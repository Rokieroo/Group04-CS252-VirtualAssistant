// @vitest-environment jsdom
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { call } from "../../../api/backend";
import { rateExercise } from "../../../api/exercises";
import snapshot from "../../../demo-data/course.json";
import { installPreview } from "../../data/preview";
import { renderNight } from "../../test/renderNight";
import { submitAssessment, submitAttempt } from "./api";
import { citeLabel } from "./labels";
import Stage from "./Stage";

afterEach(cleanup);
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

const node = (id: string, title: string, week: number, status = "available") => ({
  id,
  roadmap_id: "r1",
  type: "topic",
  kind: "topic",
  title,
  week,
  resolved_week: week,
  source_page: 2,
  duration_minutes: 60,
  est_minutes: 60,
  due_at: null,
  covers: [],
  status,
  gate_locked: false,
});
const ROADMAP = {
  id: "r1",
  roadmap_id: "r1",
  course_id: "c1",
  user_id: "u1",
  title: "CS163",
  created_at: "2026-11-01T00:00:00Z",
  nodes: [node("n0", "Recursion", 3, "verified_passed"), node("n1", "Merge sort", 4), node("n2", "Dynamic programming", 5, "locked")],
};
const GRAPH = {
  nodes: ROADMAP.nodes.map((n) => ({ id: n.id, title: n.title, type: "topic", week: n.week, outcome_ids: n.id === "n1" ? ["o1"] : [] })),
  edges: [
    { parent_id: "n0", child_id: "n1", kind: "strict", origin: "llm", confidence: 1 },
    { parent_id: "n1", child_id: "n2", kind: "strict", origin: "llm", confidence: 1 },
  ],
};
const SOURCES = {
  node_id: "n1",
  status: "ready",
  sources: [
    { kind: "user_material", id: "s-own", title: "Week4_slides.pdf", url: null, source_id: "p1", pages: [6, 7], provider: "user", format: "document", verification_status: "private", personal_state: "none", score: 0.95, reason: "Your material" },
    { kind: "catalog", id: "s-ver", title: "Merge sort and the recursion tree", url: "https://ocw.mit.edu/x", provider: "MIT", format: "video", verification_status: "verified", personal_state: "none", score: 0.92, reason: "Matches the outcome" },
    { kind: "web", id: "s-web", title: "Merge sort in 5 minutes", url: "https://youtube.com/x", provider: "web", format: "video", verification_status: "unverified", personal_state: "none", score: 0.64, reason: "Popular" },
  ],
};

type Call = { method: string; path: string; body: unknown };
function setup(over: (m: string, p: string, b: unknown) => unknown = () => undefined) {
  const calls: Call[] = [];
  renderNight(<Stage arg="n1" />, {
    route: "stage",
    api: (method, path, body) => {
      calls.push({ method, path, body });
      const o = over(method, path, body);
      if (o !== undefined) return o;
      if (path === "/me") return { name: "Minh Anh", account_level: "university", companion_mode: "buddy" };
      if (path === "/courses") return [{ id: "c1", title: "Algorithms", code: "CS163" }];
      if (path === "/courses/c1/roadmaps") return [ROADMAP];
      if (path === "/roadmaps/r1/graph") return GRAPH;
      if (path === "/courses/c1/syllabus") return { learning_outcomes: [{ id: "o1", code: "CLO 2", description: "Apply divide and conquer", source_page: 2 }], assessments: [] };
      if (path === "/concepts/n1/sources") return SOURCES;
      if (path === "/roadmap-nodes/n1/resources") return { status: "ready", resources: [], gaps: [] };
      if (path === "/roadmap-nodes/n1/exercises")
        return { node_id: "n1", count: 1, exercises: [{ id: "e1", type: "short", prompt: "What does the merge step cost?", choices: [], citation: { source_id: "p1", resource_id: null, title: "Week4_slides.pdf", page: 12, url: null, institution: null, license: "private" } }] };
      if (path === "/roadmap-nodes/n1/exercise-pointers") return { pointers: [] };
      if (path === "/roadmap-nodes/n1/materials") return { node_id: "n1", files: [{ file_name: "Week4_slides.pdf", status: "attached", pages: [{ source_id: "p1", page: 6, confidence: 1, method: "manual" }] }] };
      if (path === "/roadmap-nodes/n1/progress") return { node_id: "n1", status: (body as { status: string }).status, course_progress_pct: 30 };
      if (path === "/roadmap-nodes/n1/assessment")
        return {
          node_id: "n1",
          title: "Merge sort",
          threshold_pct: 80,
          questions: [{ id: "q1", prompt: "What does merging two sorted runs cost?", choices: ["O(1)", "O(n)", "O(n²)"], origin: "user_material", source_ref: "Week4_slides.pdf", source_page: 12, quote: "Merging takes linear time." }],
        };
      return undefined;
    },
  });
  return calls;
}

it("shows Course / Roadmap / stage in the breadcrumb", async () => {
  setup();
  await screen.findByRole("heading", { name: "Merge sort" });
  const crumb = document.getElementById("crumb")!;
  await waitFor(() => expect(crumb.textContent).toMatch(/CS163.*Roadmap.*Merge sort/));
  expect(within(crumb).getByRole("link", { name: "Roadmap" }).getAttribute("href")).toBe("#roadmap");
});

