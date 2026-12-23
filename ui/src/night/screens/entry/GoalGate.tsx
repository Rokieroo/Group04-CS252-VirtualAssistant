/**
 * The self-study gate (#336, #330): goal → self level → a short cited entry test → the
 * programme map. It sits behind the secondary "No syllabus? Start from a goal" link under the
 * upload box. The backend maps the goal onto the track's courses and seeds their roadmaps on
 * submit; the caller then plays the curriculum genesis and opens #program.
 */
import { useCallback, useEffect, useRef, useState, type FormEvent, type RefObject } from "react";
import { BackendError } from "../../../api/backend";
import {
  AI_DRAFT_ID,
  draftGoalSyllabus,
  startDiagnostic,
  submitDiagnostic,
  type DiagnosticAnswer,
  type DiagnosticResult,
  type DiagnosticStart,
  type SelfLevel,
} from "../../../api/onboarding";
import { useApp } from "../../data/AppData";
import { navigate } from "../../router";
import { Alert, Bar, Button, Chip, Seg, Skeleton } from "../../ui/kit";
import { keepDraft } from "./drafts";
import { bindSession, type ProgramMap } from "./pipeline";

export type GoalResult = DiagnosticResult<ProgramMap>;
/** "review" is the end of step 3: the learner checks every answer before it builds the roadmap. */
type Step = "goal" | "level" | "test" | "review";
const HOURS = ["3", "6", "10"] as const;
const LEVELS: SelfLevel[] = ["basic", "intermediate", "advanced"];

