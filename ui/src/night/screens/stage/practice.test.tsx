// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it } from "vitest";
import { renderNight } from "../../test/renderNight";
import Stage from "./Stage";

afterEach(cleanup);
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

type Call = { method: string; path: string; body: unknown };
const own = (id: string, over: object = {}) => ({
  id,
  origin: "user_material",
  location: `Exercise ${id}:`,
  type: "short",
  prompt: `Question ${id}?`,
  choices: [],
  citation: { source_id: "p1", resource_id: null, title: "exam.pdf", page: 2, url: null, institution: null, license: "private" },
  ...over,
});
const catalog = (id: string, over: object = {}) =>
  own(id, { origin: "catalog", citation: { source_id: null, resource_id: "r1", title: "MIT 6.006", page: null, url: "https://ocw.mit.edu/x", institution: "MIT", license: "CC-BY-SA-4.0" }, ...over });

/** The Practice tab of stage n1 with `exercises`; `over` answers a call first. */
async function practice(exercises: object[], over: (m: string, p: string, b: unknown) => unknown = () => undefined, node: object = {}, level = "university") {
  const calls: Call[] = [];
  renderNight(<Stage arg="n1" />, {
    route: "stage",
    api: (method, path, body) => {
      calls.push({ method, path, body });
      const o = over(method, path, body);
      if (o !== undefined) return o;
      if (path === "/me") return { name: "Minh Anh", account_level: level };
      if (path === "/courses") return [{ id: "c1", title: "Algorithms", code: "CS163" }];
      if (path === "/courses/c1/roadmaps")
        return [{ id: "r1", roadmap_id: "r1", course_id: "c1", user_id: "u1", title: "CS163", created_at: "2026-11-01T00:00:00Z", nodes: [{ id: "n1", roadmap_id: "r1", type: "topic", kind: "topic", title: "Merge sort", week: 4, status: "available", gate_locked: false, ...node }] }];
      if (path === "/roadmap-nodes/n1/exercises") return { node_id: "n1", count: exercises.length, total: exercises.length, exercises };
      if (path === "/roadmap-nodes/n1/exercise-pointers") return { pointers: [] };
      if (path === "/roadmap-nodes/n1/materials") return { node_id: "n1", files: [] };
      if (path.endsWith("/attempts") && method === "POST") return { id: "a", exercise_id: path.split("/")[4], mode: "auto", correct: false, source_answer: "O(n)", solution_ref: null };
      if (path.endsWith("/reviews") && method === "POST") return { item_id: path.split("/")[4], rating: (body as { rating: number }).rating };
      return undefined;
    },
  });
  fireEvent.click(await screen.findByRole("tab", { name: /Practice|Luyện tập/ }));
  const posts = (end: string) => calls.filter((c) => c.method === "POST" && c.path.endsWith(end));
  return { calls, posts };
}
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const card = () => screen.getByRole("article");
const dontKnow = async () => {
  fireEvent.click(await screen.findByRole("button", { name: "I don’t know" }));
  await screen.findByRole("group", { name: "Answer" });
};

it("shows one card at a time with progress, brings Again back, and ends with a summary", async () => {
  const { posts } = await practice([own("1"), own("2")]);
  expect(await screen.findByText("Question 1?")).toBeTruthy();
  expect(screen.queryByText("Question 2?")).toBeNull();
  expect(screen.getByText("Card 1 of 2")).toBeTruthy();

  await dontKnow();
  fireEvent.click(button(/^Again/));
  expect(await screen.findByText("Question 2?")).toBeTruthy();
  expect(screen.getByText("Card 2 of 2")).toBeTruthy();
  await dontKnow();
  fireEvent.click(button(/^Good/));

  // Card 1 comes back: it was attempted, so the learner thinks and flips, and nothing is marked again.
  expect(await screen.findByText("Question 1?")).toBeTruthy();
  expect(screen.getByText("Once more · 1 left")).toBeTruthy();
  expect(screen.getByRole("progressbar", { name: "Cards finished" }).getAttribute("aria-valuenow")).toBe("50");
  expect(screen.queryByRole("textbox", { name: "Your answer" })).toBeNull();
  fireEvent.click(button(/^Show answer/));
  fireEvent.click(await screen.findByRole("button", { name: /^Easy/ }));

  const summary = await screen.findByTestId("deck-summary");
  expect(summary.textContent).toContain("You went through 2 cards.");
  for (const line of ["Again · 1", "Hard · 0", "Good · 1", "Easy · 0"]) expect(within(summary).getByText(line)).toBeTruthy();
  expect(within(summary).getByRole("link", { name: "Review" }).getAttribute("href")).toBe("#review");
  expect(document.activeElement).toBe(summary);
  expect(posts("/attempts")).toHaveLength(2);
  expect(posts("/reviews").map((c) => [c.path, c.body])).toEqual([
    ["/roadmap-nodes/n1/exercises/1/reviews", { rating: 1 }],
    ["/roadmap-nodes/n1/exercises/2/reviews", { rating: 3 }],
    ["/roadmap-nodes/n1/exercises/1/reviews", { rating: 4 }],
  ]);

  fireEvent.click(button("Go through them again"));
  expect(await screen.findByText("Card 1 of 2")).toBeTruthy();
  expect(document.activeElement).toBe(card());
});