it("groups sources into your files, verified sources and unverified suggestions", async () => {
  setup();
  const own = await screen.findByRole("region", { name: "From your files" });
  expect(within(own).getByText("Week4_slides.pdf")).toBeTruthy();
  expect(within(screen.getByRole("region", { name: "Verified sources" })).getByText("Merge sort and the recursion tree")).toBeTruthy();
  const other = screen.getByRole("region", { name: "Other suggestions" });
  expect(within(other).getByText("Merge sort in 5 minutes")).toBeTruthy();
  expect(within(other).getByText("Not verified yet")).toBeTruthy();
  // header, goals and learn first / next
  expect(screen.getByRole("heading", { level: 1, name: "Merge sort" })).toBeTruthy();
  expect(await screen.findByText("Apply divide and conquer")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Recursion" }).getAttribute("href")).toBe("#stage/n0");
  expect(screen.getByRole("link", { name: "Dynamic programming" })).toBeTruthy();
});

it("keeps Mark as studied locked until a stage check passes; Test me opens the check", async () => {
  setup((m, p) =>
    p === "/roadmap-nodes/n1/assessment:submit"
      ? { score_pct: 100, best_test_score: 100, passed: true, threshold_pct: 80, new_status: "verified_passed", recommended_level: "intermediate", question_results: [], recommended_resources: [] }
      : undefined,
  );
  const mark = (await screen.findByRole("button", { name: "Mark as studied" })) as HTMLButtonElement;
  expect(mark.disabled).toBe(true);
  expect(screen.getByText(/Pass the stage check \(80% or more\) to unlock Mark as studied/)).toBeTruthy();
  // Test me jumps straight into the stage check on the Practice tab.
  fireEvent.click(screen.getByRole("button", { name: "Test me" }));
  expect(screen.getByRole("tab", { name: /Practice/ }).getAttribute("aria-selected")).toBe("true");
  fireEvent.click(await screen.findByRole("radio", { name: /O\(n\)$/ }));
  fireEvent.click(screen.getByRole("button", { name: "Submit answers" }));
  await screen.findByRole("heading", { name: "Mastered" });
  expect(screen.queryByText(/to unlock Mark as studied/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Test me" })).toBeNull();
});

it("marks the stage as studied once a check passed before, and undoes it through the progress endpoint", async () => {
  // A stage whose best check already passed (≥80%) but went back to review: Mark as studied is open.
  const calls = setup((_m, p) =>
    p === "/courses/c1/roadmaps" ? [{ ...ROADMAP, nodes: ROADMAP.nodes.map((n) => (n.id === "n1" ? { ...n, best_test_score: 80 } : n)) }] : undefined,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Mark as studied" }));
  const undo = await screen.findByRole("button", { name: "✓ Studied · undo" });
  expect(calls.find((c) => c.method === "PATCH")).toMatchObject({ path: "/roadmap-nodes/n1/progress", body: { status: "self_marked" } });
  fireEvent.click(undo);
  await screen.findByRole("button", { name: "Mark as studied" });
  expect(calls.filter((c) => c.method === "PATCH").at(-1)).toMatchObject({ body: { status: "in_progress" } });
});

async function takeCheck() {
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  expect(await screen.findByText("Every item is copied from a cited source.")).toBeTruthy();
  expect((await screen.findAllByText("Week4_slides.pdf · p.12")).length).toBeGreaterThan(0);
  fireEvent.click(screen.getByRole("button", { name: "Start the stage check" }));
  fireEvent.click(await screen.findByRole("radio", { name: /O\(n\)$/ }));
  fireEvent.click(screen.getByRole("button", { name: "Submit answers" }));
}

it("asks varied question kinds and sends a choice index or the learner's text for each", async () => {
  // The server's ref already names the page; the badge must not repeat it (#506).
  const src = { origin: "user_material", source_ref: "Week4_slides.pdf · p.12", source_page: 12, quote: "Merging takes linear time.", location: "" };
  const calls = setup((m, p) =>
    p === "/roadmap-nodes/n1/assessment"
      ? {
          node_id: "n1",
          title: "Merge sort",
          threshold_pct: 80,
          questions: [
            { id: "a", kind: "multiple_choice", prompt: "Cost of merging?", choices: ["O(1)", "O(n)"], ...src },
            { id: "b", kind: "true_false", prompt: "Merging is linear.", choices: ["True", "False"], ...src },
            { id: "c", kind: "fill_blank", prompt: "Merging takes ____ time.", choices: [], ...src },
            { id: "d", kind: "short_answer", prompt: "Why is merging linear?", choices: [], ...src },
          ],
        }
      : p === "/roadmap-nodes/n1/assessment:submit"
        ? {
            score_pct: 80,
            best_test_score: 80,
            passed: true,
            threshold_pct: 80,
            new_status: "verified_passed",
            recommended_level: "intermediate",
            question_results: [{ question_id: "c", correct: false, answer_text: "constant", expected_answer: "linear", explanation: "Each element is visited once.", source_ref: "Week4_slides.pdf", source_page: 12, quote: "Merging takes linear time." }],
            recommended_resources: [],
          }
        : undefined,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Test me" }));
  expect(await screen.findByText("Multiple Choice")).toBeTruthy();
  expect(screen.getByText("True / False")).toBeTruthy();
  expect(screen.getByText("Written Answer")).toBeTruthy();
  // Each question names its page, but nothing opens it (the answer is there) before grading.
  expect(screen.getAllByText("Week4_slides.pdf · p.12")).toHaveLength(4);
  expect(screen.queryByRole("button", { name: "Week4_slides.pdf · p.12" })).toBeNull();
  const submit = screen.getByRole("button", { name: "Submit answers" }) as HTMLButtonElement;
  fireEvent.click(screen.getByRole("radio", { name: /O\(n\)$/ }));
  fireEvent.click(screen.getByRole("radio", { name: "True" }));
  // The blank sits inside the sentence.
  const blank = screen.getByRole("textbox", { name: "Fill in the blank" });
  expect(blank.closest(".st-fill")?.textContent).toMatch(/Merging takes\s*time\./);
  fireEvent.change(blank, { target: { value: "  constant " } });
  expect(submit.disabled).toBe(true);
  fireEvent.change(screen.getByRole("textbox", { name: "Your answer" }), { target: { value: "Each element is copied once." } });
  expect(submit.disabled).toBe(false);
  fireEvent.click(submit);
  await screen.findByRole("heading", { name: "Mastered" });
  expect(calls.find((c) => c.path === "/roadmap-nodes/n1/assessment:submit")?.body).toEqual({
    answers: [
      { question_id: "a", selected_index: 1 },
      { question_id: "b", selected_index: 0 },
      { question_id: "c", answer_text: "constant" },
      { question_id: "d", answer_text: "Each element is copied once." },
    ],
  });
  // A wrong written answer shows what was written and what the source accepts.
  expect(screen.getByText("constant")).toBeTruthy();
  expect(screen.getByText("linear")).toBeTruthy();
});

it("a passed stage check shows Mastered and reloads the roadmap", async () => {
  const calls = setup((m, p) =>
    p === "/roadmap-nodes/n1/assessment:submit"
      ? { score_pct: 100, best_test_score: 100, passed: true, threshold_pct: 80, new_status: "verified_passed", recommended_level: "intermediate", question_results: [], recommended_resources: [] }
      : undefined,
  );
  await takeCheck();
  await screen.findByRole("heading", { name: "Mastered" });
  const submit = calls.find((c) => c.path === "/roadmap-nodes/n1/assessment:submit");
  expect(submit?.body).toEqual({ answers: [{ question_id: "q1", selected_index: 1 }] });
  await waitFor(() => expect(calls.filter((c) => c.path === "/courses/c1/roadmaps").length).toBeGreaterThan(1));
});

it("a failed stage check shows basic sources and Try again", async () => {
  setup((m, p) =>
    p === "/roadmap-nodes/n1/assessment:submit"
      ? {
          score_pct: 0,
          best_test_score: 0,
          passed: false,
          threshold_pct: 80,
          new_status: "needs_review",
          recommended_level: "basic",
          question_results: [],
          recommended_resources: [{ id: "b1", title: "Sorting, visualised", url: "https://visualgo.net/sorting", format: "article", proficiency_level: "basic", verified: true, reason: "Start here" }],
        }
      : undefined,
  );
  await takeCheck();
  await screen.findByRole("heading", { name: "Not yet" });
  expect(within(screen.getByTestId("basic-sources")).getByText("Sorting, visualised")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
});

it("uses Vietnamese labels for K-12 learners", async () => {
  setup((m, p) => (p === "/me" ? { name: "Lan", account_level: "k12" } : undefined));
  expect(await screen.findByRole("button", { name: "Đánh dấu đã học" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: /Luyện tập/ })).toBeTruthy();
});

it("trusts the server's passed flag over the score (no client-side pass)", async () => {
  setup((m, p) =>
    p === "/roadmap-nodes/n1/assessment:submit"
      ? { score_pct: 80, best_test_score: 80, passed: false, threshold_pct: 80, new_status: "needs_review", recommended_level: "intermediate", question_results: [], recommended_resources: [] }
      : undefined,
  );
  await takeCheck();
  expect(await screen.findByRole("heading", { name: "Not yet" })).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "Mastered" })).toBeNull();
});

it("refuses a stage check whose AI question has no source page or quote (ADR 004)", async () => {
  const calls = setup((m, p) =>
    p === "/roadmap-nodes/n1/assessment"
      ? { node_id: "n1", title: "Merge sort", threshold_pct: 80, questions: [{ id: "q1", prompt: "Cost?", choices: ["O(1)", "O(n)"], origin: "ai_formative", source_ref: "Week4_slides.pdf", source_page: null, quote: "Merging takes linear time.", location: "" }] }
      : undefined,
  );
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Start the stage check" }));
  expect(await screen.findByText("This check is missing its source citations")).toBeTruthy();
  expect(screen.queryByRole("radio")).toBeNull();
  expect(calls.some((c) => c.path.endsWith("assessment:submit"))).toBe(false);
});

it("sends a thumbs-down on a ranked source to its recommendation and hides it, once", async () => {
  const calls = setup((m, p) => {
    if (p === "/roadmap-nodes/n1/recommendations") return { node_id: "n1", recommendations: [{ id: "rec-9", node_id: "n1", resource_ref: "catalog:s-ver", kind: "catalog", url: "https://ocw.mit.edu/x" }] };
    if (m === "POST" && p === "/recommendations/rec-9/events") return { id: "e1", recommendation_id: "rec-9", event: "not_helpful", created_at: "2026-12-10T00:00:00Z" };
    if (m === "PATCH" && p === "/concepts/n1/library") return new Response(null, { status: 204 });
    return undefined;
  });
  const verified = await screen.findByRole("region", { name: "Verified sources" });
  const down = within(verified).getByRole("button", { name: "Not helpful" });
  fireEvent.click(down);
  fireEvent.click(down);
  await waitFor(() => expect(calls.some((c) => c.path === "/concepts/n1/library")).toBe(true));
  await waitFor(() => expect(screen.queryByText("Merge sort and the recursion tree")).toBeNull());
  expect(calls.filter((c) => c.path === "/recommendations/rec-9/events")).toEqual([{ method: "POST", path: "/recommendations/rec-9/events", body: { event: "not_helpful" } }]);
  expect(calls.find((c) => c.path === "/concepts/n1/library")?.body).toEqual({ source_key: "s-ver", state: "hidden" });
  expect(calls.some((c) => c.path.startsWith("/resources/"))).toBe(false);
});


it("fails then passes the stage check on the UI: each result refreshes the roadmap and the pass names the unlocked stage", async () => {
  let tries = 0;
  const calls = setup((m, p) => {
    if (p === "/courses/c1/sources") return [{ id: "p1", file_name: "Week4_slides.pdf", kind: "material", page: 12, text: "Merging takes linear time." }];
    if (p !== "/roadmap-nodes/n1/assessment:submit") return undefined;
    tries++;
    return tries === 1
      ? { score_pct: 0, best_test_score: 0, passed: false, threshold_pct: 80, new_status: "needs_review", recommended_level: "basic", question_results: [{ question_id: "q1", correct: false, selected_index: 0, correct_index: 1, explanation: "Merging is linear.", source_ref: "Week4_slides.pdf", source_page: 12, quote: "Merging takes linear time." }], recommended_resources: [] }
      : { score_pct: 100, best_test_score: 100, passed: true, threshold_pct: 80, new_status: "verified_passed", unlocked_next_node_ids: ["n2"], recommended_level: "intermediate", question_results: [], recommended_resources: [] };
  });
  const reloads = () => calls.filter((c) => c.path === "/courses/c1/roadmaps").length;
  await takeCheck();
  await screen.findByRole("heading", { name: "Not yet" });
  // A failed check changes the stage too (needs review): the roadmap reloads without a page reload.
  const afterFail = reloads();
  await waitFor(() => expect(reloads()).toBeGreaterThan(1));

  // Only a graded question's citation opens the cited page (it shows the answer), and logs it.
  fireEvent.click(await screen.findByRole("button", { name: "Week4_slides.pdf · p.12" }));
  expect(await screen.findByRole("dialog", { name: "Week4_slides.pdf · p.12" })).toBeTruthy();
  await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/roadmap-nodes/n1/open")).toBe(true));
  fireEvent.keyDown(document, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Week4_slides.pdf · p.12" })).toBeNull());

  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect((await screen.findAllByText("Week4_slides.pdf · p.12")).length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: "Week4_slides.pdf · p.12" })).toBeNull();
  fireEvent.click(await screen.findByRole("radio", { name: /O\(n\)$/ }));
  fireEvent.click(screen.getByRole("button", { name: "Submit answers" }));
  await screen.findByRole("heading", { name: "Mastered" });
  expect(within(screen.getByTestId("unlocked")).getByRole("link", { name: "Dynamic programming" }).getAttribute("href")).toBe("#stage/n2");
  await waitFor(() => expect(reloads()).toBeGreaterThan(Math.max(afterFail, 2)));
});

it("uses Vietnamese filter chips and exercise kinds for K-12 learners", async () => {
  setup((m, p) => (p === "/me" ? { name: "Lan", account_level: "k12" } : undefined));
  const filters = await screen.findByRole("group", { name: "Lọc theo dạng" });
  expect(within(filters).getByRole("button", { name: "Tất cả" })).toBeTruthy();
  expect(within(filters).getByRole("button", { name: "Bài viết" })).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: /Luyện tập/ }));
  expect(await screen.findByText(/Trả lời ngắn/)).toBeTruthy();
});

