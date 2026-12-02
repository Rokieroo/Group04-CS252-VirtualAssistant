// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { editLibrary } from "./personalLibrary";
import { json, stubFetch } from "../test/fetchStub";

beforeEach(() => sessionStorage.setItem("pathly.session", "tok"));

afterEach(() => {
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("personalLibrary API client (#295)", () => {
  it("sends PATCH to the URL-encoded concept library endpoint with state and note", async () => {
    const fetchMock = stubFetch(() => json({ ok: true }));

    await editLibrary("node/1", "src-1", { state: "pinned", note: "Key diagram" });
    expect(fetchMock).toHaveBeenCalledOnce();
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/v1/concepts/node%2F1/library");
    expect(init?.method).toBe("PATCH");
    expect(JSON.parse(String(init?.body))).toEqual({
      source_key: "src-1",
      state: "pinned",
      note: "Key diagram",
    });
  });
});
