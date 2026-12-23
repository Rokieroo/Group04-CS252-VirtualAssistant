import { useEffect, useRef, useState, type FormEvent } from "react";
import { BackendError, errorMessage } from "../../../api/backend";
import {
  fetchExercisePointers,
  fetchExerciseReview,
  fetchNodeExercises,
  reviewExercise,
  type ExerciseCitation,
  type ExerciseItem,
} from "../../../api/exercises";
import { decideMaterial, type MaterialFile } from "../../../api/materials";
import { DEFAULT_PASS_THRESHOLD_PCT } from "../../../api/types";
import { useApp } from "../../data/AppData";
import { useAsync } from "../../data/useAsync";
import { checkKey, readUnsaved, useUnsaved } from "../../data/unsaved";
import { Alert, Button, Card, Chip, Cite, Empty, Skeleton, useToast } from "../../ui/kit";
import { href } from "../../router";
import { BLANK, domainOf, fetchAssessment, fetchAssessmentHistory, fetchHint, generatePractice, isGrounded, isHttp, kindOf, recordOpen, submitAssessment, submitAttempt, type PracticeQuestion, type AssessmentResult, type Hint, type StageAnswer, type StageAssessment, type StageQuestion } from "./api";
import { noQuestionsReason, useLabels } from "./labels";
import type { SourceRef } from "./SourcePage";
import type { SourceItem } from "./useStageSources";

export function citeLabel(c: ExerciseCitation | { title?: string | null; page?: number | null }): string {
  const title = c.title?.trim() || "";
  const page = c.page ? `p.${c.page}` : null;
  // A stage-check ref may already end with "p.3" or "(p.3)": don't name the page twice.
  const hasPage = Boolean(page && title && new RegExp(`(?:^|[\\s·(])p\\.?\\s*${c.page}\\)?$`, "i").test(title));
  return [title, page && !hasPage ? page : null].filter(Boolean).join(" · ");
}

