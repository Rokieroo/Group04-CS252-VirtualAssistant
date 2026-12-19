import { call } from "./backend";
export type SourceState = "none" | "pinned" | "hidden";
export type LibraryItem = {
  url?: string | null;
  page?: number | null;
  node_id: string;
  node_title: string;
  course_id: string;
  course_title: string;
  roadmap_id: string;
  source_key: string;
  title: string;
  state: SourceState;
  note: string;
};
export const safeUrl = (url?: string | null) =>
  url && /^https?:\/\//i.test(url) ? url : null;
/** The site an http(s) link points to, without "www." ("" for anything else). */
export function domainOf(url?: string | null): string {
  const u = safeUrl(url);
  if (!u) return "";
  try {
    return new URL(u).hostname.replace(/^www\./, "");
  } catch {
    return "";
  }
}
/** Stable identity for a saved source on a specific roadmap stage. */
export const savedKey = (i: Pick<LibraryItem, "node_id" | "source_key">) =>
  JSON.stringify([i.node_id, i.source_key]);
/** Which type filter a saved source belongs to: a web link, or a page of the learner's upload. */
export const savedKind = (i: Pick<LibraryItem, "url" | "page">) =>
  safeUrl(i.url) ? "external" : i.page != null ? "user_material" : "other";
/** Apply an edit to a saved-source list, dropping entries with neither state nor note left. */
export function replaceLibraryItem(
  items: LibraryItem[],
  next: LibraryItem,
): LibraryItem[] {
  const key = savedKey(next);
  return items.flatMap((item) =>
    savedKey(item) === key
      ? next.state === "none" && !next.note
        ? []
        : [next]
      : [item],
  );
}

export function editLibrary(
  node: string,
  source_key: string,
  change: { state?: SourceState; note?: string },
) {
  return call<void>(`/concepts/${encodeURIComponent(node)}/library`, {
    method: "PATCH",
    body: JSON.stringify({ source_key, ...change }),
  });
}
