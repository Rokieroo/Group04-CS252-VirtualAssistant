// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { installSampleTransport } from "./backend";
import { postSource } from "./uploads";

const LOST = {
  code: "upload_loses_work",
  answers: 2,
  removed_quotes: 1,
  review_cards: 0,
  notes: 0,
  stages: ["Merge sort"],
};
let sent: { path: string; confirmed: boolean }[];
let confirm: ReturnType<typeof vi.fn<(question?: string) => boolean>>;

/** Answers uploads like the server: work at stake is refused until the learner agrees. */
function serve(detail: unknown = LOST) {
  installSampleTransport(async (url, init) => {
    const confirmed = (init!.body as FormData).get("confirm_loss") === "true";
    sent.push({ path: new URL(url).pathname, confirmed });
    return confirmed
      ? Response.json({ file_name: "exam.pdf", pages: 2 }, { status: 201 })
      : Response.json({ detail }, { status: 409 });
  }, true);
}
function exam() {
  const form = new FormData();
  form.append("file", new File(["x"], "exam.pdf"));
  return form;
}

beforeEach(() => {
  sent = [];
  confirm = vi.fn(() => true);
  vi.stubGlobal("confirm", confirm);
  document.documentElement.lang = "en";
});
afterEach(() => {
  installSampleTransport();
  vi.unstubAllGlobals();
});

it("asks with what would be lost, then replaces the file on a yes", async () => {
  serve();
  expect(await postSource("c 1", exam())).toEqual({ file_name: "exam.pdf", pages: 2 });
  expect(confirm.mock.calls).toEqual([
    [
      "The new version of exam.pdf no longer has some of what you worked on. " +
        "Replacing it loses: 2 saved answers, 1 removed quote, its place on “Merge sort”. Replace it anyway?",
    ],
  ]);
  expect(sent).toEqual([
    { path: "/api/v1/courses/c%201/sources", confirmed: false },
    { path: "/api/v1/courses/c%201/sources", confirmed: true },
  ]);
});

it("keeps the old version on a no, and says so", async () => {
  serve();
  confirm.mockReturnValue(false);
  await expect(postSource("c1", exam())).rejects.toThrow("Kept the old version of exam.pdf.");
  expect(sent).toHaveLength(1);
});

it("asks in the language of the page", async () => {
  serve({ ...LOST, answers: 0, stages: [], review_cards: 3, notes: 1 });
  document.documentElement.lang = "vi";
  confirm.mockReturnValue(false);
  await expect(postSource("c1", exam())).rejects.toThrow("Đã giữ bản cũ của exam.pdf.");
  expect(confirm.mock.calls[0][0]).toContain("bạn sẽ mất: 1 trích dẫn bạn đã gỡ, 3 thẻ ôn tập, 1 ghim hoặc ghi chú.");
});

it.each([["upload_in_progress"], [{ code: "something_else" }]])("passes on any other refusal (%o)", async (detail) => {
  serve(detail);
  await expect(postSource("c1", exam())).rejects.toMatchObject({ status: 409 });
  expect(confirm).not.toHaveBeenCalled();
});

it.each([
  ["a large file while Pathly answers", 5_000_000, true, 413, "refused_size"],
  ["a large file while Pathly is away", 5_000_000, false, 0, "unreachable"],
  ["a small file while Pathly answers", 1, true, 0, "unreachable"],
])("tells a file the host refused from a lost connection: %s (#634)", async (_, size, up, status, code) => {
  installSampleTransport(async (url) => {
    if (up && url.endsWith("/health")) return Response.json({ status: "ok" });
    throw new TypeError("Failed to fetch"); // what the browser reports for a reply without CORS
  }, true);
  const form = new FormData();
  form.append("file", new File([new Uint8Array(size)], "slides.pdf"));
  await expect(postSource("c1", form)).rejects.toMatchObject({ status, code });
});