/** One cited exercise with its three-step hint ladder (the last step shows the source’s solution). */
function ExerciseRow({
  n,
  item,
  nodeId,
  onOpenSource,
  onRemoveQuote,
}: {
  n: number;
  item: ExerciseItem;
  nodeId: string;
  onOpenSource: (s: SourceRef) => void;
  onRemoveQuote?: (item: ExerciseItem) => void;
}) {
  const L = useLabels();
  const [hints, setHints] = useState<Hint[]>([]);
  // A refusal (e.g. "attempt first") is shown on its own and never takes a rung of the ladder.
  const [refusal, setRefusal] = useState<Hint | null>(null);
  // A graded checkpoint never releases level 3, so asking again cannot succeed.
  const [closed, setClosed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [response, setResponse] = useState("");
  const [selectedChoice, setSelectedChoice] = useState<number | null>(null);
  const [verdict, setVerdict] = useState<string | null>(null);
  const isMcq = item.type === "mcq" && item.choices.length > 0;
  const next = hints.length + 1;
  const ask = async () => {
    setBusy(true);
    setError(null);
    try {
      const h = await fetchHint(nodeId, item.id, next);
      if (h.refused) {
        setRefusal(h);
        if (h.reason === "graded") setClosed(true);
      } else {
        setRefusal(null);
        setHints((x) => [...x, h]);
      }
    } catch (e) {
      setError(errorMessage(e, "Could not load a hint."));
    } finally {
      setBusy(false);
    }
  };
  // Level 3 unlocks on the server only after an attempt (#163). Show the verdict only, never the key.
  const attempt = async (e: FormEvent) => {
    e.preventDefault();
    const text = isMcq
      ? (selectedChoice !== null ? item.choices[selectedChoice] ?? "" : "").trim()
      : response.trim();
    if (busy || !text) return;
    setBusy(true);
    setError(null);
    try {
      const r = await submitAttempt(nodeId, item.id, text);
      if (!isMcq) setResponse("");
      setVerdict(r.correct === null ? L.answerSaved : r.correct ? L.answerCorrect : L.answerWrong);
      setRefusal((x) => (x?.reason === "attempt_first" ? null : x));
    } catch (err) {
      setError(errorMessage(err, "Could not save your answer."));
    } finally {
      setBusy(false);
    }
  };
  const c = item.citation;
  const open = () => {
    // A stored page opens through onOpenSource, which logs the open itself.
    if (!isHttp(c.url)) {
      if (c.source_id) onOpenSource({ sourceId: c.source_id, page: c.page, label: citeLabel(c), quote: item.prompt ?? undefined });
      return;
    }
    recordOpen(nodeId);
    window.open(c.url, "_blank", "noopener");
  };
  return (
    <details className="st-ex" data-testid="exercise-row">
      <summary className="pr-row">
        <span className="mono faint">{n}</span>
        <span style={{ flex: 1 }}>
          {L.kinds[item.type] ?? item.type}
          {item.prompt && <span className="faint"> · {item.prompt.length > 70 ? item.prompt.slice(0, 70) + "…" : item.prompt}</span>}
        </span>
        <Cite>{citeLabel(c)}</Cite>
      </summary>
      <div className="st-ex-body">
        {item.prompt ? <p className="st-prompt">{item.prompt}</p> : <p className="muted">{L.open(c.title)}</p>}
        {!isMcq && item.choices.length > 0 && (
          <ol className="st-choices-list" type="A">
            {item.choices.map((ch) => (
              <li key={ch}>{ch}</li>
            ))}
          </ol>
        )}
        {hints.map((h) => (
          <div className="hint" key={h.level}>
            <div className="kicker" style={{ color: "var(--lav)" }}>
              {h.level >= 3 ? L.solution : L.hintOf(h.level)}
            </div>
            <div style={{ marginTop: 4 }}>{h.content}</div>
            {h.citation && <span style={{ display: "inline-block", marginTop: 6 }}><Cite>{citeLabel(h.citation)}</Cite></span>}
          </div>
        ))}
        {refusal && (
          <div className="hint" data-testid="hint-refusal" role="status">
            {refusal.content}
          </div>
        )}
        {isMcq ? (
          <form className="stack" style={{ gap: 8, marginTop: 12 }} onSubmit={(e) => void attempt(e)}>
            <div className="stack" style={{ gap: 6 }} role="radiogroup" aria-label={L.yourAnswer}>
              {item.choices.map((ch, j) => (
                <label key={`${j}-${ch}`} className={`btn st-choice${selectedChoice === j ? " on" : ""}`}>
                  <input type="radio" name={`ex-${item.id}`} checked={selectedChoice === j} disabled={busy} onChange={() => setSelectedChoice(j)} />
                  <span className="mono faint">{"ABCDEFGH"[j] ?? String(j + 1)}</span> {ch}
                </label>
              ))}
            </div>
            <div className="row">
              <Button sm type="submit" disabled={busy || selectedChoice === null}>
                {L.submitAnswer}
              </Button>
            </div>
          </form>
        ) : (
          <form className="row" style={{ flexWrap: "nowrap", marginTop: 12 }} onSubmit={(e) => void attempt(e)}>
            <input type="text" value={response} onChange={(e) => setResponse(e.target.value)} placeholder={L.yourAnswer} aria-label={L.yourAnswer} autoComplete="off" maxLength={4000} disabled={busy} />
            <Button sm type="submit" disabled={busy || !response.trim()}>
              {L.submitAnswer}
            </Button>
          </form>
        )}
        {verdict && (
          <p className="faint" role="status" style={{ marginTop: 6 }}>
            {verdict}
          </p>
        )}
        {error && <Alert tone="red">{error}</Alert>}
        <div className="row" style={{ marginTop: 12 }}>
          <Button sm disabled={busy || closed || next > 3} onClick={() => void ask()}>
            {next >= 3 ? L.solution : L.hint}
            {next <= 3 ? ` · ${next}/3` : ""}
          </Button>
          {(isHttp(c.url) || c.source_id) && (
            <Button sm variant="ghost" onClick={open}>
              {L.compare}
            </Button>
          )}
          {onRemoveQuote && item.origin === "user_material" && (
            <Button sm variant="ghost" data-testid="remove-quote-btn" onClick={() => onRemoveQuote(item)}>
              {L.removeQuote}
            </Button>
          )}
        </div>
      </div>
    </details>
  );
}

/** Ungraded questions the model writes on request, cited like the stage check (#600). */
function AiPractice({ nodeId, onOpenSource }: { nodeId: string; onOpenSource: (s: SourceRef) => void }) {
  const L = useLabels();
  const [set, setSet] = useState<PracticeQuestion[] | null>(null);
  const [checkTier, setCheckTier] = useState<"full" | "basic" | null>(null);
  const [fallbackReason, setFallbackReason] = useState<string | null>(null);
  const [picked, setPicked] = useState<Record<number, number>>({});
  const [seen, setSeen] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const make = async () => {
    setBusy(true);
    setError(null);
    try {
      const avoid: string[] = [];
      let chars = 0;
      for (const prompt of [...seen].reverse()) {
        if (avoid.length >= 25) break;
        if (chars + prompt.length > 4000) continue;
        avoid.unshift(prompt);
        chars += prompt.length;
      }
      const { questions, check_tier, provider, fallback_reason } = await generatePractice(nodeId, avoid);
      setSet(questions);
      setCheckTier(check_tier ?? (provider === "offline" ? "basic" : "full"));
      setFallbackReason(fallback_reason ?? null);
      setPicked({});
      setSeen((s) => {
        const next = [...s, ...questions.map((q) => q.prompt.slice(0, 300))];
        const deduped: string[] = [];
        const used = new Set<string>();
        for (const prompt of next.reverse()) {
          if (used.has(prompt)) continue;
          used.add(prompt);
          deduped.push(prompt);
          if (deduped.length >= 25) break;
        }
        return deduped.reverse();
      });
    } catch (e) {
      setError(e instanceof BackendError && e.status === 429 ? L.aiPracticeLimit : L.aiPracticeFailed);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card>
      <div className="row between">
        <h3>{L.aiPractice}</h3>
        <Button sm variant={set?.length ? "ghost" : "primary"} disabled={busy} onClick={() => void make()}>
          {busy ? L.aiPracticeBusy : set?.length ? L.aiPracticeMore : L.aiPracticeMake}
        </Button>
      </div>
      <p className="faint" style={{ fontSize: 12.5, margin: "6px 0 0" }}>{L.aiPracticeSub}</p>
      {checkTier === "basic" && (set?.length ?? 0) > 0 && (
        <div style={{ marginTop: 10 }} data-testid="practice-basic-check-notice">
          <Alert>
            <b>{L.basicCheckTitle}</b> {L.basicCheckSub}
          </Alert>
        </div>
      )}
      {error && <Alert tone="red">{error}</Alert>}
      {busy && !set && <Skeleton height={120} />}
      {set && !set.length && (
        <p className="muted" role="status" data-testid="ai-practice-empty">
          {noQuestionsReason(fallbackReason, L)}
        </p>
      )}
      {(set ?? []).map((q, i) => {
        const mine = picked[i];
        const done = mine !== undefined;
        const wrongChoiceReason =
          done && mine !== q.correct_index ? q.choice_explanations?.[mine] : undefined;
        return (
          <fieldset key={`${i}-${q.prompt}`} className="stack" style={{ gap: 6, margin: "18px 0 0", padding: 0, border: 0, minWidth: 0 }} data-testid="ai-practice-q">
            <legend className="st-prompt">
              {i + 1}. {q.prompt}
              {q.level && L.qLevels[q.level] && (
                <span className="chip st-level" style={{ marginLeft: 8 }}>{L.qLevels[q.level]}</span>
              )}
            </legend>
            {q.choices.map((c, j) => (
              <label key={`${j}-${c}`} className={`btn st-choice${mine === j ? " on" : ""}`}>
                <input type="radio" name={`ai-${nodeId}-${i}`} checked={mine === j} disabled={done || busy} onChange={() => setPicked((p) => ({ ...p, [i]: j }))} />
                <span className="mono faint">{"ABCDEFGH"[j] ?? String(j + 1)}</span> {c}
              </label>
            ))}
            {done && (
              <div className="hint" role="status">
                <b>{mine === q.correct_index ? L.aiRight : L.aiWrong(q.choices[q.correct_index] ?? "")}</b>{" "}
                {wrongChoiceReason && (
                  <div style={{ marginTop: 4 }} data-testid="wrong-choice-explanation">
                    <span className="faint">{L.whyChoiceWrong}</span> {wrongChoiceReason}
                  </div>
                )}
                {q.explanation}
                <div style={{ marginTop: 6 }}>
                  <button
                    type="button"
                    className="chip cite"
                    disabled={!q.source_id}
                    onClick={() => q.source_id && onOpenSource({ sourceId: q.source_id, page: q.source_page, label: citeLabel({ title: q.source_ref, page: q.source_page }), quote: q.quote })}
                  >
                    {citeLabel({ title: q.source_ref, page: q.source_page })}
                  </button>
                </div>
              </div>
            )}
          </fieldset>
        );
      })}
    </Card>
  );
}

/** Stage check: questions copied from cited sources, graded on the server (≥ threshold passes). */
function StageCheck({
  nodeId,
  onDone,
  onExit,
  onOpenSource,
  onShowSources,
}: {
  nodeId: string;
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
              ? L.passedSub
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
                    <span className="faint">{L.answerWas}</span> {shownAnswer}
                  </div>
                )}
                {shownExpected && !q.correct && (
                  <div className="st-answer">
                    <span className="faint">{L.accepted}</span> {shownExpected}
                  </div>
                )}
                {wrongChoiceReason && (
                  <div className="st-answer" data-testid="wrong-choice-explanation">
                    <span className="faint">{L.whyChoiceWrong}</span> {wrongChoiceReason}
                  </div>
                )}
                <div style={{ marginTop: 4 }}>{q.explanation}</div>
                {q.quote && <p className="excerpt">“{q.quote}”</p>}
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
              <Button variant="primary" onClick={onExit}>
                {L.backToPractice}
              </Button>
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
        {before}
        <input type="text" className="st-blank" aria-label={L.blankLabel} value={text} maxLength={120} autoComplete="off" spellCheck={false} onChange={(e) => onChange(e.target.value)} />
        {after}
      </div>
    );
  }
  if (kind === "short_answer")
    return (
      <>
        <div className="q">{q.prompt}</div>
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
      <div className="q">{q.prompt}</div>
      <div className={tf ? "st-tf" : "stack"} style={tf ? undefined : { gap: 8 }}>
        {q.choices.map((c, j) => (
          <label key={j} className={`btn st-choice${value === j ? " on" : ""}`}>
            <input type="radio" name={q.id} checked={value === j} onChange={() => onChange(j)} />
            {!tf && <span className="mono faint">{"ABCDEFGH"[j]}</span>} {tf ? L.tf(c) : c}
          </label>
        ))}
      </div>
    </>
  );
}

