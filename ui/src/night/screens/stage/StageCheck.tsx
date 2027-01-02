import { useState, type ReactNode } from "react";
import { BackendError, errorMessage } from "../../../api/backend";
import { DEFAULT_PASS_THRESHOLD_PCT } from "../../../api/types";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { checkKey, readUnsaved, useUnsaved } from "../../data/unsaved";
import { href } from "../../router";
import { Alert, Button, Card, Cite, Empty, Skeleton } from "../../ui/kit";
import { invalidateSproutCache } from "../program/programData";
import { BLANK, domainOf, fetchAssessment, isGrounded, isHttp, kindOf, recordOpen, submitAssessment, type AssessmentResult, type StageAnswer, type StageAssessment, type StageQuestion } from "./api";
import { citeLabel, noQuestionsReason, useLabels } from "./labels";
import type { SourceRef } from "./SourcePage";

const LATEX_SYMBOLS: Record<string, string> = {
  "\\Theta": "Θ",
  "\\Omega": "Ω",
  "\\alpha": "α",
  "\\beta": "β",
  "\\lambda": "λ",
  "\\cdot": "·",
  "\\times": "×",
  "\\le": "≤",
  "\\leq": "≤",
  "\\ge": "≥",
  "\\geq": "≥",
  "\\ne": "≠",
  "\\neq": "≠",
  "\\infty": "∞",
  "\\to": "→",
  "\\rightarrow": "→",
  "\\sum": "∑",
  "\\log": "log",
};

function wrapMathPart(part: string): string {
  const trimmed = part.trim();
  return /^[A-Za-z0-9]+$/.test(trimmed) ? trimmed : `(${trimmed})`;
}

function readBrace(s: string, at: number): [string, number] | null {
  if (s[at] !== "{") return null;
  let depth = 0;
  for (let i = at; i < s.length; i++) {
    if (s[i] === "{") depth++;
    else if (s[i] === "}" && --depth === 0) return [s.slice(at + 1, i), i + 1];
  }
  return null;
}

function replaceFrac(s: string): string {
  let out = "";
  for (let i = 0; i < s.length; ) {
    if (s.startsWith("\\frac{", i)) {
      const a = readBrace(s, i + 5);
      const b = a && readBrace(s, a[1]);
      if (a && b) {
        out += `${wrapMathPart(replaceFrac(a[0]))}/${wrapMathPart(replaceFrac(b[0]))}`;
        i = b[1];
        continue;
      }
    }
    out += s[i++];
  }
  return out;
}

function cleanMath(expr: string): string {
  return replaceFrac(expr)
    .replace(/\\sqrt\{([^}]+)\}/g, "√($1)")
    .replace(/\\[A-Za-z]+/g, (cmd) => LATEX_SYMBOLS[cmd] ?? cmd.slice(1));
}

/** Render inline `$...$` math without raw dollar signs while leaving currency like `$10` untouched. */
export function MathText({ text }: { text: string }) {
  if (!text.includes("$")) return <>{text}</>;
  const parts: ReactNode[] = [];
  const re = /\$([^$\n]+?)\$/g;
  let last = 0;
  let match: RegExpExecArray | null;
  while ((match = re.exec(text)) !== null) {
    const inner = match[1];
    const isMath = inner === inner.trim() && !/^\d[\d.,]*$/.test(inner) && /[=+\-*/^_()\\<>A-Za-z]/.test(inner);
    if (!isMath) {
      // Advance by one character so a skipped `$` (e.g. "$10 book runs in $O(n)$") cannot swallow the next math span.
      re.lastIndex = match.index + 1;
      continue;
    }
    if (match.index > last) parts.push(text.slice(last, match.index));
    parts.push(
      <span className="st-math" key={match.index}>
        {cleanMath(inner)}
      </span>,
    );
    last = match.index + match[0].length;
  }
  if (last === 0) return <>{text}</>;
  if (last < text.length) parts.push(text.slice(last));
  return <>{parts}</>;
}

