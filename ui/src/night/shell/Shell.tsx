import { PathlyLogo } from "../../components/PathlyLogo";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useApp } from "../data/AppData";
import { useLivingGraph } from "../graph/LivingGraph";
import { href, type RouteId } from "../router";
import { toggleThemeMode, useThemeMode } from "../theme/theme";
import { ThemeIcon } from "../ui/kit";

/** A screen sets its breadcrumb with useCrumb(["CS163", "Roadmap"]); "Pathly" is prepended. */
const CrumbCtx = createContext<(parts: Crumb[]) => void>(() => {});
export type Crumb = string | { label: string; href: string };
export function useCrumb(parts: Crumb[]) {
  const set = useContext(CrumbCtx);
  const key = JSON.stringify(parts);
  useEffect(() => {
    set(parts);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, set]);
}

/** Which rail tab a route belongs to. */
const NAV: Partial<Record<RouteId, string>> = {
  roadmap: "roadmap",
  program: "roadmap",
  syllabus: "roadmap",
  stage: "roadmap",
  graph: "roadmap",
  courses: "roadmap",
  upload: "roadmap",
  library: "library",
  schedule: "schedule",
  recap: "insights",
  insights: "insights",
  review: "schedule",
  settings: "settings",
  catalog: "catalog",
  costs: "costs",
};

const ICONS = {
  roadmap: "M3 5.5l4.5-2 5 2 4.5-2v11l-4.5 2-5-2-4.5 2z M7.5 3.5v11 M12.5 5.5v11",
  library: "M3.5 3.5h5v5h-5z M11.5 3.5h5v5h-5z M3.5 11.5h5v5h-5z M11.5 11.5h5v5h-5z",
  schedule: "M3.5 5h13v11.5h-13z M3.5 8.5h13 M7 3v3.5 M13 3v3.5",
  insights: "M3.5 16.5h13 M4.5 13l4-4.5 3 2.5 4.5-5.5 M13 5.5h3v3",
  catalog: "M4 3.5h12v13H4z M7 7h6 M7 10h6 M7 13h4",
  costs: "M3.5 16.5h13 M5.5 13.5v-4 M9 13.5v-8 M12.5 13.5v-6 M16 13.5v-3",
};

export function Shell({
  route,
  bare,
  roadmapHref,
  exploreAllowed,
  overlays,
  children,
}: {
  route: RouteId;
  /** Sign-in and first run: no rail or top bar. */
  bare?: boolean;
  roadmapHref: string;
  exploreAllowed: boolean;
  overlays?: ReactNode;
  children: ReactNode;
}) {
  const { user, k12, mode, token, signOut } = useApp();
  const graph = useLivingGraph();
  const theme = useThemeMode();
  const [crumb, setCrumb] = useState<Crumb[]>([]);
  const tab = NAV[route];
  const initials = (user?.name || "You")
    .split(/\s+/)
    .map((w) => w[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();

  useEffect(() => {
    document.body.dataset.screen = route;
    document.body.dataset.exploreOff = String(!exploreAllowed);
  }, [route, exploreAllowed]);
  useEffect(() => {
    if (!exploreAllowed && graph.exploring) graph.setExploring(false);
  }, [exploreAllowed, graph]);

  const labels = k12
    ? { roadmap: "Lộ trình", library: "Thư viện", schedule: "Lịch học", insights: "Phân tích", settings: "Cài đặt", catalog: "Nguồn", costs: "Chi phí" }
    : { roadmap: "Roadmap", library: "Library", schedule: "Schedule", insights: "Insights", settings: "Settings", catalog: "Catalog", costs: "Costs" };

  return (
    <CrumbCtx.Provider value={setCrumb}>
      <div className="app" id="app">
        {!bare && (
          <aside className="rail" aria-label="Primary">
            <a className="brand" href={href("courses")} title={k12 ? "Pathly · khoá học của bạn" : "Pathly · your courses"}>
              <PathlyLogo />
              <b className="sr">Pathly</b>
            </a>
            <nav>
              {(["roadmap", "library", "schedule", "insights"] as const).map((k) => (
                <a key={k} href={k === "roadmap" ? roadmapHref : href(k)} data-nav={k} aria-current={tab === k ? "page" : undefined}>
                  <svg viewBox="0 0 20 20" aria-hidden="true">
                    <path d={ICONS[k]} />
                  </svg>
                  <span>{labels[k]}</span>
                </a>
              ))}
            </nav>
            <div className="rail-foot">
              {user?.role === "admin" &&
                (["catalog", "costs"] as const).map((k) => (
                  <a key={k} href={href(k)} data-nav={k} title={labels[k]} aria-current={tab === k ? "page" : undefined}>
                    <svg viewBox="0 0 20 20" aria-hidden="true">
                      <path d={ICONS[k]} />
                    </svg>
                    <span>{labels[k]}</span>
                  </a>
                ))}
              <a href={href("settings")} data-nav="settings" title={labels.settings} aria-current={tab === "settings" ? "page" : undefined}>
                <svg viewBox="0 0 20 20" aria-hidden="true">
                  <circle cx="10" cy="10" r="2.6" />
                  <path d="M10 2.5v2.2 M10 15.3v2.2 M2.5 10h2.2 M15.3 10h2.2 M4.7 4.7l1.6 1.6 M13.7 13.7l1.6 1.6 M4.7 15.3l1.6-1.6 M13.7 6.3l1.6-1.6" />
                </svg>
                <span>{labels.settings}</span>
              </a>
              <span className="avatar" title={user?.name}>
                {initials}
              </span>
            </div>
          </aside>
        )}
        <div className="main">
          {!bare && (
            <header className="topbar">
              <div className="crumb" id="crumb">
                <span>PATHLY</span>
                {crumb.map((c, i) => (
                  <span key={i}>
                    {" / "}
                    {typeof c === "string" ? c : <a href={c.href}>{c.label}</a>}
                  </span>
                ))}
              </div>
              <div className="row">
                {exploreAllowed && (
                  <button
                    type="button"
                    className="btn sm gx-toggle"
                    aria-pressed={graph.exploring}
                    title={k12 ? "Tương tác với bản đồ kiến thức (G)" : "Interact with your knowledge map (G)"}
                    onClick={() => graph.setExploring(!graph.exploring)}
                  >
                    <span className="gx-spark" aria-hidden="true">
                      ✦
                    </span>{" "}
                    {k12 ? "Bản đồ kiến thức" : "Knowledge map"} <kbd>G</kbd>
                  </button>
                )}
                <button
                  type="button"
                  className="icon-btn theme-toggle"
                  aria-label={
                    theme === "light"
                      ? k12 ? "Chuyển sang giao diện tối" : "Switch to dark theme"
                      : k12 ? "Chuyển sang giao diện sáng" : "Switch to light theme"
                  }
                  title={
                    theme === "light"
                      ? k12 ? "Giao diện tối" : "Dark theme"
                      : k12 ? "Giao diện sáng" : "Light theme"
                  }
                  onClick={() => toggleThemeMode()}
                >
                  <ThemeIcon mode={theme === "light" ? "dark" : "light"} />
                </button>
                {mode === "live" && Boolean(token) && (
                  <button type="button" className="btn sm ghost" onClick={signOut}>
                    {k12 ? "Đăng xuất" : "Sign out"}
                  </button>
                )}
              </div>
            </header>
          )}
          <main id="view" tabIndex={-1}>
            {children}
          </main>
        </div>
      </div>
      {overlays}
    </CrumbCtx.Provider>
  );
}