export function gateLabels(vi: boolean) {
  return {
    steps: vi ? ["Mục tiêu", "Trình độ", "Bài kiểm tra đầu vào"] : ["Your goal", "Your level", "Entry test"],
    stepOf: (i: number, name: string) => (vi ? `Bước ${i} / 3 · ${name}` : `Step ${i} of 3 · ${name}`),
    goalTitle: vi ? "Bạn muốn học gì?" : "What do you want to learn?",
    goalLabel: vi ? "Mục tiêu của bạn" : "Your goal",
    goalHint: vi ? "Ví dụ: Ôn chắc Toán 11 để thi học kỳ, hoặc nắm vững hàm số và đạo hàm." : "e.g. Strong CS fundamentals for backend work: data structures, algorithms, databases.",
    hours: vi ? "Mỗi tuần bạn học được" : "Time you have each week",
    hoursOpt: (h: string) => (vi ? `${h} giờ` : `${h} h`),
    levelTitle: vi ? "Bạn đang ở mức nào?" : "Where are you starting from?",
    levelLabel: vi ? "Trình độ hiện tại" : "Your current level",
    level: (vi
      ? { basic: ["Mới bắt đầu", "Mình chưa biết nhiều về phần này."], intermediate: ["Đã học một phần", "Mình đã học qua vài nội dung."], advanced: ["Khá vững", "Mình muốn lấp các lỗ hổng còn lại."] }
      : { basic: ["Just starting", "I know little about this yet."], intermediate: ["Some experience", "I have studied parts of it."], advanced: ["Confident", "I want to fill the remaining gaps."] }) as Record<SelfLevel, [string, string]>,
    testIntro: vi ? "Vài câu hỏi ngắn để Pathly biết nên bắt đầu từ đâu. Không biết thì chọn “Chưa chắc”." : "A few short questions so Pathly knows where to start. Pick “Not sure” rather than guess.",
    preparing: vi ? "Pathly đang chọn câu hỏi cho mục tiêu của bạn…" : "Picking questions for your goal…",
    scoring: vi ? "Đang chấm bài và xếp các môn theo tầng…" : "Scoring your answers and laying out your courses…",
    question: (i: number, n: number) => (vi ? `Câu ${i} / ${n}` : `Question ${i} of ${n}`),
    source: vi ? "Nguồn" : "Source",
    summaryNote: vi ? "Tóm tắt tham khảo (chưa đối chiếu nguyên văn)" : "Topic summary (not a verbatim quote)",
    page: (p: number) => (vi ? `tr. ${p}` : `p.${p}`),
    notSure: vi ? "Chưa chắc" : "Not sure",
    markedNotSure: vi ? "Đã chọn: chưa chắc" : "Marked: not sure",
    next: vi ? "Tiếp tục" : "Continue",
    back: vi ? "Quay lại" : "Back",
    startTest: vi ? "Làm bài kiểm tra" : "Start the test",
    finish: vi ? "Xem lộ trình của mình" : "See my roadmap",
    review: vi ? "Xem lại bài làm" : "Review my answers",
    reviewTitle: vi ? "Bài làm của bạn" : "Your answers",
    reviewSummary: (answered: number, unsure: number) =>
      vi ? `${answered} câu đã trả lời · ${unsure} câu chưa chắc. Mở từng câu để xem lại nguồn.` : `${answered} answered · ${unsure} not sure. Open a question to trace it to its source.`,
    yourChoice: vi ? "Bạn chọn" : "You chose",
    change: vi ? "Sửa câu này" : "Change this answer",
    upload: vi ? "← Tải tài liệu lên thay vì vậy" : "← Upload a document instead",
    retry: vi ? "Thử lại" : "Try again",
    fallback: vi ? "Dựng một môn từ mục tiêu này" : "Build one course from this goal",
    failStart: vi ? "Chưa chuẩn bị được bài kiểm tra." : "We couldn’t prepare your test.",
    notCovered: vi ? "Pathly chưa có môn nào cho mục tiêu này." : "Pathly has no courses for this goal yet.",
    notCoveredIt: vi ? "Hiện Pathly hỗ trợ Công nghệ thông tin và Khoa học máy tính, ví dụ lập trình web, thuật toán, học máy. Hãy viết lại mục tiêu, tải đề cương của bạn lên, hoặc để AI soạn đề cương nháp." : "Goals work for IT and computer science for now, such as web development, algorithms or machine learning. Try rewording your goal, upload a syllabus, or let AI draft one.",
    notCoveredK12: vi ? "Hiện Pathly hỗ trợ các môn THPT như Toán, Lý, Hoá, Tin, Tiếng Anh. Hãy viết lại mục tiêu, ví dụ “Ôn Toán 11 thi học kỳ”, hoặc để AI soạn đề cương nháp." : "Goals work for high-school subjects for now, such as Math, Physics, Chemistry, Informatics and English. Try rewording it, for example “Prepare for my Math 11 exam”, or let AI draft a syllabus.",
    draftWithAi: vi ? "Để AI soạn đề cương nháp" : "Draft a syllabus with AI",
    drafting: vi ? "AI đang soạn đề cương nháp…" : "AI is drafting your syllabus…",
    notDraftable: vi ? "AI không soạn được đề cương cho mục tiêu này." : "AI can’t draft a syllabus for this goal.",
    notDraftableSub: vi ? "Hãy viết rõ điều bạn muốn học, ví dụ “Chơi cờ vua lên trình độ câu lạc bộ”." : "Say clearly what you want to learn, for example “Play chess at club level”.",
    failDraft: vi ? "Chưa soạn được đề cương." : "We couldn’t draft a syllabus.",
    draftLater: vi ? "AI đang bận hoặc hết lượt. Thử lại sau ít phút." : "The AI is busy or out of quota. Try again in a few minutes.",
    failSubmit: vi ? "Chưa chấm được bài." : "We couldn’t score your answers.",
    offline: vi ? "Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại." : "The server can’t be reached. Check your connection and try again.",
    later: vi ? "Thử lại sau ít phút, hoặc dựng một môn từ mục tiêu này." : "Try again in a moment, or build one course from this goal.",
    unavailable: vi ? "Lộ trình theo mục tiêu chưa có trên máy chủ này. Bạn vẫn có thể dựng một môn từ mục tiêu." : "Goal-first roadmaps aren’t available on this server yet. You can still build one course from your goal.",
  };
}

function failure(e: unknown, title: string, L: ReturnType<typeof gateLabels>) {
  if (e instanceof BackendError) {
    if (e.status === 0) return { title, detail: L.offline };
    if (e.status === 404 || e.status === 405 || e.status === 501) return { title, detail: L.unavailable };
  }
  return { title, detail: L.later };
}

function SourceChip({ q, L }: { q: DiagnosticStart["questions"][number]; L: ReturnType<typeof gateLabels> }) {
  return (
    <Chip tone="cite">
      {L.source}: {q.source_ref}
      {q.source_page ? ` · ${L.page(q.source_page)}` : ""}
    </Chip>
  );
}

function selectedChoice(answer: DiagnosticAnswer | undefined): number | null {
  return answer && !answer.unsure && answer.selected_index != null ? answer.selected_index : null;
}

