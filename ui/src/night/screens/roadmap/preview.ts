/**
 * Preview (no backend) routes for the course roadmap and the syllabus check. The recorded
 * sample has no workspace endpoint, so the workspace is built from the recorded roadmap,
 * edges, graph and syllabus. Learner changes (known stages, accepted suggestions, a saved
 * syllabus, an applied syllabus update) live in previewState for this tab only.
 */
import { call } from "../../../api/backend";
import { normalizeGraph } from "../../../api/graph";
import { restoreSavedSyllabus } from "../../../api/syllabus";
import type { SyllabusChange } from "../../../api/syllabusUpdate";
import type { Roadmap, RoadmapNode, Syllabus } from "../../../api/types";
import { latestRoadmap } from "../../data/AppData";
import { previewRoute, previewState } from "../../data/preview";
import { workspaceFromParts, type Workspace } from "./model";

const notFound = () => Response.json({ detail: "not_found" }, { status: 404 });
const enc = encodeURIComponent;

type Topic = { node_id: string; title: string; week: number | null };
const K = {
  known: "rm.known",
  minutes: "rm.minutes",
  syllabus: (c: string) => `rm.syllabus.${c}`,
  topics: (r: string) => `rm.topics.${r}`,
  undo: (r: string) => `rm.topicsUndo.${r}`,
  proposals: "rm.proposals",
};

async function latestRoadmapForCourse(courseId: string): Promise<Roadmap | null> {
  const list = await call<Roadmap[]>(`/courses/${enc(courseId)}/roadmaps`);
  const head = latestRoadmap(list);
  return head ? call<Roadmap>(`/roadmaps/${enc(head.id)}`) : null;
}

/** The roadmap's topics after any syllabus update applied in this preview. */
function effectiveTopics(roadmap: Roadmap): RoadmapNode[] {
  const stored = previewState.read<Topic[] | null>(K.topics(roadmap.id), null);
  if (!stored) return roadmap.nodes;
  const byId = new Map(roadmap.nodes.map((n) => [n.id, n]));
  const template = roadmap.nodes.find((n) => n.type === "topic");
  const topics = stored.map((t) => {
    const old = byId.get(t.node_id);
    return old
      ? { ...old, title: t.title, week: t.week, resolved_week: t.week }
      : ({
          ...(template as RoadmapNode),
          id: t.node_id,
          title: t.title,
          week: t.week,
          resolved_week: t.week,
          origin: "user_custom",
          status: "available",
          gate_locked: false,
          best_test_score: null,
        } as RoadmapNode);
  });
  return [...topics, ...roadmap.nodes.filter((n) => n.type === "milestone")];
}

async function buildWorkspace(courseId: string): Promise<Workspace | null> {
  const roadmap = await latestRoadmapForCourse(courseId);
  if (!roadmap) return null;
  const [edges, rawGraph, syllabus, courses] = await Promise.all([
    call<{ parent_id: string; child_id: string; kind: string; reason?: string }[]>(`/roadmaps/${enc(roadmap.id)}/edges`).catch(() => []),
    call<Parameters<typeof normalizeGraph>[0]>(`/roadmaps/${enc(roadmap.id)}/graph`).catch(() => null),
    call<Syllabus>(`/courses/${enc(courseId)}/syllabus`).catch(() => null),
    call<{ id: string; title: string }[]>("/courses").catch(() => []),
  ]);
  const ws = workspaceFromParts({
    courseId,
    title: courses.find((c) => c.id === courseId)?.title,
    roadmap: { ...roadmap, nodes: effectiveTopics(roadmap) },
    edges,
    syllabus,
    graph: rawGraph ? normalizeGraph(rawGraph) : null,
  });
  const known = previewState.read<Record<string, string | null>>(K.known, {});
  const minutes = previewState.read<Record<string, number>>(K.minutes, {});
  ws.stages = ws.stages.map((s) => ({
    ...s,
    known: s.node_id in known ? known[s.node_id] : (s.known ?? null),
    est_minutes: minutes[s.node_id] ?? s.est_minutes,
  }));
  return ws;
}

previewRoute("GET", /^\/courses\/([^/]+)\/workspace$/, async ({ match }) => {
  const ws = await buildWorkspace(decodeURIComponent(match[1])).catch(() => null);
  return ws ? Response.json(ws) : notFound();
});