it("ignores a Mark as studied reply that lands after a passed stage check", async () => {
  let release: (v: unknown) => void = () => undefined;
  const late = new Promise((r) => (release = r));
  setup((m, p) => {
    if (m === "PATCH" && p === "/roadmap-nodes/n1/progress") return late.then(() => ({ node_id: "n1", status: "self_marked", course_progress_pct: 30 }));
    if (p === "/roadmap-nodes/n1/assessment:submit")
      return { score_pct: 100, best_test_score: 100, passed: true, threshold_pct: 80, new_status: "verified_passed", recommended_level: "intermediate", question_results: [], recommended_resources: [] };
    return undefined;
  });
  fireEvent.click(await screen.findByRole("button", { name: "Mark as studied" }));
  await takeCheck();
  await screen.findByRole("heading", { name: "Mastered" });
  release(undefined);
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.queryByRole("button", { name: "✓ Studied · undo" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Mark as studied" })).toBeNull();
});

it("keeps an accepted source search pending when the first status read fails", async () => {
  let searched = false;
  const calls = setup((m, p) => {
    if (m === "POST" && p === "/roadmap-nodes/n1/resources:search") {
      searched = true;
      return { run_id: "run1" };
    }
    if (searched && p === "/roadmap-nodes/n1/resources") return Response.json({ detail: "busy" }, { status: 503 });
    return undefined;
  });
  await screen.findByRole("region", { name: "From your files" });
  fireEvent.click(screen.getByRole("button", { name: "↻ Search again" }));
  expect(await screen.findByText("Still looking for more sources…")).toBeTruthy();
  expect(calls.filter((c) => c.path === "/roadmap-nodes/n1/resources").length).toBe(2);
  expect(screen.getByRole("region", { name: "From your files" })).toBeTruthy();
});

it("keeps the ranked sources on screen when a quiet search poll fails (#506)", async () => {
  let searched = false;
  setup((m, p) => {
    if (m === "POST" && p === "/roadmap-nodes/n1/resources:search") {
      searched = true;
      return { run_id: "run1" };
    }
    if (searched && p === "/concepts/n1/sources") return Response.json({ detail: "busy" }, { status: 503 });
    if (searched && p === "/roadmap-nodes/n1/resources") return { status: "searching", resources: [], gaps: [] };
    return undefined;
  });
  await screen.findByRole("region", { name: "Verified sources" });
  fireEvent.click(screen.getByRole("button", { name: "↻ Search again" }));
  expect(await screen.findByText("Still looking for more sources…")).toBeTruthy();
  expect(within(screen.getByRole("region", { name: "Verified sources" })).getByText("Merge sort and the recursion tree")).toBeTruthy();
});

it("saves a practice answer in the backend-free preview instead of failing", async () => {
  installPreview();
  // Any recorded exercise: the sample's ids change whenever it is exported again.
  const [path, recorded] = Object.entries(snapshot.responses as Record<string, { exercises?: { id: string }[] }>).find(
    ([key, value]) => /^GET \/roadmap-nodes\/[^/]+\/exercises$/.test(key) && value?.exercises?.length,
  )!;
  const nodeId = path.split("/")[2];
  const exerciseId = recorded.exercises![0].id;
  const r = await submitAttempt(nodeId, exerciseId, "End users and sponsors");
  // The recorded exercise has no automatic key: the answer is kept unmarked, as the server does.
  expect(r).toMatchObject({ exercise_id: exerciseId, correct: null });
  // The flipped card shows what the recorded file prints, and rating it is accepted.
  expect(r.source_answer).toMatch(/End users/);
  expect(await rateExercise(nodeId, exerciseId, 3)).toMatchObject({ rating: 3 });
});

it("offers the stage's own and verified sources when it has no exercises (#558)", async () => {
  setup((_m, p) => (p === "/roadmap-nodes/n1/exercises" ? { node_id: "n1", count: 0, exercises: [] } : undefined));
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  expect(await screen.findByText("No cited exercises for this stage yet")).toBeTruthy();
  const reading = await screen.findByRole("region", { name: "Study from these sources meanwhile" });
  expect(within(reading).getByRole("link", { name: /Open ocw.mit.edu/ }).getAttribute("href")).toBe("https://ocw.mit.edu/x");
  expect(within(reading).getByRole("button", { name: "Open page 6" })).toBeTruthy();
  expect(within(reading).queryByText("Merge sort in 5 minutes")).toBeNull(); // not verified
  fireEvent.click(within(reading).getByRole("button", { name: "Open the sources" }));
  expect(screen.getByRole("tab", { name: /Sources/ }).getAttribute("aria-selected")).toBe("true");
});

it("keeps the reading list out of the way when the stage has exercises", async () => {
  setup();
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  expect(await screen.findAllByText(/What does the merge step cost/)).not.toHaveLength(0);
  expect(screen.queryByRole("region", { name: "Study from these sources meanwhile" })).toBeNull();
});

it("renders interactive radio choices for multiple-choice exercises and grades the chosen option", async () => {
  const calls = setup((m, p, b) => {
    if (p === "/roadmap-nodes/n1/exercises")
      return {
        node_id: "n1",
        count: 1,
        exercises: [
          {
            id: "ex-mcq",
            type: "mcq",
            prompt: "Which sorting step takes linear time?",
            choices: ["Partition pivot", "Merge two sorted runs", "Heap build"],
            citation: { source_id: "p1", resource_id: null, title: "Week4_slides.pdf", page: 12, url: null, institution: null, license: "private" },
          },
        ],
      };
    if (m === "POST" && p === "/roadmap-nodes/n1/exercises/ex-mcq/attempts") {
      const resp = (b as { response: string }).response;
      return { id: "att-1", exercise_id: "ex-mcq", mode: "auto", correct: resp === "Merge two sorted runs" };
    }
    return undefined;
  });

  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  const submit = await screen.findByRole("button", { name: "Submit answer" }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  fireEvent.click(screen.getByRole("radio", { name: /Merge two sorted runs$/ }));
  expect(submit.disabled).toBe(false);
  fireEvent.click(submit);
  expect(await screen.findByText("Correct.")).toBeTruthy();
  expect(screen.queryByRole("radio")).toBeNull();
  expect(calls.find((c) => c.path === "/roadmap-nodes/n1/exercises/ex-mcq/attempts")?.body).toEqual({
    response: "Merge two sorted runs",
  });
});

it("shows the learner's choice and accepted choice when a multiple-choice stage check answer is wrong", async () => {
  setup((_m, p) =>
    p === "/roadmap-nodes/n1/assessment:submit"
      ? {
          score_pct: 0,
          best_test_score: 0,
          passed: false,
          threshold_pct: 80,
          new_status: "needs_review",
          recommended_level: "basic",
          question_results: [
            {
              question_id: "q1",
              correct: false,
              selected_index: 0,
              correct_index: 1,
              explanation: "Each element is visited once.",
              source_ref: "Week4_slides.pdf",
              source_page: 12,
              quote: "Merging takes linear time.",
            },
          ],
          recommended_resources: [],
        }
      : undefined,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Test me" }));
  fireEvent.click(await screen.findByRole("radio", { name: /O\(1\)$/ }));
  fireEvent.click(screen.getByRole("button", { name: "Submit answers" }));
  await screen.findByRole("heading", { name: "Not yet" });
  expect(screen.getByText("O(1)")).toBeTruthy();
  expect(screen.getByText("O(n)")).toBeTruthy();
});

it("offers a reload button when submitting a stale stage check (409 assessment_changed)", async () => {
  let fetches = 0;
  setup((m, p) => {
    if (m === "GET" && p === "/roadmap-nodes/n1/assessment") {
      fetches++;
      return {
        node_id: "n1",
        title: "Merge sort",
        threshold_pct: 80,
        questions: [
          {
            id: `q${fetches}`,
            kind: "multiple_choice",
            prompt: "What does merging two sorted runs cost?",
            choices: ["O(1)", "O(n)", "O(n²)"],
            origin: "user_material",
            source_ref: "Week4_slides.pdf",
            source_page: 12,
            quote: "Merging takes linear time.",
          },
        ],
      };
    }
    if (m === "POST" && p === "/roadmap-nodes/n1/assessment:submit")
      return Response.json({ detail: "assessment_changed" }, { status: 409 });
    return undefined;
  });

  fireEvent.click(await screen.findByRole("button", { name: "Test me" }));
  fireEvent.click(await screen.findByRole("radio", { name: /O\(n\)$/ }));
  fireEvent.click(screen.getByRole("button", { name: "Submit answers" }));
  expect(await screen.findByText(/refreshed after your materials changed/i)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(fetches).toBe(2));
});

it("avoids duplicating page numbers across citation formats (#506)", () => {
  expect(citeLabel({ title: "slides.pdf · p.3", page: 3 })).toBe("slides.pdf · p.3");
  expect(citeLabel({ title: "slides.pdf (p.3)", page: 3 })).toBe("slides.pdf (p.3)");
  expect(citeLabel({ title: "p.3", page: 3 })).toBe("p.3");
  expect(citeLabel({ title: "slides.pdf", page: 3 })).toBe("slides.pdf · p.3");
  expect(citeLabel({ title: "slides.pdf · p.13", page: 3 })).toBe("slides.pdf · p.13 · p.3");
});

it("keeps a half-done practice when the learner switches tabs and comes back (#505)", async () => {
  setup((m, p, b) =>
    p === "/roadmap-nodes/n1/exercises/e1/hints" && m === "POST"
      ? { level: (b as { level: number }).level, content: "Hint level 1: think", refused: false, reason: null, citation: null }
      : undefined,
  );
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Hint · 1/2" }));
  await screen.findByText("Hint level 1: think");
  fireEvent.click(screen.getByRole("tab", { name: /Sources/ }));
  // Hidden, not unmounted: the revealed hint is still there when Practice comes back.
  expect(screen.getByText("Hint level 1: think").closest("[hidden]")).not.toBeNull();
  fireEvent.click(screen.getByRole("tab", { name: /Practice/ }));
  expect(screen.getByText("Hint level 1: think").closest("[hidden]")).toBeNull();
});

it("keeps ranked sources on screen when both endpoints fail during a quiet poll (#506)", async () => {
  let searched = false;
  setup((m, p) => {
    if (m === "POST" && p === "/roadmap-nodes/n1/resources:search") {
      searched = true;
      return { run_id: "run1" };
    }
    if (searched && (p === "/concepts/n1/sources" || p === "/roadmap-nodes/n1/resources")) {
      return Response.json({ detail: "busy" }, { status: 503 });
    }
    return undefined;
  });

  await screen.findByRole("region", { name: "Verified sources" });
  fireEvent.click(screen.getByRole("button", { name: "↻ Search again" }));
  expect(await screen.findByText("Still looking for more sources…")).toBeTruthy();
  expect(within(screen.getByRole("region", { name: "Verified sources" })).getByText("Merge sort and the recursion tree")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("counts suggested files in the My files badge, shows page ranges, and updates on Attach/Skip (#531)", async () => {
  let files = [
    { file_name: "Chapter 2.pdf", status: "suggested", pages: [{ source_id: "s1", page: 2, confidence: 0.3, method: "auto" }, { source_id: "s2", page: 3, confidence: 0.3, method: "auto" }] },
    { file_name: "Notes.pdf", status: "suggested", pages: [{ source_id: "s3", page: 5, confidence: 0.3, method: "auto" }] },
  ];
  setup((m, p, b) => {
    if (m === "GET" && p === "/roadmap-nodes/n1/materials") return { node_id: "n1", files };
    if (m === "PUT" && p.startsWith("/roadmap-nodes/n1/materials/")) {
      const attached = (b as { attached?: boolean } | null)?.attached;
      if (p.endsWith("/s1")) {
        files = attached
          ? files.map((f) =>
              f.file_name === "Chapter 2.pdf"
                ? { file_name: "Chapter 2.pdf", status: "attached", pages: [{ source_id: "s1", page: 2, confidence: 1, method: "manual" }] }
                : f,
            )
          : files;
      } else if (p.endsWith("/s3") && attached === false) {
        files = files.filter((f) => f.file_name !== "Notes.pdf");
      }
      return { node_id: "n1" };
    }
    return undefined;
  });

  const filesTab = await screen.findByRole("tab", { name: /My files/ });
  await waitFor(() => expect(filesTab.textContent).toContain("2"));

  fireEvent.click(filesTab);
  expect(await screen.findByText(/Does Chapter 2\.pdf belong to this stage\?/)).toBeTruthy();
  expect(screen.getByText(/p\.2–3/)).toBeTruthy();
  expect(screen.getByText(/p\.5/)).toBeTruthy();

  fireEvent.click(screen.getAllByRole("button", { name: "Skip" })[1]);
  await waitFor(() => expect(filesTab.textContent).toContain("1"));

  fireEvent.click(screen.getByRole("button", { name: "Attach" }));
  expect(await screen.findByTestId("stage-file")).toBeTruthy();
  expect(filesTab.textContent).toContain("1");
});

it("lists the learner's past stage checks on the Practice tab (#524 R3)", async () => {
  setup((_m, p) =>
    p === "/roadmap-nodes/n1/assessment/attempts"
      ? {
          node_id: "n1",
          attempts: [
            { attempt_id: "a2", submitted_at: "2026-12-17T09:30:00Z", score_pct: 80, passed: true, threshold_pct: 80, new_status: "verified_passed" },
            { attempt_id: "a1", submitted_at: "2026-12-16T09:30:00Z", score_pct: 40, passed: false, threshold_pct: 80, new_status: "in_progress" },
          ],
        }
      : undefined,
  );
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  const card = (await screen.findByText("Your stage checks")).closest(".card") as HTMLElement;
  expect(within(card).getByText("80%")).toBeTruthy();
  expect(within(card).getByText("Passed")).toBeTruthy();
  expect(within(card).getByText("40%")).toBeTruthy();
  expect(within(card).getByText("Not yet")).toBeTruthy();
});

it("returns preview assessment attempts newest-first and honors limit (#524)", async () => {
  installPreview();
  const nodeId = "pv-attempts-node";
  await submitAssessment(nodeId, []);
  await submitAssessment(nodeId, [
    { question_id: "pv_q1", selected_index: 1 },
    { question_id: "pv_q2", selected_index: 0 },
    { question_id: "pv_q3", answer_text: "regulators" },
    { question_id: "pv_q4", answer_text: "To serve all end users, staff, sponsors and regulators" },
  ]);

  const one = await call<{ node_id: string; attempts: Record<string, unknown>[] }>(
    `/roadmap-nodes/${nodeId}/assessment/attempts?limit=1`,
  );
  expect(one.node_id).toBe(nodeId);
  expect(one.attempts).toHaveLength(1);
  expect(one.attempts[0]).toMatchObject({
    attempt_id: `pv-check-${nodeId}-2`,
    new_status: "verified_passed",
    score_pct: 100,
    passed: true,
    submitted_at: expect.any(String),
  });

  const all = await call<{ node_id: string; attempts: Record<string, unknown>[] }>(
    `/roadmap-nodes/${nodeId}/assessment/attempts?limit=10`,
  );
  expect(all.node_id).toBe(nodeId);
  expect(all.attempts.map((a) => a.attempt_id)).toEqual([
    `pv-check-${nodeId}-2`,
    `pv-check-${nodeId}-1`,
  ]);
  expect(all.attempts[1]).toMatchObject({
    new_status: "needs_review",
    score_pct: 0,
    passed: false,
    threshold_pct: 80,
    submitted_at: expect.any(String),
  });

  // Preview requires 80%: 3/4 (75%) fails, while 4/4 (100%) passes.
  const partial = await submitAssessment("pv-threshold-node", [
    { question_id: "pv_q1", selected_index: 1 },
    { question_id: "pv_q2", selected_index: 0 },
    { question_id: "pv_q3", answer_text: "regulators" },
    { question_id: "pv_q4", answer_text: "no" },
  ]);
  expect(partial).toMatchObject({ score_pct: 75, passed: false, threshold_pct: 80 });
});

it("creates ungraded AI practice, explains the answer with its source, and asks for new questions next time", async () => {
  const q = (prompt: string) => ({ prompt, choices: ["O(1)", "O(n)"], correct_index: 1, explanation: "Each element moves once.", source_id: "p1", source_ref: "Week4_slides.pdf", source_page: 12, quote: "Merging takes linear time." });
  let n = 0;
  const calls = setup((m, p) => (m === "POST" && p === "/roadmap-nodes/n1/practice:generate" ? { questions: [q(`Question ${++n}?`)] } : undefined));
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Create practice questions" }));
  const box = within(await screen.findByTestId("ai-practice-deck"));
  expect(box.queryByText(/Each element moves once/)).toBeNull();
  fireEvent.click(box.getByRole("radio", { name: /O\(1\)/ }));
  fireEvent.click(box.getByRole("button", { name: "Submit answer" }));
  expect(await box.findByText("Not quite. Answer: O(n)")).toBeTruthy();
  expect(box.getByText(/Each element moves once/)).toBeTruthy();
  expect(box.getByRole("button", { name: /Week4_slides\.pdf/ })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "New set" }));
  await screen.findByText(/Question 2\?/);
  expect(calls.filter((c) => c.path.endsWith("practice:generate")).map((c) => c.body)).toEqual([{ avoid: [] }, { avoid: ["Question 1?"] }]);
  expect(calls.some((c) => c.path.endsWith("assessment:submit"))).toBe(false);
});

it("keeps Create practice questions label when an empty set returns", async () => {
  setup((m, p) => (m === "POST" && p === "/roadmap-nodes/n1/practice:generate" ? { questions: [] } : undefined));
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Create practice questions" }));
  expect(await screen.findByText(/No questions could be written/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Create practice questions" })).toBeTruthy();
});

it("caps accumulated long practice prompts before sending avoid", async () => {
  let n = 0;
  const calls = setup((m, p) => (m === "POST" && p === "/roadmap-nodes/n1/practice:generate"
    ? { questions: [{ prompt: `${String(++n).padStart(2, "0")}${"x".repeat(208)}`, choices: ["a", "b"], correct_index: 0, explanation: "e", source_id: "p1", source_ref: "source", source_page: 1, quote: "quote" }] }
    : undefined));
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Create practice questions" }));
  for (let i = 0; i < 20; i++) {
    fireEvent.click(await screen.findByRole("button", { name: "New set" }));
    await screen.findByText(new RegExp(`${String(i + 2).padStart(2, "0")}${"x".repeat(20)}`));
  }
  const bodies = calls.filter((c) => c.path.endsWith("practice:generate")).map((c) => c.body as { avoid: string[] });
  const last = bodies.at(-1)!.avoid;
  const promptFor = (k: number) => `${String(k).padStart(2, "0")}${"x".repeat(208)}`;
  expect(last).toHaveLength(19);
  expect(last).toContain(promptFor(20));
  expect(last).not.toContain(promptFor(1));
  expect(last.reduce((total, prompt) => total + prompt.length, 0)).toBeLessThanOrEqual(4000);
});

it("returns cited Practice.txt items from preview /practice:generate and honors avoid", async () => {
  installPreview();
  const first = await call<{ node_id: string; provider: string; questions: { prompt: string; source_ref: string; source_page: number; origin: string; location: string; quote: string }[] }>(
    "/roadmap-nodes/pv-practice-node/practice:generate",
    { method: "POST", body: JSON.stringify({ avoid: [] }) },
  );
  expect(first.node_id).toBe("pv-practice-node");
  expect(first.provider).toBe("offline");
  expect(first.questions.length).toBeGreaterThanOrEqual(2);
  for (const q of first.questions) {
    expect(q.origin).toBe("ai_formative");
    expect(q.source_ref).toBe("Practice.txt");
    expect(q.source_page).toBe(1);
    expect(q.location).toBe("p.1");
    expect(q.quote.length).toBeGreaterThan(20);
  }
  const second = await call<{ questions: { prompt: string }[] }>(
    "/roadmap-nodes/pv-practice-node/practice:generate",
    { method: "POST", body: JSON.stringify({ avoid: [first.questions[0].prompt] }) },
  );
  expect(second.questions.map((q) => q.prompt)).not.toContain(first.questions[0].prompt);
});

it("deduplicates repeated prompts newest-first in avoid across practice sets", async () => {
  const q = (prompt: string) => ({ prompt, choices: ["O(1)", "O(n)"], correct_index: 1, explanation: "e", source_id: "p1", source_ref: "Week4_slides.pdf", source_page: 12, quote: "quote" });
  const responses = [[q("Q1?"), q("Q2?")], [q("Q1?")], [q("Q3?")]];
  let idx = 0;
  const calls = setup((m, p) => (m === "POST" && p === "/roadmap-nodes/n1/practice:generate" ? { questions: responses[idx++] ?? [] } : undefined));
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Create practice questions" }));
  const box = within(await screen.findByTestId("ai-practice-deck"));
  expect(box.getByText("Card 1 of 2")).toBeTruthy();
  expect(box.getByText(/Q1\?/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "New set" }));
  expect(await box.findByText("Card 1 of 1")).toBeTruthy();
  expect(box.getByText(/Q1\?/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "New set" }));
  await screen.findByText(/Q3\?/);
  expect(calls.filter((c) => c.path.endsWith("practice:generate")).map((c) => c.body)).toEqual([
    { avoid: [] },
    { avoid: ["Q1?", "Q2?"] },
    { avoid: ["Q2?", "Q1?"] },
  ]);
});

it.each(["materials", "exercises", "syllabus", "exercise-pointers", "attempts"])("can retry failed %s requests (#640)", async (route) => {
  let failed = true;
  setup((_m, path) => {
    if (path.endsWith("/" + route) && failed) return Response.json({ detail: "temporarily unavailable" }, { status: 500 });
  });
  if (route === "exercise-pointers" || route === "attempts") fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  const message = await screen.findByText(/temporarily unavailable/);
  failed = false;
  fireEvent.click(message.closest('[role="alert"]')!.querySelector("button")!);
  await waitFor(() => expect(screen.queryByText(/temporarily unavailable/)).toBeNull());
});

it("offers suggested files in Practice once a failed materials request is retried (#640)", async () => {
  let failed = true;
  setup((m, p) => {
    if (m !== "GET" || p !== "/roadmap-nodes/n1/materials") return undefined;
    if (failed) return Response.json({ detail: "materials unavailable" }, { status: 500 });
    return { node_id: "n1", files: [{ file_name: "exam.pdf", status: "suggested", exercise_count: 3, pages: [{ source_id: "s1", page: 1, confidence: 0.3, method: "auto" }] }] };
  });
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  const message = await screen.findByText("materials unavailable");
  failed = false;
  fireEvent.click(within(message.closest('[role="alert"]') as HTMLElement).getByRole("button", { name: "Retry" }));
  expect((await screen.findByTestId("suggested-exercises-banner")).textContent).toContain("exam.pdf");
});

it("offers a retry when the removed quotes cannot be read (#640)", async () => {
  let failed = true;
  setup((_m, p) => {
    if (p !== "/roadmap-nodes/n1/exercises:review") return undefined;
    if (failed) return Response.json({ detail: "quotes unavailable" }, { status: 500 });
    return { node_id: "n1", exercises: [{ id: "e9", type: "short", prompt: "Wrong quote", choices: [], location: "p. 3", removed: true, citation: { source_id: "p1", title: "Week4_slides.pdf", page: 3 } }] };
  });
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  const message = await screen.findByText("quotes unavailable");
  failed = false;
  fireEvent.click(within(message.closest('[role="alert"]') as HTMLElement).getByRole("button", { name: "Retry" }));
  expect(await screen.findByTestId("removed-quotes")).toBeTruthy();
  expect(screen.queryByText("quotes unavailable")).toBeNull();
});

it("drops a late Load more reply once the exercise list was reset (#640)", async () => {
  const item = (n: number) => ({ id: `e${n}`, type: "short", prompt: `Question ${n}?`, choices: [], origin: "user_material", citation: { source_id: "p1", title: "Week4_slides.pdf", page: n } });
  let release!: (r: Response) => void;
  const late = new Promise<Response>((resolve) => { release = resolve; });
  let removed = false;
  let lists = 0;
  setup((m, p) => {
    if (m === "PUT" && p === "/roadmap-nodes/n1/exercises/e1/review") {
      removed = true;
      return { ...item(1), removed };
    }
    if (p === "/roadmap-nodes/n1/exercises:review") return { node_id: "n1", exercises: [] };
    if (p !== "/roadmap-nodes/n1/exercises") return undefined;
    if (removed) return { node_id: "n1", count: 1, total: 1, exercises: [item(3)] };
    // Stage and Practice each read the list once; the third read is Load more.
    return ++lists === 3 ? late : { node_id: "n1", count: 1, total: 2, exercises: [item(1)] };
  });
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  fireEvent.click(await screen.findByTestId("load-more-exercises"));
  await waitFor(() => expect(lists).toBe(2));
  fireEvent.click(screen.getByTestId("remove-quote-btn"));
  expect((await screen.findAllByText(/Question 3\?/)).length).toBeGreaterThan(0);
  await act(async () => { release(Response.json({ node_id: "n1", count: 1, total: 2, exercises: [item(2)] })); });
  expect(screen.queryByText(/Question 2\?/)).toBeNull();
});

it("shows no error for a goal-first course, which has no syllabus (#640)", async () => {
  const calls = setup((_m, path) =>
    path === "/courses/c1/syllabus" ? Response.json({ detail: "Syllabus not found" }, { status: 404 }) : undefined,
  );
  await screen.findByRole("heading", { level: 1, name: "Merge sort" });
  await waitFor(() => expect(calls.some((c) => c.path === "/courses/c1/syllabus")).toBe(true));
  await act(async () => {});
  expect(screen.queryByText("Syllabus not found")).toBeNull();
});

it("enables Mark as studied on soft gating and keeps it disabled on strict gating (#588)", async () => {
  const softCalls = setup((_m, p) =>
    p === "/courses" ? [{ id: "c1", title: "Chess mastery", origin: "ai_draft", gating_mode: "soft" }] : undefined,
  );
  const softBtn = (await screen.findByRole("button", { name: "Mark as studied" })) as HTMLButtonElement;
  expect(softBtn.disabled).toBe(false);
  fireEvent.click(softBtn);
  await waitFor(() =>
    expect(softCalls.find((c) => c.method === "PATCH")).toMatchObject({
      path: "/roadmap-nodes/n1/progress",
      body: { status: "self_marked" },
    }),
  );

  cleanup();
  setup((_m, p) =>
    p === "/courses" ? [{ id: "c1", title: "Algorithms", code: "CS163", gating_mode: "strict" }] : undefined,
  );
  const strictBtn = (await screen.findByRole("button", { name: "Mark as studied" })) as HTMLButtonElement;
  expect(strictBtn.disabled).toBe(true);
});

it("shows basic check notice, level badge, and wrong-choice explanation (#632)", async () => {
  setup((m, p) => {
    if (m === "GET" && p === "/roadmap-nodes/n1/assessment") {
      return {
        node_id: "n1",
        title: "Binary search",
        threshold_pct: 80,
        provider: "offline",
        check_tier: "basic",
        questions: [
          {
            id: "q_bs",
            kind: "multiple_choice",
            level: "apply",
            prompt: "A sorted array has 1,000,000 items. About how many comparisons at most?",
            choices: ["10", "20", "1,000", "500,000"],
            origin: "ai_formative",
            source_id: "s1",
            source_ref: "Slides · p.1",
            source_page: 1,
            quote: "Binary search halves a sorted array in O(log n) worst-case comparisons.",
          },
        ],
      };
    }
    if (m === "POST" && p === "/roadmap-nodes/n1/assessment:submit") {
      return {
        score_pct: 0,
        best_test_score: 0,
        passed: false,
        threshold_pct: 80,
        new_status: "in_progress",
        recommended_level: "basic",
        question_results: [
          {
            question_id: "q_bs",
            level: "apply",
            correct: false,
            selected_index: 2,
            correct_index: 1,
            explanation: "Binary search takes about log2(1,000,000) ≈ 20 comparisons.",
            choice_explanations: [
              "2^10 is only 1,024, far too small.",
              "2^20 is about 1,048,576, so ~20 steps suffice.",
              "1,000 confuses log2(n) with sqrt(n).",
              "500,000 is the average for a linear scan, not binary search.",
            ],
            source_ref: "Slides · p.1",
            source_page: 1,
            quote: "Binary search halves a sorted array in O(log n) worst-case comparisons.",
          },
        ],
      };
    }
    return undefined;
  });

  fireEvent.click(await screen.findByRole("button", { name: "Test me" }));
  expect(await screen.findByTestId("basic-check-notice")).toBeTruthy();
  expect(screen.getByTestId("question-level-badge").textContent).toBe("Apply");
  fireEvent.click(screen.getByLabelText(/1,000/));
  fireEvent.click(screen.getByRole("button", { name: "Submit answers" }));
  const result = await screen.findByTestId("check-result");
  expect(within(result).getByTestId("wrong-choice-explanation").textContent).toContain(
    "1,000 confuses log2(n) with sqrt(n).",
  );
});

it("offers attach for suggested files with exercises, paginates, removes/restores quotes, and shows specific AI reasons (#634)", async () => {
  let attached = false;
  let removed = false;
  let exFetchCount = 0;
  const exItem = (i: number) => ({
    id: `ex-${i}`,
    origin: "user_material",
    location: `Q${i}.`,
    type: "short",
    prompt: `Question ${i}?`,
    choices: [],
    citation: { source_id: "s1", resource_id: null, title: "exam25.pdf", page: 1, url: null, institution: null, license: "private" },
  });
  const calls = setup((m, p) => {
    if (m === "GET" && p === "/roadmap-nodes/n1/materials") {
      return {
        node_id: "n1",
        files: [
          {
            file_name: "exam25.pdf",
            status: attached ? "attached" : "suggested",
            exercise_count: 25,
            pages: [{ source_id: "s1", page: 1, confidence: attached ? 1 : 0.3, method: attached ? "manual" : "auto" }],
          },
        ],
      };
    }
    if (m === "PUT" && p === "/roadmap-nodes/n1/materials/s1") {
      attached = true;
      exFetchCount = 0;
      return { source_id: "s1", page: 1, confidence: 1, method: "manual" };
    }
    if (m === "GET" && p === "/roadmap-nodes/n1/exercises") {
      if (!attached) return { node_id: "n1", count: 0, total: 0, exercises: [] };
      const all = Array.from({ length: 2 }, (_, idx) => exItem(idx + 1)).filter((e) => !(removed && e.id === "ex-1"));
      if (removed) return { node_id: "n1", count: all.length, total: all.length, exercises: all };
      // First load after attach (Stage + Practice) returns item 1 of 2; clicking Load more returns item 2 of 2.
      exFetchCount++;
      if (exFetchCount >= 3) return { node_id: "n1", count: 1, total: 2, exercises: [all[1]] };
      return { node_id: "n1", count: 1, total: 2, exercises: [all[0]] };
    }
    if (m === "GET" && p === "/roadmap-nodes/n1/exercises:review") {
      return {
        node_id: "n1",
        exercises: attached
          ? [{ ...exItem(1), answer: "42", removed }]
          : [],
      };
    }
    if (m === "PUT" && p === "/roadmap-nodes/n1/exercises/ex-1/review") {
      removed = !removed;
      exFetchCount = 0;
      return { ...exItem(1), answer: "42", removed };
    }
    if (m === "POST" && p === "/roadmap-nodes/n1/practice:generate") {
      return { node_id: "n1", provider: "offline", check_tier: "basic", fallback_reason: "provider_rate_limit", questions: [] };
    }
    return undefined;
  });

  // My files was opened first: it must follow what the learner then attaches from Practice.
  fireEvent.click(await screen.findByRole("tab", { name: /My files/ }));
  const files = screen.getByRole("tabpanel", { name: /My files/ });
  expect(await within(files).findByRole("button", { name: "Attach" })).toBeTruthy();
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  const banner = await screen.findByTestId("suggested-exercises-banner");
  expect(banner.textContent).toContain("25 exercises found in exam25.pdf, attach?");
  fireEvent.click(within(banner).getByRole("button", { name: "Attach" }));
  await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.path === "/roadmap-nodes/n1/materials/s1")).toBe(true));

  await waitFor(() => expect(within(files).queryByRole("button", { name: "Attach", hidden: true })).toBeNull());

  // Pagination button loads remaining exercise
  const moreBtn = await screen.findByTestId("load-more-exercises");
  expect(moreBtn.textContent).toContain("1 of 2");
  fireEvent.click(moreBtn);
  // The deck grows behind the card in front of the learner.
  expect(await screen.findByText("Card 1 of 2")).toBeTruthy();
  expect(screen.getByText("Question 1?")).toBeTruthy();

  // Remove wrong quote in Night and restore it
  fireEvent.click(screen.getByTestId("remove-quote-btn"));
  await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.path === "/roadmap-nodes/n1/exercises/ex-1/review")).toBe(true));
  const removedDetails = await screen.findByTestId("removed-quotes");
  fireEvent.click(within(removedDetails).getByRole("button", { name: "Restore" }));
  await waitFor(() => expect(screen.queryByTestId("removed-quotes")).toBeNull());

  // Specific fallback reason in AI practice
  fireEvent.click(screen.getByRole("button", { name: "Create practice questions" }));
  expect((await screen.findByTestId("ai-practice-empty")).textContent).toContain("The AI has too many requests");
});

