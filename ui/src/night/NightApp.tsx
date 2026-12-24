import { Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AppDataProvider, useApp } from "./data/AppData";
import { errorMessage } from "../api/backend";
import { AI_DRAFT_ID } from "../api/onboarding";
import { useEndSessionWork } from "./data/endSession";
import { conceptStatus, courseGraph, courseHubId } from "./graph/data";
import { LivingGraphProvider, useLivingGraph } from "./graph/LivingGraph";
import { href, navigate, useRoute, type Route, type RouteId } from "./router";
import { ProgramDataContext, useProgramData } from "./screens/program/programData";
import { labels } from "./screens/program/model";
import { useProgramGraph } from "./screens/program/useProgramGraph";
import { SCREENS } from "./screens";
import { resumeMinaChoices } from "./screens/account/companion";
import Mina from "./screens/account/mina/Mina";
import { MinaReminder } from "./screens/account/mina/MinaReminder";
import { MinaProvider, useMina } from "./shell/mina";
import { Shell } from "./shell/Shell";
import { Alert, Button, ToastProvider, useToast } from "./ui/kit";

/** Screens shown without rail/top bar. */
const BARE: RouteId[] = ["signin", "start"];
/** Screens where the background graph is not the course graph (or is hidden). */
const OWN_GRAPH: RouteId[] = ["signin", "start", "upload", "program", "syllabus"];
const OVERVIEW: RouteId[] = ["courses", "library", "schedule", "insights", "settings"];
const NO_EXPLORE: RouteId[] = ["signin", "start", "upload", "graph", "chat"];
const STAFF: RouteId[] = ["catalog", "costs"];

function SessionMinaProvider({ children }: { children: ReactNode }) {
  const { session } = useApp();
  return <MinaProvider key={session}>{children}</MinaProvider>;
}

/** The Night UI (default). Data comes from src/api; see data/preview.ts for preview mode. */
export default function NightApp() {
  return (
    <AppDataProvider>
      <LivingGraphProvider>
        <SessionMinaProvider>
          <ToastProvider>
            <Router />
          </ToastProvider>
        </SessionMinaProvider>
      </LivingGraphProvider>
    </AppDataProvider>
  );
}


const EMPTY: Route = { id: "courses" };

// The top-right Knowledge map explores the very same engine as the backdrop.
// Use the programme's node actions here too, including selecting the owning course.
function OverviewGraph({ data }: { data: ReturnType<typeof useProgramData> }) {
  const { vi, setCourseId } = useApp();
  useProgramGraph({
    ...data, vi, t: labels(vi),
    onOpen: (course) => {
      setCourseId(course.id);
      navigate("roadmap");
    },
    onShow: (course, route, node) => {
      setCourseId(course.id);
      navigate(route, node);
    },
    onAddMaterials: (course) => navigate("program", course.id),
  });
  return null;
}

