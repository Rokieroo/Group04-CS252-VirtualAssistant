/**
 * Syllabus check (#338, `#syllabus/<courseId>`): reopen the saved syllabus and fix it. Tabs
 * Outcomes · Weeks & topics · Assessments · Textbooks, each row with its page chip. Topics are
 * one title each (never split on commas); topics from the original syllabus are only hidden or
 * marked known, topics the learner added can be renamed or removed. Confirm saves it back.
 */
import "./preview";
import "./roadmap.css";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { BackendError, call } from "../../../api/backend";
import { liveCoreService, type SyllabusDraft } from "../../../api/core";
import { AI_DRAFT_ID, confirmGoalSyllabus } from "../../../api/onboarding";
import { setNodeKnown } from "../../../api/placement";
import { confirmationPayload, fetchSavedSyllabus, renameCourse, syllabusError, validateDraft, weightTotal } from "../../../api/syllabus";
import type { Roadmap } from "../../../api/types";
import { useApp } from "../../data/AppData";
import { DateField } from "../../../components/DateField";
import { useAsync } from "../../data/useAsync";
import { readUnsaved, syllabusKey, useUnsaved } from "../../data/unsaved";
import { courseGenesisOptions } from "../../graph/data";
import { useLivingGraph } from "../../graph/LivingGraph";
import { href, navigate } from "../../router";
import { useCrumb } from "../../shell/Shell";
import { Alert, Button, Chip, Empty, Head, Skeleton, Tabs, useToast } from "../../ui/kit";
import { dropDraft, keepDraft, readDraft } from "../entry/drafts";
import { useSyLabels, type SyLabels } from "./labels";
import {
  activeBuilds,
  buildListeners,
  cleanDraft,
  commitSyllabusRoadmap,
  groupBlocking,
  groupNotices,
  normalizeDraft,
  notifyBuilds,
  pendingDraft,
  pruneWarningsAt,
  sortDraftWeeks,
  type SectionTarget,
  type Tab,
} from "./syllabusDraft";

export { normalizeDraft };

const Page = ({ n, S }: { n?: number | null; S: SyLabels }) =>
  n != null ? <Chip tone="cite">{S.page(n)}</Chip> : <Chip tone="nosrc">{S.noPage}</Chip>;

