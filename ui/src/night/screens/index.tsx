import { lazy, type ComponentType, type LazyExoticComponent } from "react";
import type { RouteId } from "../router";

/**
 * One file per screen, owned by one issue. Each default-exports a component that receives
 * the route argument (`#stage/<id>` → arg = id).
 */
type Screen = LazyExoticComponent<ComponentType<{ arg?: string }>>;
export const SCREENS: Record<RouteId, Screen> = {
  signin: lazy(() => import("./entry/SignIn")),
  start: lazy(() => import("./entry/Start")),
  upload: lazy(() => import("./entry/Upload")),
  courses: lazy(() => import("./entry/Courses")),
  roadmap: lazy(() => import("./roadmap/Roadmap")),
  syllabus: lazy(() => import("./roadmap/Syllabus")),
  program: lazy(() => import("./program/Program")),
  graph: lazy(() => import("./graph/KnowledgeGraph")),
  stage: lazy(() => import("./stage/Stage")),
  review: lazy(() => import("./stage/Review")),
  library: lazy(() => import("./plan/Library")),
  schedule: lazy(() => import("./plan/Schedule")),
  insights: lazy(() => import("./insights/Insights")),
  recap: lazy(() => import("./plan/Recap")),
  settings: lazy(() => import("./account/Settings")),
  chat: lazy(() => import("./account/ChatPage")),
  catalog: lazy(() => import("./account/Catalog")),
  costs: lazy(() => import("./account/Costs")),
};