// ---- what comes after a finished stage (#692) ----
type StageNode = ReturnType<typeof node>;
/** Stage n1 on a roadmap of `nodes`; its check passes and opens `unlocked`. */
function setupPath(nodes: StageNode[], { edges = [] as [string, string][], unlocked = [] as string[], k12 = false, passed = true } = {}) {
  return setup((_m, p) => {
    if (p === "/me") return { name: "Minh Anh", account_level: k12 ? "k12" : "university" };
    if (p === "/courses/c1/roadmaps") return [{ ...ROADMAP, nodes }];
    if (p === "/roadmaps/r1/graph") return { nodes: nodes.map((n) => ({ id: n.id, title: n.title, type: n.type, week: n.week })), edges: edges.map(([parent_id, child_id]) => ({ parent_id, child_id, kind: "strict" })) };
    if (p === "/roadmap-nodes/n1/assessment:submit")
      return { score_pct: passed ? 100 : 0, best_test_score: 100, passed, threshold_pct: 80, new_status: passed ? "verified_passed" : "needs_review", unlocked_next_node_ids: unlocked, recommended_level: "basic", question_results: [], recommended_resources: [] };
    return undefined;
  });
}
const WORDS = [
  { lang: "EN", k12: false, go: "Next stage →", home: "Back to roadmap", back: "Back to practice", test: "Test me", submit: "Submit answers", opened: /The next stage is unlocked/, undo: "✓ Studied · undo", mastered: "✓ Mastered" },
  { lang: "VI", k12: true, go: "Chặng tiếp theo →", home: "Về lộ trình", back: "Về phần luyện tập", test: "Kiểm tra tôi", submit: "Nộp bài", opened: /Chặng sau đã mở/, undo: "✓ Đã học · hoàn tác", mastered: "✓ Đã thành thạo" },
];
async function takeStageCheck(w: (typeof WORDS)[number]) {
  fireEvent.click(await screen.findByRole("button", { name: w.test }));
  fireEvent.click(await screen.findByRole("radio", { name: /O\(n\)$/ }));
  fireEvent.click(screen.getByRole("button", { name: w.submit }));
  return within(await screen.findByTestId("check-result"));
}
const LINEAR = [node("n0", "Recursion", 3, "verified_passed"), node("n1", "Merge sort", 4)];

