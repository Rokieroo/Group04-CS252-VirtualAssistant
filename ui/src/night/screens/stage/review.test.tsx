// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it } from "vitest";
import { renderNight } from "../../test/renderNight";
import Review from "./Review";

afterEach(cleanup);
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

const card = (id: string, prompt: string) => ({
  item_id: id,
  user_id: "u1",
  node_id: "n1",
  due_at: "2026-12-10T00:00:00Z",
  stability: 0,
  difficulty: 0,
  state: 0,
  step: 0,
  prompt,
  choices: null,
  type: "short",
  source_id: "p1",
});

function setup(due: unknown) {
  const posts: { path: string; body: unknown }[] = [];
  renderNight(<Review />, {
    route: "review",
    api: (method, path, body) => {
      if (path === "/me") return { name: "Minh Anh", account_level: "university" };
      if (path === "/courses") return [];
      if (path.startsWith("/reviews/due")) return due;
      if (method === "POST" && path.startsWith("/reviews/")) {
        posts.push({ path, body });
        return { item_id: path.split("/")[2], rating: (body as { rating: number }).rating };
      }
      return undefined;
    },
  });
  return posts;
}

it("reveals with Space and rates with keys 1–4, then shows the end of the session", async () => {
  const posts = setup([card("i1", "Identify the stakeholders."), card("i2", "What is a use case?")]);
  expect(await screen.findByText("Identify the stakeholders.")).toBeTruthy();
  expect(screen.getByText("Card 1 of 2")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Good/ })).toBeNull();
  fireEvent.keyDown(document, { key: " ", code: "Space" });
  expect(await screen.findByRole("button", { name: /Good/ })).toBeTruthy();
  fireEvent.keyDown(document, { key: "3" });
  expect(await screen.findByText("What is a use case?")).toBeTruthy();
  expect(posts[0]).toEqual({ path: "/reviews/i1", body: { rating: 3, node_id: "n1" } });
  // Rating keys do nothing before the answer is shown.
  fireEvent.keyDown(document, { key: "1" });
  expect(posts).toHaveLength(1);
  fireEvent.keyDown(document, { key: " ", code: "Space" });
  await screen.findByRole("button", { name: /Again/ });
  fireEvent.keyDown(document, { key: "1" });
  expect(await screen.findByText("That’s everything due today")).toBeTruthy();
  expect(posts[1]).toEqual({ path: "/reviews/i2", body: { rating: 1, node_id: "n1" } });
});

it("says no cards are due when the queue is empty", async () => {
  setup([]);
  expect(await screen.findByText("That’s everything due today")).toBeTruthy();
  expect(screen.getByText(/No cards due/)).toBeTruthy();
});

it("shows a readable error with a retry", async () => {
  setup(new Response(JSON.stringify({ detail: "boom" }), { status: 500 }));
  await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
  expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
});

it("shows a recall card, not a blank question, for a card without a quoted exercise (#407)", async () => {
  // GET /reviews/due sends prompt "" and a placeholder type when no verified exercise backs it.
  setup([{ ...card("g1", ""), type: "mcq", source_id: null }]);
  expect(await screen.findByText("Recall what you studied for this card, then rate how well you remembered it.")).toBeTruthy();
  expect(screen.queryByText("Multiple choice")).toBeNull();
});

it("records one rating when two rating keys arrive before the re-render", async () => {
  const posts = setup([card("i1", "Identify the stakeholders."), card("i2", "What is a use case?")]);
  await screen.findByText("Identify the stakeholders.");
  fireEvent.keyDown(document, { key: " ", code: "Space" });
  const good = await screen.findByRole("button", { name: /Good/ });
  fireEvent.click(good);
  fireEvent.click(good);
  await screen.findByText("What is a use case?");
  expect(posts).toHaveLength(1);
});
