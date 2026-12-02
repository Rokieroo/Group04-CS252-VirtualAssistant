// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { answerPlacement, setNodeKnown, startPlacement } from "./placement";
import { json, stubFetch } from "../test/fetchStub";

beforeEach(() => sessionStorage.setItem("pathly.session", "tok"));

afterEach(() => {
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("placement API client (#295)", () => {
  it("starts a placement session with URL-encoded roadmap ID", async () => {
    const fetchMock = stubFetch(() =>
      json({ id: "pl-1", roadmap_id: "rm 1", status: "active", asked: 0, max_questions: 5 }),
    );

    const state = await startPlacement("rm 1");
    expect(state.id).toBe("pl-1");
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/roadmaps/rm%201/placement"),
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("submits placement answers and returns updated state", async () => {
    const fetchMock = stubFetch(() =>
      json({ id: "pl/1", roadmap_id: "rm-1", status: "finished", asked: 1, max_questions: 5 }),
    );

    const next = await answerPlacement("pl/1", "ex-1", "Choice A");
    expect(next.status).toBe("finished");
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/v1/placements/pl%2F1/answers");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      exercise_id: "ex-1",
      response: "Choice A",
    });
  });

  it("marks or unmarks a node as known via PUT", async () => {
    const fetchMock = stubFetch(() =>
      json({ node_id: "node/1", known: "learner", changed: ["node/1"] }),
    );

    const res = await setNodeKnown("node/1", true);
    expect(res.known).toBe("learner");
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/v1/roadmap-nodes/node%2F1/known");
    expect(init?.method).toBe("PUT");
    expect(JSON.parse(String(init?.body))).toEqual({ known: true });
  });
});
