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
  // The key listener attaches in an effect after the card paints; Space is idempotent once shown.
  await waitFor(() => {
    fireEvent.keyDown(document, { key: " ", code: "Space" });
    expect(screen.getByRole("button", { name: /Good/ })).toBeTruthy();
  });
  fireEvent.keyDown(document, { key: "3" });
  expect(await screen.findByText("What is a use case?")).toBeTruthy();
  expect(posts[0]).toEqual({ path: "/reviews/i1", body: { rating: 3, node_id: "n1" } });
  // Rating keys do nothing before the answer is shown.
  fireEvent.keyDown(document, { key: "1" });
  expect(posts).toHaveLength(1);
  await waitFor(() => {
    fireEvent.keyDown(document, { key: " ", code: "Space" });
    expect(screen.getByRole("button", { name: /Again/ })).toBeTruthy();
  });
  fireEvent.keyDown(document, { key: "1" });
  expect(await screen.findByText("That’s everything due today")).toBeTruthy();
  expect(posts[1]).toEqual({ path: "/reviews/i2", body: { rating: 1, node_id: "n1" } });
});

it("moves the focus to the answer, then to the next card, and reads out the rating (#633)", async () => {
  setup([card("i1", "Identify the stakeholders."), card("i2", "What is a use case?")]);
  fireEvent.click(await screen.findByRole("button", { name: /^Show answer/ }));
  expect(document.activeElement).toBe(screen.getByRole("group", { name: "Answer" }));
  fireEvent.click(screen.getByRole("button", { name: /^Good/ }));
  expect(await screen.findByText("What is a use case?")).toBeTruthy();
  expect(document.activeElement).toBe(screen.getByRole("article", { name: "Card 2 of 2" }));
  expect(screen.getByText("Rated. 1 card left.").getAttribute("role")).toBe("status");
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
  expect(screen.queryByText("Multiple Choice")).toBeNull();
});

it("records one rating when two rating keys arrive before the re-render", async () => {
  const posts = setup([card("i1", "Identify the stakeholders."), card("i2", "What is a use case?")]);
  await screen.findByText("Identify the stakeholders.");
  await waitFor(() => {
    fireEvent.keyDown(document, { key: " ", code: "Space" });
    expect(screen.getByRole("button", { name: /Good/ })).toBeTruthy();
  });
  const good = screen.getByRole("button", { name: /Good/ });
  fireEvent.click(good);
  fireEvent.click(good);
  await screen.findByText("What is a use case?");
  expect(posts).toHaveLength(1);
});

