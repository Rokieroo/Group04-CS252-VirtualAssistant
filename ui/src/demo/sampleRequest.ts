import snapshot from "../demo-data/course.json";
import type { LibraryItem } from "../api/personalLibrary";
import type { NodeSources } from "../api/materials";
import type { Roadmap } from "../api/types";

type EdgeRecord = {
  parent_id: string;
  child_id: string;
  kind: string;
  origin: string;
  confidence: number;
  reason: string;
};

type GraphEdgeRecord = {
  parent: string;
  child: string;
  kind: string;
  origin: string;
  confidence: number;
  reason: string;
};

type SampleStore = {
  read: (key: string) => unknown;
  write: (key: string, value: unknown) => void;
  commit: (value: unknown) => Response;
};

const SAMPLE_QUESTION = "Identify the stakeholders in a problem statement.";
const records: Record<string, unknown> = snapshot.responses;

function fingerprint(input: string): string {
  let hash = 0x811c9dc5;
  for (let i = 0; i < input.length; i++) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}

const storageKey =
  "pathly.sample." +
  snapshot.schema.slice(0, 12) +
  "." +
  fingerprint(JSON.stringify(snapshot.responses));

const recordedCourseIds = new Set(
  ((records["GET /courses"] as { id: string }[] | undefined) ?? []).map(
    (course) => course.id,
  ),
);
const recordedRoadmapIds = new Set(
  Object.keys(records)
    .map((key) => /^GET \/roadmaps\/([^/]+)$/.exec(key)?.[1])
    .filter((id): id is string => Boolean(id)),
);

export function isRecordedSampleSearch(search: string): boolean {
  const params = new URLSearchParams(search);
  const courseId = params.get("course");
  const roadmapId = params.get("kg_roadmap");
  return Boolean(
    (courseId && recordedCourseIds.has(courseId)) ||
      (roadmapId && recordedRoadmapIds.has(roadmapId)),
  );
}

export async function offlinePreviewRequest(): Promise<Response> {
  return Response.json(
    {
      detail:
        "This action requires the connected app. You are viewing the syllabus preview.",
    },
    { status: 503 },
  );
}

function loadOverrides(): Record<string, unknown> {
  try {
    return JSON.parse(sessionStorage.getItem(storageKey) || "{}");
  } catch {
    return {};
  }
}

function handleReviewSubmit(
  path: string,
  body: Record<string, unknown>,
  store: SampleStore,
): Response | null {
  const grade = records["POST " + path + "?rating=" + String(body.rating)];
  if (!grade) return null;
  const report = store.read("/reports/weekly") as { review_count: number };
  const cards = store.read("/reviews/due") as { item_id: string }[];
  if (cards.some((card) => path.endsWith("/" + card.item_id))) {
    store.write("/reports/weekly", {
      ...report,
      review_count: report.review_count + 1,
    });
  }
  store.write(
    "/reviews/due",
    cards.filter((card) => !path.endsWith("/" + card.item_id)),
  );
  return store.commit(grade);
}

function handleEdgeMutation(
  method: "POST" | "DELETE",
  edgeRoute: RegExpMatchArray,
  body: Record<string, unknown>,
  store: SampleStore,
): Response {
  const root = edgeRoute[1];
  const edgesKey = root + "/edges";
  const graphKey = root + "/graph";
  const current = (store.read(edgesKey) as EdgeRecord[] | undefined) ?? [];
  const graph = store.read(graphKey) as { edges: GraphEdgeRecord[] };
  const parent = edgeRoute[2] ?? String(body.parent_id ?? "");
  const child = edgeRoute[3] ?? String(body.child_id ?? "");

  const keepEdge = (edge: EdgeRecord) =>
    edge.parent_id !== parent || edge.child_id !== child;
  const keepGraphEdge = (edge: GraphEdgeRecord) =>
    edge.parent !== parent || edge.child !== child;

  const kind = String(body.kind ?? "strict");
  const reason = String(body.reason ?? "");
  const addedEdge: EdgeRecord[] =
    method === "POST"
      ? [
          {
            parent_id: parent,
            child_id: child,
            kind,
            origin: "user",
            confidence: 1.0,
            reason,
          },
        ]
      : [];
  const addedGraphEdge: GraphEdgeRecord[] =
    method === "POST"
      ? [
          {
            parent,
            child,
            kind,
            origin: "user",
            confidence: 1.0,
            reason,
          },
        ]
      : [];

  store.write(edgesKey, [...current.filter(keepEdge), ...addedEdge]);
  store.write(graphKey, {
    ...graph,
    edges: [...graph.edges.filter(keepGraphEdge), ...addedGraphEdge],
  });
  return store.commit(addedEdge[0] ?? {});
}