function DiagnosticReview({
  diag,
  answers,
  L,
  heading,
  busy,
  onChangeAnswer,
  onBack,
  onSubmit,
}: {
  diag: DiagnosticStart;
  answers: Record<string, DiagnosticAnswer>;
  L: ReturnType<typeof gateLabels>;
  heading: RefObject<HTMLHeadingElement | null>;
  busy: boolean;
  onChangeAnswer: (index: number) => void;
  onBack: () => void;
  onSubmit: () => void;
}) {
  const answered = diag.questions.reduce((count, x) => count + (selectedChoice(answers[x.id]) != null ? 1 : 0), 0);
  return (
    <div className="stack">
      <h2 className="en-gate-h" ref={heading} tabIndex={-1}>
        {L.reviewTitle}
      </h2>
      <p className="muted en-gate-intro">{L.reviewSummary(answered, diag.questions.length - answered)}</p>
      <ol className="stack en-review">
        {diag.questions.map((x, i) => {
          const pick = selectedChoice(answers[x.id]);
          return (
            <li key={x.id}>
              <details className="en-cite">
                <summary>
                  <span className="en-review-q">
                    {L.question(i + 1, diag.questions.length)} · {x.prompt}
                  </span>
                  <Chip tone={pick == null ? "amber" : undefined}>{pick == null ? L.notSure : String.fromCharCode(65 + pick)}</Chip>
                </summary>
                <div className="stack en-review-body">
                  {pick != null && (
                    <p>
                      <span className="faint">{L.yourChoice}:</span> {x.choices[pick]}
                    </p>
                  )}
                  <SourceChip q={x} L={L} />
                  {x.quote &&
                    (x.quote_kind === "summary" ? (
                      <p className="muted">
                        <span className="faint">{L.summaryNote}:</span> {x.quote}
                      </p>
                    ) : (
                      <blockquote className="excerpt">{x.quote}</blockquote>
                    ))}
                  <div>
                    <Button variant="ghost" sm onClick={() => onChangeAnswer(i)}>
                      {L.change}
                    </Button>
                  </div>
                </div>
              </details>
            </li>
          );
        })}
      </ol>
      <div className="row between en-gate-foot">
        <Button variant="ghost" sm onClick={onBack}>
          {L.back}
        </Button>
        <Button variant="primary" sm disabled={busy} onClick={onSubmit}>
          {L.finish}
        </Button>
      </div>
    </div>
  );
}