it("flips only after an attempt, and shows the source's own answer with its citation", async () => {
  const { posts } = await practice([own("1", { type: "mcq", choices: ["O(1)", "O(n)"] })], (m, p, b) => {
    if (m === "POST" && p.endsWith("/attempts")) return { id: "a", exercise_id: "1", mode: "auto", correct: false, source_answer: "B", solution_ref: "Every element moves once." };
    if (m === "POST" && p.endsWith("/hints")) return { level: (b as { level: number }).level, content: "Think about each element.", refused: false, reason: null, citation: null };
    return undefined;
  });
  expect(await screen.findByText("Question 1?")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Show answer/ })).toBeNull();
  expect(screen.queryByRole("group", { name: "How well did you know it?" })).toBeNull();
  fireEvent.keyDown(card(), { key: " ", code: "Space" });
  expect(screen.queryByRole("group", { name: "Answer" })).toBeNull();

  // Two hints; the third step of the ladder is the answer itself, reached by answering.
  fireEvent.click(button("Hint · 1/2"));
  fireEvent.click(await screen.findByRole("button", { name: "Hint · 2/2" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: /^Hint/ })).toBeNull());

  fireEvent.click(screen.getByRole("radio", { name: /O\(1\)/ }));
  fireEvent.click(button("Submit answer"));
  const back = await screen.findByRole("group", { name: "Answer" });
  expect(posts("/attempts")[0].body).toEqual({ response: "O(1)" });
  expect(back.textContent).toContain("Your answer: O(1) Not correct yet.");
  expect(within(back).getByText("B. O(n)")).toBeTruthy();
  expect(within(back).getByText("Every element moves once.")).toBeTruthy();
  fireEvent.click(within(back).getByRole("button", { name: "exam.pdf · p.2" }));
  expect(await screen.findByRole("dialog")).toBeTruthy();
});

it("says when the source prints no answer and links to its page; a catalog rating stays in the session", async () => {
  const opened: unknown[] = [];
  window.open = ((url: string) => (opened.push(url), null)) as typeof window.open;
  const { posts } = await practice([catalog("1"), catalog("2", { prompt: null })], (m, p) =>
    m === "POST" && p.endsWith("/attempts") ? { id: "a", exercise_id: "1", mode: "self_check", correct: null, source_answer: null, solution_ref: null } : undefined,
  );
  await dontKnow();
  expect(screen.getByText(/The source prints no answer here/)).toBeTruthy();
  fireEvent.click(within(screen.getByRole("group", { name: "Answer" })).getByRole("button", { name: "MIT 6.006" }));
  expect(opened).toEqual(["https://ocw.mit.edu/x"]);
  expect(screen.getByText("This rating only counts in this session.")).toBeTruthy();
  fireEvent.click(button(/^Good/));
  // A link-only source: we hold neither its text nor its answer.
  expect(await screen.findByText("Exercise 2: Do this exercise on its own page.")).toBeTruthy();
  await dontKnow();
  expect(screen.getByText(/license does not let us copy/)).toBeTruthy();
  fireEvent.click(button(/^Good/));
  expect((await screen.findByTestId("deck-summary")).textContent).not.toContain("come back in Review");
  expect(posts("/reviews")).toEqual([]);
});