previewRoute("PUT", /^\/roadmap-nodes\/([^/]+)\/known$/, ({ match, body }) => {
  const id = decodeURIComponent(match[1]);
  const value = (body as { known?: boolean } | null)?.known ? "learner" : null;
  previewState.write(K.known, { ...previewState.read<Record<string, string | null>>(K.known, {}), [id]: value });
  return Response.json({ node_id: id, known: value, changed: [id] });
});

// ---- AI suggestions (contract-shaped, deterministic) ----
previewRoute("POST", /^\/courses\/([^/]+)\/roadmap:propose$/, async ({ match, body }) => {
  const ws = await buildWorkspace(decodeURIComponent(match[1])).catch(() => null);
  if (!ws?.roadmap_id) return Response.json({ detail: "roadmap_not_found" }, { status: 404 });
  const hours = Number((body as { weekly_hours?: number } | null)?.weekly_hours) || 5;
  const open = ws.stages.filter((s) => !s.known && !s.gate_locked && s.status !== "verified_passed");
  const exam = ws.assessments.find((a) => a.resolved_week != null);
  const changes = [];
  if (open[0])
    changes.push({
      node_id: open[0].node_id,
      action: "adjust_minutes",
      from_value: open[0].est_minutes ?? 60,
      to_value: Math.max(30, (open[0].est_minutes ?? 60) - 15),
      reason: `Fits ${hours} h a week${exam ? ` without moving ${exam.title} in week ${exam.resolved_week}` : ""}.`,
    });
  if (open[1])
    changes.push({
      node_id: open[1].node_id,
      action: "add_foundation",
      from_value: null,
      to_value: { title: `Warm-up before ${open[1].title.split(/[.,]/)[0]}`, duration_minutes: 20 },
      reason: "A short refresher first makes this stage easier to start.",
    });
  const proposal = {
    proposal_id: `prop_preview_${Date.now()}`,
    provider: "offline",
    summary: changes.length ? `${changes.length} small changes to fit ${hours} h a week.` : "Your roadmap already fits this goal.",
    changes,
  };
  previewState.write(K.proposals, { ...previewState.read<Record<string, unknown>>(K.proposals, {}), [proposal.proposal_id]: proposal });
  return Response.json(proposal);
});

previewRoute("POST", /^\/courses\/([^/]+)\/roadmap:accept$/, ({ body }) => {
  const { proposal_id, accepted_change_indices = [] } = (body ?? {}) as { proposal_id?: string; accepted_change_indices?: number[] };
  const proposal = previewState.read<Record<string, { changes: { node_id: string; action: string; to_value: unknown }[] }>>(K.proposals, {})[proposal_id ?? ""];
  if (!proposal) return Response.json({ detail: "proposal_not_found" }, { status: 404 });
  const minutes = previewState.read<Record<string, number>>(K.minutes, {});
  accepted_change_indices.forEach((i) => {
    const c = proposal.changes[i];
    if (c?.action === "adjust_minutes" && typeof c.to_value === "number") minutes[c.node_id] = c.to_value;
  });
  previewState.write(K.minutes, minutes);
  return Response.json({ applied: accepted_change_indices.length });
});

// ---- saved syllabus (the syllabus check saves here in preview) ----
previewRoute("GET", /^\/courses\/([^/]+)\/syllabus$/, ({ match }) => {
  const saved = previewState.read<Syllabus | null>(K.syllabus(decodeURIComponent(match[1])), null);
  return saved ? Response.json(saved) : undefined;
});
async function saveSyllabus(courseId: string, body: Record<string, unknown> | FormData | null) {
  const b = (body ?? {}) as { parsed?: unknown; learning_outcomes?: Syllabus["learning_outcomes"]; assessments?: Syllabus["assessments"] };
  const before = await call<Syllabus>(`/courses/${enc(courseId)}/syllabus`).catch(() => null);
  const saved: Syllabus = {
    ...(before ?? { id: `syl_${courseId}`, syllabus_id: `syl_${courseId}`, course_id: courseId, created_at: new Date().toISOString() }),
    raw_text: JSON.stringify(b.parsed ?? {}),
    learning_outcomes: b.learning_outcomes ?? before?.learning_outcomes ?? [],
    assessments: b.assessments ?? before?.assessments ?? [],
  } as Syllabus;
  previewState.write(K.syllabus(courseId), saved);
  return Response.json(saved);
}
previewRoute("PUT", /^\/courses\/([^/]+)\/syllabus\/[^/]+$/, ({ match, body }) => saveSyllabus(decodeURIComponent(match[1]), body));
previewRoute("POST", /^\/courses\/([^/]+)\/syllabus$/, ({ match, body }) => saveSyllabus(decodeURIComponent(match[1]), body));

