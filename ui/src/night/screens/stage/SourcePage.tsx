import { useMemo, useState } from "react";
import { useAsync } from "../../data/useAsync";
import { Alert, Button, Cite, IconButton, Modal, Skeleton } from "../../ui/kit";
import { fetchCourseSources, type CourseSource } from "./api";
import { useLabels } from "./labels";

export interface SourceRef {
  /** Page id of the learner's file (course source); absent for a catalog quote. */
  sourceId?: string | null;
  page?: number | null;
  /** What the citation says, e.g. "Week 4 slides · p.12". */
  label: string;
  quote?: string;
}

/** Highlight `quote` inside `text` when it is there word for word. */
function Marked({ text, quote }: { text: string; quote?: string }) {
  const at = quote ? text.indexOf(quote) : -1;
  if (!quote || at < 0) return <>{text}</>;
  return (
    <>
      {text.slice(0, at)}
      <mark className="st-mark">{quote}</mark>
      {text.slice(at + quote.length)}
    </>
  );
}

export type SourceFilePage = { id: string; file_name: string; kind?: string; page: number; text?: string };

/** Filter and order all pages belonging to the same uploaded file/kind as `sourceId`. */
export function filePagesForSource(rows: SourceFilePage[], sourceId: string, page?: number | null): SourceFilePage[] {
  const hit = rows.find((r) => r.id === sourceId);
  if (!hit) return [];
  return rows
    .filter((r) => r.file_name === hit.file_name && r.kind === hit.kind && (page == null || r.page === page))
    .sort((a, b) => a.page - b.page);
}

/**
 * The cited page itself: the learner's file page from GET /courses/{id}/sources (like the classic
 * SourcePageDialog), or the quote and reference of a catalog source that has no stored page.
 */
export function SourcePage({ courseId, source, onClose, onRead }: { courseId?: string; source: SourceRef; onClose: () => void; onRead?: () => void }) {
  const L = useLabels();
  const wantsFile = Boolean(source.sourceId && courseId);
  const { data, error, loading, reload } = useAsync<CourseSource[]>(
    wantsFile
      ? () =>
          fetchCourseSources(courseId!).then((rows) => {
            onRead?.();
            return rows;
          })
      : null,
    [courseId, source.sourceId],
  );
  const pages = useMemo(
    () => (data && source.sourceId ? filePagesForSource(data, source.sourceId) : []),
    [data, source.sourceId],
  );
  const startAt = Math.max(
    0,
    pages.findIndex((p) => (source.page != null ? p.page === source.page : p.id === source.sourceId)),
  );
  const [offset, setOffset] = useState(0);
  const index = Math.min(pages.length - 1, Math.max(0, startAt + offset));
  const current = pages[index];

  return (
    <Modal title={current ? `${current.file_name} · p.${current.page}` : source.label} onClose={onClose} wide>
      <div className="row between">
        <Cite>{current ? `${current.file_name} · p.${current.page}` : source.label}</Cite>
        <IconButton label={L.close} onClick={onClose}>
          ✕
        </IconButton>
      </div>
      {wantsFile && loading && <Skeleton height={160} />}
      {wantsFile && error && (
        <Alert tone="red" action={<Button sm onClick={reload}>{L.retry}</Button>}>
          {error}
        </Alert>
      )}
      {wantsFile && !loading && !error && !current && (
        <>
          <Alert>{L.sourceMissing}</Alert>
          {source.quote && <p className="excerpt">“{source.quote}”</p>}
        </>
      )}
      {current && (
        <div className="st-page" tabIndex={0} aria-label={`${current.file_name}, page ${current.page}`}>
          <Marked text={current.text || ""} quote={source.quote} />
        </div>
      )}
      {!wantsFile && (source.quote ? <p className="excerpt">“{source.quote}”</p> : <p className="muted">{source.label}</p>)}
      {pages.length > 1 && (
        <div className="row between" style={{ marginTop: 12 }}>
          <Button sm disabled={index === 0} onClick={() => setOffset(offset - 1)}>
            ‹ {L.back}
          </Button>
          <span className="faint mono" aria-live="polite">
            {index + 1} / {pages.length}
          </span>
          <Button sm disabled={index === pages.length - 1} onClick={() => setOffset(offset + 1)}>
            {L.next} ›
          </Button>
        </div>
      )}
    </Modal>
  );
}
