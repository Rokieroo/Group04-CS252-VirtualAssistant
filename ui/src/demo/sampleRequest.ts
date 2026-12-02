import snapshot from "../demo-data/course.json";
import type { LibraryItem } from "../api/personalLibrary";
import type { NodeSources } from "../api/materials";
import type { Roadmap } from "../api/types";

const records: Record<string, unknown> = snapshot.responses;
const storageKey = "pathly.sample." + snapshot.schema;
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

function changes(): Record<string, unknown> {
  try {
    return JSON.parse(sessionStorage.getItem(storageKey) || "{}");
  } catch {
    return {};
  }
}

export async function sampleRequest(url: string, init: RequestInit = {}) {
  const path = new URL(url, location.origin).pathname.split("/api/v1")[1];
  const method = init.method || "GET";
  const overrides = changes();
  const read = (key: string) =>
    overrides["GET " + key] ?? records["GET " + key];
  const write = (key: string, value: unknown) => {
    overrides["GET " + key] = value;
  };
  const commit = (value: unknown) => {
    sessionStorage.setItem(storageKey, JSON.stringify(overrides));
    return Response.json(value);
  };
  const body = typeof init.body === "string" ? JSON.parse(init.body) : {};
  const direct = overrides[method + " " + path] ?? records[method + " " + path];
  if (
    direct !== undefined &&
    (!path.endsWith("/ask") ||
      body.question === "Identify the stakeholders in a problem statement.")
  )
    return Response.json(direct);
  if (method === "POST" && path.startsWith("/reviews/")) {
    const grade = records["POST " + path + "?rating=" + body.rating];
    if (grade) {
      const report = read("/reports/weekly") as { review_count: number };
      const cards = read("/reviews/due") as { item_id: string }[];
      if (cards.some((card) => path.endsWith("/" + card.item_id)))
        write("/reports/weekly", {
          ...report,
          review_count: report.review_count + 1,
        });
      write(
        "/reviews/due",
        (read("/reviews/due") as { item_id: string }[]).filter(
          (card) => !path.endsWith("/" + card.item_id),
        ),
      );
      return commit(grade);
    }
  }
  if (method === "POST" && path === "/goals") {
    const goal = { ...body, id: crypto.randomUUID() };
    write(path, [...(read(path) as object[]), goal]);
    return commit(goal);
  }
  if (method === "PATCH" && path.startsWith("/goals/")) {
    const id = path.split("/")[2];
    const goals = read("/goals") as { id: string }[];
    const updated = { ...goals.find((g) => g.id === id), ...body, id };
    write(
      "/goals",
      goals.map((g) => (g.id === id ? updated : g)),
    );
    return commit(updated);
  }
  if (path.endsWith("/ask"))
    return Response.json(
      {
        detail:
          "Sample question: Identify the stakeholders in a problem statement.",
      },
      { status: 422 },
    );
  const edgeRoute = path.match(/^(.*)\/graph\/edges(?:\/([^/]+)\/([^/]+))?$/);
  if (edgeRoute && (method === "POST" || method === "DELETE")) {
    const root = edgeRoute[1],
      key = root + "/edges";
    const current = read(key) as {
      parent_id: string;
      child_id: string;
      kind: string;
    }[];
    const graph = read(root + "/graph") as { edges: typeof current };
    const parent = edgeRoute[2] ?? body.parent_id,
      child = edgeRoute[3] ?? body.child_id;
    const keep = (e: (typeof current)[number]) =>
      e.parent_id !== parent || e.child_id !== child;
    const add = method === "POST" ? [{ ...body, origin: "manual" }] : [];
    write(key, [...current.filter(keep), ...add]);
    write(root + "/graph", {
      ...graph,
      edges: [...graph.edges.filter(keep), ...add],
    });
    return commit(add[0] ?? {});
  }
  if (method === "PUT" && path.endsWith("/graph/layout")) {
    write(path, { positions: body.positions });
    return commit({ saved: body.positions.length });
  }
  if (method === "PATCH" && path === "/me/learning-preferences") {
    const prefs = { ...(read(path) as object), ...body };
    write(path, prefs);
    write("/reports/weekly", {
      ...(read("/reports/weekly") as object),
      reminder_enabled: prefs.weekly_reminder,
    });
    return commit(prefs);
  }
  if (method === "PATCH" && path.endsWith("/library")) {
    const nodeId = path.split("/")[2];
    const sourcePath = "/concepts/" + nodeId + "/sources";
    const result = read(sourcePath) as NodeSources;
    const source = result.sources.find(
      (s) => s.id === body.source_key || s.source_id === body.source_key,
    );
    const road = Object.entries(records).find(([key]) =>
      /^GET \/roadmaps\/[^/]+$/.test(key),
    )?.[1] as Roadmap;
    const node = road.nodes.find((n) => n.id === nodeId);
    if (source && node) {
      const items = read("/me/library") as LibraryItem[];
      const previous = items.find(
        (i) => i.node_id === nodeId && i.source_key === body.source_key,
      );
      const updated = {
        title: source.title,
        course_id: road.course_id,
        course_title:
          (read("/courses") as { id: string; title: string }[]).find(
            (c) => c.id === road.course_id,
          )?.title ?? "",
        roadmap_id: road.id,
        node_id: nodeId,
        node_title: node.title,
        source_key: body.source_key,
        url: source.url,
        page: source.pages[0],
        state: "none",
        note: "",
        ...previous,
        ...body,
      };
      write("/me/library", [
        ...items.filter((i) => i !== previous),
        ...(updated.state !== "none" || updated.note ? [updated] : []),
      ]);
      write(sourcePath, {
        ...result,
        sources: result.sources.map((s) =>
          s === source ? { ...s, personal_state: updated.state } : s,
        ),
      });
      return commit(updated);
    }
  }
  return Response.json(
    {
      detail:
        "This action requires the connected app. You are viewing sample data.",
    },
    { status: 422 },
  );
}