it("resolves a card's stage and source page from the course that owns it, not the selected one", async () => {
  const rm = (id: string, course: string, nodes: [string, string][]) => ({
    id,
    roadmap_id: id,
    course_id: course,
    user_id: "u1",
    title: course,
    created_at: "2026-11-01T00:00:00Z",
    nodes: nodes.map(([nid, title]) => ({ id: nid, roadmap_id: id, type: "topic", kind: "topic", title, week: 1, status: "available", gate_locked: false })),
  });
  renderNight(<Review />, {
    route: "review",
    api: (_m, path) => {
      if (path === "/me") return { name: "Minh Anh", account_level: "university" };
      if (path === "/courses") return [{ id: "c1", title: "Algorithms" }, { id: "c2", title: "Databases" }];
      if (path === "/courses/c1/roadmaps") return [rm("r1", "c1", [["n1", "Merge sort"]])];
      if (path === "/courses/c2/roadmaps") return [rm("r2", "c2", [["n9", "Normal forms"]])];
      if (path === "/courses/c1/sources") return [{ id: "p1", file_name: "algo.pdf", kind: "material", page: 3, text: "Merging is linear." }];
      if (path === "/courses/c2/sources") return [{ id: "p9", file_name: "db.pdf", kind: "material", page: 7, text: "3NF removes transitive dependencies." }];
      if (path.startsWith("/reviews/due")) return [{ ...card("i9", ""), node_id: "n9", source_id: "p9" }];
      return undefined;
    },
  });
  expect(await screen.findByText(/Normal forms/, { selector: ".q" })).toBeTruthy();
  fireEvent.keyDown(document, { key: " ", code: "Space" });
  expect(await screen.findByText("3NF removes transitive dependencies.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "db.pdf · p.7" }));
  expect(await screen.findByLabelText("db.pdf, page 7")).toBeTruthy();
  expect(screen.queryByText("This source page could not be found.")).toBeNull();
});

it("shows the offline state when a rating cannot reach the server, keeps the card, and clears it back online", async () => {
  let down = true;
  const posts: string[] = [];
  renderNight(<Review />, {
    route: "review",
    api: (method, path) => {
      if (path === "/me") return { name: "Minh Anh", account_level: "university" };
      if (path === "/courses") return [];
      if (path.startsWith("/reviews/due")) return [card("i1", "Identify the stakeholders."), card("i2", "What is a use case?")];
      if (method === "POST" && path.startsWith("/reviews/")) {
        if (down) throw new TypeError("Failed to fetch");
        posts.push(path);
        return { item_id: "i1", rating: 3 };
      }
      return undefined;
    },
  });
  expect(await screen.findByText("Identify the stakeholders.")).toBeTruthy();
  expect(screen.queryByText("You’re offline.")).toBeNull();
  fireEvent.keyDown(document, { key: " ", code: "Space" });
  fireEvent.click(await screen.findByRole("button", { name: /Good/ }));
  expect(await screen.findByText("You’re offline.")).toBeTruthy();
  // The card stays: nothing was saved, so the learner rates it again once back online.
  expect(screen.getByText("Identify the stakeholders.")).toBeTruthy();
  expect(screen.getByText("Card 1 of 2")).toBeTruthy();
  down = false;
  fireEvent(window, new Event("online"));
  await waitFor(() => expect(screen.queryByText("You’re offline.")).toBeNull());
  fireEvent.click(screen.getByRole("button", { name: /Good/ }));
  expect(await screen.findByText("What is a use case?")).toBeTruthy();
  expect(posts).toEqual(["/reviews/i1"]);
});

it("shows the offline state when the browser goes offline", async () => {
  setup([card("i1", "Identify the stakeholders.")]);
  expect(await screen.findByText("Identify the stakeholders.")).toBeTruthy();
  fireEvent(window, new Event("offline"));
  expect(await screen.findByText("You’re offline.")).toBeTruthy();
});

const roadmapOf = (id: string, course: string, created: string, nodes: [string, string][]) => ({
  id,
  roadmap_id: id,
  course_id: course,
  user_id: "u1",
  title: course,
  created_at: created,
  nodes: nodes.map(([nid, title]) => ({ id: nid, roadmap_id: id, type: "topic", kind: "topic", title, week: 1, status: "available", gate_locked: false })),
});

it("keeps a failed lookup of the other courses retryable instead of treating it as empty", async () => {
  let fail = true;
  renderNight(<Review />, {
    route: "review",
    api: (_m, path) => {
      if (path === "/me") return { name: "Minh Anh", account_level: "university" };
      if (path === "/courses") return [{ id: "c1", title: "Algorithms" }, { id: "c2", title: "Databases" }];
      if (path === "/courses/c1/roadmaps") return [roadmapOf("r1", "c1", "2026-11-01T00:00:00Z", [["n1", "Merge sort"]])];
      if (path === "/courses/c2/roadmaps") return fail ? Response.json({ detail: "Server unavailable" }, { status: 503 }) : [roadmapOf("r2", "c2", "2026-11-01T00:00:00Z", [["n9", "Normal forms"]])];
      if (path.startsWith("/reviews/due")) return [{ ...card("i9", ""), node_id: "n9", source_id: null }];
      return undefined;
    },
  });
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toMatch(/Could not load this card’s stage from your other courses/);
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText(/Normal forms/, { selector: ".q" })).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("names a stage from an older roadmap without linking to a stage the route cannot open", async () => {
  renderNight(<Review />, {
    route: "review",
    api: (_m, path) => {
      if (path === "/me") return { name: "Minh Anh", account_level: "university" };
      if (path === "/courses") return [{ id: "c1", title: "Algorithms" }, { id: "c2", title: "Databases" }];
      if (path === "/courses/c1/roadmaps") return [roadmapOf("r1", "c1", "2026-11-01T00:00:00Z", [["n1", "Merge sort"]])];
      if (path === "/courses/c2/roadmaps")
        return [roadmapOf("r2old", "c2", "2026-10-01T00:00:00Z", [["n8", "Keys and indexes"]]), roadmapOf("r2", "c2", "2026-11-01T00:00:00Z", [["n9", "Normal forms"]])];
      if (path.startsWith("/reviews/due")) return [{ ...card("i8", ""), node_id: "n8", source_id: null }, { ...card("i9", ""), node_id: "n9", source_id: null }];
      if (path.startsWith("/reviews/")) return { item_id: path.split("/")[2], rating: 3 };
      return undefined;
    },
  });
  expect(await screen.findByText(/Keys and indexes/, { selector: ".q" })).toBeTruthy();
  expect(screen.getByText("Keys and indexes", { selector: ".chip" })).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Keys and indexes" })).toBeNull();
  fireEvent.keyDown(document, { key: " ", code: "Space" });
  fireEvent.keyDown(document, { key: "3" });
  expect(await screen.findByText(/Normal forms/, { selector: ".q" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Normal forms" }).getAttribute("href")).toBe("#stage/n9");
});