/** An outside page, recorded as studied when it is opened. */
function OpenLink({ nodeId, url, name }: { nodeId: string; url: string; name: string }) {
  const L = useLabels();
  return (
    <a className="btn sm ghost" href={url} target="_blank" rel="noreferrer" onClick={() => recordOpen(nodeId)} onAuxClick={() => recordOpen(nodeId)}>
      {L.open(name)}
    </a>
  );
}

/** A stage without exercises still offers something to study: its best sources (#558). */
function ReadingInstead({ nodeId, sources, onOpenSource, onShowSources }: { nodeId: string; sources: SourceItem[]; onOpenSource: (s: SourceRef) => void; onShowSources: () => void }) {
  const L = useLabels();
  return (
    <section aria-label={L.readInstead}>
      <div className="row between">
        <div className="kicker">{L.readInstead}</div>
        <Button sm variant="ghost" onClick={onShowSources}>
          {L.openSources}
        </Button>
      </div>
      {sources.map((s) => (
        <div className="pr-row" key={s.key}>
          <span style={{ flex: 1 }}>
            {s.title}
            {s.domain && <span className="faint"> · {s.domain}</span>}
          </span>
          {isHttp(s.url) ? (
            <OpenLink nodeId={nodeId} url={s.url} name={s.domain || "source"} />
          ) : (
            s.sourceId && (
              <Button sm variant="ghost" onClick={() => onOpenSource({ sourceId: s.sourceId, page: s.pages[0] ?? null, label: citeLabel({ title: s.title, page: s.pages[0] }) })}>
                {s.pages[0] ? L.openPage(s.pages[0]) : s.title}
              </Button>
            )
          )}
        </div>
      ))}
    </section>
  );
}