it.each(WORDS)("a passed check leads to the stage it unlocked, even before the roadmap reloads ($lang)", async (w) => {
  // The mocked roadmap keeps saying n2 is locked: only the check's reply knows it is open now.
  setupPath([...LINEAR, { ...node("n2", "Dynamic programming", 5, "locked"), gate_locked: true }], { edges: [["n1", "n2"]], unlocked: ["n2"], k12: w.k12 });
  const card = await takeStageCheck(w);
  const go = card.getByRole("link", { name: w.go });
  expect(go.getAttribute("href")).toBe("#stage/n2");
  expect(go.className).toContain("primary");
  expect(card.getByText(w.opened)).toBeTruthy();
  const back = card.getByRole("button", { name: w.back });
  expect(back.className).not.toContain("primary");
  fireEvent.click(back);
  expect(screen.queryByTestId("check-result")).toBeNull();
});

it.each(WORDS)("a passed check that unlocks nothing leads to the next open stage and claims no unlock ($lang)", async (w) => {
  setupPath([...LINEAR, node("n2", "Dynamic programming", 5, "locked"), node("n3", "Graphs", 6)], { k12: w.k12 });
  const card = await takeStageCheck(w);
  expect(card.getByRole("link", { name: w.go }).getAttribute("href")).toBe("#stage/n3");
  expect(screen.queryByText(w.opened)).toBeNull();
});