// ---- syllabus update: compare the saved syllabus with the roadmap's topics ----
async function diff(roadmapId: string) {
  const roadmap = await call<Roadmap>(`/roadmaps/${enc(roadmapId)}`);
  const current: Topic[] = effectiveTopics(roadmap)
    .filter((n) => n.type === "topic")
    .map((n) => ({ node_id: n.id, title: n.title, week: n.resolved_week ?? n.week }));
  const saved = await call<Syllabus>(`/courses/${enc(roadmap.course_id)}/syllabus`).catch(() => null);
  const changes: SyllabusChange[] = [];
  const next: Topic[] = [];
  if (saved) {
    const draft = restoreSavedSyllabus(saved);
    const wanted = draft.weeks.flatMap((w) =>
      w.topics.flatMap((t, i) => (t.trim() && !w.topic_details?.[i]?.hidden ? [{ title: t.trim(), week: w.week }] : [])),
    );
    if (!wanted.length) return { roadmap, current, changes, next: current };
    const left = [...current];
    const unmatched: { title: string; week: number }[] = [];
    wanted.forEach((t) => {
      const i = left.findIndex((c) => c.title === t.title);
      if (i < 0) return unmatched.push(t);
      const [c] = left.splice(i, 1);
      next.push({ ...c, week: t.week });
      if (c.week !== t.week)
        changes.push({ key: `move:${c.node_id}`, action: "update", kind: "topic", title: c.title, week: t.week, node_id: c.node_id, before_title: c.title, before_week: c.week });
    });
    unmatched.forEach((t, i) => {
      const old = left.find((c) => c.week === t.week);
      if (old) {
        left.splice(left.indexOf(old), 1);
        next.push({ ...old, title: t.title });
        changes.push({ key: `rename:${old.node_id}`, action: "update", kind: "topic", title: t.title, week: t.week, node_id: old.node_id, before_title: old.title, before_week: old.week });
      } else {
        const id = `preview-topic-${roadmapId.slice(-4)}-${i}-${t.week}`;
        next.push({ node_id: id, title: t.title, week: t.week });
        changes.push({ key: `add:${id}`, action: "add", kind: "topic", title: t.title, week: t.week, node_id: null, before_title: null, before_week: null });
      }
    });
    left.forEach((c) => changes.push({ key: `drop:${c.node_id}`, action: "drop", kind: "topic", title: c.title, week: c.week, node_id: c.node_id, before_title: c.title, before_week: c.week }));
  }
  return { roadmap, current, changes, next };
}
const schedule = { moved: [], added: [], dropped: [] };
previewRoute("GET", /^\/roadmaps\/([^/]+)\/syllabus-changes$/, async ({ match }) => {
  const id = decodeURIComponent(match[1]);
  const { changes } = await diff(id);
  return Response.json({ roadmap_id: id, changes, schedule, can_undo: previewState.read(K.undo(id), null) !== null });
});
previewRoute("POST", /^\/roadmaps\/([^/]+)\/syllabus-changes:apply$/, async ({ match, body }) => {
  const id = decodeURIComponent(match[1]);
  const accept = new Set(((body ?? {}) as { accept?: string[] }).accept ?? []);
  const { roadmap, current, changes } = await diff(id);
  let topics = [...current];
  changes.filter((c) => accept.has(c.key)).forEach((c) => {
    if (c.action === "drop") topics = topics.filter((t) => t.node_id !== c.node_id);
    else if (c.action === "update") topics = topics.map((t) => (t.node_id === c.node_id ? { ...t, title: c.title, week: c.week } : t));
    else topics.push({ node_id: c.key.slice(4), title: c.title, week: c.week });
  });
  previewState.write(K.undo(id), previewState.read(K.topics(id), current));
  previewState.write(K.topics(id), topics);
  return Response.json(roadmap);
});
previewRoute("POST", /^\/roadmaps\/([^/]+)\/syllabus-changes:undo$/, async ({ match }) => {
  const id = decodeURIComponent(match[1]);
  const prev = previewState.read<Topic[] | null>(K.undo(id), null);
  if (!prev) return Response.json({ detail: "nothing_to_undo" }, { status: 409 });
  previewState.write(K.topics(id), prev);
  previewState.write(K.undo(id), null);
  return Response.json(await call<Roadmap>(`/roadmaps/${enc(id)}`));
});
