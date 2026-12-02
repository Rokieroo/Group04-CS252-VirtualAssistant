import { useEffect, useRef, useState, type FormEvent } from "react";
import { call, errorMessage } from "../../api/backend";
import type { RankedSource } from "../../api/materials";
import { Modal } from "../../components/Modal";

type Answer = {
  answer: string;
  found: boolean;
  citations: {
    source_id: string;
    file_name: string | null;
    page: number | null;
    quote: string;
  }[];
  sources: RankedSource[];
};

export function NodeQuestionDialog({
  node,
  onOpenPage,
  onClose,
}: {
  node: { id: string; title: string };
  onOpenPage?: (sourceId: string, page: number) => void;
  onClose: () => void;
}) {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<Answer | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const mountedRef = useRef(true);
  const requestRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      ++requestRef.current;
    };
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !question.trim()) return;
    const reqId = ++requestRef.current;
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const answer = await call<Answer>(
        "/roadmap-nodes/" + encodeURIComponent(node.id) + "/ask",
        {
          method: "POST",
          body: JSON.stringify({ question: question.trim() }),
        },
      );
      if (mountedRef.current && reqId === requestRef.current) setResult(answer);
    } catch (err) {
      if (mountedRef.current && reqId === requestRef.current)
        setError(errorMessage(err));
    } finally {
      if (mountedRef.current && reqId === requestRef.current) setBusy(false);
    }
  }
  return (
    <Modal title={"Ask about " + node.title} onClose={onClose}>
      <form onSubmit={submit}>
        <label>
          Your question
          <textarea
            maxLength={1000}
            value={question}
            disabled={busy}
            onChange={(event) => setQuestion(event.target.value)}
          />
        </label>
        <button type="submit" disabled={busy || !question.trim()}>
          Ask question
        </button>
      </form>
      {busy && <p role="status">Looking for evidence…</p>}
      {error && <p role="alert">{error}</p>}
      {result && (
        <>
          <p role="status">{result.answer}</p>
          {result.citations.map((citation, index) => (
            <blockquote key={index}>
              {citation.quote}{" "}
              {onOpenPage && citation.page !== null ? (
                <button
                  type="button"
                  onClick={() => onOpenPage(citation.source_id, citation.page!)}
                >
                  {citation.file_name || "Source"} · p. {citation.page}
                </button>
              ) : (
                <span>
                  {citation.file_name || "Source"}
                  {citation.page !== null ? ` · p. ${citation.page}` : ""}
                </span>
              )}
            </blockquote>
          ))}
          {!result.found && result.sources.length > 0 && (
            <section aria-label="Suggested reading">
              <h3>Suggested reading</h3>
              <ul>
                {result.sources.map((source) => (
                  <li key={source.id}>
                    {source.url && /^https?:\/\//i.test(source.url) ? (
                      <a href={source.url} target="_blank" rel="noreferrer">
                        {source.title}
                      </a>
                    ) : (
                      source.title
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </Modal>
  );
}
