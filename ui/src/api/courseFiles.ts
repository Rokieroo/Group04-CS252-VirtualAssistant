import { latestRoadmap } from "./latestRoadmap";
import { BackendError, call } from "./backend";
import { fetchExerciseReview } from "./exercises";
import { nodeMaterials } from "./materials";
import type { Roadmap } from "./types";

export type FilePage = {
  id: string;
  number: number;
  links: { node_id: string; confidence: number; needs_review: boolean }[];
};
type CourseFile = {
  name: string;
  pages: FilePage[];
  exercise_count: number;
  status: string;
};
export type Inventory = {
  nodes: { id: string; title: string }[];
  files: CourseFile[];
  reservedNames: string[];
};
type Jobs = Record<string, string>;
function jobs(path: string): Jobs {
  try {
    return (
      JSON.parse(sessionStorage.getItem("materials.jobs:" + path) || "{}") ?? {}
    );
  } catch {
    return {};
  }
}
export function rememberJob(path: string, name: string, id?: string) {
  const saved = jobs(path);
  if (id) saved[name] = id;
  else delete saved[name];
  try {
    sessionStorage.setItem("materials.jobs:" + path, JSON.stringify(saved));
  } catch {
    /* storage unavailable */
  }
}
export async function fileInventory(path: string): Promise<Inventory> {
  const sources = await call<
    { id: string; page: number; file_name: string; kind: string }[]
  >(path + "/sources");
  const files = new Map<string, CourseFile>();
  const pages = new Map<string, FilePage>();
  const reservedNames = sources
    .filter((s) => s.kind !== "material")
    .map((s) => s.file_name);
  for (const source of sources.filter((s) => s.kind === "material")) {
    const file = files.get(source.file_name) ?? {
      name: source.file_name,
      pages: [],
      exercise_count: 0,
      status: "uploaded",
    };
    const page: FilePage = { id: source.id, number: source.page, links: [] };
    file.pages.push(page);
    pages.set(source.id, page);
    files.set(file.name, file);
  }
  if (!files.size) return { nodes: [], files: [], reservedNames };
  const latest = latestRoadmap(await call<Roadmap[]>(path + "/roadmaps"));
  const nodes = latest?.nodes.filter((n) => n.type === "topic") ?? [];
  const counted = new Set<string>();
  for (let start = 0; start < nodes.length; start += 4) {
    await Promise.all(
      nodes.slice(start, start + 4).map(async (node) => {
        const mappings = await nodeMaterials(node.id);
        for (const file of mappings)
          for (const page of file.pages)
            pages
              .get(page.source_id)
              ?.links.push({
                node_id: node.id,
                confidence: page.confidence,
                needs_review: file.status === "suggested",
              });
        if (!mappings.some((f) => f.status === "attached")) return;
        for (const exercise of await fetchExerciseReview(node.id)) {
          const file = files.get(exercise.citation.title);
          if (file && !counted.has(exercise.id)) {
            file.exercise_count++;
            counted.add(exercise.id);
          }
        }
      }),
    );
  }
  const statuses = await jobStatuses(path, new Set(files.keys()));
  for (const [name, status] of Object.entries(statuses))
    if (status != null) files.get(name)!.status = status;
  return { nodes, files: [...files.values()], reservedNames };
}
/**
 * The status of each remembered mapping job, by file name: GET /jobs/{id} only, so it is cheap
 * to poll. With `names`, a job whose file is gone is forgotten.
 */
export async function jobStatuses(
  path: string,
  names?: Set<string>,
): Promise<Record<string, string | null>> {
  const out: Record<string, string | null> = {};
  await Promise.all(
    Object.entries(jobs(path)).map(async ([name, id]) => {
      if (names && !names.has(name)) return rememberJob(path, name);
      try {
        out[name] = (
          await call<{ status: string }>("/jobs/" + encodeURIComponent(id))
        ).status;
      } catch (e) {
        // An expired or foreign job id must not hide the whole file list.
        // Other failures keep the id and report null so polling keeps trying instead of reloading the list.
        if (e instanceof BackendError && e.status === 404) rememberJob(path, name);
        else out[name] = null;
      }
    }),
  );
  return out;
}
export async function assignPage(page: FilePage, target: string) {
  const decide = (node: string, attached: boolean) =>
    call(
      "/roadmap-nodes/" +
        encodeURIComponent(node) +
        "/materials/" +
        encodeURIComponent(page.id),
      { method: "PUT", body: JSON.stringify({ attached }) },
    );
  if (target) await decide(target, true);
  for (const link of page.links)
    if (link.node_id !== target) await decide(link.node_id, false);
}
