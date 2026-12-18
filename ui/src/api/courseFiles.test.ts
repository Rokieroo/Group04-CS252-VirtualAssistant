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
