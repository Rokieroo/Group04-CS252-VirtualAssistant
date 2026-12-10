import { Suspense, useEffect, useMemo, useRef } from "react";
import { AppDataProvider, useApp } from "./data/AppData";
import { toGStatus, type GLinkInput, type GNodeInput } from "./graph/engine";
import { LivingGraphProvider, useLivingGraph } from "./graph/LivingGraph";
import { href, navigate, useRoute, type Route, type RouteId } from "./router";
import { SCREENS } from "./screens";
import Mina from "./screens/account/mina/Mina";
import { MinaProvider } from "./shell/mina";
import { Shell } from "./shell/Shell";
import { ToastProvider } from "./ui/kit";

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
  const { course, graph: g } = app;
  useEffect(() => {
    if (OWN_GRAPH.includes(id) || graph.building) return;
    if (!course) {
      if (noCourses) graph.engine.clear();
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
    graph.engine.sync(nodes, links, "subject");
  }, [id, course, g, graph, noCourses]);

  // Explore mode: what a background node is and where it leads.
  const nodesById = useMemo(() => new Map((g?.nodes ?? []).map((n) => [n.id, n])), [g]);
  const describeRef = useRef(nodesById);
  describeRef.current = nodesById;
  useEffect(() => {
    graph.setDescribe((n) => {
      if (n.kind === "hub") return { kicker: "Course", title: n.sub ? `${n.label} · ${n.sub}` : n.label, actions: [{ label: "Open roadmap", run: () => navigate("roadmap") }] };
      const node = describeRef.current.get(n.id);
      if (!node) return null;
      const tone = toGStatus(node.status, node.known);
      const label = { done: "Done", progress: "In progress", available: "Available", locked: "Locked", review: "Needs review", known: "Already known" } as Record<string, string>;
      return {
        kicker: node.resolved_week ?? node.week ? `Week ${node.resolved_week ?? node.week} · concept` : "Concept",
        title: node.title,
        status: label[tone] ? { label: label[tone], tone } : undefined,
        actions: [
          ...(tone !== "locked" ? [{ label: "Open stage", run: () => navigate("stage", node.id) }] : []),
          { label: "View in full graph", run: () => navigate("graph", node.id) },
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
  const exploreAllowed = signedIn && graph.size > 0 && !NO_EXPLORE.includes(id) && !graph.building;
  return (
    <Shell
      route={id}
      bare={BARE.includes(id)}
      roadmapHref={href(graph.engine.mode === "curriculum" ? "program" : "roadmap")}
      exploreAllowed={exploreAllowed}
      overlays={signedIn && !BARE.includes(id) && app.companionMode !== "off" ? <Mina /> : null}
    >
      <Suspense fallback={<div className="skeleton" style={{ height: 160 }} aria-hidden="true" />}>
        <Screen key={id + (route.arg ?? "")} arg={id === route.id ? route.arg : undefined} />
      </Suspense>
    </Shell>
  );
}
