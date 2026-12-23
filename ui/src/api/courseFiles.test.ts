// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { fileInventory, jobStatuses, rememberJob } from "./courseFiles";

const reply = (body: unknown, status = 200) => {
  const response = { ok: status < 400, status, json: async () => body };
  return { ...response, clone: () => response };
};
const saved = () =>
  JSON.parse(sessionStorage.getItem("materials.jobs:/courses/c1") || "{}");

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe("#231 My materials job tracking", () => {
  it.each([
    [404, {}],
    [503, { "Notes.pdf": "j1" }],
  ])("a %i from the job status leaves %j remembered", async (status, left) => {
    rememberJob("/courses/c1", "Notes.pdf", "j1");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url.endsWith("/sources")
          ? reply([{ id: "s1", page: 1, file_name: "Notes.pdf", kind: "material" }])
          : url.endsWith("/roadmaps")
            ? reply([])
            : reply({ detail: "unavailable" }, status),
      ),
    );
    const inventory = await fileInventory("/courses/c1");
    expect(inventory.files.map((f) => f.name)).toEqual(["Notes.pdf"]);
    expect(inventory.files[0].status).toBe("uploaded");
    expect(saved()).toEqual(left);
  });

  it("reports null on non-404 job poll failures instead of dropping the key", async () => {
    rememberJob("/courses/c1", "Notes.pdf", "j1");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => reply({ detail: "bad gateway" }, 502)),
    );
    expect(await jobStatuses("/courses/c1")).toEqual({ "Notes.pdf": null });
    expect(saved()).toEqual({ "Notes.pdf": "j1" });
  });
});

it("uses the newest roadmap even when the oldest arrives first (#640)", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/sources")) return reply([{ id: "s", page: 1, file_name: "A.pdf", kind: "material" }]);
    if (url.endsWith("/roadmaps")) return reply([
      { created_at: "2026-01-01", nodes: [{ id: "old", type: "topic" }] },
      { created_at: "2026-02-01", nodes: [] },
    ]);
    return reply([]);
  }));
  expect((await fileInventory("/courses/c1")).nodes).toEqual([]);
});