it("works with the keyboard alone, moves the focus with each step and reads out what happened", async () => {
  const user = userEvent.setup();
  const { posts } = await practice([own("1"), own("2")]);
  await user.type(await screen.findByRole("textbox", { name: "Your answer" }), "1 2{Enter}");
  const back = await screen.findByRole("group", { name: "Answer" });
  expect(posts("/attempts")[0].body).toEqual({ response: "1 2" }); // digits and Space typed, not taken as keys
  expect(document.activeElement).toBe(back);
  await user.keyboard("1");
  expect(await screen.findByText("Question 2?")).toBeTruthy();
  expect(document.activeElement).toBe(card());
  expect(card().getAttribute("aria-label")).toBe("Card 2 of 2");
  expect(document.getElementById(card().getAttribute("aria-describedby")!)?.textContent).toBe("Question 2?");
  expect(screen.getByText("This card comes back before the end. 2 cards left.").getAttribute("role")).toBe("status");

  // Space on a focused button presses that button.
  button("I don’t know").focus();
  await user.keyboard(" ");
  await screen.findByRole("group", { name: "Answer" });
  await user.keyboard("3");
  expect(await screen.findByText("Question 1?")).toBeTruthy();
  await user.keyboard(" ");
  await screen.findByRole("group", { name: "Answer" });
  await user.keyboard("4");
  expect(await screen.findByTestId("deck-summary")).toBeTruthy();
  expect(posts("/reviews").map((c) => (c.body as { rating: number }).rating)).toEqual([1, 3, 4]);
});

it("takes keys only while the focus is in the card", async () => {
  const { posts } = await practice([own("1")]);
  await dontKnow();
  fireEvent.keyDown(document.body, { key: "3" });
  expect(posts("/reviews")).toEqual([]);
});

