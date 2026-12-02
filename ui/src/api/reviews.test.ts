// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchDueReviews, submitReview } from "./reviews";
import { json, stubFetch } from "../test/fetchStub";

beforeEach(() => sessionStorage.setItem("pathly.session", "tok"));

afterEach(() => {
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("reviews API client (#295)", () => {
  it("fetches due review cards using default and custom limit query params", async () => {
    const fetchMock = stubFetch(() =>
      json([{ item_id: "item-1", prompt: "Explain Bayes rule", type: "short" }]),
    );

    const cards = await fetchDueReviews();
    expect(cards).toHaveLength(1);
    expect(String(fetchMock.mock.calls[0][0])).toContain("/api/v1/reviews/due?limit=50");

    await fetchDueReviews(10);
    expect(String(fetchMock.mock.calls[1][0])).toContain("/api/v1/reviews/due?limit=10");
  });

  it("submits review rating and optional node_id via POST", async () => {
    const fetchMock = stubFetch(() =>
      json({ item_id: "item/1", rating: 3, state: 2, scheduled_days: 4 }),
    );

    const result = await submitReview("item/1", 3, "node-7");
    expect(result.rating).toBe(3);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/v1/reviews/item%2F1");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ rating: 3, node_id: "node-7" });
  });
});