export function GoalGate({
  big,
  disabled,
  onCancel,
  onDone,
  onFallback,
}: {
  /** Centred on the first-run page. */
  big?: boolean;
  /** Another run (upload or genesis) is going on. */
  disabled?: boolean;
  onCancel: () => void;
  onDone: (result: GoalResult, goal: string) => void;
  /** The single-course goal path, offered when the diagnostic can't run. */
  onFallback: (goal: string) => void;
}) {
  const app = useApp();
  const vi = app.vi;
  const L = gateLabels(vi);
  const [step, setStep] = useState<Step>("goal");
  const [goal, setGoal] = useState("");
  const [hours, setHours] = useState<(typeof HOURS)[number]>("6");
  const [level, setLevel] = useState<SelfLevel>("basic");
  const [diag, setDiag] = useState<DiagnosticStart | null>(null);
  const [idx, setIdx] = useState(0);
  const [answers, setAnswers] = useState<Record<string, DiagnosticAnswer>>({});
  const [loading, setLoading] = useState<"start" | "submit" | "draft" | null>(null);
  const [error, setError] = useState<{ title: string; detail: string; retry?: () => void; draft?: boolean } | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // A run belongs to the learner who started it: nothing lands after a sign-out.
  const { liveSession } = app;
  const bind = useCallback(() => {
    const started = liveSession();
    return bindSession(() => liveSession() === started);
  }, [liveSession]);

  // Keyboard and screen-reader users land on the new step's question.
  const focusKey = `${step}:${idx}:${loading ?? ""}`;
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    heading.current?.focus({ preventScroll: true });
    heading.current?.scrollIntoView?.({ block: "nearest" });
  }, [focusKey]);

  const submit = useCallback(
    async (d: DiagnosticStart, given: Record<string, DiagnosticAnswer>) => {
      const guard = bind();
      setLoading("submit");
      setError(null);
      try {
        const list = d.questions.map((q) => given[q.id] ?? { question_id: q.id, selected_index: null, unsure: true });
        guard.check();
        const result = await submitDiagnostic<ProgramMap>(d.diagnostic_id, list);
        if (!guard.ok() || !alive.current) return;
        onDone(result, goal.trim());
      } catch (e) {
        if (!guard.ok() || !alive.current) return;
        setError({ ...failure(e, L.failSubmit, L), retry: () => void submit(d, given) });
      } finally {
        if (alive.current) setLoading(null);
      }
    },
    [bind, goal, onDone, L],
  );

  const start = useCallback(async () => {
    const guard = bind();
    setLoading("start");
    setError(null);
    try {
      guard.check();
      const d = await startDiagnostic({
        // Track follows the learner's academic level, not their UI language choice.
        track: app.k12 ? "k12_vn" : "it_cs",
        goal_text: goal.trim(),
        self_level: level,
        weekly_hours: Number(hours),
      });
      if (!guard.ok() || !alive.current) return;
      setDiag(d);
      setIdx(0);
      setAnswers({});
      if (!d.questions.length) {
        void submit(d, {});
        return;
      }
      setStep("test");
    } catch (e) {
      if (!guard.ok() || !alive.current) return;
      if (e instanceof BackendError && e.status === 422 && e.code === "goal_not_covered") {
        // Nothing to retry: the goal itself has to change, so go back to it.
        setStep("goal");
        setError({ title: L.notCovered, detail: app.k12 ? L.notCoveredK12 : L.notCoveredIt, draft: true });
      } else setError({ ...failure(e, L.failStart, L), retry: () => void start() });
    } finally {
      if (alive.current) setLoading((l) => (l === "start" ? null : l));
    }
  }, [bind, app.k12, goal, level, hours, submit, L]);

  const draft = async () => {
    if (!goal.trim()) return;
    const guard = bind();
    setLoading("draft");
    setError(null);
    try {
      guard.check();
      const made = await draftGoalSyllabus({ goal_text: goal.trim(), self_level: level, weekly_hours: Number(hours) });
      if (!guard.ok() || !alive.current) return;
      // Same path as an upload that needs review: no course is created until the learner confirms.
      keepDraft(AI_DRAFT_ID, {
        id: "",
        course_id: "",
        course: { title: { value: made.title }, language: { value: made.language } },
        ai_draft: { level: made.level, language: made.language },
        raw_text: "",
        file_name: "",
        pages: 0,
        status: "draft",
        warnings: [],
        outcomes: made.outcomes.map((o) => ({ ...o, description: o.text })),
        weeks: made.weeks,
        assessments: [],
        textbooks: [],
      });
      navigate("syllabus", AI_DRAFT_ID);
    } catch (e) {
      if (!guard.ok() || !alive.current) return;
      if (e instanceof BackendError && e.code === "goal_not_draftable") setError({ title: L.notDraftable, detail: L.notDraftableSub });
      else setError({ title: L.failDraft, detail: e instanceof BackendError && e.status === 0 ? L.offline : L.draftLater, draft: true });
    } finally {
      if (alive.current) setLoading(null);
    }
  };

  const busy = disabled || loading !== null;
  const n = step === "goal" ? 1 : step === "level" ? 2 : 3;
  const q = step === "test" && diag ? diag.questions[idx] : null;
  const a = q ? answers[q.id] : undefined;
  const choose = (selected_index: number | null, unsure = false) => q && setAnswers((s) => ({ ...s, [q.id]: { question_id: q.id, selected_index, unsure } }));

  const onGoal = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (goal.trim()) setStep("level");
  };

  return (
    <div className={`card stack en-gate${big ? " en-gate-big" : ""}`}>
      <div>
        <div className="steps en-gate-steps" aria-hidden="true">
          {[1, 2, 3].map((i) => (
            <i key={i} className={i <= n ? "on" : undefined} />
          ))}
        </div>
        <div className="kicker">{L.stepOf(n, L.steps[n - 1])}</div>
      </div>

      {error && (
        <Alert
          tone="red"
          action={
            error.retry ? (
              <Button sm onClick={error.retry} disabled={busy}>
                {L.retry}
              </Button>
            ) : (
              error.draft && (
                <Button sm onClick={() => void draft()} disabled={busy || !goal.trim()}>
                  {L.draftWithAi}
                </Button>
              )
            )
          }
        >
          <b>{error.title}</b>
          {error.detail && (
            <>
              <br />
              {error.detail}
            </>
          )}
          {error.retry && goal.trim() && (
            <div className="en-gate-alt">
              <button type="button" className="en-link" onClick={() => onFallback(goal.trim())} disabled={busy}>
                {L.fallback}
              </button>
            </div>
          )}
        </Alert>
      )}

      {loading ? (
        <div className="stack" role="status" aria-live="polite">
          <h2 className="en-gate-h" ref={heading} tabIndex={-1}>
            {loading === "start" ? L.preparing : loading === "draft" ? L.drafting : L.scoring}
          </h2>
          <Skeleton height={big ? 140 : 110} />
        </div>
      ) : step === "goal" ? (
        <form className="stack" onSubmit={onGoal}>
          <h2 className="en-gate-h" ref={heading} tabIndex={-1}>
            {L.goalTitle}
          </h2>
          <label className="field">
            {L.goalLabel}
            <textarea value={goal} onChange={(e) => setGoal(e.target.value)} placeholder={L.goalHint} rows={3} maxLength={1000} />
          </label>
          <div className="field">
            {L.hours}
            <Seg label={L.hours} options={HOURS.map((h) => [h, L.hoursOpt(h)] as const)} value={hours} onChange={setHours} />
          </div>
          <div className="row en-gate-foot">
            <Button variant="primary" type="submit" disabled={!goal.trim() || busy}>
              {L.next}
            </Button>
          </div>
        </form>
      ) : step === "level" ? (
        <div className="stack">
          <h2 className="en-gate-h" ref={heading} tabIndex={-1}>
            {L.levelTitle}
          </h2>
          <div className="en-levels" role="radiogroup" aria-label={L.levelLabel}>
            {LEVELS.map((k) => (
              <button key={k} type="button" className="level" role="radio" aria-checked={level === k} onClick={() => setLevel(k)}>
                <b>{L.level[k][0]}</b>
                <small>{L.level[k][1]}</small>
              </button>
            ))}
          </div>
          <div className="row en-gate-foot">
            <Button variant="ghost" onClick={() => setStep("goal")}>
              {L.back}
            </Button>
            <Button variant="primary" onClick={() => void start()} disabled={busy}>
              {L.startTest}
            </Button>
          </div>
        </div>
      ) : q && diag ? (
        <div className="stack">
          {idx === 0 && <p className="muted en-gate-intro">{L.testIntro}</p>}
          <div className="row between en-gate-qhead">
            <span className="kicker">
              {L.question(idx + 1, diag.questions.length)} · {q.course_code}
              {q.topic ? ` · ${q.topic}` : ""}
            </span>
          </div>
          <Bar value={idx / diag.questions.length} />
          <h2 className="en-q" ref={heading} tabIndex={-1} id={`en-q-${q.id}`}>
            {q.prompt}
          </h2>
          <div className="stack en-choices" role="radiogroup" aria-labelledby={`en-q-${q.id}`}>
            {q.choices.map((c, i) => (
              <button
                key={i}
                type="button"
                role="radio"
                className="btn en-choice"
                aria-checked={a?.selected_index === i}
                onClick={() => choose(i)}
              >
                <span className="mono faint" aria-hidden="true">
                  {String.fromCharCode(65 + i)}
                </span>
                <span>{c}</span>
              </button>
            ))}
          </div>
          <details className="en-cite">
            <summary>
              <SourceChip q={q} L={L} />
            </summary>
            {q.quote &&
              (q.quote_kind === "summary" ? (
                <p className="muted">
                  <span className="faint">{L.summaryNote}:</span> {q.quote}
                </p>
              ) : (
                <blockquote className="excerpt">{q.quote}</blockquote>
              ))}
          </details>
          <div className="row between en-gate-foot">
            <Button variant="ghost" sm onClick={() => (idx ? setIdx(idx - 1) : setStep("level"))}>
              {L.back}
            </Button>
            <span className="row" style={{ gap: 8 }}>
              <Button variant="ghost" sm aria-pressed={Boolean(a?.unsure)} onClick={() => choose(null, true)}>
                {a?.unsure ? L.markedNotSure : L.notSure}
              </Button>
              <Button
                variant="primary"
                sm
                disabled={!a || busy}
                onClick={() => (idx + 1 < diag.questions.length ? setIdx(idx + 1) : setStep("review"))}
              >
                {idx + 1 < diag.questions.length ? L.next : L.review}
              </Button>
            </span>
          </div>
        </div>
      ) : step === "review" && diag ? (
        <DiagnosticReview
          diag={diag}
          answers={answers}
          L={L}
          heading={heading}
          busy={busy}
          onChangeAnswer={(i) => {
            setIdx(i);
            setStep("test");
          }}
          onBack={() => setStep("test")}
          onSubmit={() => void submit(diag, answers)}
        />
      ) : null}

      <div className={big ? "en-gate-back" : undefined}>
        <Button variant="ghost" sm onClick={onCancel} disabled={loading === "submit"}>
          {L.upload}
        </Button>
      </div>
    </div>
  );
}
