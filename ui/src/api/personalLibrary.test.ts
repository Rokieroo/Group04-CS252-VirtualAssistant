// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  editLibrary,
  replaceLibraryItem,
  safeUrl,
  savedKey,
  savedKind,
  type LibraryItem,
} from "./personalLibrary";
import { json, stubFetch } from "../test/fetchStub";

beforeEach(() => sessionStorage.setItem("pathly.session", "tok"));

afterEach(() => {
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function makeItem(overrides: Partial<LibraryItem> = {}): LibraryItem {
  return {
    node_id: "n1",
    node_title: "Hashing",
    course_id: "c1",
    course_title: "Data Structures",
    roadmap_id: "r1",
    source_key: "pg7",
    title: "Week06_Slides.pdf",
    url: null,
    page: 7,
    state: "pinned",
    note: "Review collision resolution",
    ...overrides,
  };
}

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

describe("personalLibrary helpers (#412)", () => {
  it("accepts only http(s) URLs in safeUrl", () => {
    expect(safeUrl("https://example.org/notes")).toBe("https://example.org/notes");
    expect(safeUrl("HTTP://example.org")).toBe("HTTP://example.org");
    expect(safeUrl("javascript:alert(1)")).toBeNull();
    expect(safeUrl("data:text/html,hi")).toBeNull();
    expect(safeUrl("")).toBeNull();
    expect(safeUrl(null)).toBeNull();
  });

  it("classifies saved items consistently as external, user_material, or other", () => {
    expect(savedKind({ url: "https://example.org/a", page: null })).toBe("external");
    expect(savedKind({ url: null, page: 7 })).toBe("user_material");
    expect(savedKind({ url: "javascript:void(0)", page: 2 })).toBe("user_material");
    expect(savedKind({ url: null, page: null })).toBe("other");
  });

  it("produces collision-free keys for (node_id, source_key) pairs", () => {
    expect(savedKey({ node_id: "a:b", source_key: "c" })).not.toBe(
      savedKey({ node_id: "a", source_key: "b:c" }),
    );
  });

  it("updates matching items and removes entries with neither state nor note", () => {
    const first = makeItem();
    const second = makeItem({ source_key: "pg8", page: 8, note: "Keep me" });

    const edited = replaceLibraryItem([first, second], {
      ...first,
      state: "none",
      note: "Updated note",
    });
    expect(edited).toHaveLength(2);
    expect(edited[0]).toMatchObject({ source_key: "pg7", state: "none", note: "Updated note" });
    expect(edited[1]).toEqual(second);

    const removed = replaceLibraryItem(edited, { ...first, state: "none", note: "" });
    expect(removed).toEqual([second]);
  });
});
