// @vitest-environment jsdom
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { renderNight } from "../../test/renderNight";
import { readDraft } from "./drafts";
import Start from "./Start";
import Upload from "./Upload";

const ME = { id: "u1", name: "Minh Anh", email: "a@b.co", account_level: "university", role: "learner" };
const QUESTIONS = {
  diagnostic_id: "diag_1",
  track: "it_cs",
  provider: "offline",
  fallback_reason: null,
  questions: [
    {
      id: "dq_1",
      course_code: "CS161",
      topic: "Algorithm Analysis",
      prompt: "Worst-case time of binary search?",
      choices: ["O(1)", "O(log n)", "O(n)"],
      origin: "ai_formative",
      source_ref: "CLRS §2.3",
      source_page: 27,
      quote: "Binary search halves the subarray.",
    },
    {
      id: "dq_2",
      course_code: "CS163",
      topic: "Hash Tables",
      prompt: "Which strategy stores every element in the table itself?",
      choices: ["Chaining", "Open addressing"],
      origin: "ai_formative",
      source_ref: "CLRS §11.4",
      source_page: 270,
      quote: "In open addressing, all elements occupy the hash table itself.",
    },
  ],
};
const MAP = {
  track: "it_cs",
  up_next: null,
  term_progress_pct: 0,
  tiers: [{ tier: 1, label: "Foundation" }],
  courses: [{ id: "crs_1", roadmap_id: "rm_1", code: "CS161", title: "Intro to Programming", tier: 1, status: "available", progress_pct: 0, origin: "curriculum_seed", selection_reason: "Matches your backend goal" }],
  edges: [],
};

