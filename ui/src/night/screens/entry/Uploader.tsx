/**
 * The one uploader of the app (#336, #417), shared by the first-run page (#start) and
 * "Add a course" (#upload): drop box, kind switch, error states, paste text, and the
 * secondary "start from a goal" path. It runs the real pipeline (pipeline.ts), then plays the
 * genesis animation from the result and opens the new roadmap (or the program map).
 */
import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import type { Level } from "../../../auth";
import { useApp, type Course } from "../../data/AppData";
import { courseGenesisOptions } from "../../graph/data";
import { useLivingGraph } from "../../graph/LivingGraph";
import { navigate } from "../../router";
import { Alert, Button, Seg, useToast } from "../../ui/kit";
import { GoalGate, type GoalResult } from "./GoalGate";
import {
  bindSession,
  checkFile,
  describeProblem,
  detectKind,
  detectTextKind,
  detectLevelMismatch,
  findDuplicateCourse,
  isDefinitiveRefusal,
  runCoursePipeline,
  runCurriculumPipeline,
  sameInput,
  SessionChanged,
  type CourseOutcome,
  type CurriculumOutcome,
  type Kind,
  type Problem,
  type StepFn,
} from "./pipeline";
import "./preview";
import "./entry.css";

export function entryLabels(vi: boolean) {
  return {
    kinds: [
      ["auto", vi ? "Tự nhận diện" : "Detect for me"],
      ["subject", vi ? "Một môn" : "One course"],
      ["curriculum", vi ? "Cả chương trình" : "Whole curriculum"],
    ] as const,
    kindLabel: vi ? "Loại tài liệu" : "Document kind",
    itIs: vi ? "Đây là" : "It is a",
    what: vi ? "Bạn đang tải lên gì?" : "What are you uploading?",
    dropBig: vi ? "Thả đề cương hoặc chương trình học vào đây" : "Drop a syllabus or curriculum",
    dropPage: vi ? "Thả đề cương vào đây" : "Drop your syllabus here",
    formats: vi ? "PDF, DOCX hoặc TXT · tối đa 20 MB" : "PDF, DOCX or TXT · up to 20 MB",
    choose: vi ? "Chọn tệp" : "Choose a file",
    fileInput: vi ? "Tệp đề cương hoặc chương trình học" : "Syllabus or curriculum file",
    paste: vi ? "Hoặc dán nội dung" : "Or paste the text",
    pasteLabel: vi ? "Nội dung đề cương" : "Syllabus text",
    pasteHint: vi ? "Tuần 1 — Mệnh đề và tập hợp…" : "Week 1 — Analysis of algorithms…",
    pasteGo: vi ? "Dựng bản đồ từ nội dung này" : "Map this text",
    noSy: vi ? "Không có đề cương? Bắt đầu từ một mục tiêu" : "No syllabus? Start from a goal",
    tryAgain: vi ? "Thử tệp khác" : "Try another file",
    retry: vi ? "Thử lại" : "Retry",
    listFailed: vi
      ? { kind: "other" as const, title: "Môn học đã được tạo nhưng chưa tải được danh sách môn.", detail: "Hãy thử lại để mở lộ trình." }
      : { kind: "other" as const, title: "Your course was created, but the course list did not load.", detail: "Retry to open its roadmap." },
    working: vi ? "Đang xử lý…" : "Working…",
    stepsCourse: vi
      ? ["Lưu tệp", "Tìm tuần học, mục tiêu và bài kiểm tra", "Xác nhận đề cương", "Dựng lộ trình", "Nối các điều kiện tiên quyết"]
      : ["Store the file", "Find weeks, outcomes and assessments", "Confirm the syllabus", "Build the roadmap", "Link prerequisites"],
    stepsCurriculum: vi
      ? ["Đọc từng trang", "Tìm các môn học", "Nối điều kiện tiên quyết giữa các môn"]
      : ["Read the pages", "Find the courses", "Link course prerequisites"],
    askKind: vi ? "Tài liệu này là đề cương một môn hay cả chương trình học?" : "Is this one course or a whole curriculum?",
    askKindWhy: vi ? "Pathly không chắc nên chưa tạo gì cả." : "We could not tell, so nothing has been created yet.",
    review: vi ? "Đề cương cần bạn kiểm tra trước khi dựng bản đồ." : "Check the syllabus before we build the map.",
    progressKept: vi ? "Đã cập nhật đề cương — tiến độ học của bạn vẫn được giữ nguyên." : "Syllabus updated — your earned progress was kept.",
    programReady: vi ? "Lộ trình của bạn đã sẵn sàng" : "Your roadmap is ready",
    programNext: vi ? "Tiếp theo: thêm tài liệu cho từng môn" : "Next: add materials for each course",
    analyze: vi ? "Phân tích & tạo lộ trình" : "Analyze & build",
    analyzeAnyway: vi ? "Vẫn tạo môn mới" : "Create new anyway",
    changeFile: vi ? "Đổi tệp" : "Change file",
    removeFile: vi ? "Xóa tệp" : "Remove",
    stagedReady: vi ? "Tệp đã đính kèm · sẵn sàng phân tích" : "Attached · ready to analyze",
    duplicateTitle: (t: string) => (vi ? `Môn “${t}” đã tồn tại.` : `“${t}” already exists.`),
    duplicateBody: vi
      ? "Bạn có thể cập nhật đề cương cho môn này hoặc mở lại để tránh tạo khóa học trùng."
      : "Update that course’s syllabus instead, or open it to avoid creating a duplicate course.",
    duplicateCleanupFailed: vi
      ? "Không thể xóa tự động môn tạm vừa tạo — hãy xóa môn trống trong danh sách môn học."
      : "Could not remove the temporary empty course automatically — please delete it from your courses list.",
    updateExisting: vi ? "Cập nhật môn đã có" : "Update existing",
    openExisting: vi ? "Mở môn đã có" : "Open existing",
    mismatchK12: vi
      ? "Tệp này có dấu hiệu giống đề cương Đại học, trong khi tài khoản của bạn đang ở bậc Phổ thông (K-12). Bạn vẫn có thể tiếp tục; bộ lọc an toàn K-12 vẫn luôn được giữ."
      : "This looks like a university syllabus while your account is K-12. You can still continue; K-12 safety filters remain active.",
    mismatchUni: vi
      ? "Tệp này có dấu hiệu giống chương trình Phổ thông (THPT/GDTX), trong khi tài khoản của bạn đang ở bậc Đại học. Bạn vẫn có thể tiếp tục tải lên."
      : "This looks like a high-school (K-12) syllabus while your account is University. You can still continue.",
  };
}

