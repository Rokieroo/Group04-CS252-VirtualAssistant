import "./preview";
import "./program.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BackendError, errorMessage } from "../../../api/backend";
import { ApiError } from "../../../api/courses";
import type { SyllabusDraft } from "../../../api/core";
import { syllabusError } from "../../../api/syllabus";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { bindSession } from "../entry/pipeline";
import { navigate } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Bar, Button, Chip, Empty, Skeleton, useToast } from "../../ui/kit";
import { scrollBehavior } from "../../ui/motion";
import { CourseCard, type CardActions } from "./CourseCard";
import {
  courseName,
  courseState,
  dropKind,
  groupByTier,
  labels,
  matchCourse,
  matsFromSources,
  toApiMaterialKind,
  type CourseMats,
  type CourseState,
  type MatKind,
} from "./model";
import {
  addCoursePrereq,
  addMaterial,
  addSyllabus,
  buildRoadmap,
  committedRoadmap,
  fetchProgramMap,
  fetchSources,
  fetchSprout,
  keepDraft,
  proposePrereqs,
  removeCoursePrereq,
  type ProgramCourse,
  type Sprout,
} from "./programApi";
import { courseNodeId, sproutSteps, useProgramGraph } from "./useProgramGraph";

// Material kind is kept per browser until the upload API takes it (backend gap #429).
const HINTS_KEY = "pathly.night.program.kinds";
type Hints = Record<string, Record<string, MatKind>>;
const readHints = (): Hints => {
  try {
    return JSON.parse(localStorage.getItem(HINTS_KEY) || "{}") ?? {};
  } catch {
    return {};
  }
};
const saveHint = (courseId: string, name: string, kind: MatKind) => {
  const all = readHints();
  all[courseId] = { ...all[courseId], [name]: kind };
  try {
    localStorage.setItem(HINTS_KEY, JSON.stringify(all));
  } catch {
    /* hints are only a nicety */
  }
};

function materialError(e: unknown, vi: boolean) {
  const code = e instanceof ApiError ? e.code : e instanceof BackendError ? e.code : null;
  if (e instanceof BackendError && e.status === 0)
    return vi ? "Không thể kết nối tới Pathly. Kiểm tra kết nối mạng rồi thử lại." : "Cannot reach Pathly. Check your connection and try again.";
  if (code === "not_pdf" || code === "unsupported_type")
    return vi
      ? "Chỉ hỗ trợ tệp PDF, DOCX, PPTX, ảnh (JPG/PNG) hoặc văn bản thuần (.txt)."
      : "Only PDF, DOCX, PPTX, JPG/PNG photos and plain-text (.txt) files are supported.";
  if (code === "file_too_large") return vi ? "Tệp lớn hơn 20 MB." : "The file is larger than 20 MB.";
  if (code === "invalid_pdf") return vi ? "Tệp PDF này bị hỏng hoặc không mở được." : "This PDF is damaged or cannot be opened.";
  if (code === "invalid_file") return vi ? "Tệp này bị hỏng hoặc không có văn bản đọc được." : "This file is damaged or has no readable text.";
  if (code === "scanned_pdf")
    return vi ? "Không đọc được chữ trong tệp này." : "No readable text could be found in this file.";
  if (code === "upload_in_progress") return vi ? "Tệp đang được xử lý, thử lại sau ít phút." : "That file is still being processed. Try again in a moment.";
  if (code && /^[a-z0-9_]+$/i.test(code)) return vi ? "Không thể tải tệp lên. Vui lòng thử lại." : "Could not upload this file. Please try again.";
  return syllabusError(e);
}

/**
 * Your roadmap (#337): every course of the programme by tier, with what each still needs.
 * The programme name, credits and semester need backend gap #426; edges from the goal-first
 * diagnostic are not persisted yet (#407).
 */
