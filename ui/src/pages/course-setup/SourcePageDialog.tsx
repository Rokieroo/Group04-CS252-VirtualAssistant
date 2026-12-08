import { useEffect, useState } from "react";
import { call, errorMessage } from "../../api/backend";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";

type SourcePage = { id: string; file_name: string; kind?: string; page: number; text: string };
export function SourcePageDialog({
  courseId,
  sourceId,
  page,
  k12 = false,
  onRead,
  onClose,
}: {
  courseId: string;
  sourceId: string;
  page?: number;
  k12?: boolean;
  onRead?: (sourceId: string) => void;
  onClose: () => void;
}) {
  const [pages, setPages] = useState<SourcePage[]>([]);
  const [index, setIndex] = useState(0);
  const result = pages[index];
  function go(next: number) {
    if (!pages[next]) return;
    setIndex(next);
    onRead?.(pages[next].id);
  }
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setPages([]);
    setIndex(0);
    setError("");
    call<SourcePage[]>(`/courses/${encodeURIComponent(courseId)}/sources`)
      .then((rows) => {
        const source = rows.find((r) => r.id === sourceId);
        // Unified Library groups uploads by filename. Its representative ID
        // need not be the first page or the page associated with a stage.
        const found = source && rows
          .filter(r => r.file_name === source.file_name && r.kind === source.kind && (page == null || r.page === page))
          .sort((a, b) => a.page - b.page);
        if (active) {
          if (found?.length) {
            setPages(found);
            onRead?.(found[0].id);
          } else setError("This source page could not be found.");
        }
      })
      .catch((e) => {
        if (active)
          setError(
            errorMessage(e, "Could not load source page."),
          );
      });
    return () => {
      active = false;
    };
  }, [courseId, sourceId, page, retry, onRead]);
  return (
    <Modal
      title={
        result
          ? `${result.file_name} · p. ${result.page}`
          : page == null ? "Study material" : `Source page · p. ${page}`
      }
      onClose={onClose}
    >
      <div className="core-source-page">
        {pages.length > 1 && (
          <div className="source-page-controls">
            <Button disabled={index === 0} onClick={() => go(index - 1)}>
              {k12 ? "Trang trước" : "Previous page"}
            </Button>
            <span aria-live="polite">{index + 1} / {pages.length}</span>
            <Button disabled={index + 1 === pages.length} onClick={() => go(index + 1)}>
              {k12 ? "Trang sau" : "Next page"}
            </Button>
          </div>
        )}
        {error ? (
          <div>
            <p role="alert">{error}</p>
            <Button onClick={() => setRetry((n) => n + 1)}>
              Retry source page
            </Button>
          </div>
        ) : result ? (
          <p style={{ whiteSpace: "pre-wrap" }}>
            {result.text || "No extracted text is available for this page yet."}
          </p>
        ) : (
          <p role="status">Loading source page…</p>
        )}
      </div>
    </Modal>
  );
}