const unreadNote = (vi: boolean, n: number) =>
  vi ? `Không đọc được ${n} trang. Hãy kiểm tra xem đề cương có thiếu nội dung không.` : `${n} page${n === 1 ? "" : "s"} could not be read. Check that nothing is missing from the syllabus.`;

type Run =
  | { phase: "idle" }
  | { phase: "running"; kind: "subject" | "curriculum"; name: string; step: number; notes: Record<number, string> }
  | { phase: "genesis" }
  /** "Detect for me" could not tell: the learner picks, and the same input runs on. */
  | { phase: "ask"; name: string; pick: (kind: "subject" | "curriculum") => void }
  /** The document is for a course the learner already has: `again` runs it the way they choose. */
  | { phase: "duplicate"; course: Course; cleanupFailed?: boolean; again: (choice: { existing: Course } | { separate: true }) => void }
  /** `retry` resumes this run (the same input, or the same finished course); a new file starts over. */
  | { phase: "error"; problem: Problem; retry?: () => void };

const short = (t: string) => (t.length > 38 ? t.slice(0, 36) + "…" : t);

const formatSize = (bytes: number) =>
  bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;

export { genesisOrder } from "../../graph/data";

/** Runs the pipeline, plays genesis and opens the result. */
export function useLaunch() {
  const app = useApp();
  const lg = useLivingGraph();
  const toast = useToast();
  const vi = app.vi;
  const L = entryLabels(vi);
  const [run, setRun] = useState<Run>({ phase: "idle" });
  const [pending, setPending] = useState<string | null>(null);
  const alive = useRef(true);
  const cancelRef = useRef<(() => void) | null>(null);
  // A course a failed run created (POST /courses worked, a later step did not): retrying that
  // run, or running the same document or text again, reuses it instead of adding a duplicate.
  // It is bound to the input itself, not its derived name: another file called "syllabus.pdf"
  // starts a new course.
  const orphan = useRef<{ course: Course; input: File | string; goals: boolean } | null>(null);
  // The app's authentication generation, when AppData provides one (the bearer is compared too).
  const sessionNow = (app as { session?: number }).session;
  const sessionRef = useRef(sessionNow);
  useEffect(() => {
    if (sessionRef.current !== sessionNow) orphan.current = null; // another learner's course
    sessionRef.current = sessionNow;
  }, [sessionNow]);
  // Read from the provider, so a continuation still sees a session change after this screen
  // has unmounted (sessionRef stops updating then).
  const liveSession = (app as { liveSession?: () => number }).liveSession;
  const sessionAt = useCallback(() => (liveSession ? liveSession() : sessionRef.current), [liveSession]);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      cancelRef.current?.();
    };
  }, []);

  // Open the roadmap once the new course's roadmap and graph are loaded, so the background
  // keeps the nodes genesis just placed (with a fallback if loading is slow).
  const { course, roadmap, graph } = app;
  useEffect(() => {
    if (!pending) return;
    const ready =
      course?.id === pending &&
      roadmap !== undefined &&
      (roadmap === null || Boolean(graph?.nodes.some((n) => roadmap.nodes.some((m) => m.id === n.id))));
    if (ready) {
      setPending(null);
      navigate("roadmap");
      return;
    }
    const t = window.setTimeout(() => {
      setPending(null);
      navigate("roadmap");
    }, 4000);
    return () => window.clearTimeout(t);
  }, [pending, course, roadmap, graph]);

  const playCourse = useCallback(
    (out: Extract<CourseOutcome, { status: "built" }>, kicker: string) => {
      const started = sessionAt();
      const guard = bindSession(() => sessionAt() === started);
      const sameSession = guard.ok;
      const { engine } = lg;
      const c = out.course;
      const d = out.draft;
      setRun({ phase: "genesis" });
      const g = lg.genesis(
        courseGenesisOptions({
          engine,
          course: c,
          topics: out.roadmap.nodes,
          edges: out.roadmap.edges,
          kicker,
          counts: {
            weeks: d.weeks.length,
            outcomes: d.outcomes.length,
            assessments: d.assessments.length,
            pages: out.pages,
          },
          vi,
          onDone: () => {
            cancelRef.current = null;
            const open = () => {
              void app.reloadCourses().then((list) => {
                // Signed out, or left the screen meanwhile: keep the refreshed list, change nothing else.
                if (!sameSession() || !alive.current) return;
                if (!list.some((x) => x.id === c.id)) {
                  // The list did not load (or lacks the course): leave the busy state so the
                  // learner can retry instead of waiting on a course that is not listed.
                  setRun({
                    phase: "error",
                    problem: L.listFailed,
                    retry: () => {
                      setRun({ phase: "genesis" });
                      open();
                    },
                  });
                  return;
                }
                app.setCourseId(c.id);
                void app.reloadRoadmapIfSelected(c.id, { reset: true });
                setPending(c.id);
              });
            };
            open();
          },
        }),
      );
      // Leaving the page mid-animation: the course exists, so still list and select it.
      cancelRef.current = () => {
        g.cancel();
        void app.reloadCourses().then(() => {
          if (sameSession()) app.setCourseId(c.id);
        });
      };
    },
    [lg, app, vi, L.listFailed, sessionAt],
  );

  const playCurriculum = useCallback(
    (out: CurriculumOutcome, kicker: string, custom?: string[]) => {
      const started = sessionAt();
      const guard = bindSession(() => sessionAt() === started);
      const sameSession = guard.ok;
      const { engine } = lg;
      const { map } = out;
      const setup = () => {
        engine.clear();
        engine.mode = "curriculum";
        // The track id (it_cs, k12_vn) is not a name: the hub shows the document or goal name.
        engine.node({ id: "prog", kind: "hub", label: short(out.name), sub: vi ? `${map.courses.length} môn` : `${map.courses.length} courses`, r: 7 });
      };
      const steps = map.courses.map((c) => () => {
        engine.node({ id: "c:" + c.id, kind: "course", label: c.code || short(c.title), sub: c.code ? short(c.title) : undefined, r: 7, status: c.roadmap_id ? "built" : "needs" }, "prog");
        engine.link("prog", "c:" + c.id, "spoke");
        map.edges.filter((e) => e.child_course_id === c.id).forEach((e) => engine.link("c:" + e.parent_course_id, "c:" + c.id, "pre"));
      });
      const built = map.courses.filter((c) => c.roadmap_id).length;
      const lines = custom ?? (vi
        ? [`Đọc ${out.pages} trang`, `Tìm thấy ${map.courses.length} môn học`, "Nối điều kiện tiên quyết giữa các môn", `${built} môn đã có lộ trình · ${map.courses.length - built} môn cần đề cương`]
        : [`Reading ${out.pages} page${out.pages === 1 ? "" : "s"}`, `Found ${map.courses.length} courses`, "Linking course prerequisites", `${built} mapped · ${map.courses.length - built} still need a syllabus`]);
      setRun({ phase: "genesis" });
      const g = lg.genesis({
        kicker,
        title: out.name,
        lines,
        setup,
        steps,
        gap: 520,
        doneTitle: L.programReady,
        doneLine: L.programNext,
        onDone: () => {
          cancelRef.current = null;
          void app.reloadCourses().then(() => {
            // Left for another screen meanwhile: the list is refreshed, the destination stays theirs.
            if (sameSession() && alive.current) navigate("program");
          });
        },
      });
      cancelRef.current = () => {
        g.cancel();
        void app.reloadCourses();
      };
    },
    [lg, app, vi, L.programReady, L.programNext, sessionAt],
  );

  const launch = useCallback(
    async function launch(
      input: File | string,
      chosen: Kind,
      { goals = false, existing: reuse = null, separate = Boolean(reuse) }: { goals?: boolean; existing?: Course | null; separate?: boolean } = {},
    ): Promise<void> {
      const file = typeof input === "string" ? undefined : input;
      const name = file?.name ?? (goals ? (vi ? "Mục tiêu của bạn" : "Your goal") : vi ? "Nội dung đã dán" : "Pasted text");
      const level: Level = app.user?.account_level ?? "university";
      let kind: "subject" | "curriculum" = chosen === "curriculum" ? "curriculum" : "subject";
      let created: Course | null = null;
      // Bound to the learner who started it: nothing is sent once they sign out or another
      // learner signs in, even while a large file is still being read.
      const started = sessionAt();
      const guard = bindSession(() => sessionAt() === started);
      setRun({ phase: "running", kind, name, step: 0, notes: {} });
      try {
        // Refuse a file the pipeline would refuse before reading it to detect its kind.
        if (file) checkFile(file);
        const found = file ? await detectKind(file, chosen) : chosen === "auto" ? detectTextKind(input as string) : chosen;
        if (!alive.current) return;
        if (!found) {
          guard.check();
          setRun({ phase: "ask", name, pick: (picked) => void launch(input, picked, { existing: reuse, separate }) });
          return;
        }
        kind = found;
        setRun({ phase: "running", kind, name, step: 0, notes: {} });
        const step: StepFn = (i, note) => {
          if (!alive.current) return;
          setRun((r) => (r.phase === "running" ? { ...r, step: i + 1, notes: note ? { ...r.notes, [i]: note } : r.notes } : r));
        };
        if (kind === "curriculum") {
          const out = await runCurriculumPipeline(input, { level, guard }, step);
          if (!guard.ok()) return;
          // Left the page while the backend worked: the courses exist, so list them.
          if (alive.current) playCurriculum(out, name);
          else void app.reloadCourses();
          return;
        }
        const left = orphan.current;
        const existing = reuse ?? (left && left.goals === goals && (await sameInput(left.input, input)) ? left.course : null);
        if (!alive.current) return;
        const out = await runCoursePipeline(input, { goals, level, existing, separate, guard, onCourse: (c) => (created = c) }, step);
        orphan.current = null;
        if (!guard.ok()) return;
        if (out.status === "duplicate") {
          void app.reloadCourses();
          if (alive.current)
            setRun({
              phase: "duplicate",
              course: out.course,
              cleanupFailed: out.cleanupFailed,
              again: (choice) => void launch(input, chosen, { goals, ...choice }),
            });
          else toast([L.duplicateTitle(out.course.title), ...(out.cleanupFailed ? [L.duplicateCleanupFailed] : [])].join(" ")); // left the page: say why no course was added
          return;
        }
        if (!alive.current) {
          void app.reloadCourses();
          return;
        }
        const unread = out.unread ? [unreadNote(vi, out.unread)] : []; // one toast shows at a time
        if (out.status === "review") {
          toast([L.review, ...unread].join(" "));
          await app.reloadCourses();
          // The session may have ended, or the learner left this screen, while the list
          // reloaded: keep the refreshed list, but do not replace where they are now.
          if (!guard.ok() || !alive.current) return;
          app.setCourseId(out.course.id);
          // Name the course: the syllabus page must not open the previously selected one.
          navigate("syllabus", out.course.id);
          return;
        }
        const notes = [...(out.progressKept ? [L.progressKept] : []), ...unread];
        if (notes.length) toast(notes.join(" "));
        playCourse(out, name);
      } catch (e) {
        if (e instanceof SessionChanged || !guard.ok()) {
          // The previous learner's run: keep nothing of it for the next one.
          orphan.current = null;
          if (alive.current) setRun({ phase: "idle" });
          return;
        }
        const refused = isDefinitiveRefusal(e);
        let retry: (() => void) | undefined;
        if (created && !refused) {
          // The course was created before the failure: keep it for a retry of this same
          // input, and list it.
          if (!reuse) orphan.current = { course: created, input, goals };
          retry = () => void launch(input, chosen, { goals, existing: reuse, separate });
          void app.reloadCourses();
        } else if (refused) {
          orphan.current = null;
        }
        if (alive.current) setRun({ phase: "error", problem: describeProblem(e, { vi, file, curriculum: kind === "curriculum" }), retry });
      }
    },
    [app, vi, toast, L, playCourse, playCurriculum, sessionAt],
  );

  /** The self-study gate's result (#330): the seeded programme, played like a curriculum. */
  const playGoal = useCallback(
    (res: GoalResult) => {
      const map = { ...res.program_map, edges: res.program_map.edges ?? [] };
      const n = map.courses.length;
      const score = Math.round(res.diagnostic_summary?.score_pct ?? 0);
      const bands = (res.diagnostic_summary?.skill_bands ?? []).slice(0, 2);
      const level = (l: string) => (vi ? ({ basic: "cơ bản", intermediate: "trung bình", advanced: "nâng cao" } as Record<string, string>)[l] ?? l : l);
      const showScore = bands.length > 0 || score > 0;
      const lines = vi
        ? [...(showScore ? [`Điểm bài kiểm tra: ${score}%`] : []), ...bands.map((b) => `${b.area} · ${level(b.level)}`), `Xếp ${n} môn theo tầng`, "Nối điều kiện tiên quyết giữa các môn"]
        : [...(showScore ? [`Entry test score: ${score}%`] : []), ...bands.map((b) => `${b.area} · ${level(b.level)}`), `Laying out ${n} course${n === 1 ? "" : "s"} by tier`, "Linking course prerequisites"];
      // Why each course was picked (#557), for the first few so the steps stay short.
      const reasons = map.courses.filter((c) => c.selection_reason).slice(0, 3);
      lines.push(...reasons.map((c) => `${c.title}: ${c.selection_reason}`));
      const name = vi ? "Lộ trình của bạn" : "Your roadmap";
      playCurriculum({ map, pages: 0, name }, vi ? "Từ mục tiêu của bạn" : "From your goal", lines);
      if (res.pacing_warning) toast(res.pacing_warning);
    },
    [playCurriculum, toast, vi],
  );

  return { run, launch, playGoal, fail: (problem: Problem) => setRun({ phase: "error", problem }), reset: () => setRun({ phase: "idle" }), L };
}