export default function Program() {
  const app = useApp();
  const { vi, setCourseId, reloadCourses, liveSession } = app;
  // Binds an upload or build to the learner who started it, live even after this page unmounts:
  // a reply that lands after sign-out keeps no draft, graph change or navigation for the next one.
  const bindRun = useCallback(() => {
    const started = liveSession();
    return bindSession(() => liveSession() === started);
  }, [liveSession]);
  const t = labels(vi);
  const toast = useToast();
  useCrumb([t.crumb]);

  const { data: map, error, loading, reload } = useAsync(fetchProgramMap, []);
  const [mats, setMats] = useState<Record<string, CourseMats>>({});
  const [drafts, setDrafts] = useState<Record<string, SyllabusDraft>>({});
  const [sprouts, setSprouts] = useState<Record<string, Sprout>>({});
  const [busy, setBusy] = useState<Record<string, string | null>>({});
  // Roadmaps built here, so Build stays gone while (or if) the map refresh is slow or fails.
  const [built, setBuilt] = useState<Record<string, string>>({});
  // One operation per course at a time, whether it started on a card or from the bulk picker.
  const locks = useRef(new Set<string>());
  // Courses whose last build failed in a way that may have committed a roadmap anyway: the next
  // Build checks the server's list before it may generate again.
  const unsure = useRef(new Set<string>());
  // The syllabus a failed Build already confirmed, per course: the retry generates from that one,
  // not from a newer syllabus confirmed elsewhere in the meantime.
  const confirmedFor = useRef(new Map<string, string>());
  const appRef = useRef(app);
  appRef.current = app;
  /** A roadmap found on the server after a failed Build: show it as built, and refresh the shared
   *  roadmap when this course is the selected one (selecting it again would not reload it). */
  const recovered = (c: ProgramCourse, roadmapId: string) => {
    confirmedFor.current.delete(c.id);
    setBuilt((b) => ({ ...b, [c.id]: roadmapId }));
    reload();
    // Asked of the provider, which outlives this screen: the learner may have left Program and
    // opened this course while the build was running.
    void appRef.current.reloadRoadmapIfSelected(c.id);
  };
  const [errors, setErrors] = useState<Record<string, string | null>>({});
  const [proposing, setProposing] = useState(false);
  const [over, setOver] = useState(false);
  const multi = useRef<HTMLInputElement>(null);

  // Each course's files, to tell "needs materials" from "syllabus added".
  const courseIds = map?.courses.map((c) => c.id).join("|") ?? "";
  useEffect(() => {
    if (!map) return;
    let on = true;
    const hints = readHints();
    map.courses.forEach((c) => {
      fetchSources(c.id).then(
        (s) =>
          on &&
          setMats((m) => {
            // An upload that finished before this reply is newer than it: keep what it added.
            const loaded = matsFromSources(s, hints[c.id]);
            const cur = m[c.id];
            if (!cur) return { ...m, [c.id]: loaded };
            const names = new Set(loaded.files.map((f) => f.name));
            return {
              ...m,
              [c.id]: { syllabus: loaded.syllabus ?? cur.syllabus, files: [...loaded.files, ...cur.files.filter((f) => !names.has(f.name))] },
            };
          }),
        () => on && setMats((m) => ({ ...m, [c.id]: m[c.id] ?? { syllabus: null, files: [] } })),
      );
    });
    return () => {
      on = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [courseIds]);

  // Topics of mapped courses, sprouted around their nodes on the background.
  const mappedKey = map?.courses.map((c) => c.roadmap_id ?? "").join("|") ?? "";
  useEffect(() => {
    if (!map) return;
    let on = true;
    map.courses.forEach((c) => {
      if (!c.roadmap_id || sprouts[c.id]) return;
      fetchSprout(c.roadmap_id).then(
        (s) => on && setSprouts((x) => (x[c.id] ? x : { ...x, [c.id]: s })),
        () => {},
      );
    });
    return () => {
      on = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mappedKey]);

  const states = useMemo(() => {
    const out: Record<string, CourseState> = {};
    map?.courses.forEach((c) => (out[c.id] = courseState({ roadmap_id: c.roadmap_id ?? built[c.id] ?? null }, mats[c.id])));
    return out;
  }, [map, mats, built]);

  const open = useCallback(
    (c: ProgramCourse) => {
      setCourseId(c.id);
      navigate("roadmap");
    },
    [setCourseId],
  );
  const focusCard = useCallback((c: ProgramCourse) => {
    const el = document.querySelector<HTMLElement>(`[data-course="${CSS.escape(c.id)}"]`);
    el?.scrollIntoView({ block: "center", behavior: scrollBehavior() });
    el?.querySelector<HTMLButtonElement>(".mat button:not([disabled])")?.focus({ preventScroll: true });
  }, []);

  const show = useCallback(
    (c: ProgramCourse, route: "stage" | "graph", nodeId?: string) => {
      setCourseId(c.id);
      navigate(route, nodeId);
    },
    [setCourseId],
  );
  const graph = useProgramGraph({ map, states, sprouts, t, vi, onOpen: open, onAddMaterials: focusCard, onShow: show });
  const { engine, genesis, focus } = graph;

  const setFlag = (id: string, v: string | null) => setBusy((b) => ({ ...b, [id]: v }));
  const setErr = (id: string, v: string | null) => setErrors((b) => ({ ...b, [id]: v }));

  const upload = useCallback(
    async (c: ProgramCourse, kind: "syllabus" | MatKind | "other", files: File[]): Promise<boolean> => {
      if (locks.current.has(c.id)) return false;
      locks.current.add(c.id);
      const guard = bindRun();
      setFlag(c.id, kind);
      setErr(c.id, null);
      let added = 0;
      const scanned: string[] = [];
      try {
        for (const file of kind === "syllabus" ? files.slice(0, 1) : files) {
          guard.check();
          if (kind === "syllabus") {
            const draft = await addSyllabus(c.id, file, guard);
            if (!guard.ok()) return true;
            // "Review syllabus" opens #syllabus/<id>, which reads the draft from this tab.
            keepDraft(c.id, draft);
            setDrafts((d) => ({ ...d, [c.id]: draft }));
            setMats((m) => ({ ...m, [c.id]: { syllabus: draft.file_name || file.name, files: m[c.id]?.files ?? [] } }));
            if (!c.roadmap_id) engine.status(courseNodeId(c.id), "ready");
          } else {
            const res = await addMaterial(c.id, c.title, file, toApiMaterialKind(kind));
            if (!guard.ok()) return true;
            const name = res.file_name || file.name;
            if (res.warning === "scanned_pdf") scanned.push(name);
            const matKind = kind === "other" ? null : kind;
            if (matKind) saveHint(c.id, name, matKind);
            setMats((m) => {
              const cur = m[c.id] ?? { syllabus: null, files: [] };
              return { ...m, [c.id]: { ...cur, files: [...cur.files.filter((f) => f.name !== name), { name, kind: matKind }] } };
            });
          }
          added++;
        }
        toast(
          kind === "syllabus"
            ? vi
              ? `Đã thêm đề cương cho ${courseName(c)}.`
              : `Syllabus added to ${courseName(c)}.`
            : vi
              ? `Đã thêm ${added} tệp cho ${courseName(c)}.`
              : `Added ${added} file${added === 1 ? "" : "s"} to ${courseName(c)}.`,
        );
        // Saved, but a scan has little text to read: say so instead of a plain success.
        if (scanned.length)
          setErr(
            c.id,
            vi
              ? `${scanned.join(", ")} là bản quét, có rất ít chữ đọc được. Hãy kiểm tra các trang đã trích.`
              : `${scanned.join(", ")} looks like a scan with little readable text. Check the extracted pages.`,
          );
      } catch (e) {
        if (!guard.ok()) return true;
        setErr(c.id, kind === "syllabus" ? syllabusError(e) : materialError(e, vi));
      } finally {
        locks.current.delete(c.id);
        setFlag(c.id, null);
      }
      return true;
    },
    [engine, vi, toast, bindRun],
  );

  const build = useCallback(
    async (c: ProgramCourse) => {
      if (locks.current.has(c.id)) return;
      locks.current.add(c.id);
      const guard = bindRun();
      setFlag(c.id, "build");
      setErr(c.id, null);
      let animating = false;
      // The draft is confirmed now: a retry after a failed generate must not confirm it again.
      const retire = () =>
        setDrafts((d) => {
          const next = { ...d };
          delete next[c.id];
          return next;
        });
      try {
        if (unsure.current.has(c.id)) {
          const existing = await committedRoadmap(c.id);
          if (!guard.ok()) return;
          unsure.current.delete(c.id);
          if (existing) {
            recovered(c, existing);
            return;
          }
        }
        const res = await buildRoadmap(c.id, {
          draft: drafts[c.id],
          storedAs: mats[c.id]?.syllabus,
          syllabusId: confirmedFor.current.get(c.id),
          guard,
          onConfirmed: (id) => {
            confirmedFor.current.set(c.id, id);
            if (guard.ok()) retire();
          },
        });
        if (!guard.ok()) return;
        if (!res.ok) {
          if (res.draft) keepDraft(c.id, res.draft);
          toast(vi ? "Đề cương cần được xem lại trước khi dựng." : "Check the syllabus before Pathly maps it.");
          navigate("syllabus", c.id);
          return;
        }
        retire();
        confirmedFor.current.delete(c.id);
        setBuilt((b) => ({ ...b, [c.id]: res.roadmapId }));
        const id = courseNodeId(c.id);
        engine.focusId = id;
        animating = true;
        genesis({
          kicker: mats[c.id]?.syllabus || courseName(c),
          title: c.code ? `${c.code} · ${c.title}` : c.title,
          lines: vi
            ? ["Đang đọc đề cương", "Tìm tuần học và chủ đề", "Nối các chủ đề tiên quyết", "Xếp chặng vào thời gian rảnh"]
            : ["Reading the syllabus", "Finding weeks and topics", "Linking prerequisites", "Placing stages into your free time"],
          steps: sproutSteps(engine, c.id, res.sprout),
          after: [() => engine.status(id, "built")],
          doneTitle: vi ? `${courseName(c)} đã dựng xong` : `${courseName(c)} is mapped`,
          doneLine: vi ? `${res.sprout.topics.length} chủ đề` : `${res.sprout.topics.length} topics`,
          onDone: () => {
            locks.current.delete(c.id);
            if (!guard.ok()) return;
            // The shared roadmap loads per course, and selecting the same course again does not reload it.
            void appRef.current.reloadRoadmapIfSelected(c.id);
            // A sprout without its links is not kept: the graph read after the map refresh replaces it.
            if (res.edgesRead) setSprouts((x) => ({ ...x, [c.id]: res.sprout }));
            // The course counts as built from `built` until the map refresh agrees.
            setFlag(c.id, null);
            reload();
            void reloadCourses();
          },
        });
      } catch (e) {
        if (!guard.ok()) return;
        // The generate POST may have committed before its reply was lost: ask the server before
        // Build is offered again, so a retry never makes a second roadmap.
        let existing: string | null | undefined;
        try {
          existing = await committedRoadmap(c.id);
        } catch {
          existing = undefined;
        }
        if (!guard.ok()) return;
        if (existing) {
          recovered(c, existing);
          // The server shows a roadmap for this course, not which attempt (this tab or another)
          // made it: say what is true without claiming this Build succeeded.
          toast(vi ? `${courseName(c)} đã có lộ trình. Hãy mở để kiểm tra.` : `${courseName(c)} already has a roadmap. Open it to check.`);
        } else if (existing === undefined) {
          unsure.current.add(c.id);
          setErr(
            c.id,
            `${syllabusError(e)} ${
              vi ? "Không kiểm tra được lộ trình đã được tạo chưa: bấm Dựng để kiểm tra lại trước." : "Pathly couldn’t check whether a roadmap was made, so Build checks again first."
            }`,
          );
        } else {
          // Empty now, but a generate whose reply was lost may still commit later: the next Build
          // checks the list again right before generating. (Only the server can rule a duplicate
          // out completely; see the review thread on #435.)
          unsure.current.add(c.id);
          setErr(c.id, syllabusError(e));
        }
      } finally {
        if (!animating) {
          locks.current.delete(c.id);
          setFlag(c.id, null);
        }
      }
    },
    [drafts, mats, engine, genesis, vi, reload, reloadCourses, toast, bindRun],
  );

  const edgeError = (e: unknown) =>
    e instanceof BackendError && e.status === 409
      ? vi
        ? "Không thể nối: các môn sẽ tạo thành vòng lặp."
        : "That link would make a loop between courses."
      : errorMessage(e);

  const actions: CardActions = {
    onUpload: (c, k, f) => void upload(c, k, f),
    onBuild: (c) => void build(c),
    onOpen: open,
    onReview: (c) => navigate("syllabus", c.id),
    onFocus: (c) => focus(c ? courseNodeId(c.id) : null),
    onAddPrereq: async (c, parentId) => {
      const guard = bindRun();
      setErr(c.id, null);
      try {
        await addCoursePrereq(c.id, parentId);
        if (guard.ok()) reload();
      } catch (e) {
        if (guard.ok()) setErr(c.id, edgeError(e));
      }
    },
    onRemovePrereq: async (c, parentId) => {
      const guard = bindRun();
      setErr(c.id, null);
      try {
        await removeCoursePrereq(c.id, parentId);
        if (guard.ok()) reload();
      } catch (e) {
        if (guard.ok()) setErr(c.id, edgeError(e));
      }
    },
  };

  const suggest = async () => {
    // The toasts outlive this page (and a sign-out): an old learner's result must not show.
    const guard = bindRun();
    setProposing(true);
    try {
      const r = await proposePrereqs();
      if (!guard.ok()) return;
      toast(
        r.created_count
          ? vi
            ? `Đã thêm ${r.created_count} liên kết môn tiên quyết.`
            : `Added ${r.created_count} prerequisite link${r.created_count === 1 ? "" : "s"}.`
          : vi
            ? "Không tìm thấy liên kết mới."
            : "No new links found.",
      );
      reload();
    } catch (e) {
      if (guard.ok()) toast(errorMessage(e));
    } finally {
      setProposing(false);
    }
  };

  /** Several files at once, placed by the course code in their names. */
  const take = async (files: File[]) => {
    if (!map) return;
    const miss: string[] = [];
    const plan = new Map<string, { c: ProgramCourse; kind: "syllabus" | MatKind | "other"; files: File[] }>();
    files.forEach((f) => {
      const c = matchCourse(f.name, map.courses);
      if (!c) return miss.push(f.name);
      const kind = dropKind(f.name, Boolean(mats[c.id]?.syllabus || c.roadmap_id || plan.has(c.id + "syllabus")));
      const key = c.id + kind;
      const p = plan.get(key) ?? { c, kind, files: [] };
      p.files.push(f);
      plan.set(key, p);
    });
    const skipped: string[] = [];
    const held: string[] = [];
    for (const p of plan.values()) {
      // A course takes one syllabus: the rest are named instead of silently dropped.
      if (p.kind === "syllabus") skipped.push(...p.files.slice(1).map((f) => f.name));
      if (!(await upload(p.c, p.kind, p.files))) held.push(...p.files.map((f) => f.name));
    }
    if (skipped.length)
      toast(
        vi
          ? `Mỗi môn chỉ có một đề cương, nên chưa thêm ${skipped.join(", ")}. Thêm lại từ thẻ môn nếu đó mới là đề cương.`
          : `Each course takes one syllabus, so ${skipped.join(", ")} wasn’t added. Add it from its card if it’s the right one.`,
      );
    if (held.length)
      toast(
        vi
          ? `${held.join(", ")} chưa được thêm vì môn đó đang bận. Thử lại khi xong.`
          : `${held.join(", ")} wasn’t added because that course is busy. Try again when it’s done.`,
      );
    if (miss.length)
      toast(
        vi
          ? `Không xếp được ${miss.join(", ")}: thêm từ thẻ môn học.`
          : `Couldn’t place ${miss.join(", ")}: add it from its course card.`,
      );
  };

  if (loading && !map)
    return (
      <div className="stack" aria-busy="true">
        <Skeleton height={110} />
        <Skeleton height={90} />
        <div className="grid g3">
          <Skeleton height={320} />
          <Skeleton height={320} />
          <Skeleton height={320} />
        </div>
      </div>
    );
  if (error && !map)
    return (
      <Alert
        tone="red"
        action={
          <Button sm onClick={reload}>
            {t.retry}
          </Button>
        }
      >
        {error}
      </Alert>
    );
  if (!map || !map.courses.length)
    return (
      <Empty title={t.empty} action={<Button variant="primary" href="#upload">{t.upload}</Button>}>
        {t.emptyBody}
      </Empty>
    );

  const tiers = groupByTier(map, vi);
  const total = map.courses.length;
  const ready = map.courses.filter((c) => states[c.id] !== "needs").length;
  const mapped = map.courses.filter((c) => states[c.id] === "built").length;
  const pct = Math.round(map.term_progress_pct || 0);

  return (
    <div className="pg">
      <div className="head">
        <div>
          <div className="kicker">{t.kicker}</div>
          <h1 style={{ marginTop: 8 }}>{t.title}</h1>
          <p className="sub">{t.sub(total)}</p>
        </div>
        <div className="row">
          <Chip tone={ready === total ? "teal" : "amber"}>{t.ready(ready, total)}</Chip>
          <Chip>{t.mapped(mapped)}</Chip>
          <Button sm variant="ghost" onClick={suggest} disabled={proposing || total < 2}>
            {proposing ? "…" : t.suggest}
          </Button>
        </div>
      </div>

      {error && (
        <Alert tone="red" action={<Button sm onClick={reload}>{t.retry}</Button>}>
          {error}
        </Alert>
      )}

      <div className="card tight prog-bar">
        <div className="pg-meter">
          <div className="row between">
            <span className="kicker">{t.progress}</span>
            <b className="mono">{pct}%</b>
          </div>
          <div aria-label={t.progress}>
            <Bar value={pct / 100} />
          </div>
          <div className="legend" style={{ gap: 16 }}>
            <span>
              <i className="dot" style={{ background: "var(--teal)", boxShadow: "0 0 8px var(--teal)" }} />
              {t.legend.built}
            </span>
            <span>
              <i className="dot" style={{ background: "var(--lav)", boxShadow: "0 0 8px var(--lav)" }} />
              {t.legend.ready}
            </span>
            <span>
              <i className="dot" style={{ border: "1px dashed var(--amber)" }} />
              {t.legend.needs}
            </span>
          </div>
          <span className="faint pg-hint">{t.legendHint}</span>
        </div>
        <div
          className={`drop mini${over ? " over" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setOver(false);
            void take([...e.dataTransfer.files]);
          }}
        >
          <div>
            <b>{t.dropTitle}</b>
            <div className="faint" style={{ fontSize: 12 }}>
              {t.dropHint}
            </div>
          </div>
          <Button sm onClick={() => multi.current?.click()}>
            {t.choose}
          </Button>
          <input
            ref={multi}
            type="file"
            multiple
            hidden
            accept=".pdf,.docx,.txt,.pptx,.jpg,.jpeg,.png"
            aria-label={t.dropTitle}
            data-testid="program-files"
            onChange={(e) => {
              const files = [...(e.target.files ?? [])];
              e.target.value = "";
              if (files.length) void take(files);
            }}
          />
        </div>
      </div>

      {tiers.map((g) => (
        <section key={g.tier} className="pg-tier" aria-labelledby={`pg-tier-${g.tier}`}>
          <h2 id={`pg-tier-${g.tier}`} className="pg-tier-h">
            <span className="kicker">{t.tier(g.tier, g.label)}</span>
            <span className="faint pg-count">
              {g.courses.length} {vi ? "môn" : g.courses.length === 1 ? "course" : "courses"}
            </span>
          </h2>
          <ul className="grid g3 pg-list" role="list">
            {g.courses.map((c) => (
              <li key={c.id}>
                <CourseCard
                  course={c}
                  map={map}
                  state={states[c.id]}
                  mats={mats[c.id]}
                  busy={busy[c.id] ?? null}
                  error={errors[c.id] ?? null}
                  hasDraft={Boolean(drafts[c.id])}
                  t={t}
                  vi={vi}
                  tierLabel={g.label}
                  actions={actions}
                />
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
