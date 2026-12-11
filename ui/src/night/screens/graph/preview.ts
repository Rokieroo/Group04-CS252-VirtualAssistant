/**
 * Preview (no backend) routes for editing prerequisites on the knowledge graph. The recorded
 * sample cannot add or remove graph edges, so the learner's edits live in previewState for this
 * tab and are laid over the recorded graph when it is read again.
 */
import { sampleRequest } from "../../../demo/sampleRequest";
import { previewRoute, previewState } from "../../data/preview";

type RawEdge = { parent_id: string; child_id: string; kind?: string; origin?: string; confidence?: number };
type Edits = { added: RawEdge[]; removed: string[] };

const key = (rid: string) => `kg.edges.${rid}`;
const read = (rid: string): Edits => previewState.read<Edits>(key(rid), { added: [], removed: [] });
const ek = (p: string, c: string) => `${p}>${c}`;

previewRoute("POST", /^\/roadmaps\/([^/]+)\/graph\/edges$/, ({ match, body }) => {
  const rid = decodeURIComponent(match[1]);
  const b = (body ?? {}) as Record<string, unknown>;
  const parent = String(b.parent_id ?? "");
  const child = String(b.child_id ?? "");
  if (!parent || !child || parent === child) return Response.json({ detail: "invalid_edge" }, { status: 422 });
  const edits = read(rid);
  const edge: RawEdge = { parent_id: parent, child_id: child, kind: "strict", origin: "user", confidence: 1 };
  edits.removed = edits.removed.filter((k) => k !== ek(parent, child));
  if (!edits.added.some((e) => ek(e.parent_id, e.child_id) === ek(parent, child))) edits.added.push(edge);
  previewState.write(key(rid), edits);
  return Response.json(edge, { status: 201 });
});

previewRoute("DELETE", /^\/roadmaps\/([^/]+)\/graph\/edges\/([^/]+)\/([^/]+)$/, ({ match }) => {
  const rid = decodeURIComponent(match[1]);
  const k = ek(decodeURIComponent(match[2]), decodeURIComponent(match[3]));
  const edits = read(rid);
  edits.added = edits.added.filter((e) => ek(e.parent_id, e.child_id) !== k);
  if (!edits.removed.includes(k)) edits.removed.push(k);
  previewState.write(key(rid), edits);
  return new Response(null, { status: 204 });
});

previewRoute("GET", /^\/roadmaps\/([^/]+)\/graph$/, ({ match, url }) => {
  const edits = read(decodeURIComponent(match[1]));
  if (!edits.added.length && !edits.removed.length) return undefined;
  return (async () => {
    const base = await sampleRequest(url.toString(), { method: "GET" });
    if (!base.ok) return base;
    const raw = (await base.json()) as { edges?: RawEdge[] } & Record<string, unknown>;
    const gone = new Set(edits.removed);
    const edges = (raw.edges ?? []).filter((e) => !gone.has(ek(e.parent_id, e.child_id)));
    for (const e of edits.added) if (!edges.some((x) => ek(x.parent_id, x.child_id) === ek(e.parent_id, e.child_id))) edges.push(e);
    return Response.json({ ...raw, edges });
  })();
});