/** Pipeline steps while the backend works (prototype `.pipeline`). */
function Progress({ run, steps }: { run: Extract<Run, { phase: "running" }>; steps: string[] }) {
  return (
    <div className="card tight en-progress" role="status" aria-live="polite">
      <div className="row between">
        <div>
          <b>{run.name}</b>
        </div>
        <span className="chip lav">≈ 30 s</span>
      </div>
      <hr className="hr" />
      <div className="pipeline">
        {steps.map((t, i) => (
          <div key={t} className={`pipe${i < run.step ? " done" : i === run.step ? " now" : ""}`}>
            <span className="n">{i < run.step ? "✓" : i + 1}</span>
            <span>{t}</span>
            <span className="mono faint" style={{ fontSize: 11 }}>
              {i < run.step ? run.notes[i] ?? "" : ""}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function Uploader({ variant, onGoalMode }: { variant: "start" | "page"; onGoalMode?: (open: boolean) => void }) {
  const { user, courses, vi } = useApp();
  const { run, launch, playGoal, fail, reset, L } = useLaunch();
  const [kind, setKind] = useState<Kind>("auto");
  const [over, setOver] = useState(false);
  const [goalOpen, setGoalOpenState] = useState(false);
  const [text, setText] = useState("");
  const [staged, setStaged] = useState<File | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const busy = run.phase === "running" || run.phase === "genesis";
  const big = variant === "start";
  const level: Level = user?.account_level ?? "university";
  const setGoalOpen = (v: boolean) => {
    setGoalOpenState(v);
    onGoalMode?.(v);
  };

  const take = (f: File | undefined) => {
    if (!f || busy) return;
    try {
      checkFile(f);
    } catch (e) {
      setStaged(null);
      fail(describeProblem(e, { vi, file: f, curriculum: kind === "curriculum" }));
      return;
    }
    reset();
    setStaged(f);
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    take(e.dataTransfer.files[0]);
  };
  const duplicate = staged && kind !== "curriculum" ? findDuplicateCourse(courses, staged) : null;
  const mismatch = staged ? detectLevelMismatch(level, staged) : null;
  const pasteDuplicate = text.trim() && kind !== "curriculum" ? findDuplicateCourse(courses, text) : null;
  const pasteMismatch = text.trim() ? detectLevelMismatch(level, text) : null;

  const seg = <Seg label={L.kindLabel} options={L.kinds} value={kind} onChange={setKind} />;
  const duplicateAlert = (dup: Course, onUpdate: () => void, onCreate?: () => void, cleanupFailed?: boolean) => {
    const actions = (
      <div className="row" style={onCreate ? { gap: 6, marginTop: 10 } : { gap: 6, flexWrap: "nowrap" }}>
        <Button sm variant="primary" onClick={onUpdate}>
          {L.updateExisting}
        </Button>
        <Button sm onClick={() => navigate("syllabus", dup.id)}>
          {L.openExisting}
        </Button>
        {onCreate && (
          <Button sm variant="ghost" onClick={onCreate}>
            {L.analyzeAnyway}
          </Button>
        )}
      </div>
    );
    return (
      // Three buttons beside the text would squeeze it on a phone: they go below it.
      <Alert action={onCreate ? undefined : actions}>
        <b>{L.duplicateTitle(dup.title)}</b> {L.duplicateBody}
        {cleanupFailed && (
          <>
            <br />
            {L.duplicateCleanupFailed}
          </>
        )}
        {onCreate && actions}
      </Alert>
    );
  };
  const stagedWarnings = (dup: Course | null, mm: "k12_uploaded_uni" | "uni_uploaded_k12" | null, onUpdate: () => void) => (
    <>
      {dup && duplicateAlert(dup, onUpdate)}
      {mm && <Alert>{mm === "k12_uploaded_uni" ? L.mismatchK12 : L.mismatchUni}</Alert>}
    </>
  );
  const drop =
    run.phase === "running" ? (
      <Progress run={run} steps={run.kind === "curriculum" ? L.stepsCurriculum : L.stepsCourse} />
    ) : (
      <div className="stack">
        <div
          className={`drop${big ? " big" : ""}${over ? " over" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={onDrop}
        >
          {staged ? (
            <div className="en-staged stack">
              <span className="kicker">{L.stagedReady}</span>
              <div>
                <b>{staged.name}</b>{" "}
                <span className="mono faint" style={{ fontSize: 12 }}>
                  · {formatSize(staged.size)}
                </span>
              </div>
              <div className="row" style={{ justifyContent: "center" }}>
                <Button
                  variant="primary"
                  disabled={busy}
                  onClick={() => {
                    const f = staged;
                    setStaged(null);
                    void launch(f, kind, { separate: Boolean(duplicate) });
                  }}
                >
                  {duplicate ? L.analyzeAnyway : L.analyze}
                </Button>
                <Button sm onClick={() => input.current?.click()} disabled={busy}>
                  {L.changeFile}
                </Button>
                <Button sm variant="ghost" onClick={() => setStaged(null)} disabled={busy}>
                  {L.removeFile}
                </Button>
              </div>
            </div>
          ) : (
            <>
              <div className="glyph" aria-hidden="true">
                ↥
              </div>
              <b>{big ? L.dropBig : L.dropPage}</b>
              <p className="muted" style={{ margin: big ? "4px 0 16px" : "4px 0 14px", fontSize: 13 }}>
                {L.formats}
              </p>
              <Button variant="primary" onClick={() => input.current?.click()} disabled={busy}>
                {L.choose}
              </Button>
            </>
          )}
          <input
            ref={input}
            type="file"
            accept=".pdf,.docx,.txt"
            hidden
            aria-label={L.fileInput}
            data-testid="entry-file"
            onChange={(e) => {
              take(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </div>
        {staged &&
          stagedWarnings(duplicate, mismatch, () => {
            if (!duplicate) return;
            const f = staged;
            setStaged(null);
            void launch(f, kind, { existing: duplicate });
          })}
      </div>
    );
  const outcome =
    run.phase === "duplicate" ? (
      <div className={big ? "en-error-start" : undefined}>
        {duplicateAlert(run.course, () => run.again({ existing: run.course }), () => run.again({ separate: true }), run.cleanupFailed)}
      </div>
    ) : run.phase === "error" ? (
      <div className={big ? "en-error-start" : undefined}>
        <Alert
          tone="red"
          action={
            run.retry ? (
              <div className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
                <Button sm onClick={run.retry}>
                  {L.retry}
                </Button>
                <Button sm onClick={reset}>
                  {L.tryAgain}
                </Button>
              </div>
            ) : (
              <Button sm onClick={reset}>
                {L.tryAgain}
              </Button>
            )
          }
        >
          <b>{run.problem.title}</b>
          {run.problem.detail && (
            <>
              <br />
              {run.problem.detail}
            </>
          )}
        </Alert>
      </div>
    ) : run.phase === "ask" ? (
      <div className={big ? "en-error-start" : undefined}>
        <Alert
          action={
            <div className="row" style={{ gap: 6 }}>
              {L.kinds.map(
                ([value, label]) =>
                  value !== "auto" && (
                    <Button key={value} sm onClick={() => run.pick(value)}>
                      {label}
                    </Button>
                  ),
              )}
            </div>
          }
        >
          <b>{L.askKind}</b>
          <br />
          {run.name} · {L.askKindWhy}
        </Alert>
      </div>
    ) : null;
  // The self-study gate (#330) replaces the upload box while it is open; the link stays secondary.
  const gate = (
    <GoalGate
      big={big}
      disabled={busy}
      onCancel={() => setGoalOpen(false)}
      onDone={(res) => playGoal(res)}
      onFallback={(goal) => {
        setGoalOpen(false);
        void launch(goal, "subject", { goals: true });
      }}
    />
  );
  const goalLink = (
    <div className={big ? "en-goal en-goal-start" : "en-goal"}>
      <Button variant="ghost" sm onClick={() => setGoalOpen(true)} disabled={busy}>
        {L.noSy} →
      </Button>
    </div>
  );

  if (big)
    return goalOpen && run.phase !== "running" ? (
      <>
        {outcome}
        {gate}
      </>
    ) : (
      <>
        {drop}
        {outcome}
        <div className="row" style={{ justifyContent: "center", marginTop: 18 }}>
          <span className="faint" style={{ fontSize: 12.5 }}>
            {L.itIs}
          </span>
          {seg}
        </div>
        {goalLink}
      </>
    );

  if (goalOpen && run.phase !== "running")
    return (
      <div className="stack">
        {outcome}
        {gate}
      </div>
    );
  return (
    <div className="card stack">
      <div className="field">
        {L.what}
        {seg}
      </div>
      {drop}
      {outcome}
      <details>
        <summary className="muted" style={{ cursor: "pointer" }}>
          {L.paste}
        </summary>
        <div className="stack" style={{ marginTop: 10 }}>
          <textarea aria-label={L.pasteLabel} value={text} onChange={(e) => setText(e.target.value)} placeholder={L.pasteHint} />
          {stagedWarnings(pasteDuplicate, pasteMismatch, () => {
            if (!pasteDuplicate || !text.trim() || busy) return;
            void launch(text, kind, { existing: pasteDuplicate });
          })}
          <div>
            <Button sm onClick={() => text.trim() && !busy && void launch(text, kind, { separate: Boolean(pasteDuplicate) })} disabled={!text.trim() || busy}>
              {pasteDuplicate ? L.analyzeAnyway : L.pasteGo}
            </Button>
          </div>
        </div>
      </details>
      {goalLink}
    </div>
  );
}