/** Stage check: questions copied from cited sources, graded on the server (≥ threshold passes). */
export function StageCheck({
  nodeId,
  forward,
  onDone,
  onExit,
  onOpenSource,
  onShowSources,
}: {
  nodeId: string;
  /** The way on once this check passes: the next stage, or the roadmap. */
  forward: ReactNode;
  onDone: (r: AssessmentResult) => void;
  onExit: () => void;
  onOpenSource: (s: SourceRef) => void;
  onShowSources: () => void;
}) {
  const L = useLabels();
  const { reloadRoadmap, roadmap, course } = useApp();
  const { data, error, loading, reload } = useAsync<StageAssessment>(() => fetchAssessment(nodeId), [nodeId]);
  // A choice index for multiple choice / true-false, the learner's text for fill-in and written answers.
  // Answers given before this learner's session expired are kept (same questions until graded).
  const [answers, setAnswers] = useState<Record<string, number | string>>(() => readUnsaved(checkKey(nodeId)) ?? {});
  const [result, setResult] = useState<AssessmentResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [staleCheck, setStaleCheck] = useState(false);
  useUnsaved(checkKey(nodeId), answers, !result && Object.keys(answers).length > 0);

  if (loading) return <Skeleton height={220} />;
  if (error)
    return (
      <Alert tone="red" action={<Button sm onClick={reload}>{L.retry}</Button>}>
        {error}
      </Alert>
    );
  if (!data?.questions.length)
    return (
      <Empty title={L.noQuestions} action={<Button onClick={onExit}>{L.backToPractice}</Button>}>
        {noQuestionsReason(data?.fallback_reason, L, course?.origin === "ai_draft")}
      </Empty>
    );

  // ADR 004: never grade a learner on a question that does not quote its page.
  if (!data.questions.every(isGrounded))
    return (
      <Empty title={L.ungrounded} action={<Button onClick={onExit}>{L.backToPractice}</Button>}>
        {L.ungroundedSub}
      </Empty>
    );

  const answered = (q: StageQuestion) => {
    const a = answers[q.id];
    return typeof a === "number" || (typeof a === "string" && a.trim().length > 0);
  };
  const all = data.questions.every(answered);
  const submit = async () => {
    if (!all || busy) return;
    setBusy(true);
    setSubmitError(null);
    setStaleCheck(false);
    try {
      const r = await submitAssessment(
        nodeId,
        data.questions.map((q): StageAnswer => {
          const a = answers[q.id];
          return typeof a === "number" ? { question_id: q.id, selected_index: a } : { question_id: q.id, answer_text: String(a).trim() };
        }),
      );
      setResult(r);
      onDone(r);
      invalidateSproutCache(roadmap?.id);
      // Pass or fail, the stage's status changed on the server (passed / needs review): refresh
      // the roadmap and graph so the roadmap, Learn next and the background graph follow at once.
      void reloadRoadmap();
    } catch (e) {
      if (e instanceof BackendError && e.status === 409 && e.code === "assessment_changed") {
        setStaleCheck(true);
        setSubmitError(L.staleCheck);
      } else {
        setSubmitError(errorMessage(e, "Could not submit your answers."));
      }
    } finally {
      setBusy(false);
    }
  };
  const again = () => {
    setResult(null);
    setAnswers({});
    setSubmitError(null);
    setStaleCheck(false);
    reload();
  };

  if (result) {
    // The server grades and gates; its `passed` is the only verdict (pathly-v1 §5.2).
    const passed = result.passed;
    const unlocked = (result.unlocked_next_node_ids ?? []).flatMap((id) => {
      const n = roadmap?.nodes.find((x) => x.id === id);
      return n ? [n] : [];
    });
    return (
      <div className="stack" data-testid="check-result">
        <Card className="st-result">
          <div className="kicker" style={{ color: passed ? "var(--teal)" : "var(--amber)" }}>
            {L.check} · {result.score_pct}%
          </div>
          <h2 style={{ marginTop: 6 }}>{passed ? L.passed : L.failed}</h2>
          <p className="muted">
            {passed
              ? L.passedSub(Boolean(result.unlocked_next_node_ids?.length))
              : L.failedSub(result.threshold_pct ?? data.threshold_pct ?? DEFAULT_PASS_THRESHOLD_PCT)}
          </p>
          {passed && unlocked.length > 0 && (
            <div className="row st-unlocked" data-testid="unlocked">
              <span className="kicker" style={{ color: "var(--teal)" }}>
                {L.unlocked}
              </span>
              {unlocked.map((n) => (
                <a key={n.id} className="wiki" href={href("stage", n.id)}>
                  {n.title}
                </a>
              ))}
            </div>
          )}
          {(result.question_results ?? []).map((q, i) => {
            const orig = data.questions.find((x) => x.id === q.question_id);
            const tf = orig ? kindOf(orig) === "true_false" : false;
            const choiceLabel = (idx?: number | null) => {
              if (orig && typeof idx === "number" && idx >= 0 && idx < orig.choices.length) {
                return tf ? L.tf(orig.choices[idx]) : orig.choices[idx];
              }
              return null;
            };
            const shownAnswer = q.answer_text ?? choiceLabel(q.selected_index);
            const shownExpected = q.expected_answer ?? choiceLabel(q.correct_index);
            const wrongChoiceReason =
              !q.correct && typeof q.selected_index === "number" && q.selected_index >= 0
                ? q.choice_explanations?.[q.selected_index]
                : undefined;
            return (
              <div className="solution" key={q.question_id} style={{ borderLeftColor: q.correct ? "var(--teal)" : "var(--red)" }}>
                <div className="kicker" style={{ color: q.correct ? "var(--teal)" : "var(--red)" }}>
                  {L.questionOf(i + 1, data.questions.length)}
                  {(q.level ?? orig?.level) && L.qLevels[(q.level ?? orig?.level) as string]
                    ? ` · ${L.qLevels[(q.level ?? orig?.level) as string]}`
                    : ""}
                </div>
                {shownAnswer != null && (
                  <div className="st-answer">
                    <span className="faint">{L.answerWas}</span> <MathText text={shownAnswer} />
                  </div>
                )}
                {shownExpected && !q.correct && (
                  <div className="st-answer">
                    <span className="faint">{L.accepted}</span> <MathText text={shownExpected} />
                  </div>
                )}
                {wrongChoiceReason && (
                  <div className="st-answer" data-testid="wrong-choice-explanation">
                    <span className="faint">{L.whyChoiceWrong}</span> <MathText text={wrongChoiceReason} />
                  </div>
                )}
                <div style={{ marginTop: 4 }}><MathText text={q.explanation} /></div>
                {q.quote && <p className="excerpt">“<MathText text={q.quote} />”</p>}
                <button
                  type="button"
                  className="chip cite"
                  onClick={() => onOpenSource({ sourceId: orig?.source_id ?? null, page: q.source_page ?? null, label: citeLabel({ title: q.source_ref, page: q.source_page }), quote: q.quote ?? undefined })}
                >
                  {citeLabel({ title: q.source_ref, page: q.source_page })}
                </button>
              </div>
            );
          })}
          <div className="row" style={{ marginTop: 16 }}>
            {passed ? (
              <>
                {forward}
                <Button variant="ghost" onClick={onExit}>
                  {L.backToPractice}
                </Button>
              </>
            ) : (
              <>
                <Button variant="primary" onClick={again}>
                  {L.tryAgain}
                </Button>
                {!(result.recommended_resources ?? []).length && (
                  <Button onClick={onShowSources} data-testid="basic-sources">
                    {L.openSources}
                  </Button>
                )}
                <Button variant="ghost" onClick={onExit}>
                  {L.backToPractice}
                </Button>
              </>
            )}
          </div>
        </Card>
        {!passed && (result.recommended_resources ?? []).length > 0 && (
          <section className="src-group" aria-label={L.basicSources} data-testid="basic-sources">
            <h2 className="kicker st-group-title">{L.basicSources}</h2>
            {(result.recommended_resources ?? []).map((r) => (
              <div className="src st-basic" key={r.id}>
                <div className="src-main">
                  <b>{r.title}</b>
                  <span className="faint src-meta">
                    {r.format} · {r.proficiency_level}
                    {r.verified ? ` · ${L.verifiedTag}` : ""}
                  </span>
                  {r.reason && <span className="faint" style={{ fontSize: 12.5 }}>{r.reason}</span>}
                </div>
                {isHttp(r.url) && (
                  <a className="btn sm" href={r.url} target="_blank" rel="noreferrer" onClick={() => recordOpen(nodeId)} onAuxClick={() => recordOpen(nodeId)}>
                    {L.open(domainOf(r.url) || "source")}
                  </a>
                )}
              </div>
            ))}
          </section>
        )}
      </div>
    );
  }

  const isBasicCheck = data.check_tier === "basic" || data.provider === "offline";
  return (
    <div className="stack">
      <div className="row between">
        <span className="kicker">
          {L.check} · {data.questions.length} · ≥{data.threshold_pct ?? DEFAULT_PASS_THRESHOLD_PCT}%
        </span>
        <Button sm variant="ghost" onClick={onExit}>
          {L.backToPractice}
        </Button>
      </div>
      {isBasicCheck && (
        <div data-testid="basic-check-notice">
          <Alert>
            <b>{L.basicCheckTitle}</b> {L.basicCheckSub}
          </Alert>
        </div>
      )}
      {data.questions.map((q, i) => (
        <fieldset className="card qcard st-q" key={q.id} data-kind={kindOf(q)}>
          <legend className="st-sr">{L.questionOf(i + 1, data.questions.length)}</legend>
          <div className="row between">
            <span className="row st-qhead">
              <span className="kicker">{L.questionOf(i + 1, data.questions.length)}</span>
              <span className="chip st-kind">{L.qKinds[kindOf(q)]}</span>
              {q.level && L.qLevels[q.level] && (
                <span className="chip st-level" data-testid="question-level-badge">{L.qLevels[q.level]}</span>
              )}
            </span>
            {/* Named, not opened: the cited line holds the answer. The result links to it. */}
            <Cite>{citeLabel({ title: q.source_ref, page: q.source_page })}</Cite>
          </div>
          <QuestionInput q={q} value={answers[q.id]} onChange={(v) => setAnswers((a) => ({ ...a, [q.id]: v }))} />
        </fieldset>
      ))}
      {submitError && (
        <Alert tone="red" action={staleCheck ? <Button sm onClick={again}>{L.retry}</Button> : undefined}>
          {submitError}
        </Alert>
      )}
      <div className="row between">
        <span className="faint" style={{ fontSize: 12.5 }}>{all ? L.checkLine : L.answerAll}</span>
        <Button variant="primary" disabled={!all || busy} onClick={() => void submit()}>
          {busy ? L.submitting : L.submit}
        </Button>
      </div>
    </div>
  );
}

