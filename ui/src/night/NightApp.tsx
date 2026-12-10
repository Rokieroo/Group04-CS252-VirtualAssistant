import { clearDrafts } from "./screens/entry/drafts";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { AppDataProvider, useApp } from "./data/AppData";
import { toGStatus, type GLinkInput, type GNodeInput } from "./graph/engine";
import { LivingGraphProvider, useLivingGraph } from "./graph/LivingGraph";
import { href, navigate, useRoute, type Route, type RouteId } from "./router";
import { SCREENS } from "./screens";
import Mina from "./screens/account/mina/Mina";
import { MinaProvider } from "./shell/mina";
import { Shell } from "./shell/Shell";
import { Alert, Button, ToastProvider } from "./ui/kit";

/** Screens shown without rail/top bar. */
const BARE: RouteId[] = ["signin", "start"];
/** Screens where the background graph is not the course graph (or is hidden). */
const OWN_GRAPH: RouteId[] = ["signin", "start", "upload", "program"];
const NO_EXPLORE: RouteId[] = ["signin", "start", "upload", "graph"];
const STAFF: RouteId[] = ["catalog", "costs"];

/** The Night UI (default). Data comes from src/api; see data/preview.ts for preview mode. */
export default function NightApp() {
  return (
    <AppDataProvider>
      <LivingGraphProvider>
        <MinaProvider>
          <ToastProvider>
            <Router />
          </ToastProvider>
        </MinaProvider>
      </LivingGraphProvider>
    </AppDataProvider>
  );
}

const EMPTY: Route = { id: "courses" };

