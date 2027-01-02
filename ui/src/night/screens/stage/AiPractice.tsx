import { useState } from "react";
import { BackendError } from "../../../api/backend";
import { Alert, Button, Card, Skeleton } from "../../ui/kit";
import { generatePractice, type PracticeQuestion } from "./api";
import { Deck, type CardView } from "./Deck";
import { AnswerForm, Choices } from "./Exercises";
import { citeLabel, noQuestionsReason, useLabels, type StageLabels } from "./labels";
import { MathText } from "./StageCheck";
import type { SourceRef } from "./SourcePage";

type AiCard = PracticeQuestion & { id: string };

/** A question as a flashcard; `given` is the option picked, -1 for "I don't know". */
function aiCard(q: AiCard, L: StageLabels, onOpenSource: (s: SourceRef) => void): CardView<number> {
  const label = citeLabel({ title: q.source_ref, page: q.source_page });
  const right = q.choices[q.correct_index] ?? "";
  return {
    head: q.level && L.qLevels[q.level] ? <span className="chip st-level">{L.qLevels[q.level]}</span> : null,
    prompt: <MathText text={q.prompt} />,
    ask: (answer, busy) => (
      <AnswerForm item={{ id: q.id, type: "mcq", choices: q.choices }} busy={busy} onSubmit={(_, choice) => answer(async () => choice)}>
        <Button sm disabled={busy} onClick={() => answer(async () => -1)}>
          {L.dontKnow}
        </Button>
      </AnswerForm>
    ),
    recall: <Choices choices={q.choices} />,
    back: (given, returned) => {
      const wrong = !returned && given >= 0 && given !== q.correct_index;
      const whyWrong = wrong && q.choice_explanations?.[given];
      return (
        <>
          <b>
            <MathText text={wrong ? L.aiWrong(right) : !returned && given >= 0 ? L.aiRight : L.aiAnswer(right)} />
          </b>{" "}
          {whyWrong && (
            <div style={{ marginTop: 4 }} data-testid="wrong-choice-explanation">
              <span className="faint">{L.whyChoiceWrong}</span> <MathText text={whyWrong} />
            </div>
          )}
          <MathText text={q.explanation} />
          <div style={{ marginTop: 6 }}>
            <button
              type="button"
              className="chip cite"
              disabled={!q.source_id}
              onClick={() => q.source_id && onOpenSource({ sourceId: q.source_id, page: q.source_page, label, quote: q.quote })}
            >
              {label}
            </button>
          </div>
        </>
      );
    },
  };
}

/** Ungraded questions the model writes on request, cited like the stage check (#600). */
export function AiPractice({ nodeId, onOpenSource }: { nodeId: string; onOpenSource: (s: SourceRef) => void }) {
  const L = useLabels();
  // The cards live in this component only: AI practice is never stored or scheduled.
  const [set, setSet] = useState<{ n: number; cards: AiCard[] } | null>(null);
  const [checkTier, setCheckTier] = useState<"full" | "basic" | null>(null);
  const [fallbackReason, setFallbackReason] = useState<string | null>(null);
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
      setSet((old) => {
        const n = (old?.n ?? 0) + 1;
        return { n, cards: questions.map((q, i) => ({ ...q, id: `${n}-${i}` })) };
      });
      setCheckTier(check_tier ?? (provider === "offline" ? "basic" : "full"));
      setFallbackReason(fallback_reason ?? null);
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
  const count = set?.cards.length ?? 0;
  return (
    <Card>
      <div className="row between">
        <h3>{L.aiPractice}</h3>
        <Button sm variant={count ? "ghost" : "primary"} disabled={busy} onClick={() => void make()}>
          {busy ? L.aiPracticeBusy : count ? L.aiPracticeMore : L.aiPracticeMake}
        </Button>
      </div>
      <p className="faint" style={{ fontSize: 12.5, margin: "6px 0 0" }}>{L.aiPracticeSub}</p>
      {checkTier === "basic" && count > 0 && (
        <div style={{ marginTop: 10 }} data-testid="practice-basic-check-notice">
          <Alert>
            <b>{L.basicCheckTitle}</b> {L.basicCheckSub}
          </Alert>
        </div>
      )}
      {error && <Alert tone="red">{error}</Alert>}
      {busy && !set && <Skeleton height={120} />}
      {set && !count && (
        <p className="muted" role="status" data-testid="ai-practice-empty">
          {noQuestionsReason(fallbackReason, L)}
        </p>
      )}
      {set && count > 0 && (
        <div style={{ marginTop: 16 }} data-testid="ai-practice-deck">
          <Deck key={set.n} local cards={set.cards} view={(q) => aiCard(q, L, onOpenSource)} />
        </div>
      )}
    </Card>
  );
}