it.each(WORDS)("passing the last stage leads back to the roadmap ($lang)", async (w) => {
  setupPath(LINEAR, { edges: [["n0", "n1"]], k12: w.k12 });
  const card = await takeStageCheck(w);
  const home = card.getByRole("link", { name: w.home });
  expect(home.getAttribute("href")).toBe("#roadmap");
  expect(home.className).toContain("primary");
  expect(screen.queryByRole("link", { name: w.go })).toBeNull();
  expect(screen.queryByText(w.opened)).toBeNull();
});

it.each(WORDS)("a studied or mastered stage offers the next one and keeps its undo or chip ($lang)", async (w) => {
  const path = (status: string) => [node("n0", "Recursion", 3, "verified_passed"), node("n1", "Merge sort", 4, status), node("n2", "Dynamic programming", 5)];
  setupPath(path("self_marked"), { k12: w.k12 });
  const undo = await screen.findByRole("button", { name: w.undo });
  expect(undo.className).not.toContain("primary");
  const go = screen.getByRole("link", { name: w.go });
  expect(go.getAttribute("href")).toBe("#stage/n2");
  expect(go.className).toContain("primary");
  cleanup();
  setupPath(path("verified_passed"), { k12: w.k12 });
  expect(await screen.findByText(w.mastered)).toBeTruthy();
  expect(screen.getByRole("link", { name: w.go }).getAttribute("href")).toBe("#stage/n2");
});

