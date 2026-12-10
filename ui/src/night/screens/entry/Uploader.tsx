/**
 * The one uploader of the app (#336, #417), shared by the first-run page (#start) and
 * "Add a course" (#upload): drop box, kind switch, error states, paste text, and the
 * secondary "start from a goal" path. It runs the real pipeline (pipeline.ts), then plays the
 * genesis animation from the result and opens the new roadmap (or the program map).
 */
import { useCallback, useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import type { Level } from "../../../auth";
import { useApp, type Course } from "../../data/AppData";
import { toGStatus } from "../../graph/engine";
import { useLivingGraph } from "../../graph/LivingGraph";
import { navigate } from "../../router";
import { Alert, Button, Seg, useToast } from "../../ui/kit";
import {
  bindSession,
  describeProblem,
  detectKind,
  looksLikeCurriculum,
  runCoursePipeline,
  runCurriculumPipeline,
  namingKey,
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
    goalLabel: vi ? "Bạn muốn học gì, và đến mức nào?" : "What do you want to learn, and how far?",
    goalHint: vi ? "Ví dụ: Lập trình Python cơ bản trong 8 tuần, để làm phân tích dữ liệu." : "e.g. Python basics in 8 weeks, enough for data analysis.",
    goalGo: vi ? "Dựng lộ trình" : "Build my path",
    cancel: vi ? "Huỷ" : "Cancel",
    tryAgain: vi ? "Thử tệp khác" : "Try another file",
    working: vi ? "Đang xử lý…" : "Working…",
    stepsCourse: vi
      ? ["Lưu tệp", "Tìm tuần học, mục tiêu và bài kiểm tra", "Xác nhận đề cương", "Dựng lộ trình", "Nối các điều kiện tiên quyết"]
      : ["Store the file", "Find weeks, outcomes and assessments", "Confirm the syllabus", "Build the roadmap", "Link prerequisites"],
    stepsCurriculum: vi
      ? ["Đọc từng trang", "Tìm các môn học", "Nối điều kiện tiên quyết giữa các môn"]
      : ["Read the pages", "Find the courses", "Link course prerequisites"],
    review: vi ? "Đề cương cần bạn kiểm tra trước khi dựng bản đồ." : "Check the syllabus before we build the map.",
    courseReady: vi ? "Bản đồ môn học đã sẵn sàng" : "Your course map is ready",
    courseNext: vi ? "Đang mở lộ trình" : "Opening your roadmap",
    programReady: vi ? "Lộ trình của bạn đã sẵn sàng" : "Your roadmap is ready",
    programNext: vi ? "Tiếp theo: thêm tài liệu cho từng môn" : "Next: add materials for each course",
  };
}

type Run =
  | { phase: "idle" }
  | { phase: "running"; kind: "subject" | "curriculum"; name: string; step: number; notes: Record<number, string> }
  | { phase: "genesis" }
  | { phase: "error"; problem: Problem };

const short = (t: string) => (t.length > 38 ? t.slice(0, 36) + "…" : t);

/** Topics ordered so every prerequisite is placed before what it unlocks (week order otherwise). */
export function genesisOrder<T extends { id: string }>(topics: T[], edges: { parent_id: string; child_id: string }[]) {
  const ids = new Set(topics.map((t) => t.id));
  const parents = new Map<string, string[]>();
  edges.forEach((e) => {
    if (ids.has(e.parent_id) && ids.has(e.child_id)) parents.set(e.child_id, [...(parents.get(e.child_id) ?? []), e.parent_id]);
  });
  const placed = new Set<string>();
  const out: T[] = [];
  let rest = [...topics];
  while (rest.length) {
    const ready = rest.filter((t) => (parents.get(t.id) ?? []).every((p) => placed.has(p)));
    const take = ready.length ? ready : [rest[0]]; // a loop: place it anyway
    take.forEach((t) => {
      placed.add(t.id);
      out.push(t);
    });
    rest = rest.filter((t) => !placed.has(t.id));
  }
  return { order: out, parents };
}

