import { useCallback, useEffect, useState, type ReactNode } from "react";
import { call, errorMessage } from "../../../api/backend";
import { useApp } from "../../data/AppData";
import { navigate } from "../../router";
import { Alert, Button, Modal, Skeleton } from "../../ui/kit";
import { courseOfNode, recordLibraryOpen, safeUrl } from "./api";

/** English by default, friendly Vietnamese for K-12 learners. */
export function useL() {
  const { k12 } = useApp();
  return useCallback((en: string, vi: string) => (k12 ? vi : en), [k12]);
}

/** Open a stage; when the course is unknown (as with /today items) look it up first. */
export function useOpenStage() {
  const { courses, setCourseId } = useApp();
  return useCallback(
    async (nodeId: string, courseId?: string | null) => {
      const course = courseId ?? (await courseOfNode(nodeId, (courses ?? []).map((c) => c.id)));
      if (!course) throw new Error("Could not locate this stage in your roadmaps.");
      setCourseId(course);
      navigate("stage", nodeId);
    },
    [courses, setCourseId],
  );
}

/** A resource title: a link for http(s) URLs (recording the open when tracked), plain text otherwise. */
export function ResourceLink({ item, track, children }: { item: { id: string; title: string; url?: string | null }; track: boolean; children?: ReactNode }) {
  const url = safeUrl(item.url);
  if (!url) return <>{children ?? item.title}</>;
  const record = () => {
    if (track) recordLibraryOpen(item.id);
  };
  return (
    <a
      href={url}
      target="_blank"
      rel="noreferrer"
      onClick={record}
      onAuxClick={(e) => {
        if (e.button === 1) record();
      }}
    >
      {children ?? item.title}
    </a>
  );
}

type SourcePage = { id: string; file_name: string; kind?: string; page: number; text: string };

/**
 * Read an uploaded file page by page. The unified Library groups uploads by file name and its
 * representative id need not be the first page, so every page of that file (same kind) is
 * loaded in page order; `onRead` gets the id of each page actually shown.
 */
export function SourceReader({
  courseId,
  sourceId,
  page,
  onRead,
  onClose,
}: {
  courseId: string;
  sourceId: string;
  page?: number;
  onRead?: (pageId: string) => void;
  onClose: () => void;
}) {
  const L = useL();
  const [pages, setPages] = useState<SourcePage[]>([]);
  const [index, setIndex] = useState(0);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setPages([]);
    setIndex(0);
    setError("");
    call<SourcePage[]>(`/courses/${encodeURIComponent(courseId)}/sources`)
      .then((rows) => {
        if (!active) return;
        const source = rows.find((r) => r.id === sourceId);
        const found =
          source &&
          rows.filter((r) => r.file_name === source.file_name && r.kind === source.kind && (page == null || r.page === page)).sort((a, b) => a.page - b.page);
        if (found?.length) {
          setPages(found);
          onRead?.(found[0].id);
        } else setError(L("This source page could not be found.", "Không tìm thấy trang tài liệu này."));
      })
      .catch((e) => active && setError(errorMessage(e, "Could not load source page.")));
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [courseId, sourceId, page, retry]);
  const go = (next: number) => {
    if (!pages[next]) return;
    setIndex(next);
    onRead?.(pages[next].id);
  };
  const current = pages[index];
  const title = current ? `${current.file_name} · p. ${current.page}` : page == null ? L("Study material", "Tài liệu học") : `${L("Source page", "Trang tài liệu")} · p. ${page}`;
  return (
    <Modal title={title} onClose={onClose} wide>
      <div className="row between" style={{ marginBottom: 12 }}>
        <h3>{title}</h3>
        <Button sm variant="ghost" onClick={onClose}>
          {L("Close", "Đóng")}
        </Button>
      </div>
      {pages.length > 1 && (
        <div className="row" style={{ marginBottom: 12 }}>
          <Button sm disabled={index === 0} onClick={() => go(index - 1)}>
            {L("Previous page", "Trang trước")}
          </Button>
          <span className="faint mono" aria-live="polite" style={{ fontSize: 12 }}>
            {index + 1} / {pages.length}
          </span>
          <Button sm disabled={index + 1 === pages.length} onClick={() => go(index + 1)}>
            {L("Next page", "Trang sau")}
          </Button>
        </div>
      )}
      {error ? (
        <Alert
          tone="red"
          action={
            <Button sm onClick={() => setRetry((n) => n + 1)}>
              {L("Retry source page", "Thử lại")}
            </Button>
          }
        >
          {error}
        </Alert>
      ) : current ? (
        <div className="pl-reader">{current.text || L("No extracted text is available for this page yet.", "Trang này chưa có nội dung trích xuất.")}</div>
      ) : (
        <div role="status" aria-label={L("Loading source page…", "Đang tải trang…")}>
          <Skeleton height={180} />
        </div>
      )}
    </Modal>
  );
}

/** The current time, refreshed every `ms` (the calendar's now-line and today). Cleared on unmount. */
export function useNow(ms = 60_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(t);
  }, [ms]);
  return now;
}
