import { useEffect, useRef, useState } from "react";
import { call, errorMessage } from "../../api/backend";
import type { ExerciseItem } from "../../api/exercises";

export function CitedHelp({
  nodeId,
  item,
}: {
  nodeId: string;
  item: ExerciseItem;
}) {
  const [level, setLevel] = useState(1);
  const [complete, setComplete] = useState(false);
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const requestRef = useRef(0);

  useEffect(() => {
    ++requestRef.current;
    setLevel(1);
    setComplete(false);
    setAnswer("");
    setError("");
    setBusy(false);
    return () => {
      ++requestRef.current;
    };
  }, [nodeId, item.id]);

  const base = "/roadmap-nodes/" + encodeURIComponent(nodeId);
  async function load(hint: boolean) {
    const reqId = ++requestRef.current;
    setBusy(true);
    setAnswer("");
    setError("");
    try {
      if (hint) {
        const data = await call<{
          content: string;
          refused: boolean;
          reason: string | null;
          citation: ExerciseItem["citation"];
        }>(base + "/exercises/" + encodeURIComponent(item.id) + "/hints", {
          method: "POST",
          body: JSON.stringify({ level }),
        });
        if (reqId !== requestRef.current) return;
        if (data.refused) {
          setAnswer(data.content);
          if (data.reason === "graded") setComplete(true);
          return;
        }
        if (level === 3) setComplete(true);
        else setLevel(level + 1);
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
        if (reqId !== requestRef.current) return;
        setAnswer(
          [
            data.answer,
            ...data.citations.map((c) => c.file_name + ", p. " + c.page),
          ].join(" · "),
        );
      }
    } catch (e) {
      if (reqId === requestRef.current) setError(errorMessage(e));
    } finally {
      if (reqId === requestRef.current) setBusy(false);
    }
  }
  return (
    <div>
      <button type="button" disabled={busy} onClick={() => void load(false)}>
        Find answer in material
      </button>
      <button
        type="button"
        disabled={busy || complete}
        onClick={() => void load(true)}
      >
        {level === 1 ? "Show hint" : "Show hint level " + level}
      </button>
      {answer && (
        <p role="status" aria-label="Exercise help">
          {answer}
        </p>
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
