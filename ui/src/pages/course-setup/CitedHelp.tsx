import { notifyStudyChange } from "../../features/mina/events";
import { useState, type FormEvent } from "react";
import { call, errorMessage } from "../../api/backend";
import type { ExerciseItem } from "../../api/exercises";

// Callers key this per exercise, so a reply for an exercise the learner left
// lands on an unmounted instance and is dropped.
export function CitedHelp({
  nodeId,
  item,
}: {
  nodeId: string;
  item: ExerciseItem;
}) {
  const [level, setLevel] = useState(1);
  const [complete, setComplete] = useState(false);
  const [response, setResponse] = useState("");
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const node = "/roadmap-nodes/" + encodeURIComponent(nodeId);
  const exercise = node + "/exercises/" + encodeURIComponent(item.id);

  async function run(request: () => Promise<string>) {
    setBusy(true);
    setAnswer("");
    setError("");
    try {
      setAnswer(await request());
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const hint = async () => {
    const data = await call<{
      content: string;
      refused: boolean;
      reason: string | null;
      citation: ExerciseItem["citation"];
    }>(exercise + "/hints", { method: "POST", body: JSON.stringify({ level }) });
    if (data.refused) {
      if (data.reason === "graded") setComplete(true);
      return data.content;
    }
    if (level === 3) setComplete(true);
    else setLevel(level + 1);
    return (
      data.content +
      " · " +
      data.citation.title +
      (data.citation.page ? ", p. " + data.citation.page : "")
    );
  };

  const find = async () => {
    const data = await call<{
      answer: string;
      citations: { file_name: string | null; page: number | null }[];
    }>(node + "/ask", {
      method: "POST",
      body: JSON.stringify({ question: item.prompt }),
    });
    return [
      data.answer,
      ...data.citations.map(
        (c) => (c.file_name || "Source") + (c.page ? ", p. " + c.page : ""),
      ),
    ].join(" · ");
  };

  // Level 3 (the source's solution) unlocks only after an attempt (#163). Show
  // the verdict only: a milestone checkpoint must not reveal its key here.
  const attempt = async () => {
    const data = await call<{ correct: boolean | null }>(exercise + "/attempts", {
      method: "POST",
      body: JSON.stringify({ response: response.trim() }),
    });
    notifyStudyChange();
    setResponse("");
    return data.correct === null
      ? "Answer saved. This exercise has no automatic key."
      : data.correct
        ? "Correct."
        : "Not correct yet.";
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!busy && response.trim()) void run(attempt);
  };

  return (
    <div>
      {item.prompt && (
        <button type="button" disabled={busy} onClick={() => void run(find)}>
          Find answer in material
        </button>
      )}
      <button
        type="button"
        disabled={busy || complete}
        onClick={() => void run(hint)}
      >
        {level === 1 ? "Show hint" : "Show hint level " + level}
      </button>
      <form onSubmit={submit}>
        <label>
          Your answer
          <input
            maxLength={4000}
            value={response}
            disabled={busy}
            onChange={(event) => setResponse(event.target.value)}
          />
        </label>
        <button type="submit" disabled={busy || !response.trim()}>
          Submit answer
        </button>
      </form>
      {answer && (
        <p role="status" aria-label="Exercise help">
          {answer}
        </p>
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
