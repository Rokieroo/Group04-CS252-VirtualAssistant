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
export const safeUrl = (url?: string | null) => (url && /^https?:\/\//i.test(url) ? url : null);
/** Which type filter a saved source belongs to: a web link, or a page of the learner's upload. */
export const savedKind = (i: Pick<LibraryItem, "url" | "page">) => (safeUrl(i.url) ? "external" : i.page != null ? "user_material" : "other");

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