export default function Syllabus({ arg }: { arg?: string }) {
  const fieldPrefix = useId();
  const { course, courses, roadmap, graph, reloadRoadmap, reloadRoadmapIfSelected, reloadCourses, setCourseId, liveSession, k12, vi } = useApp();
  const lg = useLivingGraph();
  const S = useSyLabels();
  const toast = useToast();
  const courseId = arg || course?.id || "";
  const isUnsavedAiDraft = courseId === AI_DRAFT_ID;
  const courseLabel = isUnsavedAiDraft ? undefined : courses?.find((c) => c.id === courseId);
  useCrumb([
    isUnsavedAiDraft
      ? { label: S.aiDraft, href: href("start") }
      : courseLabel
        ? { label: courseLabel.code || courseLabel.title, href: href("roadmap", courseId) }
        : { label: "Roadmap", href: "#roadmap" },
    S.title,
  ]);

  const saved = useAsync(
    courseId
      ? () =>
          // An upload that needs review leaves its unconfirmed draft in this tab. It is newer than any
          // confirmed syllabus on the server (e.g. a replaced syllabus), so it wins when present.
          Promise.resolve(pendingDraft(courseId)).then(
            (pending) =>
              pending ??
              (isUnsavedAiDraft
                ? null
                : fetchSavedSyllabus(courseId).then(normalizeDraft, (e: unknown) => {
                    if (e instanceof BackendError && e.status === 404) return null;
                    throw e;
                  })),
          )
      : null,
    [courseId, isUnsavedAiDraft],
  );
  const [draft, setDraft] = useState<SyllabusDraft | null>(null);
  const [edited, setEdited] = useState<Set<string>>(new Set());
  // The course `draft` was loaded for: it trails `courseId` while another course is loading.
  const [draftCourse, setDraftCourse] = useState(courseId);
  const [tab, setTab] = useState<Tab>("weeks");
  const [courseOpen, setCourseOpen] = useState<boolean | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const buildKey = `${liveSession()}:${courseId}`;
  const [building, setBuilding] = useState(() => activeBuilds.has(buildKey));
  useEffect(() => {
    const sync = () => setBuilding(activeBuilds.has(buildKey));
    sync();
    buildListeners.add(sync);
    return () => {
      buildListeners.delete(sync);
    };
  }, [buildKey]);
  const courseInfoRef = useRef<HTMLDetailsElement>(null);
  const tabsCardRef = useRef<HTMLDivElement>(null);
  // Does this course have a roadmap yet? A confirmed syllabus without one offers "Build roadmap".
  const roadmapsPath = `/courses/${encodeURIComponent(courseId)}/roadmaps`;
  const roadmaps = useAsync(courseId && !isUnsavedAiDraft ? async () => ({ courseId, list: await call<Roadmap[]>(roadmapsPath) }) : null, [courseId, isUnsavedAiDraft, roadmap?.id]);
  // A build outlives the screen: once the learner left it (or this course), it must not navigate.
  const mounted = useRef(false);
  const cancelGenesisRef = useRef<(() => void) | null>(null);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      cancelGenesisRef.current?.();
      cancelGenesisRef.current = null;
    };
  }, []);
  const activeCourse = useRef(courseId);
  activeCourse.current = courseId;
  useEffect(() => {
    if (saved.data !== undefined) {
      // Edits put aside when this learner's session expired are newer than any saved copy.
      const back = readUnsaved<{ draft: SyllabusDraft; edited: string[] }>(syllabusKey(activeCourse.current));
      setDraftCourse(activeCourse.current);
      setDraft(back?.draft ?? saved.data);
      setEdited(new Set(back?.edited));
      setCourseOpen(undefined);
      setDone(false);
      setError("");
      if (back) toast(S.restored);
    }
    // Runs once per load; the toast and its language must not reload the form.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saved.data]);
  const unsaved = useMemo(() => ({ draft, edited: [...edited] }), [draft, edited]);
  useUnsaved(syllabusKey(draftCourse), unsaved, draft?.status === "draft");
  // An import still waiting for review keeps its edits when the learner opens another page (#290).
  useEffect(() => {
    if (draft?.status === "draft" && readDraft(draftCourse)) keepDraft(draftCourse, draft);
  }, [draft, draftCourse]);

  const warnings = useMemo(() => {
    if (!draft) return [];
    const total = weightTotal(draft.assessments);
    return validateDraft(draft).map((w) => ({ ...w, message: S.warning(w.code, w.message, total) }));
  }, [draft, S]);
  const blocking = useMemo(() => warnings.filter((w) => w.blocking), [warnings]);
  const groupedBlocking = useMemo(() => (draft ? groupBlocking(blocking, draft.weeks, S) : []), [blocking, draft, S]);
  const notices = useMemo(() => warnings.filter((w) => !w.blocking), [warnings]);
  const groupedNotices = useMemo(() => (draft ? groupNotices(notices, draft.weeks, S) : []), [notices, draft, S]);

  // Topics of the roadmap by title, so an original topic can be marked known.
  const stageByTitle = useMemo(() => {
    const m = new Map<string, { id: string; known: boolean }>();
    const known = new Map((graph?.nodes ?? []).map((n) => [n.id, Boolean(n.known)]));
    if (roadmap && roadmap.course_id === courseId)
      roadmap.nodes.filter((n) => n.type === "topic").forEach((n) => m.set(n.title.trim().toLocaleLowerCase(), { id: n.id, known: known.get(n.id) ?? false }));
    return m;
  }, [roadmap, graph, courseId]);
  const [knownOverride, setKnownOverride] = useState<Record<string, boolean>>({});

  if (!courseId) return <Empty title={S.noCourse} action={<Button href={href("courses")}>{S.back}</Button>} />;
  if (saved.error)
    return (
      <div className="stack">
        <Head title={S.title} />
        <Alert tone="red" action={<Button sm onClick={saved.reload}>{S.retry}</Button>}>
          <b>{S.loadFailed}</b> {saved.error}
        </Alert>
      </div>
    );
  if (saved.loading || saved.data === undefined)
    return (
      <div className="stack" aria-busy="true">
        <Skeleton height={64} />
        <Skeleton height={320} />
      </div>
    );
  if (!draft)
    return (
      <Empty title={S.noSyllabus} action={<Button variant="primary" href={href("upload")}>{S.upload}</Button>}>
        {S.noSyllabusBody}
      </Empty>
    );

  const isAiDraftCourse = courseLabel?.origin === "ai_draft";
  const hasUploadedSource = draft.pages > 0 || Object.keys(draft.source_pages ?? {}).length > 0;
  const aiDraft = isUnsavedAiDraft || (isAiDraftCourse && !hasUploadedSource);
  // Nothing cites an AI outline, so its topics can be reworded or removed until it is first saved.
  const freeTopics = aiDraft && !draft.id;
  const mark = (key: string) => setEdited((prev) => (prev.has(key) ? prev : new Set(prev).add(key)));
  const update = (patch: Partial<SyllabusDraft>) => {
    setDraft((d) => (d ? { ...d, ...patch, status: "draft" } : d));
    setDone(false);
  };
  const ackWarnings = (keys: string[]) => {
    setDraft((d) =>
      d
        ? {
            ...d,
            reviewed_warnings: [...new Set([...(d.reviewed_warnings ?? []), ...keys])],
            status: "draft",
          }
        : d,
    );
    setDone(false);
  };
  const editWeek = (i: number, fn: (w: SyllabusDraft["weeks"][number]) => SyllabusDraft["weeks"][number]) =>
    update({ weeks: draft.weeks.map((w, j) => (j === i ? fn(w) : w)) });
  const mutateDraft = (fn: (d: SyllabusDraft) => Partial<SyllabusDraft>) => {
    setDraft((d) => (d ? { ...d, ...fn(d), status: "draft" } : d));
    setDone(false);
  };
  const detailsOf = (w: SyllabusDraft["weeks"][number]) => w.topics.map((_, j) => w.topic_details?.[j] ?? {});

  const addOutcome = () =>
    update({
      outcomes: [...draft.outcomes, { code: `CLO${draft.outcomes.length + 1}`, description: "" }],
    });
  const addWeek = () => {
    const nextWeek = draft.weeks.reduce((max, w) => Math.max(max, Number(w.week) || 0), 0) + 1;
    update({
      weeks: [...draft.weeks, { week: nextWeek, topics: [""], topic_details: [{ origin: "user_custom" }] }],
    });
  };
  const addAssessment = () =>
    update({
      assessments: [...draft.assessments, { name: "", weight: undefined, due_week: null }],
    });
  const addTextbook = () =>
    update({
      textbooks: [...draft.textbooks, { title: "", author: "", required: true }],
    });

  async function toggleKnown(id: string, value: boolean) {
    setKnownOverride((k) => ({ ...k, [id]: value }));
    try {
      await setNodeKnown(id, value);
      void reloadRoadmap();
    } catch {
      setKnownOverride((k) => ({ ...k, [id]: !value }));
      toast(S.knownFailed);
    }
  }

  const sortWeeks = () => {
    setEdited((prev) => new Set([...prev].filter((k) => !k.startsWith("w."))));
    update(sortDraftWeeks(draft));
  };

  async function confirm() {
    // `done` clears on the next edit: nothing new to save until then.
    if (!draft || done || blocking.length) return;
    setBusy(true);
    setError("");
    try {
      const cleaned = cleanDraft(draft, freeTopics);
      if (isUnsavedAiDraft) {
        if (validateDraft(cleaned).some((w) => w.blocking)) {
          setError(syllabusError(new BackendError(422, "has_blocking_warnings")));
          return;
        }
        const title = String(cleaned.course?.title?.value ?? "").trim() || S.aiDraft;
        const made = await confirmGoalSyllabus({
          title,
          level: cleaned.ai_draft?.level ?? (k12 ? "k12" : "university"),
          language: cleaned.ai_draft?.language ?? (k12 ? "vi" : "en"),
          syllabus: confirmationPayload(cleaned),
        });
        dropDraft(AI_DRAFT_ID);
        setDraft({ ...cleaned, id: made.syllabus.id, course_id: made.course.id, status: "confirmed" });
        setEdited(new Set());
        await reloadCourses();
        setCourseId(made.course.id);
        toast(S.confirmed);
        navigate("syllabus", made.course.id, true);
        return;
      }
      const next = await liveCoreService.confirm({ ...cleaned, course_id: draft.course_id ?? courseId });
      // The course name follows the header only where the learner changed it (best effort).
      await renameCourse(
        { id: courseId, title: courseLabel?.title, code: courseLabel?.code },
        {
          title: edited.has("course.title") ? draft.course?.title?.value : "",
          code: edited.has("course.code") ? draft.course?.code?.value : "",
        },
      ).catch(() => null);
      await reloadCourses(); // saving can also change the course's name, code or language
      setDraft(normalizeDraft(next));
      dropDraft(courseId);
      setEdited(new Set());
      setDone(true);
      toast(S.confirmed);
    } catch (e) {
      setError(syllabusError(e));
    } finally {
      setBusy(false);
    }
  }

  /** First roadmap for a confirmed syllabus (the upload stopped for review before generating). */
  async function build() {
    if (!draft?.id || building || activeBuilds.has(buildKey)) return;
    const g = liveSession();
    const key = `${g}:${courseId}`;
    const owns = () => mounted.current && activeCourse.current === courseId && liveSession() === g;
    setError("");
    const task = (async () => {
      const result = await commitSyllabusRoadmap(draft.id, courseId, roadmapsPath, () => liveSession() === g);
      if (!result) return;
      if (!result.ok) {
        if (!owns()) return;
        setError(`${S.buildFailed} ${syllabusError(result.error)}`);
        // Build comes back only after a successful empty list; a failed check offers its retry.
        if (result.roadmaps) roadmaps.setData({ courseId, list: result.roadmaps });
        else roadmaps.reload();
        return;
      }
      // Refresh the selected course immediately (avoids stale `course` closure when courses finish loading late).
      const refresh = reloadRoadmapIfSelected(courseId, { reset: true });
      const topics = result.nodes.filter((n) => n.type === "topic");
      const openRoadmap = () => {
        if (!owns()) return;
        setCourseId(courseId);
        navigate("roadmap", courseId);
      };
      if (topics.length > 0 && owns()) {
        const targetCourse = courseLabel ?? {
          id: courseId,
          title: courseField("title") || courseId,
          code: courseField("code") || null,
        };
        await new Promise<void>((resolve) => {
          let settled = false;
          const finish = () => {
            if (settled) return;
            settled = true;
            cancelGenesisRef.current = null;
            resolve();
          };
          const anim = lg.genesis(
            courseGenesisOptions({
              engine: lg.engine,
              course: targetCourse,
              topics,
              edges: result.edges,
              kicker: draft.file_name || targetCourse.code || S.title,
              counts: {
                weeks: draft.weeks.length,
                outcomes: draft.outcomes.length,
                assessments: draft.assessments.length,
              },
              vi,
              onDone: () => {
                // Wait briefly for the roadmap refresh so skipping genesis never flashes empty hub-only nodes.
                let timer = 0;
                const bounded = Promise.race([
                  refresh,
                  new Promise<void>((r) => {
                    timer = window.setTimeout(r, 1500);
                  }),
                ]).finally(() => window.clearTimeout(timer));
                void bounded.then(() => {
                  finish();
                  openRoadmap();
                });
              },
            }),
          );
          cancelGenesisRef.current = () => {
            anim.cancel();
            finish();
          };
        });
        return;
      }
      await refresh;
      openRoadmap();
    })();
    activeBuilds.set(key, task);
    notifyBuilds();
    try {
      await task;
    } finally {
      activeBuilds.delete(key);
      notifyBuilds();
    }
  }
  const currentList = roadmaps.data && roadmaps.data.courseId === courseId ? roadmaps.data.list : undefined;
  const hasRoadmap = (roadmap != null && roadmap.course_id === courseId) || Boolean(currentList?.length);
  const confirmedSyllabus = draft.status === "confirmed" && Boolean(draft.id);
  const canBuild = confirmedSyllabus && !hasRoadmap && (building || (currentList !== undefined && !roadmaps.loading && !roadmaps.error));
  // Without the roadmap list there is no telling whether Build is safe: say so and offer a retry.
  const roadmapsFailed = confirmedSyllabus && !hasRoadmap && Boolean(roadmaps.error) && !roadmaps.loading;

  // Term dates let the validator check estimated weeks, so offer them when there are any.
  const courseField = (key: string) => String(draft.course?.[key]?.value ?? "");
  const setCourseField = (key: string, value: string) => {
    const courseInfo = { ...(draft.course ?? {}) };
    courseInfo[key] = value ? { ...courseInfo[key], value } : { value: "" };
    mark(`course.${key}`);
    update({ course: courseInfo });
  };
  const needsTerm =
    draft.weeks.some((w) => w.estimated) ||
    blocking.some((w) => w.code === "term_order" || w.code === "invalid_term_date" || w.path === "course" || w.path?.startsWith("course."));

  function jumpTo(target: SectionTarget) {
    if (target === "course") {
      setCourseOpen(true);
      courseInfoRef.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
      return;
    }
    setTab(target);
    tabsCardRef.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }

  // validateDraft owns the weight rules; the screen only reads its verdict.
  const hasWarning = (code: string) => warnings.some((w) => w.code === code);
  const hasAnyWeight = !hasWarning("missing_weights");
  const weightOutOfRange = hasWarning("weight_range");
  const weightsSumOff = hasWarning("weights_sum");
  const weightsOff = weightOutOfRange || weightsSumOff;
  const total = weightTotal(draft.assessments);
  const ed = (k: string) => (edited.has(k) ? " edited" : "");

  let body = null;
  if (tab === "clo")
    body = (
      <>
        {draft.outcomes.length ? (
          <table>
            <thead>
              <tr>
                <th style={{ width: 110 }}>{S.code}</th>
                <th>{S.outcome}</th>
                <th style={{ width: 110 }}>{S.source}</th>
                <th style={{ width: 90 }} />
              </tr>
            </thead>
            <tbody>
              {draft.outcomes.map((o, i) => (
                <tr key={i} className={ed(`clo.${i}`).trim()}>
                  <td>
                    <input
                      type="text"
                      className="sy-cell mono"
                      aria-label={`${S.code} ${i + 1}`}
                      placeholder={String(i + 1)}
                      value={o.code}
                      onChange={(e) => {
                        mark(`clo.${i}`);
                        update({ outcomes: draft.outcomes.map((x, j) => (j === i ? { ...x, code: e.target.value } : x)) });
                      }}
                    />
                  </td>
                  <td>
                    <input
                      type="text"
                      className="sy-cell"
                      aria-label={`${S.outcome} ${o.code || i + 1}`}
                      value={o.description}
                      onChange={(e) => {
                        mark(`clo.${i}`);
                        update({ outcomes: draft.outcomes.map((x, j) => (j === i ? { ...x, description: e.target.value } : x)) });
                      }}
                    />
                  </td>
                  <td>
                    <Page n={o.source_page} S={S} />
                  </td>
                  <td>
                    <Button
                      sm
                      variant="ghost"
                      aria-label={S.removeRow(o.code || `${S.outcome} ${i + 1}`)}
                      onClick={() =>
                        mutateDraft((d) => ({
                          outcomes: d.outcomes.filter((_, j) => j !== i),
                          ...pruneWarningsAt(d, "outcomes", i),
                        }))
                      }
                    >
                      {S.remove}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Empty title={S.noOutcomes} />
        )}
        <div className="sy-table-foot">
          <Button sm variant="ghost" onClick={addOutcome}>
            + {S.addOutcome}
          </Button>
        </div>
      </>
    );
  if (tab === "weeks") {
    const estIdx = draft.weeks.reduce<number[]>((acc, w, i) => ((w.estimated || edited.has(`w.${i}.est`)) ? [...acc, i] : acc), []);
    const estChecked = estIdx.filter((i) => Boolean(draft.weeks[i].estimated)).length;
    const hideTargets = draft.weeks.flatMap((w, i) =>
      detailsOf(w)
        .map((d, j) => (d.origin !== "user_custom" ? ([i, j, Boolean(d.hidden)] as const) : null))
        .filter((x): x is readonly [number, number, boolean] => x !== null),
    );
    const hiddenCount = hideTargets.filter((x) => x[2]).length;
    body = (
      <>
        {draft.weeks.length ? (
          <>
            <p className="faint sy-protected-hint">{freeTopics ? S.aiDraftTopics : S.protectedHint}</p>
            {(estIdx.length > 0 || hideTargets.length > 0) && (
              <div className="sy-bulk">
                {estIdx.length > 0 && (
                  <label className="sy-check">
                    <input
                      type="checkbox"
                      checked={estChecked === estIdx.length}
                      ref={(el) => {
                        if (el) el.indeterminate = estChecked > 0 && estChecked < estIdx.length;
                      }}
                      onChange={(e) => {
                        const next = e.target.checked;
                        const set = new Set(estIdx);
                        setEdited((prev) => new Set([...prev, ...estIdx.map((i) => `w.${i}.est`)]));
                        update({ weeks: draft.weeks.map((w, i) => (set.has(i) ? { ...w, estimated: next } : w)) });
                      }}
                    />
                    {S.selectAllEstimated}
                  </label>
                )}
                {hideTargets.length > 0 && (
                  <label className="sy-check">
                    <input
                      type="checkbox"
                      checked={hiddenCount === hideTargets.length}
                      ref={(el) => {
                        if (el) el.indeterminate = hiddenCount > 0 && hiddenCount < hideTargets.length;
                      }}
                      onChange={(e) => {
                        const next = e.target.checked;
                        const marks = hideTargets.map(([i, j]) => `w.${i}.${j}`);
                        setEdited((prev) => new Set([...prev, ...marks]));
                        update({
                          weeks: draft.weeks.map((w) => ({
                            ...w,
                            topic_details: detailsOf(w).map((d) => (d.origin !== "user_custom" ? { ...d, hidden: next } : d)),
                          })),
                        });
                      }}
                    />
                    {S.selectAllHide}
                  </label>
                )}
              </div>
            )}
            <table className="sy-weeks">
              <thead>
                <tr>
                  <th style={{ width: 115 }}>{S.week}</th>
                  <th>{S.topics}</th>
                  <th style={{ width: 110 }}>{S.source}</th>
                </tr>
              </thead>
              <tbody>
                {draft.weeks.map((w, i) => {
                  const details = detailsOf(w);
                  const allCustom = details.every((d, j) => d.origin === "user_custom" || !w.topics[j]?.trim());
                  return (
                    <tr key={i}>
                      <td className="mono">
                        <div className="row" style={{ gap: 4, flexWrap: "nowrap" }}>
                          <span aria-hidden="true">W</span>
                          <input
                            type="number"
                            className="sy-num"
                            min={1}
                            max={52}
                            aria-label={S.weekNumberLabel(i + 1)}
                            value={Number.isFinite(w.week) ? w.week : ""}
                            onChange={(e) => {
                              mark(`w.${i}.num`);
                              const v = e.target.value === "" ? Number.NaN : Number(e.target.value);
                              editWeek(i, (x) => ({ ...x, week: v }));
                            }}
                          />
                        </div>
                        {(w.estimated || edited.has(`w.${i}.est`)) && (
                          <label className="sy-check" style={{ display: "flex", fontFamily: "inherit" }}>
                            <input
                              type="checkbox"
                              aria-label={S.estimatedWeek(w.week)}
                              checked={Boolean(w.estimated)}
                              onChange={(e) => {
                                mark(`w.${i}.est`);
                                editWeek(i, (x) => ({ ...x, estimated: e.target.checked }));
                              }}
                            />
                            {S.estimated}
                          </label>
                        )}
                        {allCustom && (
                          <Button
                            sm
                            variant="ghost"
                            aria-label={S.removeRow(`${S.week} ${w.week}`)}
                            onClick={() =>
                              mutateDraft((d) => ({
                                weeks: d.weeks.filter((_, j) => j !== i),
                                ...pruneWarningsAt(d, "weeks", i),
                              }))
                            }
                          >
                            {S.remove}
                          </Button>
                        )}
                      </td>
                      <td>
                        <div className="sy-topics">
                          {w.topics.map((t, j) => {
                            const d = details[j];
                            const custom = d.origin === "user_custom";
                            const editable = custom || freeTopics;
                            const stage = !custom ? stageByTitle.get(t.trim().toLocaleLowerCase()) : undefined;
                            const isKnown = stage ? (knownOverride[stage.id] ?? stage.known) : false;
                            const k = `w.${i}.${j}`;
                            return (
                              <div key={j} className={`sy-topic${d.hidden ? " hidden" : ""}${ed(k)}`}>
                                <input
                                  type="text"
                                  aria-label={S.topicLabel(w.week, j + 1)}
                                  value={t}
                                  readOnly={!editable}
                                  title={editable ? undefined : aiDraft ? S.aiDraft : S.original}
                                  onChange={(e) => {
                                    mark(k);
                                    const value = e.target.value; // one title; commas stay inside it
                                    editWeek(i, (x) => ({ ...x, topics: x.topics.map((v, n) => (n === j ? value : v)) }));
                                  }}
                                />
                                <Chip tone={custom ? "lav" : undefined}>{custom ? S.custom : aiDraft ? S.aiDraft : S.original}</Chip>
                                {editable ? (
                                  <Button
                                    sm
                                    variant="ghost"
                                    aria-label={S.removeTopic(t)}
                                    onClick={() =>
                                      mutateDraft((d) => ({
                                        weeks: d.weeks.map((x, wi) =>
                                          wi === i
                                            ? {
                                                ...x,
                                                topics: x.topics.filter((_, n) => n !== j),
                                                topic_details: detailsOf(x).filter((_, n) => n !== j),
                                              }
                                            : x,
                                        ),
                                        ...pruneWarningsAt(d, `weeks.${i}.topics`, j),
                                      }))
                                    }
                                  >
                                    {S.remove}
                                  </Button>
                                ) : (
                                  <span className="row" style={{ gap: 10, flexWrap: "nowrap" }}>
                                    <label className="sy-check">
                                      <input
                                        type="checkbox"
                                        aria-label={S.hideTopic(t)}
                                        checked={Boolean(d.hidden)}
                                        onChange={(e) => {
                                          mark(k);
                                          editWeek(i, (x) => ({ ...x, topic_details: detailsOf(x).map((v, n) => (n === j ? { ...v, hidden: e.target.checked } : v)) }));
                                        }}
                                      />
                                      {S.hide}
                                    </label>
                                    {stage && (
                                      <label className="sy-check">
                                        <input type="checkbox" aria-label={S.markKnownTopic(t)} checked={isKnown} onChange={(e) => void toggleKnown(stage.id, e.target.checked)} />
                                        {S.markKnown}
                                      </label>
                                    )}
                                  </span>
                                )}
                              </div>
                            );
                          })}
                          <div>
                            <Button
                              sm
                              variant="ghost"
                              onClick={() => editWeek(i, (x) => ({ ...x, topics: [...x.topics, ""], topic_details: [...detailsOf(x), { origin: "user_custom" }] }))}
                            >
                              + {S.addTopic}
                            </Button>
                          </div>
                        </div>
                      </td>
                      <td>
                        <Page n={w.source_page} S={S} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </>
        ) : (
          <Empty title={S.noWeeks} />
        )}
        <div className="sy-table-foot">
          <Button sm variant="ghost" onClick={addWeek}>
            + {S.addWeek}
          </Button>
        </div>
      </>
    );
  }
  if (tab === "assess")
    body = (
      <>
        {draft.assessments.length ? (
          <>
            <div className="sy-warn">
              {!hasAnyWeight ? (
                <Alert icon="i">{S.weightsUnset}</Alert>
              ) : weightOutOfRange ? (
                <Alert>
                  <b>{S.weightRange}</b>
                  {weightsSumOff ? ` ${S.weightsOff(total)}` : ""}
                </Alert>
              ) : weightsSumOff ? (
                <Alert>
                  <b>{S.weightsOff(total)}</b>
                </Alert>
              ) : (
                <Alert tone="teal" icon="✓">
                  {S.weightsOk}
                </Alert>
              )}
            </div>
            <table>
              <thead>
                <tr>
                  <th>{S.assessment}</th>
                  <th style={{ width: 95 }}>{S.week}</th>
                  <th style={{ width: 150 }}>{S.dueDate}</th>
                  <th style={{ width: 120 }}>{S.weight}</th>
                  <th style={{ width: 100 }}>{S.source}</th>
                  <th style={{ width: 90 }} />
                </tr>
              </thead>
              <tbody>
                {draft.assessments.map((a, i) => (
                  <tr key={i} className={ed(`a.${i}`).trim()}>
                    <td>
                      <input
                        type="text"
                        className="sy-cell"
                        aria-label={`${S.assessment} ${i + 1}`}
                        value={a.name}
                        onChange={(e) => {
                          mark(`a.${i}`);
                          update({ assessments: draft.assessments.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)) });
                        }}
                      />
                    </td>
                    <td>
                      <input
                        type="number"
                        className="sy-num"
                        min={1}
                        max={52}
                        aria-label={`${S.week} · ${a.name || i + 1}`}
                        value={a.due_week ?? ""}
                        onChange={(e) => {
                          mark(`a.${i}`);
                          const v = e.target.value === "" ? null : Number(e.target.value);
                          update({ assessments: draft.assessments.map((x, j) => (j === i ? { ...x, due_week: v, resolved_week: v } : x)) });
                        }}
                      />
                    </td>
                    <td>
                      <DateField
                        className="sy-cell"
                        ariaLabel={`${S.dueDate} · ${a.name || i + 1}`}
                        pickerLabel={S.pickDate(`${S.dueDate} · ${a.name || i + 1}`)}
                        value={a.due_date ?? ""}
                        onChange={(val) => {
                          mark(`a.${i}`);
                          update({ assessments: draft.assessments.map((x, j) => (j === i ? { ...x, due_date: val || undefined } : x)) });
                        }}
                      />
                    </td>
                    <td>
                      <input
                        type="number"
                        className="sy-num"
                        min={0}
                        max={100}
                        aria-label={`${S.weight} · ${a.name || i + 1}`}
                        value={a.weight ?? ""}
                        onChange={(e) => {
                          mark(`a.${i}`);
                          const v = e.target.value === "" ? undefined : Number(e.target.value);
                          update({ assessments: draft.assessments.map((x, j) => (j === i ? { ...x, weight: v } : x)) });
                        }}
                      />{" "}
                      %
                    </td>
                    <td>
                      <Page n={a.source_page} S={S} />
                    </td>
                    <td>
                      <Button
                        sm
                        variant="ghost"
                        aria-label={S.removeRow(a.name || `${S.assessment} ${i + 1}`)}
                        onClick={() =>
                          mutateDraft((d) => ({
                            assessments: d.assessments.filter((_, j) => j !== i),
                            ...pruneWarningsAt(d, "assessments", i),
                          }))
                        }
                      >
                        {S.remove}
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        ) : (
          <Empty title={S.noAssessments} />
        )}
        <div className="sy-table-foot">
          <Button sm variant="ghost" onClick={addAssessment}>
            + {S.addAssessment}
          </Button>
        </div>
      </>
    );
  if (tab === "books")
    body = (
      <>
        {draft.textbooks.length ? (
          <table>
            <thead>
              <tr>
                <th>{S.textbook}</th>
                <th style={{ width: 200 }}>{S.author}</th>
                <th style={{ width: 140 }}>{S.role}</th>
                <th style={{ width: 100 }}>{S.source}</th>
                <th style={{ width: 90 }} />
              </tr>
            </thead>
            <tbody>
              {draft.textbooks.map((b, i) => (
                <tr key={i} className={ed(`b.${i}`).trim()}>
                  <td>
                    <input
                      type="text"
                      className="sy-cell"
                      aria-label={`${S.textbook} ${i + 1}`}
                      value={b.title}
                      onChange={(e) => {
                        mark(`b.${i}`);
                        update({ textbooks: draft.textbooks.map((x, j) => (j === i ? { ...x, title: e.target.value } : x)) });
                      }}
                    />
                  </td>
                  <td>
                    <input
                      type="text"
                      className="sy-cell"
                      aria-label={`${S.author} ${i + 1}`}
                      value={b.author}
                      onChange={(e) => {
                        mark(`b.${i}`);
                        update({ textbooks: draft.textbooks.map((x, j) => (j === i ? { ...x, author: e.target.value } : x)) });
                      }}
                    />
                  </td>
                  <td>
                    <select
                      className="sy-cell"
                      aria-label={`${S.role} ${i + 1}`}
                      value={b.required === false ? "recommended" : "required"}
                      onChange={(e) => {
                        mark(`b.${i}`);
                        update({ textbooks: draft.textbooks.map((x, j) => (j === i ? { ...x, required: e.target.value !== "recommended" } : x)) });
                      }}
                    >
                      <option value="required">{S.required}</option>
                      <option value="recommended">{S.recommended}</option>
                    </select>
                  </td>
                  <td>
                    <Page n={b.source_page} S={S} />
                  </td>
                  <td>
                    <Button
                      sm
                      variant="ghost"
                      aria-label={S.removeRow(b.title || `${S.textbook} ${i + 1}`)}
                      onClick={() =>
                        mutateDraft((d) => ({
                          textbooks: d.textbooks.filter((_, j) => j !== i),
                          ...pruneWarningsAt(d, "textbooks", i),
                        }))
                      }
                    >
                      {S.remove}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Empty title={S.noTextbooks} />
        )}
        <div className="sy-table-foot">
          <Button sm variant="ghost" onClick={addTextbook}>
            + {S.addTextbook}
          </Button>
        </div>
      </>
    );

  return (
    <div className="sy">
      <Head
        title={S.title}
        sub={aiDraft ? S.aiDraftSub : S.sub}
        actions={
          <div className="stack sy-actions">
            <div className="row">
              <Button href={isUnsavedAiDraft ? href("start") : href("roadmap")}>{S.back}</Button>
              <Button variant="primary" disabled={busy || building || done || blocking.length > 0} aria-describedby={blocking.length ? "sy-blocking" : undefined} onClick={() => void confirm()}>
                {busy ? S.confirming : S.confirm}
              </Button>
            </div>
            {weightsOff && tab !== "assess" && (
              <Button sm variant="ghost" onClick={() => setTab("assess")}>
                {weightOutOfRange ? S.weightRange : S.weightsOff(total)} →
              </Button>
            )}
          </div>
        }
      />
      {aiDraft && (
        <div className="sy-warn">
          <Alert>
            <b>{S.aiDraft}</b> · {S.aiDraftNote}
          </Alert>
        </div>
      )}
      {canBuild && (
        <div className="sy-warn">
          <Alert
            tone="teal"
            icon="✓"
            action={
              <Button sm variant="primary" disabled={building} onClick={() => void build()}>
                {building ? S.building : S.build}
              </Button>
            }
          >
            {done && !building && <b>{S.confirmed}</b>} {building ? S.buildingBody : S.buildBody}
          </Alert>
        </div>
      )}
      {roadmapsFailed && (
        <div className="sy-warn">
          <Alert tone="red" action={<Button sm onClick={roadmaps.reload}>{S.retry}</Button>}>
            <b>{S.roadmapsFailed}</b> {roadmaps.error}
          </Alert>
        </div>
      )}
      {done && !canBuild && !roadmapsFailed && (
        <div className="sy-warn">
          <Alert tone="teal" icon="✓" action={<Button sm onClick={() => navigate("roadmap", courseId)}>{S.openUpdate}</Button>}>
            <b>{S.confirmed}</b> {S.confirmedBody}
          </Alert>
        </div>
      )}
      {error && (
        <div className="sy-warn">
          <Alert tone="red">{error}</Alert>
        </div>
      )}
      {groupedBlocking.length > 0 && (
        <div className="sy-warn" id="sy-blocking">
          <Alert>
            <b>{S.blocking}</b>
            <ul className="sy-list">
              {groupedBlocking.map((item) => (
                <li key={item.id} className="sy-warn-item">
                  <span>{item.text}</span>
                  <div className="sy-warn-actions">
                    <Button sm variant="ghost" onClick={() => jumpTo(item.target)}>
                      {S.jumpTo(item.sectionLabel)}
                    </Button>
                    {(item.code === "week_order" || item.code === "weeks_order") && (
                      <Button sm variant="ghost" onClick={sortWeeks}>
                        {S.sortWeeks}
                      </Button>
                    )}
                    {item.reviewable && (
                      <label className="sy-check">
                        <input
                          type="checkbox"
                          onChange={(e) => {
                            if (e.target.checked) ackWarnings(item.keys);
                          }}
                        />
                        {S.reviewAck}
                      </label>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </Alert>
        </div>
      )}
      {groupedNotices.length > 0 && (
        <div className="sy-warn" id="sy-notices">
          <Alert icon="i">
            <b>{S.notices}</b>
            <ul className="sy-list">
              {groupedNotices.map((item) => (
                <li key={item.id} className="sy-warn-item">
                  <span>{item.text}</span>
                  {item.target && (
                    <div className="sy-warn-actions">
                      <Button sm variant="ghost" onClick={() => jumpTo(item.target!)}>
                        {S.jumpTo(item.sectionLabel)}
                      </Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </Alert>
        </div>
      )}
      <details
        ref={courseInfoRef}
        id="sy-course-info"
        className="sy-course-info"
        open={courseOpen ?? needsTerm}
        onToggle={(e) => setCourseOpen(e.currentTarget.open)}
      >
        <summary>{S.courseInfo}</summary>
        <div className="sy-course-grid">
          {(
            [
              ["code", S.courseCode, "text"],
              ["title", S.courseTitle, "text"],
              ["credits", S.credits, "text"],
              ["term_start", S.termStart, "date"],
              ["term_end", S.termEnd, "date"],
              ["language", S.language, "text"],
            ] as const
          )
            // Credits are a university idea; K-12 courses have none.
            .filter(([key]) => !(k12 && key === "credits"))
            .map(([key, label, type]) => {
              if (type === "date") {
                const fieldId = `${fieldPrefix}-course-${key}`;
                return (
                  <div key={key} className={`sy-course-field${ed(`course.${key}`)}`}>
                    <label htmlFor={fieldId}>{label}</label>
                    <DateField
                      id={fieldId}
                      pickerLabel={S.pickDate(label)}
                      value={courseField(key)}
                      onChange={(val) => setCourseField(key, val)}
                    />
                  </div>
                );
              }
              return (
                <label key={key} className={ed(`course.${key}`).trim()}>
                  {label}
                  <input type={type} value={courseField(key)} onChange={(e) => setCourseField(key, e.target.value)} />
                </label>
              );
            })}
        </div>
      </details>
      <p className="faint sy-hint">{S.confirmHint}</p>
      <div ref={tabsCardRef} className="card sy-tabs-card" style={{ marginTop: 10 }}>
        <Tabs
          label={S.tabsLabel}
          value={tab}
          onChange={setTab}
          tabs={[
            ["clo", S.outcomes, draft.outcomes.length],
            ["weeks", S.weeks, draft.weeks.length],
            ["assess", S.assessments, draft.assessments.length],
            ["books", S.textbooks, draft.textbooks.length],
          ]}
        />
        <div role="tabpanel">
          {/* Edits wait while Confirm is saving: the reply replaces the draft. */}
          <fieldset disabled={busy || building} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
            {body}
          </fieldset>
        </div>
      </div>
    </div>
  );
}