/** Runs the pipeline, plays genesis and opens the result. */
export function useLaunch() {
  const app = useApp();
  const lg = useLivingGraph();
  const toast = useToast();
  const vi = app.k12;
  const L = entryLabels(vi);
  const [run, setRun] = useState<Run>({ phase: "idle" });
  const [pending, setPending] = useState<string | null>(null);
  const alive = useRef(true);
  const cancelRef = useRef<(() => void) | null>(null);
  // A course a failed run created (POST /courses worked, a later step did not): the next
  // run for the same input reuses it instead of adding a duplicate.
  const orphan = useRef<{ course: Course; key: string } | null>(null);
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
      const hub = "hub:" + c.id;
      const topics = out.roadmap.nodes.filter((n) => n.type === "topic");
      const { order, parents } = genesisOrder(topics, out.roadmap.edges);
      engine.clear();
      engine.mode = "subject";
      engine.node({ id: hub, kind: "hub", label: c.code || short(c.title), sub: c.code ? short(c.title.replace(/^.*?·\s*/, "")) : undefined, r: 7 });
      const steps = order.map((n) => () => {
        const ps = parents.get(n.id) ?? [];
        engine.node({ id: n.id, label: short(n.title), status: "new" }, ps[0] ?? hub);
        if (ps.length) ps.forEach((p) => engine.link(p, n.id));
        else engine.link(hub, n.id, "spoke");
      });
      const after = order.map((n) => () => engine.status(n.id, toGStatus(n.status, (n as { known?: unknown }).known)));
      const d = out.draft;
      const links = out.roadmap.edges.length;
      const lines = vi
        ? [`Đọc ${out.pages} trang`, `Tìm thấy ${d.weeks.length} tuần · ${d.outcomes.length} mục tiêu · ${d.assessments.length} bài kiểm tra`, `Dựng ${topics.length} chặng`, `Nối ${links} điều kiện tiên quyết`, "Xếp các chặng vào thời gian rảnh"]
        : [`Reading ${out.pages} page${out.pages === 1 ? "" : "s"}`, `Found ${d.weeks.length} weeks · ${d.outcomes.length} outcomes · ${d.assessments.length} assessments`, `Mapping ${topics.length} stages`, `Linking ${links} prerequisites`, "Placing stages into your free time"];
      setRun({ phase: "genesis" });
      const g = lg.genesis({
        kicker,
        title: c.title,
        lines,
        steps,
        after,
        doneTitle: L.courseReady,
        doneLine: L.courseNext,
        onDone: () => {
          cancelRef.current = null;
          void app.reloadCourses().then(() => {
            if (!sameSession()) return;
            app.setCourseId(c.id);
            if (app.course?.id === c.id) void app.reloadRoadmap();
            setPending(c.id);
          });
        },
      });
      // Leaving the page mid-animation: the course exists, so still list and select it.
      cancelRef.current = () => {
        g.cancel();
        void app.reloadCourses().then(() => {
          if (sameSession()) app.setCourseId(c.id);
        });
      };
    },
    [lg, app, vi, L.courseReady, L.courseNext, sessionAt],
  );

  const playCurriculum = useCallback(
    (out: CurriculumOutcome, kicker: string) => {
      const started = sessionAt();
      const guard = bindSession(() => sessionAt() === started);
      const sameSession = guard.ok;
      const { engine } = lg;
      const { map } = out;
      engine.clear();
      engine.mode = "curriculum";
      engine.node({ id: "prog", kind: "hub", label: map.track && map.track !== "it_cs" ? map.track : out.name, sub: vi ? `${map.courses.length} môn` : `${map.courses.length} courses`, r: 7 });
      const steps = map.courses.map((c) => () => {
        engine.node({ id: "c:" + c.id, kind: "course", label: c.code || short(c.title), sub: c.code ? short(c.title) : undefined, r: 7, status: c.roadmap_id ? "built" : "needs" }, "prog");
        engine.link("prog", "c:" + c.id, "spoke");
        map.edges.filter((e) => e.child_course_id === c.id).forEach((e) => engine.link("c:" + e.parent_course_id, "c:" + c.id, "pre"));
      });
      const built = map.courses.filter((c) => c.roadmap_id).length;
      const lines = vi
        ? [`Đọc ${out.pages} trang`, `Tìm thấy ${map.courses.length} môn học`, "Nối điều kiện tiên quyết giữa các môn", `${built} môn đã có lộ trình · ${map.courses.length - built} môn cần đề cương`]
        : [`Reading ${out.pages} page${out.pages === 1 ? "" : "s"}`, `Found ${map.courses.length} courses`, "Linking course prerequisites", `${built} mapped · ${map.courses.length - built} still need a syllabus`];
      setRun({ phase: "genesis" });
      const g = lg.genesis({
        kicker,
        title: out.name,
        lines,
        steps,
        gap: 520,
        doneTitle: L.programReady,
        doneLine: L.programNext,
        onDone: () => {
          cancelRef.current = null;
          void app.reloadCourses().then(() => {
            if (sameSession()) navigate("program");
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
    async (input: File | string, chosen: Kind, { goals = false }: { goals?: boolean } = {}) => {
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
        if (goals) kind = "subject";
        else if (file) kind = await detectKind(file, chosen);
        else if (chosen === "auto" && looksLikeCurriculum(input as string)) kind = "curriculum";
        if (!alive.current) return;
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
        const existing = orphan.current?.key === namingKey(input) ? orphan.current.course : null;
        const out = await runCoursePipeline(input, { goals, level, existing, guard, onCourse: (c) => (created = c) }, step);
        orphan.current = null;
        if (!guard.ok()) return;
        if (!alive.current) {
          void app.reloadCourses();
          return;
        }
        if (out.status === "review") {
          toast(L.review);
          await app.reloadCourses();
          // The session may have ended while the list reloaded: open nothing for the next learner.
          if (!guard.ok()) return;
          app.setCourseId(out.course.id);
          // Name the course: the syllabus page must not open the previously selected one.
          navigate("syllabus", out.course.id);
          return;
        }
        playCourse(out, name);
      } catch (e) {
        if (e instanceof SessionChanged || !guard.ok()) {
          // The previous learner's run: keep nothing of it for the next one.
          orphan.current = null;
          if (alive.current) setRun({ phase: "idle" });
          return;
        }
        if (created) {
          // The course was created before the failure: keep it for a retry, and list it.
          orphan.current = { course: created, key: namingKey(input) };
          void app.reloadCourses();
        }
        if (alive.current) setRun({ phase: "error", problem: describeProblem(e, { vi, file, curriculum: kind === "curriculum" }) });
      }
    },
    [app, vi, toast, L.review, playCourse, playCurriculum, sessionAt],
  );

  return { run, launch, reset: () => setRun({ phase: "idle" }), L };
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

export function Uploader({ variant }: { variant: "start" | "page" }) {
  const { run, launch, reset, L } = useLaunch();
  const [kind, setKind] = useState<Kind>("auto");
  const [over, setOver] = useState(false);
  const [goalOpen, setGoalOpen] = useState(false);
  const [goal, setGoal] = useState("");
  const [text, setText] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const busy = run.phase === "running" || run.phase === "genesis";
  const big = variant === "start";

  const take = (f: File | undefined) => {
    if (!f || busy) return;
    void launch(f, kind);
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    take(e.dataTransfer.files[0]);
  };
  const onGoal = (e: FormEvent) => {
    e.preventDefault();
    if (goal.trim() && !busy) void launch(goal.trim(), "subject", { goals: true });
  };

  const seg = <Seg label={L.kindLabel} options={L.kinds} value={kind} onChange={setKind} />;
  const drop =
    run.phase === "running" ? (
      <Progress run={run} steps={run.kind === "curriculum" ? L.stepsCurriculum : L.stepsCourse} />
    ) : (
      <div
        className={`drop${big ? " big" : ""}${over ? " over" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
      >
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
    );
  const error =
    run.phase === "error" ? (
      <div className={big ? "en-error-start" : undefined}>
        <Alert tone="red" action={<Button sm onClick={reset}>{L.tryAgain}</Button>}>
          <b>{run.problem.title}</b>
          {run.problem.detail && (
            <>
              <br />
              {run.problem.detail}
            </>
          )}
        </Alert>
      </div>
    ) : null;
  const goalPath = (
    <div className={big ? "en-goal en-goal-start" : "en-goal"}>
      {!goalOpen ? (
        <Button variant="ghost" sm onClick={() => setGoalOpen(true)} disabled={busy}>
          {L.noSy} →
        </Button>
      ) : (
        <form className="stack en-goal-form" onSubmit={onGoal}>
          <label className="field">
            {L.goalLabel}
            <textarea value={goal} onChange={(e) => setGoal(e.target.value)} placeholder={L.goalHint} rows={3} maxLength={120000} />
          </label>
          <div className="row" style={{ gap: 8, justifyContent: big ? "center" : "flex-start" }}>
            <Button variant="primary" sm type="submit" disabled={!goal.trim() || busy}>
              {L.goalGo}
            </Button>
            <Button variant="ghost" sm onClick={() => setGoalOpen(false)}>
              {L.cancel}
            </Button>
          </div>
        </form>
      )}
    </div>
  );

  if (big)
    return (
      <>
        {drop}
        {error}
        <div className="row" style={{ justifyContent: "center", marginTop: 18 }}>
          <span className="faint" style={{ fontSize: 12.5 }}>
            {L.itIs}
          </span>
          {seg}
        </div>
        {goalPath}
      </>
    );

  return (
    <div className="card stack">
      <div className="field">
        {L.what}
        {seg}
      </div>
      {drop}
      {error}
      <details>
        <summary className="muted" style={{ cursor: "pointer" }}>
          {L.paste}
        </summary>
        <div className="stack" style={{ marginTop: 10 }}>
          <textarea aria-label={L.pasteLabel} value={text} onChange={(e) => setText(e.target.value)} placeholder={L.pasteHint} maxLength={120000} />
          <div>
            <Button sm onClick={() => text.trim() && !busy && void launch(text, kind)} disabled={!text.trim() || busy}>
              {L.pasteGo}
            </Button>
          </div>
        </div>
      </details>
      {goalPath}
    </div>
  );
}