it("keeps the card and what was typed while offline, and saves once back online", async () => {
  let down = true;
  await practice([own("1")], (m) => {
    if (m === "POST" && down) throw new TypeError("Failed to fetch");
    return undefined;
  });
  const field = (await screen.findByRole("textbox", { name: "Your answer" })) as HTMLInputElement;
  fireEvent.change(field, { target: { value: "half done" } });
  fireEvent.click(button("Submit answer"));
  expect(await screen.findByText("You’re offline.")).toBeTruthy();
  expect(field.value).toBe("half done");
  down = false;
  fireEvent(window, new Event("online"));
  await waitFor(() => expect(screen.queryByText("You’re offline.")).toBeNull());
  await waitFor(() => expect((button("Submit answer") as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(button("Submit answer"));
  await screen.findByRole("group", { name: "Answer" });

  down = true;
  fireEvent.click(button(/^Good/));
  expect(await screen.findByText("You’re offline.")).toBeTruthy();
  expect(screen.getByText("Question 1?")).toBeTruthy();
});

it("shows an error on the card when a rating fails, and keeps the card", async () => {
  await practice([own("1")], (m, p) => (m === "POST" && p.endsWith("/reviews") ? Response.json({ detail: "Exercise not found" }, { status: 404 }) : undefined));
  await dontKnow();
  fireEvent.click(button(/^Good/));
  expect((await within(screen.getByTestId("deck")).findByRole("alert")).textContent).toContain("Exercise not found");
  expect(screen.getByText("Question 1?")).toBeTruthy();
});

it("shows loading, then a retry when the exercises cannot be read, then the empty state", async () => {
  let reply: () => unknown = () => new Promise(() => {});
  let release!: (v: unknown) => void;
  const held = new Promise((r) => (release = r));
  reply = () => held;
  await practice([], (_m, p) => (p === "/roadmap-nodes/n1/exercises" ? reply() : undefined));
  expect(screen.getByRole("tabpanel", { name: "Practice" }).querySelector('[aria-busy="true"]')).toBeTruthy();
  release(Response.json({ detail: "exercises unavailable" }, { status: 500 }));
  const panel = within(screen.getByRole("tabpanel", { name: "Practice" }));
  const alert = (await panel.findByText("exercises unavailable")).closest('[role="alert"]') as HTMLElement;
  reply = () => ({ node_id: "n1", count: 0, total: 0, exercises: [] });
  fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
  expect(await panel.findByText("No cited exercises for this stage yet")).toBeTruthy();
});

it("keeps an answer being typed when another quote is restored, and moves on when its own is removed", async () => {
  let removed = ["1"];
  const all = [own("1"), own("2"), own("3")];
  await practice([], (m, p, b) => {
    if (p === "/roadmap-nodes/n1/exercises") {
      const exercises = all.filter((e) => !removed.includes(e.id));
      return { node_id: "n1", count: exercises.length, total: exercises.length, exercises };
    }
    if (p === "/roadmap-nodes/n1/exercises:review") return { node_id: "n1", exercises: all.map((e) => ({ ...e, answer: null, removed: removed.includes(e.id) })) };
    if (m === "PUT") {
      const id = p.split("/")[4];
      removed = (b as { removed: boolean }).removed ? [...removed, id] : removed.filter((x) => x !== id);
      return { ...own(id), answer: null, removed: removed.includes(id) };
    }
    return undefined;
  });
  const field = (await screen.findByRole("textbox", { name: "Your answer" })) as HTMLInputElement;
  fireEvent.change(field, { target: { value: "half done" } });
  fireEvent.click(await screen.findByRole("button", { name: "Restore" }));
  expect(await screen.findByText("Card 1 of 3")).toBeTruthy();
  expect(screen.getByRole("textbox", { name: "Your answer" })).toBe(field);
  expect(field.value).toBe("half done");
  fireEvent.click(screen.getByTestId("remove-quote-btn"));
  expect(await screen.findByText("Card 1 of 2")).toBeTruthy();
  expect(screen.queryByText("Question 2?", { selector: ".q" })).toBeNull();
});

it("lists a milestone's exercises as test questions, with two hints and no solution", async () => {
  const { posts } = await practice(
    [own("1")],
    (m, p, b) => {
      if (m === "POST" && p.endsWith("/attempts")) return { id: "a", exercise_id: "1", mode: "auto", correct: false, source_answer: null, solution_ref: null };
      if (m === "POST" && p.endsWith("/hints")) return { level: (b as { level: number }).level, content: `Hint text ${(b as { level: number }).level}`, refused: false, reason: null, citation: null };
      return undefined;
    },
    { type: "milestone", kind: "milestone" },
  );
  expect(await screen.findByTestId("exercise-row")).toBeTruthy();
  expect(screen.queryByTestId("deck")).toBeNull();
  expect(screen.queryByRole("button", { name: "I don’t know" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Hint · 1/2", hidden: true }));
  fireEvent.click(await screen.findByRole("button", { name: "Hint · 2/2", hidden: true }));
  expect(await screen.findByText("Hint text 2")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Your answer"), { target: { value: "x" } });
  fireEvent.click(screen.getByRole("button", { name: "Submit answer", hidden: true }));
  expect(await screen.findByText("Not correct yet.")).toBeTruthy();
  expect(posts("/hints").map((c) => c.body)).toEqual([{ level: 1 }, { level: 2 }]);
  expect(posts("/reviews")).toEqual([]);
});

it("plays AI questions as cards of this session only: Again returns one, and nothing is stored", async () => {
  const q = (n: number) => ({ level: "apply", prompt: `AI ${n}?`, choices: ["Yes", "No"], choice_explanations: ["Not here.", "Right."], correct_index: 1, explanation: "Because.", source_id: "p1", source_ref: "exam.pdf", source_page: 2, quote: "q" });
  const { calls } = await practice([], (m, p) => (m === "POST" && p.endsWith("practice:generate") ? { node_id: "n1", provider: "offline", fallback_reason: null, questions: [q(1), q(2)] } : undefined));
  fireEvent.click(await screen.findByRole("button", { name: "Create practice questions" }));
  const deck = within(await screen.findByTestId("ai-practice-deck"));
  expect(screen.getByTestId("practice-basic-check-notice")).toBeTruthy();
  expect(deck.getByText("Apply")).toBeTruthy();
  fireEvent.click(deck.getByRole("radio", { name: /Yes/ }));
  fireEvent.click(deck.getByRole("button", { name: "Submit answer" }));
  expect((await deck.findByTestId("wrong-choice-explanation")).textContent).toContain("Not here.");
  expect(deck.getByRole("button", { name: "exam.pdf · p.2" })).toBeTruthy();
  fireEvent.click(deck.getByRole("button", { name: /^Again/ }));
  expect(await deck.findByText("AI 2?")).toBeTruthy();
  fireEvent.click(deck.getByRole("button", { name: "I don’t know" }));
  expect(await deck.findByText("Answer: No")).toBeTruthy();
  fireEvent.click(deck.getByRole("button", { name: /^Good/ }));
  expect(await deck.findByText("AI 1?")).toBeTruthy();
  fireEvent.click(deck.getByRole("button", { name: /^Show answer/ }));
  fireEvent.click(await deck.findByRole("button", { name: /^Good/ }));
  expect(await deck.findByTestId("deck-summary")).toBeTruthy();
  expect(calls.filter((c) => c.method === "POST" && c.path.startsWith("/roadmap-nodes") && !c.path.endsWith("practice:generate"))).toEqual([]);
});

it("rates an exercise pointer through its own route and shows when it is due again (#227)", async () => {
  const pointer = { id: "ptr", provider: "OpenStax", title: "Intro", url: "https://openstax.org/x", section: "chapter 2", exercises: "the Review Questions", license: "CC", license_name: "CC", license_url: null, no_ai_ingest: true, review: null };
  const { posts } = await practice([], (m, p, b) => {
    if (p === "/roadmap-nodes/n1/exercise-pointers") return { pointers: [pointer] };
    if (m === "POST" && p.endsWith("/exercise-pointers/ptr/reviews"))
      return { ...pointer, review: { rating: (b as { rating: number }).rating, reviewed_at: "2026-12-23T00:00:00Z", due_at: "2026-12-30T12:00:00Z" } };
    return undefined;
  });
  const row = await screen.findByTestId("pointer-row");
  fireEvent.click(within(row).getByText("Done? Rate how it went"));
  fireEvent.click(within(row).getByRole("button", { name: /^Good/, hidden: true }));
  expect(await within(row).findByText("Rated. Due again 30 Dec 2026")).toBeTruthy();
  expect(posts("/reviews").map((c) => [c.path, c.body])).toEqual([["/roadmap-nodes/n1/exercise-pointers/ptr/reviews", { rating: 3 }]]);
});

it("speaks Vietnamese to a K-12 learner", async () => {
  await practice([own("1")], undefined, {}, "k12");
  expect(await screen.findByText("Thẻ 1/1")).toBeTruthy();
  fireEvent.click(button("Tôi không biết"));
  expect(await screen.findByText("Đáp án của nguồn")).toBeTruthy();
  expect(screen.getByRole("group", { name: "Bạn nhớ câu này đến mức nào?" })).toBeTruthy();
});

it("formats nested LaTeX fractions in AI practice cards (#708)", async () => {
  const q = {
    level: "apply",
    prompt: "Compute $\\frac{\\sqrt{x}}{2}$ and $\\frac{1}{2^{n}}$.",
    choices: ["A", "B"],
    choice_explanations: ["Wrong because $\\frac{\\sqrt{x}}{2} \\le x$.", "Right."],
    correct_index: 1,
    explanation: "Result is $\\frac{\\sqrt{x}}{2}$.",
    source_id: "p1",
    source_ref: "notes.pdf",
    source_page: 1,
    quote: "q",
  };
  await practice([], (m, p) => (m === "POST" && p.endsWith("practice:generate") ? { node_id: "n1", provider: "live", fallback_reason: null, questions: [q] } : undefined));
  fireEvent.click(await screen.findByRole("button", { name: "Create practice questions" }));
  const deck = within(await screen.findByTestId("ai-practice-deck"));
  expect(deck.getByText("(√(x))/2")).toBeTruthy();
  expect(deck.getByText("1/(2^{n})")).toBeTruthy();
  fireEvent.click(deck.getByRole("radio", { name: /A/ }));
  fireEvent.click(deck.getByRole("button", { name: "Submit answer" }));
  expect((await deck.findByTestId("wrong-choice-explanation")).textContent).toContain("(√(x))/2 ≤ x");
});