function Router() {
  const app = useApp();
  const graph = useLivingGraph();
  const route = useRoute(EMPTY);
  const signedIn = Boolean(app.token);
  const noCourses = app.courses !== null && app.courses.length === 0;

  // Where a route actually goes: sign-in first, the blank upload page until there is a course.
  let id: RouteId = route.id;
  if (!signedIn) id = "signin";
  else if (id === "signin") id = noCourses ? "start" : "courses";
  else if (noCourses && !["start", "upload", "settings", "catalog", "costs"].includes(id)) id = "start";
  if (STAFF.includes(id) && app.user && app.user.role !== "admin") id = "courses";
  useEffect(() => {
    if (id !== route.id) navigate(id, undefined, true);
  }, [id, route.id]);

  // The background is the learner's graph for the course in focus.
  // Depends on the engine and `building` only (not the whole graph API object, which changes
  // whenever the node count or explore mode changes), so it re-syncs when the data changes.
  const { course, graph: g } = app;
  const { engine, building, abortGenesis } = graph;
  // Signed out (sign-out or an expired session): drop the previous learner's graph at once.
  // The provider stays mounted behind the sign-in page, so its titles would otherwise remain.
  useEffect(() => {
    if (!signedIn) {
      abortGenesis(); // a running build must not re-add the previous learner's nodes
      engine.clear();
      clearDrafts(); // nor leave their unconfirmed syllabus for the next learner
    }
  }, [signedIn, engine, abortGenesis]);
  useEffect(() => {
    if (!signedIn || OWN_GRAPH.includes(id) || building) return;
    if (!course) {
      if (noCourses) engine.clear();
      return;
    }
    const hub = "hub:" + course.id;
    const nodes: GNodeInput[] = [{ id: hub, kind: "hub", label: course.code || course.title, sub: course.code ? course.title.replace(/^.*?·\s*/, "") : undefined, r: 7 }];
    const links: GLinkInput[] = [];
    const topics = (g?.nodes ?? []).filter((n) => n.type === "topic");
    const ids = new Set(topics.map((n) => n.id));
    topics.forEach((n) => nodes.push({ id: n.id, label: n.title.length > 38 ? n.title.slice(0, 36) + "…" : n.title, status: toGStatus(n.status, n.known) }));
    const hasParent = new Set<string>();
    (g?.edges ?? []).forEach((e) => {
      if (ids.has(e.parent_id) && ids.has(e.child_id) && e.kind !== "covers") {
        links.push({ source: e.parent_id, target: e.child_id });
        hasParent.add(e.child_id);
      }
    });
    topics.filter((n) => !hasParent.has(n.id)).forEach((n) => links.push({ source: hub, target: n.id, cls: "spoke" }));
    engine.sync(nodes, links, "subject");
  }, [signedIn, id, course, g, engine, building, noCourses]);

  // Explore mode: what a background node is and where it leads.
  const nodesById = useMemo(() => new Map((g?.nodes ?? []).map((n) => [n.id, n])), [g]);
  const describeRef = useRef(nodesById);
  describeRef.current = nodesById;
  const k12Ref = useRef(app.k12);
  k12Ref.current = app.k12;
  useEffect(() => {
    graph.setDescribe((n) => {
      const vi = k12Ref.current;
      if (n.kind === "hub")
        return {
          kicker: vi ? "Môn học" : "Course",
          title: n.sub ? `${n.label} · ${n.sub}` : n.label,
          actions: [{ label: vi ? "Mở lộ trình" : "Open roadmap", run: () => navigate("roadmap") }],
        };
      const node = describeRef.current.get(n.id);
      if (!node) return null;
      const tone = toGStatus(node.status, node.known);
      const label: Record<string, string> = vi
        ? { done: "Đã xong", progress: "Đang học", available: "Có thể học", locked: "Đang khoá", review: "Cần ôn lại", known: "Đã biết" }
        : { done: "Done", progress: "In progress", available: "Available", locked: "Locked", review: "Needs review", known: "Already known" };
      const week = node.resolved_week ?? node.week;
      return {
        kicker: week ? (vi ? `Tuần ${week} · khái niệm` : `Week ${week} · concept`) : vi ? "Khái niệm" : "Concept",
        title: node.title,
        status: label[tone] ? { label: label[tone], tone } : undefined,
        actions: [
          ...(tone !== "locked" ? [{ label: vi ? "Mở chặng" : "Open stage", run: () => navigate("stage", node.id) }] : []),
          { label: vi ? "Xem trong đồ thị đầy đủ" : "View in full graph", run: () => navigate("graph", node.id) },
        ],
      };
    });
    // Re-registered on every screen change, so a screen that sets its own describer
    // (e.g. the programme roadmap) hands back to this one when it unmounts.
  }, [graph, id]);

  // Keep focus where a keyboard user expects it after navigating.
  const last = useRef(id);
  useEffect(() => {
    if (last.current === id) return;
    last.current = id;
    const v = document.getElementById("view");
    if (v) {
      v.scrollTop = 0;
      v.focus({ preventScroll: true });
    }
  }, [id]);

  const Screen = SCREENS[id];
  // A failed course load is not an empty account: say so and offer a retry instead of the
  // upload page. With no list yet the screen waits behind the error; otherwise it keeps the
  // list it has.
  const [retrying, setRetrying] = useState(false);
  const retry = () => {
    setRetrying(true);
    void app.reloadCourses().finally(() => setRetrying(false));
  };
  const loadError =
    signedIn && app.coursesError && !BARE.includes(id) ? (
      <Alert
        tone="red"
        action={
          <Button sm onClick={retry} disabled={retrying}>
            {app.k12 ? "Thử lại" : "Try again"}
          </Button>
        }
      >
        <strong>{app.k12 ? "Không tải được danh sách môn học." : "Your courses could not be loaded."}</strong>{" "}
        {app.k12 ? "Kiểm tra kết nối rồi thử lại." : app.coursesError}
      </Alert>
    ) : null;
  const blocked = loadError && app.courses === null;
  const exploreAllowed = signedIn && graph.size > 0 && !NO_EXPLORE.includes(id) && !graph.building;
  return (
    <Shell
      route={id}
      bare={BARE.includes(id)}
      roadmapHref={href(graph.engine.mode === "curriculum" ? "program" : "roadmap")}
      exploreAllowed={exploreAllowed}
      overlays={signedIn && !BARE.includes(id) && app.companionMode !== "off" ? <Mina /> : null}
    >
      {loadError}
      {!blocked && (
        <Suspense fallback={<div className="skeleton" style={{ height: 160 }} aria-hidden="true" />}>
          <Screen key={id + (route.arg ?? "")} arg={id === route.id ? route.arg : undefined} />
        </Suspense>
      )}
    </Shell>
  );
}
