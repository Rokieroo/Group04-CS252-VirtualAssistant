import { useEffect, useState } from "react";

/** Every route; the id is the #hash, so old bookmarks keep opening the same page. */
export type Page =
  | "Home"
  | "Library"
  | "Roadmap"
  | "Schedule"
  | "Sources"
  | "Progress"
  | "AI Reporter"
  | "Companion"
  | "Chat"
  | "Workspace"
  | "Costs"
  | "Catalog";
export const pages: Page[] = [
  "Home",
  "Library",
  "Roadmap",
  "Schedule",
  "Sources",
  "Progress",
  "AI Reporter",
  "Companion",
  "Chat",
  "Workspace",
  "Costs",
  "Catalog",
];
// Visible names. "Library" keeps the id it had when it held the course list.
export const pageLabels: Record<Page, string> = {
  Home: "Home",
  Library: "Courses",
  Roadmap: "Roadmap",
  Schedule: "Schedule",
  Sources: "Library",
  Progress: "Mastery",
  "AI Reporter": "Ask",
  Companion: "Companion",
  // Mina full screen (#chat): the floating chat expands into this page.
  Chat: "Mina",
  Workspace: "Workspace",
  Costs: "Costs",
  Catalog: "Catalog",
};
/**
 * The three primary tabs (Roadmap, Library, Schedule). Courses opens from the brand mark
 * and the breadcrumb; Mastery, Ask and Companion keep their routes but open from a course
 * or node. Settings is a dialog, rendered after these. Icons are 20×20 SVG path data.
 */
export const nav: { page: Page; icon: string }[] = [
  { page: "Roadmap", icon: "M3 5.5l4.5-2 5 2 4.5-2v11l-4.5 2-5-2-4.5 2z M7.5 3.5v11 M12.5 5.5v11" },
  { page: "Sources", icon: "M3.5 3.5h5v5h-5z M11.5 3.5h5v5h-5z M3.5 11.5h5v5h-5z M11.5 11.5h5v5h-5z" },
  { page: "Schedule", icon: "M3.5 5h13v11.5h-13z M3.5 8.5h13 M7 3v3.5 M13 3v3.5" },
];
export const settingsIcon =
  "M12.6 10a2.6 2.6 0 1 1-5.2 0a2.6 2.6 0 1 1 5.2 0z M10 2.5v2.2 M10 15.3v2.2 M2.5 10h2.2 M15.3 10h2.2 M4.7 4.7l1.6 1.6 M13.7 13.7l1.6 1.6 M4.7 15.3l1.6-1.6 M13.7 6.3l1.6-1.6";

export const routeOf = (page: Page) => page.toLowerCase().replaceAll(" ", "-");

/** The page for a #hash, or ``fallback`` when the hash is unknown or not ``allowed``. */
export function pageFromHash(
  hash: string,
  fallback: Page,
  allowed: readonly Page[] = pages,
): Page {
  const route = hash.startsWith("#") ? hash.slice(1) : hash;
  const page = pages.find((p) => routeOf(p) === route);
  return page && allowed.includes(page) ? page : fallback;
}

/**
 * The current page, kept in sync with the #hash; ``go`` sends pages that are not
 * ``allowed`` to ``fallback``. Pass a module-level ``allowed`` so it stays stable.
 */
export function useHashPage(fallback: Page, allowed: readonly Page[] = pages) {
  const [page, setPage] = useState(() =>
    pageFromHash(location.hash, fallback, allowed),
  );
  useEffect(() => {
    // A hash that is not a route (the #main skip link) keeps the current page.
    const sync = () =>
      setPage((current) => pageFromHash(location.hash, current, allowed));
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, [allowed]);
  useEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: "auto" });
  }, [page]);
  const go = (next: Page) => {
    const target = allowed.includes(next) ? next : fallback;
    setPage(target);
    location.hash = routeOf(target);
  };
  return [page, go] as const;
}