function Router() {
  const app = useApp();
  const graph = useLivingGraph();
  const route = useRoute(EMPTY);
  const { leaveChat: leaveChatPage } = useMina();
  const signedIn = Boolean(app.token);
  const noCourses = app.courses !== null && app.courses.length === 0;

  // Where a route actually goes: sign-in first, the blank upload page until there is a course.
  let id: RouteId = route.id;
  const isAiDraftReview = id === "syllabus" && route.arg === AI_DRAFT_ID;
  if (!signedIn) id = "signin";
  else if (id === "signin") id = noCourses ? "start" : "courses";
  else if (noCourses && !isAiDraftReview && !["start", "upload", "settings", "chat", "catalog", "costs"].includes(id)) id = "start";
  // Staff screens need a loaded admin profile: a failed /me is not a pass.
  if (STAFF.includes(id) && (app.userError || (app.user && app.user.role !== "admin"))) id = "courses";
  // #chat is only Mina: with her off, go back to where full screen was opened from.
  const leaveChat = id === "chat" && app.companionMode === "off";
  useEffect(() => {
    if (leaveChat) leaveChatPage();
    else if (id !== route.id) navigate(id, undefined, true);
  }, [id, route.id, leaveChat, leaveChatPage]);

  const overview = OVERVIEW.includes(id) && !!app.courses?.length;
  const programme = useProgramData(id === "program" || overview, app.courses, id === "program");
  // Standalone courses without a matching programme still use their own graph.
  const showProgramme = overview && programme.matches;
  const pendingProgramme = overview && !programme.map && !programme.error;
  const ownsGraph = id === "program" || showProgramme || pendingProgramme;

  // Course-level screens keep the graph for the course in focus.
  // Depends on the engine and `building` only (not the whole graph API object, which changes
  // whenever the node count or explore mode changes), so it re-syncs when the data changes.
  const { course, graph: g } = app;
  const { engine, building } = graph;
  useEndSessionWork();
  useEffect(() => {
    if (!signedIn || ownsGraph || OWN_GRAPH.includes(id) || building) return;
    if (!course) {
      if (noCourses) engine.clear();
      return;
    }
    const roadmapMatches =
      app.roadmap !== undefined &&
      (app.roadmap === null || !app.roadmap.course_id || app.roadmap.course_id === course.id);
    const hasThisCourse = engine.has(courseHubId(course.id));
    // Stale roadmap from the previous course (before AppDataProvider's effect clears it) or still loading:
    if (!roadmapMatches) {
      if (!hasThisCourse) engine.clear();
      return;
    }
    if (app.roadmap && !g && hasThisCourse && engine.nodes.length > 1) return;
    const { nodes, links } = courseGraph(course, g?.nodes ?? [], g?.edges ?? [], { vi: app.vi });
    engine.sync(nodes, links, "subject");
  }, [signedIn, id, course, app.roadmap, g, engine, building, noCourses, app.vi, ownsGraph]);

  const toast = useToast();
  useEffect(() => {
    if (app.user) resumeMinaChoices(app, (e) => toast(errorMessage(e, app.vi ? "Chưa đổi được cài đặt của Mina. Thử lại nhé." : "Couldn't update Mina's settings. Please try again.")));
    // Once per sign-in or reload, when the profile arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [app.session, app.user?.id]);

  // Explore mode: what a background node is and where it leads.
  const nodesById = useMemo(() => new Map((g?.nodes ?? []).map((n) => [n.id, n])), [g]);
  const describeRef = useRef(nodesById);
  describeRef.current = nodesById;
  const viRef = useRef(app.vi);
  viRef.current = app.vi;
  useEffect(() => {
    if (ownsGraph) return;
    graph.setDescribe((n) => {
      const vi = viRef.current;
      if (n.kind === "hub")
        return {
          kicker: vi ? "Môn học" : "Course",
          title: n.sub ? `${n.label} · ${n.sub}` : n.label,
          actions: [{ label: vi ? "Mở lộ trình" : "Open roadmap", run: () => navigate("roadmap") }],
        };
      if (n.kind === "week")
        return {
          kicker: vi ? "Tuần học" : "Week",
          title: n.label,
          actions: [{ label: vi ? "Mở lộ trình" : "Open roadmap", run: () => navigate("roadmap") }],
        };
      const node = describeRef.current.get(n.id);
      if (!node) return null;
      const tone = conceptStatus(node);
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
  }, [graph, id, ownsGraph]);

  // Keep focus where a keyboard user expects it after navigating.
  // The whole route counts: #stage/a → #stage/b remounts the screen and drops the focused link.
  const where = id + (route.arg ?? "");
  const last = useRef(where);
  useEffect(() => {
    if (last.current === where) return;
    last.current = where;
    const v = document.getElementById("view");
    if (v) {
      v.scrollTop = 0;
      v.focus({ preventScroll: true });
    }
  }, [where]);

  const Screen = SCREENS[id];
  // A failed course load is not an empty account: say so and offer a retry instead of the
  // upload page. With no list yet the screen waits behind the error; otherwise it keeps the
  // list it has.
  const [retrying, setRetrying] = useState(false);
  const retry = () => {
    setRetrying(true);
    void app.reloadCourses().finally(() => setRetrying(false));
  };
  // The blank upload page hides the shell, but a learner with no course yet must still see a
  // failed load (after a first upload) and its retry instead of a silently stuck page.
  const loadError =
    signedIn && app.coursesError && (!BARE.includes(id) || (id === "start" && noCourses)) ? (
      <Alert
        tone="red"
        action={
          <Button sm onClick={retry} disabled={retrying}>
            {app.vi ? "Thử lại" : "Try again"}
          </Button>
        }
      >
        <strong>{app.vi ? "Không tải được danh sách môn học." : "Your courses could not be loaded."}</strong>{" "}
        {app.vi ? "Kiểm tra kết nối rồi thử lại." : app.coursesError}
      </Alert>
    ) : null;
  const blocked = loadError && app.courses === null;
  const roadmapError =
    signedIn && !loadError && app.roadmapError && !BARE.includes(id) ? (
      <Alert
        tone="red"
        action={
          <Button sm onClick={() => void app.reloadRoadmap()}>
            {app.vi ? "Thử lại" : "Try again"}
          </Button>
        }
      >
        <strong>{app.vi ? "Không tải lại được lộ trình." : "Your roadmap could not be refreshed."}</strong>{" "}
        {app.vi ? "Đang hiển thị bản đã tải trước đó." : app.roadmapError}
      </Alert>
    ) : null;
  const userError =
    signedIn && app.userError && (!BARE.includes(id) || id === "start") ? (
      <Alert
        tone="red"
        action={
          <Button sm onClick={app.reloadUser}>
            {app.vi ? "Thử lại" : "Try again"}
          </Button>
        }
      >
        <strong>{app.vi ? "Không tải được thông tin tài khoản." : "Your account details could not be loaded."}</strong>{" "}
        {app.vi ? "Kiểm tra kết nối rồi thử lại." : app.userError}
      </Alert>
    ) : null;
  const exploreAllowed = signedIn && !pendingProgramme && graph.size > 0 && !NO_EXPLORE.includes(id) && !graph.building;
  const withMina = signedIn && !BARE.includes(id) && app.companionMode !== "off";
  // Not mounted where it would not show, so it loads nothing there: Schedule has the same data itself.
  const withReminder = withMina && id !== "schedule" && !graph.building && !graph.exploring;
  return (
    <Shell
      route={id}
      bare={BARE.includes(id)}
      // The tab is the overview (programme map, Level 1); a course's roadmap opens only from its card.
      roadmapHref={href("program")}
      exploreAllowed={exploreAllowed}
      // Keyed by session: an account switch in another tab must not keep the last learner's chat or drafts.
      overlays={withMina ? <Mina key={app.session} /> : null}
      notice={withReminder ? <MinaReminder key={app.session} route={id} /> : null}
    >
      {showProgramme && <OverviewGraph data={programme} />}
      {userError}
      {loadError}
      {roadmapError}
      {!blocked && (
        <Suspense fallback={<div className="skeleton" style={{ height: 160 }} aria-hidden="true" />}>
          <ProgramDataContext.Provider value={programme}>
            <Screen key={`${app.session}:${id}${route.arg ?? ""}`} arg={id === route.id ? route.arg : undefined} />
          </ProgramDataContext.Provider>
        </Suspense>
      )}
    </Shell>
  );
}
