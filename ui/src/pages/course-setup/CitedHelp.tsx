import { useState } from "react";
import { call, errorMessage } from "../../api/backend";
import type { ReviewExercise } from "../../api/exercises";

export function CitedHelp({
  nodeId,
  item,
}: {
  nodeId: string;
  item: ReviewExercise;
}) {
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const base = "/roadmap-nodes/" + encodeURIComponent(nodeId);
  async function load(hint: boolean) {
    setBusy(true);
    setAnswer("");
    setError("");
    try {
      if (hint) {
        const data = await call<{
          content: string;
          citation: ReviewExercise["citation"];
        }>(base + "/exercises/" + encodeURIComponent(item.id) + "/hints", {
          method: "POST",
          body: JSON.stringify({ level: 1 }),
        });
        setAnswer(
          data.content +
            " · " +
            data.citation.title +
            (data.citation.page ? ", p. " + data.citation.page : ""),
        );
      } else {
        const data = await call<{
          answer: string;
          citations: { file_name: string; page: number }[];
        }>(base + "/ask", {
          method: "POST",
          body: JSON.stringify({ question: item.prompt }),
        });
        setAnswer(
          [
            data.answer,
            ...data.citations.map((c) => c.file_name + ", p. " + c.page),
          ].join(" · "),
        );
      }
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div>
      <button type="button" disabled={busy} onClick={() => void load(false)}>
        Find answer in material
      </button>
      <button type="button" disabled={busy} onClick={() => void load(true)}>
        Show hint
      </button>
      {answer && <p role="status">{answer}</p>}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