/** Practice tab: cited exercises with hints, then the stage check. */
export function Practice({
  nodeId,
  locked,
  onResult,
  onOpenSource,
  onCount,
  onShowSources,
  onMaterialsChanged,
  materialsVersion = 0,
  startCheck,
  sources,
  files,
}: {
  nodeId: string;
  /** The stage's sources, best first, as its Sources tab lists them. */
  sources: SourceItem[];
  /** The learner's files on this stage; the stage page loads them and reports a failure. */
  files: MaterialFile[];
  onShowSources: () => void;
  onMaterialsChanged?: () => void;
  materialsVersion?: number;
  locked: boolean;
  /** Bumped by the stage header's "Test me": opens the stage check straight away. */
  startCheck?: number;
  onResult: (r: AssessmentResult) => void;
  onOpenSource: (s: SourceRef) => void;
  onCount?: (n: number) => void;
}) {
  const L = useLabels();
  const toast = useToast();
  const [checking, setChecking] = useState(() => Boolean(startCheck) && !locked);
  const [extraExercises, setExtraExercises] = useState<ExerciseItem[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  const [decidingFile, setDecidingFile] = useState<string | null>(null);
  const [reviewTick, setReviewTick] = useState(0);
  useEffect(() => {
    if (startCheck && !locked) setChecking(true);
  }, [startCheck, locked]);
  // Bumped with each fresh list, so a late "load more" reply for the old one is dropped.
  const listRun = useRef(0);
  useEffect(() => {
    listRun.current++;
    setExtraExercises([]);
  }, [nodeId, materialsVersion, reviewTick]);
  const ex = useAsync(() => fetchNodeExercises(nodeId, 50), [nodeId, materialsVersion, reviewTick]);
  useEffect(() => {
    if (ex.data && !ex.loading && !ex.error) onCount?.(ex.data.total ?? ex.data.exercises.length);
  }, [ex.data, ex.loading, ex.error, onCount]);
  const review = useAsync(() => fetchExerciseReview(nodeId), [nodeId, materialsVersion, reviewTick]);
  const pointers = useAsync(() => fetchExercisePointers(nodeId), [nodeId]);
  // Past "Test me" checks (#524 R3); read again after each check ends.
  const history = useAsync(checking ? null : () => fetchAssessmentHistory(nodeId), [nodeId, checking]);
  const { vi } = useApp();

  if (checking) return <StageCheck nodeId={nodeId} onDone={onResult} onExit={() => setChecking(false)} onOpenSource={onOpenSource} onShowSources={onShowSources} />;

  const baseItems = ex.data?.exercises ?? [];
  const seenIds = new Set(baseItems.map((it) => it.id));
  const items = [...baseItems, ...extraExercises.filter((it) => !seenIds.has(it.id))];
  const totalExercises = ex.data?.total ?? items.length;
  const hasMore = items.length < totalExercises;
  const suggestedWithExercises = files.filter(
    (f) => f.status === "suggested" && (f.exercise_count ?? 0) > 0,
  );
  const removedQuotes = (review.data ?? []).filter((it) => it.removed);
  const reading = sources.filter((s) => s.group !== "other").slice(0, 3);

  const loadMore = async () => {
    if (loadingMore || !hasMore) return;
    const run = listRun.current;
    setLoadingMore(true);
    try {
      const next = await fetchNodeExercises(nodeId, 50, items.length);
      if (run === listRun.current) setExtraExercises((prev) => [...prev, ...next.exercises]);
    } catch (e) {
      toast(errorMessage(e, L.retry));
    } finally {
      setLoadingMore(false);
    }
  };

  const decideSuggested = async (file: MaterialFile, attached: boolean) => {
    setDecidingFile(file.file_name);
    try {
      await decideMaterial(nodeId, file, attached);
      setReviewTick((n) => n + 1);
      onMaterialsChanged?.();
    } catch (e) {
      toast(errorMessage(e, L.updateFileFailed));
    } finally {
      setDecidingFile(null);
    }
  };

  const setRemoved = async (exerciseId: string, removed: boolean) => {
    try {
      await reviewExercise(nodeId, exerciseId, removed);
      toast(removed ? L.quoteRemovedToast : L.quoteRestoredToast);
      setReviewTick((n) => n + 1);
    } catch (e) {
      toast(errorMessage(e, L.quoteUpdateFailed));
    }
  };

  return (
    <div className="stack">
      {suggestedWithExercises.map((f) => (
        <div key={f.file_name} data-testid="suggested-exercises-banner">
          <Alert
            action={
              <div className="row" style={{ gap: 6 }}>
                <Button
                  sm
                  variant="primary"
                  disabled={decidingFile === f.file_name}
                  onClick={() => void decideSuggested(f, true)}
                >
                  {L.attach}
                </Button>
                <Button
                  sm
                  variant="ghost"
                  disabled={decidingFile === f.file_name}
                  onClick={() => void decideSuggested(f, false)}
                >
                  {L.skip}
                </Button>
              </div>
            }
          >
            {L.suggestedExercises(f.exercise_count ?? 0, f.file_name)}
          </Alert>
        </div>
      ))}
      <Card>
        {ex.loading && !ex.data ? (
          <div className="stack" aria-busy="true">
            <Skeleton height={36} />
            <Skeleton height={36} />
          </div>
        ) : ex.error ? (
          <Alert tone="red" action={<Button sm onClick={ex.reload}>{L.retry}</Button>}>
            {ex.error}
          </Alert>
        ) : items.length ? (
          <div className="stack" style={{ gap: 0 }}>
            {items.map((it, i) => (
              <ExerciseRow
                key={it.id}
                n={i + 1}
                item={it}
                nodeId={nodeId}
                onOpenSource={onOpenSource}
                onRemoveQuote={(target) => void setRemoved(target.id, true)}
              />
            ))}
            {hasMore && (
              <div className="row" style={{ marginTop: 10 }}>
                <Button sm disabled={loadingMore} data-testid="load-more-exercises" onClick={() => void loadMore()}>
                  {L.loadMoreExercises(items.length, totalExercises)}
                </Button>
              </div>
            )}
          </div>
        ) : (
          <>
            <Empty title={L.noExercises}>{L.noExercisesSub}</Empty>
            {reading.length > 0 && <ReadingInstead nodeId={nodeId} sources={reading} onOpenSource={onOpenSource} onShowSources={onShowSources} />}
          </>
        )}
        {review.error && (
          <Alert tone="red" action={<Button sm onClick={review.reload}>{L.retry}</Button>}>
            {review.error}
          </Alert>
        )}
        {!review.error && removedQuotes.length > 0 && (
          <details style={{ marginTop: 12 }} data-testid="removed-quotes">
            <summary className="faint" style={{ cursor: "pointer", fontSize: 12.5 }}>
              {L.removedQuotesHeading(removedQuotes.length)}
            </summary>
            <div className="stack" style={{ gap: 6, marginTop: 8 }}>
              {removedQuotes.map((rq) => (
                <div className="pr-row" key={rq.id}>
                  <span style={{ flex: 1 }}>
                    <strong>{rq.location}</strong> {rq.prompt}
                    <span className="faint"> · {citeLabel(rq.citation)}</span>
                  </span>
                  <Button sm variant="ghost" onClick={() => void setRemoved(rq.id, false)}>
                    {L.restoreQuote}
                  </Button>
                </div>
              ))}
            </div>
          </details>
        )}
        <div className="row between" style={{ marginTop: 14 }}>
          <span className="faint" style={{ fontSize: 12.5 }}>{L.practiceLine}</span>
          <Button
            variant="primary"
            disabled={locked}
            onClick={() => {
              if (locked) return toast(L.locked);
              setChecking(true);
            }}
          >
            {L.startPractice}
          </Button>
        </div>
      </Card>
      {!locked && <AiPractice nodeId={nodeId} onOpenSource={onOpenSource} />}
      {history.error && (
        <Alert tone="red" action={<Button sm onClick={history.reload}>{L.retry}</Button>}>
          {history.error}
        </Alert>
      )}
      {!history.error && (history.data ?? []).length > 0 && (
        <Card>
          <div className="kicker">{L.pastChecks}</div>
          {history.data!.map((a) => (
            <div className="pr-row" key={a.attempt_id}>
              <span style={{ flex: 1 }}>
                {a.submitted_at ? new Date(a.submitted_at).toLocaleString(vi ? "vi-VN" : "en-GB", { dateStyle: "medium", timeStyle: "short" }) : "—"}
              </span>
              <span className="mono">{a.score_pct != null ? `${Math.round(a.score_pct)}%` : "—"}</span>
              <Chip tone={a.passed ? "teal" : "amber"}>{a.passed ? L.checkPassedTag : L.checkNotPassedTag}</Chip>
            </div>
          ))}
        </Card>
      )}
      {pointers.error && (
        <Alert tone="red" action={<Button sm onClick={pointers.reload}>{L.retry}</Button>}>
          {pointers.error}
        </Alert>
      )}
      {!pointers.error && (pointers.data ?? []).length > 0 && (
        <Card>
          <div className="kicker">{L.pointers}</div>
          {(pointers.data ?? []).map((p) => (
            <div className="pr-row" key={p.id}>
              <span style={{ flex: 1 }}>
                {p.exercises} · {p.section}
                <span className="faint"> · {p.provider}</span>
              </span>
              {isHttp(p.url) && <OpenLink nodeId={nodeId} url={p.url} name={p.provider} />}
            </div>
          ))}
        </Card>
      )}
    </div>
  );
}