/** One question's prompt and answer field, by kind. */
function QuestionInput({ q, value, onChange }: { q: StageQuestion; value: number | string | undefined; onChange: (v: number | string) => void }) {
  const L = useLabels();
  const kind = kindOf(q);
  const text = typeof value === "string" ? value : "";
  if (kind === "fill_blank") {
    const [before, after] = BLANK.test(q.prompt) ? q.prompt.split(BLANK, 2) : [q.prompt, ""];
    return (
      <div className="q st-fill">
        <MathText text={before} />
        <input type="text" className="st-blank" aria-label={L.blankLabel} value={text} maxLength={120} autoComplete="off" spellCheck={false} onChange={(e) => onChange(e.target.value)} />
        <MathText text={after} />
      </div>
    );
  }
  if (kind === "short_answer")
    return (
      <>
        <div className="q"><MathText text={q.prompt} /></div>
        <textarea className="st-written" rows={3} maxLength={600} aria-label={L.writtenLabel} aria-describedby={`${q.id}-hint`} value={text} onChange={(e) => onChange(e.target.value)} />
        <div className="row between faint st-written-foot" id={`${q.id}-hint`}>
          <span>{L.writtenHint}</span>
          <span className="mono">{text.length}/600</span>
        </div>
      </>
    );
  const tf = kind === "true_false";
  return (
    <>
      <div className="q"><MathText text={q.prompt} /></div>
      <div className={tf ? "st-tf" : "stack"} style={tf ? undefined : { gap: 8 }}>
        {q.choices.map((c, j) => (
          <label key={j} className={`btn st-choice${value === j ? " on" : ""}`}>
            <input type="radio" name={q.id} checked={value === j} onChange={() => onChange(j)} />
            {!tf && <span className="mono faint">{"ABCDEFGH"[j]}</span>} <MathText text={tf ? L.tf(c) : c} />
          </label>
        ))}
      </div>
    </>
  );
}