it("offers no next stage before this one is finished or after a failed check", async () => {
  setupPath([...LINEAR, node("n2", "Dynamic programming", 5)], { passed: false });
  await screen.findByRole("button", { name: "Test me" });
  expect(screen.queryByRole("link", { name: "Next stage →" })).toBeNull();
  const card = await takeStageCheck(WORDS[0]);
  expect(card.getByRole("button", { name: "Try again" }).className).toContain("primary");
  expect(screen.queryByRole("link", { name: "Next stage →" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Back to roadmap" })).toBeNull();
});

it("Learn next names the following stage when no edge says so, locked or not", async () => {
  setupPath([...LINEAR, node("n2", "Dynamic programming", 5, "locked")]);
  expect((await screen.findByRole("link", { name: "Dynamic programming" })).getAttribute("href")).toBe("#stage/n2");
  expect(screen.queryByText("Nothing yet")).toBeNull();
  cleanup();
  setupPath(LINEAR);
  expect(await screen.findByText("Nothing yet")).toBeTruthy();
});

it("waits for the refreshed roadmap after Mark as studied, so the next stage it opened is the one offered", async () => {
  let release: () => void = () => undefined;
  const reloaded = new Promise<void>((r) => (release = r));
  let marked = false;
  setup((m, p) => {
    if (p === "/courses") return [{ id: "c1", title: "Algorithms", code: "CS163", gating_mode: "soft" }];
    if (m === "PATCH") marked = true;
    if (p !== "/courses/c1/roadmaps") return undefined;
    const path = (n1: string, n2: string) => [{ ...ROADMAP, nodes: [node("n1", "Merge sort", 4, n1), node("n2", "Dynamic programming", 5, n2)] }];
    return marked ? reloaded.then(() => path("self_marked", "available")) : path("available", "locked");
  });
  fireEvent.click(await screen.findByRole("button", { name: "Mark as studied" }));
  await screen.findByRole("button", { name: "✓ Studied · undo" });
  expect(screen.queryByRole("link", { name: "Back to roadmap" })).toBeNull();
  release();
  expect((await screen.findByRole("link", { name: "Next stage →" })).getAttribute("href")).toBe("#stage/n2");
});

it("opens the stages a passed check unlocks in the preview too", async () => {
  installPreview();
  const read = async (courseId: string) => (await call<{ nodes: { id: string; status: string; gate_locked: boolean }[] }[]>(`/courses/${courseId}/roadmaps`))[0]?.nodes;
  const courses = await call<{ id: string }[]>("/courses");
  const maps = await Promise.all(courses.map(async (c) => ({ id: c.id, nodes: await read(c.id) })));
  const { id, nodes } = maps.find((m) => m.nodes)!;
  expect(nodes[1]).toMatchObject({ status: "locked", gate_locked: true });
  const r = await submitAssessment(nodes[0].id, [
    { question_id: "pv_q1", selected_index: 1 },
    { question_id: "pv_q2", selected_index: 0 },
    { question_id: "pv_q3", answer_text: "regulators" },
    { question_id: "pv_q4", answer_text: "To serve all end users, staff, sponsors and regulators" },
  ]);
  // Week 3 needs week 2 as well, so only week 2 opens.
  expect(r.unlocked_next_node_ids).toEqual([nodes[1].id]);
  const after = await read(id);
  expect(after[1]).toMatchObject({ status: "available", gate_locked: false });
  expect(after[2]).toMatchObject({ status: "locked", gate_locked: true });
});

it("formats inline LaTeX math in stage check questions without breaking prices (#700)", async () => {
  setup((_m, p) => {
    if (p === "/roadmap-nodes/n1/assessment")
      return {
        questions: [
          {
            id: "q_math",
            prompt: "The $10 book solves $T(n) = 2T(n/2) + O(n)$ and $\\frac{n+1}{2}$ (also $20).",
            choices: ["$\\Theta(n \\log n)$", "$O(n)$", "$O(n^2)$", "$O(1)$"],
            source_ref: "CLRS",
            source_page: 1,
            quote: "Master theorem.",
          },
        ],
        threshold_pct: 80,
      };
    return undefined;
  });
  fireEvent.click(await screen.findByRole("button", { name: "Test me" }));
  const prompt = await screen.findByText(/The \$10 book solves/);
  expect(prompt.textContent).toBe("The $10 book solves T(n) = 2T(n/2) + O(n) and (n+1)/2 (also $20).");
  expect(screen.getByText("Θ(n log n)")).toBeTruthy();
  expect(Array.from(prompt.querySelectorAll(".st-math"), (el) => el.textContent)).toEqual(["T(n) = 2T(n/2) + O(n)", "(n+1)/2"]);
});

it("reuses Stage exercise fetch when opening the Practice tab (#708)", async () => {
  let exerciseGets = 0;
  setup((m, p) => {
    if (m === "GET" && (p === "/roadmap-nodes/n1/exercises" || p.startsWith("/roadmap-nodes/n1/exercises?"))) {
      exerciseGets++;
    }
    return undefined;
  });
  fireEvent.click(await screen.findByRole("tab", { name: /Practice/ }));
  await waitFor(() => expect(exerciseGets).toBe(1));
});
