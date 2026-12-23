import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useApp, useT } from "../../data/AppData";
import { courseOfNode } from "../../data/courseOfNode";
import { navigate } from "../../router";
import { SourcePage } from "../stage/SourcePage";
import { recordLibraryOpen, safeUrl } from "./api";

/** Pick English or Vietnamese copy for the learner's active UI language. */
export const useL = useT;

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

/**
 * Read an uploaded file page by page, from `page` (or the page `sourceId` names). The unified
 * Library groups uploads by file name, so the whole file is readable; `onRead` gets the id of
 * each page actually shown.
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
  return <SourcePage courseId={courseId} source={{ sourceId, page, label: L("Study material", "Tài liệu học") }} onRead={onRead} onClose={onClose} />;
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