function handleLibraryMutation(
  path: string,
  body: Record<string, unknown>,
  store: SampleStore,
): Response | null {
  const nodeId = path.split("/")[2];
  const sourcePath = "/concepts/" + nodeId + "/sources";
  const result = store.read(sourcePath) as NodeSources | undefined;
  const source = result?.sources.find(
    (s) => s.id === body.source_key || s.source_id === body.source_key,
  );
  const road = Object.entries(records).find(([key]) =>
    /^GET \/roadmaps\/[^/]+$/.test(key),
  )?.[1] as Roadmap | undefined;
  const node = road?.nodes.find((n) => n.id === nodeId);
  if (!result || !source || !road || !node) return null;

  const items = store.read("/me/library") as LibraryItem[];
  const previous = items.find(
    (i) => i.node_id === nodeId && i.source_key === body.source_key,
  );
  const courses = store.read("/courses") as { id: string; title: string }[];
  const updated = {
    title: source.title,
    course_id: road.course_id,
    course_title: courses.find((c) => c.id === road.course_id)?.title ?? "",
    roadmap_id: road.id,
    node_id: nodeId,
    node_title: node.title,
    source_key: String(body.source_key),
    url: source.url,
    page: source.pages[0],
    state: "none",
    note: "",
    ...previous,
    ...body,
  };
  store.write("/me/library", [
    ...items.filter((i) => i !== previous),
    ...(updated.state !== "none" || updated.note ? [updated] : []),
  ]);
  store.write(sourcePath, {
    ...result,
    sources: result.sources.map((s) =>
      s === source ? { ...s, personal_state: updated.state } : s,
    ),
  });
  return store.commit(updated);
}

export async function sampleRequest(url: string, init: RequestInit = {}) {
  const path = new URL(url, location.origin).pathname.split("/api/v1")[1];
  const method = init.method || "GET";
  const overrides = loadOverrides();
  const store: SampleStore = {
    read: (key) => overrides["GET " + key] ?? records["GET " + key],
    write: (key, value) => {
      overrides["GET " + key] = value;
    },
    commit: (value) => {
      sessionStorage.setItem(storageKey, JSON.stringify(overrides));
      return Response.json(value);
    },
  };
  const body: Record<string, unknown> =
    typeof init.body === "string" ? JSON.parse(init.body) : {};
  const direct = overrides[method + " " + path] ?? records[method + " " + path];
  if (
    direct !== undefined &&
    (!path.endsWith("/hints") || body.level === 1) &&
    (!path.endsWith("/ask") || body.question === SAMPLE_QUESTION)
  ) {
    return Response.json(direct);
  }
  if (method === "POST" && path.startsWith("/reviews/")) {
    const res = handleReviewSubmit(path, body, store);
    if (res) return res;
  }
  if (method === "POST" && path === "/goals") {
    const goal = { ...body, id: crypto.randomUUID() };
    store.write(path, [...(store.read(path) as object[]), goal]);
    return store.commit(goal);
  }
  if (method === "PATCH" && path.startsWith("/goals/")) {
    const id = path.split("/")[2];
    const goals = store.read("/goals") as { id: string }[];
    const updated = { ...goals.find((g) => g.id === id), ...body, id };
    store.write(
      "/goals",
      goals.map((g) => (g.id === id ? updated : g)),
    );
    return store.commit(updated);
  }
  if (path.endsWith("/ask")) {
    return Response.json(
      { detail: "Sample question: " + SAMPLE_QUESTION },
      { status: 422 },
    );
  }
  const edgeRoute = path.match(/^(.*)\/graph\/edges(?:\/([^/]+)\/([^/]+))?$/);
  if (edgeRoute && (method === "POST" || method === "DELETE")) {
    return handleEdgeMutation(method, edgeRoute, body, store);
  }
  if (method === "PUT" && path.endsWith("/graph/layout")) {
    store.write(path, { positions: body.positions });
    return store.commit({
      saved: Array.isArray(body.positions) ? body.positions.length : 0,
    });
  }
  if (method === "PATCH" && path === "/me/learning-preferences") {
    const prefs = {
      ...(store.read(path) as Record<string, unknown>),
      ...body,
    };
    store.write(path, prefs);
    store.write("/reports/weekly", {
      ...(store.read("/reports/weekly") as Record<string, unknown>),
      reminder_enabled: prefs.weekly_reminder,
    });
    return store.commit(prefs);
  }
  if (method === "PATCH" && path.endsWith("/library")) {
    const res = handleLibraryMutation(path, body, store);
    if (res) return res;
  }
  return Response.json(
    {
      detail:
        "This action requires the connected app. You are viewing sample data.",
    },
    { status: 422 },
  );
}
