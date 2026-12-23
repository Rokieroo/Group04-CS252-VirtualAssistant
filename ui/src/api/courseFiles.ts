import { BackendError, call } from "./backend";

type CourseFile = {
  source_id: string; // its first page, to open the file at
  file_name: string;
  pages: number;
  exercise_count: number;
  stages: { title: string; status: "attached" | "suggested" }[];
};
export type Inventory = {
  files: (CourseFile & { status: string })[];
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
/** Every material file of a course with its stages: one request, plus one per remembered job. */
export async function fileInventory(path: string): Promise<Inventory> {
  const { files, reserved_names } = await call<{
    files: CourseFile[];
    reserved_names: string[];
  }>(path + "/materials");
  const statuses = await jobStatuses(path, new Set(files.map((f) => f.file_name)));
  return {
    files: files.map((f) => ({ ...f, status: statuses[f.file_name] ?? "uploaded" })),
    reservedNames: reserved_names,
  };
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