beforeEach(() => {
  location.hash = "";
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(cleanup);

function api(calls: { method: string; path: string; body: unknown }[], me: Record<string, unknown> = ME, start: unknown = QUESTIONS) {
  let seeded = false;
  return (method: string, path: string, body: unknown) => {
    calls.push({ method, path, body });
    if (path === "/me") return me;
    if (path === "/courses") return seeded ? [{ id: "crs_1", title: "CS161 · Intro to Programming", code: "CS161", origin: "curriculum_seed", level: "university" }] : [];
    if (path === "/onboarding/diagnostic:start") return start;
    if (path === "/onboarding/diagnostic/diag_1:submit") {
      seeded = true;
      return { diagnostic_summary: { score_pct: 50, skill_bands: [{ area: "Programming Basics", level: "intermediate", score_pct: 50 }] }, program_map: MAP, pacing_warning: "Needs 12 h/week to finish by your deadline." };
    }
    return undefined;
  };
}

describe("Self-study gate", () => {
  it("goes goal → level → cited entry test → programme map, and opens #program", async () => {
    const calls: { method: string; path: string; body: unknown }[] = [];
    renderNight(<Start />, { route: "start", api: api(calls) });
    fireEvent.click(screen.getByRole("button", { name: "No syllabus? Start from a goal →" }));
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Start from a goal");

    // Step 1: the goal is required.
    const next = screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement;
    expect(next.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Your goal"), { target: { value: "Backend fundamentals" } });
    fireEvent.click(screen.getByRole("radio", { name: "10 h" }));
    fireEvent.click(next);

    // Step 2: self level.
    fireEvent.click(screen.getByRole("radio", { name: /Some experience/ }));
    expect(screen.getByRole("radio", { name: /Some experience/ }).getAttribute("aria-checked")).toBe("true");
    expect(document.querySelector('[role="radio"][aria-pressed]')).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Start the test" }));

    // Step 3: every question carries its source.
    expect(await screen.findByRole("heading", { name: "Worst-case time of binary search?" })).toBeTruthy();
    expect(screen.getByText(/Source: CLRS §2\.3 · p\.27/)).toBeTruthy();
    const start = calls.find((c) => c.path === "/onboarding/diagnostic:start");
    expect(start?.body).toEqual({ track: "it_cs", goal_text: "Backend fundamentals", self_level: "intermediate", weekly_hours: 10 });

    const cont = screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement;
    expect(cont.disabled).toBe(true);
    fireEvent.click(screen.getByRole("radio", { name: /O\(log n\)/ }));
    fireEvent.click(cont);
    expect(await screen.findByText(/Source: CLRS §11\.4 · p\.270/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Not sure" }));
    // A summary comes before the roadmap is built (#506 SUG-02): every answer traces to its source.
    fireEvent.click(screen.getByRole("button", { name: "Review my answers" }));
    expect(await screen.findByRole("heading", { name: "Your answers" })).toBeTruthy();
    expect(screen.getByText(/1 answered · 1 not sure/)).toBeTruthy();
    expect(calls.some((c) => c.path === "/onboarding/diagnostic/diag_1:submit")).toBe(false);
    expect(screen.getByText(/Source: CLRS §2\.3 · p\.27/)).toBeTruthy();
    // Change goes back to that question; Continue walks forward to the summary again.
    fireEvent.click(screen.getAllByRole("button", { name: "Change this answer" })[0]);
    expect(await screen.findByRole("heading", { name: "Worst-case time of binary search?" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(await screen.findByRole("button", { name: "Review my answers" }));
    fireEvent.click(await screen.findByRole("button", { name: "See my roadmap" }));

    const skip = await screen.findByRole("button", { name: "Skip animation" }, { timeout: 3000 });
    const submit = calls.find((c) => c.path === "/onboarding/diagnostic/diag_1:submit");
    expect(submit?.body).toEqual({
      answers: [
        { question_id: "dq_1", selected_index: 1, unsure: false },
        { question_id: "dq_2", selected_index: null, unsure: true },
      ],
    });
    // #557: the pacing warning and why each course was picked reach the learner.
    expect(await screen.findByText("Needs 12 h/week to finish by your deadline.")).toBeTruthy();
    expect(await screen.findByText(/Intro to Programming: Matches your backend goal/, undefined, { timeout: 3000 })).toBeTruthy();
    act(() => fireEvent.click(skip));
    await waitFor(() => expect(location.hash).toBe("#program"), { timeout: 3000 });
  });

  it("offers a retry and the single-course goal path when the test can't start", async () => {
    const calls: { method: string; path: string; body: unknown }[] = [];
    renderNight(<Upload />, {
      route: "upload",
      api: api(calls, ME, Response.json({ detail: "not_found" }, { status: 404 })),
    });
    fireEvent.click(screen.getByRole("button", { name: "No syllabus? Start from a goal →" }));
    fireEvent.change(screen.getByLabelText("Your goal"), { target: { value: "Python basics" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Start the test" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("We couldn’t prepare your test.");
    expect(alert.textContent).toContain("aren’t available on this server yet");
    expect(within(alert).getByRole("button", { name: "Try again" })).toBeTruthy();

    // The fallback runs the existing goal pipeline (one course from the goal text).
    fireEvent.click(within(alert).getByRole("button", { name: "Build one course from this goal" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/courses")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.path === "/courses")?.body).toMatchObject({ title: "Python basics" });
  });

  it("returns to the goal and says what is supported when no course fits it", async () => {
    const refusal = Response.json({ detail: "goal_not_covered" }, { status: 422 });
    renderNight(<Start />, { route: "start", api: api([], ME, refusal) });
    fireEvent.click(screen.getByRole("button", { name: "No syllabus? Start from a goal →" }));
    fireEvent.change(screen.getByLabelText("Your goal"), { target: { value: "grandmaster chess" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Start the test" }));
    expect(await screen.findByText("Pathly has no courses for this goal yet.")).toBeTruthy();
    expect((screen.getByLabelText("Your goal") as HTMLTextAreaElement).value).toBe("grandmaster chess");
    expect(screen.getByRole("button", { name: "Draft a syllabus with AI" })).toBeTruthy();
    // Asking again, or building one course from it, would only fail the same way.
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Build one course from this goal" })).toBeNull();
  });

  it("drafts a syllabus with AI and opens it for review without creating a course yet", async () => {
    const calls: { method: string; path: string; body: unknown }[] = [];
    const base = api(calls, ME, Response.json({ detail: "goal_not_covered" }, { status: 422 }));
    renderNight(<Start />, {
      route: "start",
      api: (m, p, b) => {
        const out = base(m, p, b);
        return p === "/syllabus:draft"
          ? { title: "Chess mastery", level: "university", language: "en", outcomes: [{ code: "CLO1", text: "Win basic endgames" }], weeks: [{ week: 1, topics: ["Opening principles"] }] }
          : out;
      },
    });
    fireEvent.click(screen.getByRole("button", { name: "No syllabus? Start from a goal →" }));
    fireEvent.change(screen.getByLabelText("Your goal"), { target: { value: "grandmaster chess" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Start the test" }));
    fireEvent.click(await screen.findByRole("button", { name: "Draft a syllabus with AI" }));
    await waitFor(() => expect(location.hash).toBe("#syllabus/ai-draft"));
    expect(calls.find((c) => c.path === "/syllabus:draft")?.body).toEqual({ goal_text: "grandmaster chess", self_level: "basic", weekly_hours: 6 });
    expect(readDraft("ai-draft")?.weeks).toEqual([{ week: 1, topics: ["Opening principles"] }]);
    expect(readDraft("ai-draft")?.ai_draft).toEqual({ level: "university", language: "en" });
    expect(calls.some((c) => c.path === "/courses" && c.method === "POST")).toBe(false);
    expect(calls.some((c) => c.path.includes("/syllabus") && c.path !== "/syllabus:draft")).toBe(false);
  });

  it("shows a clear message when AI refuses to draft a goal (goal_not_draftable)", async () => {
    const calls: { method: string; path: string; body: unknown }[] = [];
    const base = api(calls, ME, Response.json({ detail: "goal_not_covered" }, { status: 422 }));
    renderNight(<Start />, {
      route: "start",
      api: (m, p, b) =>
        p === "/syllabus:draft" ? Response.json({ detail: "goal_not_draftable" }, { status: 422 }) : base(m, p, b),
    });
    fireEvent.click(screen.getByRole("button", { name: "No syllabus? Start from a goal →" }));
    fireEvent.change(screen.getByLabelText("Your goal"), { target: { value: "asdf qwer" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Start the test" }));
    fireEvent.click(await screen.findByRole("button", { name: "Draft a syllabus with AI" }));
    expect(await screen.findByText("AI can’t draft a syllabus for this goal.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Draft a syllabus with AI" })).toBeNull();
  });

  it("keeps the draft action available when the AI service returns 503", async () => {
    const calls: { method: string; path: string; body: unknown }[] = [];
    const base = api(calls, ME, Response.json({ detail: "goal_not_covered" }, { status: 422 }));
    renderNight(<Start />, {
      route: "start",
      api: (m, p, b) =>
        p === "/syllabus:draft" ? Response.json({ detail: "llm_unavailable" }, { status: 503 }) : base(m, p, b),
    });
    fireEvent.click(screen.getByRole("button", { name: "No syllabus? Start from a goal →" }));
    fireEvent.change(screen.getByLabelText("Your goal"), { target: { value: "grandmaster chess" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Start the test" }));
    fireEvent.click(await screen.findByRole("button", { name: "Draft a syllabus with AI" }));
    expect(await screen.findByText("We couldn’t draft a syllabus.")).toBeTruthy();
    expect(screen.getByText(/busy or out of quota/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Draft a syllabus with AI" })).toBeTruthy();
  });

  it("asks in Vietnamese and sends the K-12 track for K-12 learners", async () => {
    const calls: { method: string; path: string; body: unknown }[] = [];
    renderNight(<Start />, { route: "start", api: api(calls, { ...ME, account_level: "k12" }) });
    fireEvent.click(await screen.findByRole("button", { name: "Không có đề cương? Bắt đầu từ một mục tiêu →" }));
    fireEvent.change(screen.getByLabelText("Mục tiêu của bạn"), { target: { value: "Ôn Toán 11" } });
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));
    expect(screen.getByRole("radiogroup", { name: "Trình độ hiện tại" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Làm bài kiểm tra" }));
    expect(await screen.findByText(/Câu 1 \/ 2/)).toBeTruthy();
    expect(calls.find((c) => c.path === "/onboarding/diagnostic:start")?.body).toMatchObject({ track: "k12_vn", self_level: "basic" });
  });

  it("keeps the IT/CS track when a university learner switches the UI to Vietnamese", async () => {
    const calls: { method: string; path: string; body: unknown }[] = [];
    renderNight(<Start />, { route: "start", api: api(calls, { ...ME, account_level: "university", language: "vi" }) });
    fireEvent.click(await screen.findByRole("button", { name: "Không có đề cương? Bắt đầu từ một mục tiêu →" }));
    fireEvent.change(screen.getByLabelText("Mục tiêu của bạn"), { target: { value: "Học cấu trúc dữ liệu" } });
    fireEvent.click(screen.getByRole("button", { name: "Tiếp tục" }));
    fireEvent.click(screen.getByRole("button", { name: "Làm bài kiểm tra" }));
    expect(await screen.findByText(/Câu 1 \/ 2/)).toBeTruthy();
    expect(calls.find((c) => c.path === "/onboarding/diagnostic:start")?.body).toMatchObject({ track: "it_cs", self_level: "basic" });
  });

  it("goes back to the upload box", () => {
    renderNight(<Start />, { route: "start", api: api([]) });
    fireEvent.click(screen.getByRole("button", { name: "No syllabus? Start from a goal →" }));
    fireEvent.click(screen.getByRole("button", { name: "← Upload a document instead" }));
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Start with a document");
    expect(screen.getByTestId("entry-file")).toBeTruthy();
  });

  it("omits Entry test score: 0% when no diagnostic questions were asked", async () => {
    renderNight(<Start />, {
      route: "start",
      api: (method, path) => {
        if (path === "/me") return ME;
        if (path === "/courses") return [];
        if (path === "/onboarding/diagnostic:start") {
          return { diagnostic_id: "diag_0", track: "it_cs", provider: "offline", fallback_reason: null, questions: [] };
        }
        if (path === "/onboarding/diagnostic/diag_0:submit") {
          return { diagnostic_summary: { score_pct: 0, skill_bands: [] }, program_map: MAP, pacing_warning: null };
        }
        return method === "GET" ? [] : undefined;
      },
    });
    fireEvent.click(screen.getByRole("button", { name: "No syllabus? Start from a goal →" }));
    fireEvent.change(screen.getByLabelText("Your goal"), { target: { value: "Discrete math" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Start the test" }));
    const skip = await screen.findByRole("button", { name: "Skip animation" }, { timeout: 3000 });
    expect(screen.queryByText(/Entry test score: 0%/)).toBeNull();
    expect(await screen.findByText(/Laying out 1 course by tier/)).toBeTruthy();
    act(() => fireEvent.click(skip));
  });

  it("renders summary entries with a topic summary label instead of a blockquote (#631)", async () => {
    const startWithSummary = {
      ...QUESTIONS,
      questions: [
        { ...QUESTIONS.questions[0], quote_kind: "summary" },
        { ...QUESTIONS.questions[1], quote_kind: "verbatim" },
      ],
    };
    renderNight(<Start />, { route: "start", api: api([], ME, startWithSummary) });
    fireEvent.click(screen.getByRole("button", { name: "No syllabus? Start from a goal →" }));
    fireEvent.change(screen.getByLabelText("Your goal"), { target: { value: "Algorithms" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Start the test" }));
    expect(await screen.findByRole("heading", { name: "Worst-case time of binary search?" })).toBeTruthy();
    expect(screen.getByText(/Topic summary \(not a verbatim quote\):/)).toBeTruthy();
    expect(document.querySelector("blockquote.excerpt")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: /O\(log n\)/ }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { name: /Which strategy stores every element/ })).toBeTruthy();
    const bq = document.querySelector("blockquote.excerpt");
    expect(bq).toBeTruthy();
    expect(bq?.textContent).toContain("In open addressing");
  });
});
