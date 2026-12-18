import { useState, type FormEvent } from "react";
import { call, errorMessage } from "../../api/backend";
import type { RankedSource } from "../../api/materials";
import { safeUrl } from "../../api/personalLibrary";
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

  // The caller keys this per node and the form is locked while busy, so a late
  // reply can only reach an unmounted instance, where React drops it.
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !question.trim()) return;
    setBusy(true);
    setError("");
    setResult(null);
    try {
      setResult(
        await call<Answer>(
          "/roadmap-nodes/" + encodeURIComponent(node.id) + "/ask",
          {
            method: "POST",
            body: JSON.stringify({ question: question.trim() }),
          },
        ),
      );
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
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
                {result.sources.map((source) => {
                  const link = safeUrl(source.url);
                  return (
                  <li key={source.id}>
                    {link ? (
                      <a href={link} target="_blank" rel="noreferrer">
                        {source.title}
                      </a>
                    ) : (
                      source.title
                    )}
                  </li>
                  );
                })}
              </ul>
            </section>
          )}
        </>
      )}
    </Modal>
  );
}
