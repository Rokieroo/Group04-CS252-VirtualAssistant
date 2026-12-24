// @vitest-environment jsdom
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BackendError } from "../../../api/backend";
import { readPages } from "../../../api/demoParser";
import { syllabusError } from "../../../api/syllabus";
import snapshot from "../../../demo-data/course.json";
import { renderNight } from "../../test/renderNight";
import Courses from "./Courses";
import { describeProblem } from "./pipeline";
import SignIn from "./SignIn";
import Start from "./Start";
import Upload from "./Upload";
import { genesisOrder } from "./Uploader";

vi.mock("../../../api/demoParser", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../../api/demoParser")>();
  return { ...real, readPages: vi.fn(real.readPages) };
});

const rec = snapshot.responses as Record<string, unknown>;
const COURSE = { id: "c1", title: "CS163 · Data Structures", code: "CS163", origin: "syllabus_import", level: "university" };
const ROADMAP = Object.entries(rec).find(([k]) => /^GET \/roadmaps\/[^/]+$/.test(k))![1] as { id: string; nodes: { id: string; type: string }[] };
const EDGES = rec[`GET /roadmaps/${ROADMAP.id}/edges`];
const SYLLABUS = Object.entries(rec).find(([k]) => /^GET \/courses\/[^/]+\/syllabus$/.test(k))![1] as { raw_text: string };
const ME = { id: "u1", name: "Minh Anh", email: "a@b.co", account_level: "university", role: "learner" };

beforeEach(() => {
  vi.mocked(readPages).mockClear();
  location.hash = "";
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(cleanup);

describe("SignIn", () => {
  it("validates the form before sending, asks for parental consent under 18, then signs in", async () => {
    const calls: string[] = [];
    renderNight(<SignIn />, {
      route: "signin",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (p === "/auth/login") return { access_token: "t1" };
        if (p === "/me") return ME;
        if (p === "/courses") return [];
      },
    });
    fireEvent.click(screen.getByRole("tab", { name: "Create account" }));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "nope" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "short" } });
    fireEvent.change(screen.getByLabelText("Birth year"), { target: { value: String(new Date().getUTCFullYear() - 15) } });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Enter a valid email address.")).toBeTruthy();
    expect(screen.getByText("Password must be at least 8 characters.")).toBeTruthy();
    expect(screen.getByText(/parent or guardian must agree/)).toBeTruthy();
    expect(screen.getByLabelText(/My parent or guardian agrees/)).toBeTruthy();
    expect(calls.some((c) => c.includes("/auth/"))).toBe(false);

    fireEvent.click(screen.getByRole("tab", { name: "Sign in" }));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@b.co" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "longenough" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(location.hash).toBe("#courses"));
    expect(calls).toContain("POST /auth/login");
  });

  it("asks a learner who turns 18 this year for consent, and says why (#628)", () => {
    renderNight(<SignIn />, { route: "signin", api: () => undefined });
    fireEvent.click(screen.getByRole("tab", { name: "Create account" }));
    const year = new Date().getUTCFullYear();
    const birthYear = screen.getByLabelText("Birth year");
    fireEvent.change(birthYear, { target: { value: String(year - 18) } });
    expect(screen.getByLabelText(/My parent or guardian agrees.*turn 18 this year/)).toBeTruthy();
    fireEvent.change(birthYear, { target: { value: String(year - 19) } });
    expect(screen.queryByLabelText(/My parent or guardian agrees/)).toBeNull();
  });

  it("explains a wrong password", async () => {
    renderNight(<SignIn />, {
      route: "signin",
      api: (_m, p) => (p === "/auth/login" ? Response.json({ detail: "Invalid email or password" }, { status: 401 }) : undefined),
    });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@b.co" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "longenough" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("That email and password don’t match.")).toBeTruthy();
  });
});

describe("SignIn edge cases", () => {
  it("asks for a letter and a digit before registering, and shows a server 422 as a sentence", async () => {
    const calls: string[] = [];
    renderNight(<SignIn />, {
      route: "signin",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (p === "/auth/register") return Response.json({ detail: [{ msg: "Value error, Email domain is not allowed" }] }, { status: 422 });
      },
    });
    fireEvent.click(screen.getByRole("tab", { name: "Create account" }));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@b.co" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "onlyletters" } });
    fireEvent.change(screen.getByLabelText("Birth year"), { target: { value: "1990" } });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Password needs at least one letter and one digit.")).toBeTruthy();
    expect(calls.some((c) => c.includes("/auth/"))).toBe(false);

    fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: "letters123" } });
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Email domain is not allowed")).toBeTruthy();
  });

  it("clears a sign-in failure when switching to Create account from the link", async () => {
    renderNight(<SignIn />, {
      route: "signin",
      api: (_m, p) => (p === "/auth/login" ? Response.json({ detail: "Invalid email or password" }, { status: 401 }) : undefined),
    });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@b.co" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "longenough1" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("That email and password don’t match.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Create an account" }));
    expect(screen.queryByText("That email and password don’t match.")).toBeNull();
    expect(screen.getByLabelText("Birth year")).toBeTruthy();
  });
});

describe("Start", () => {
  it("refuses a file over 20 MB without uploading it", async () => {
    const calls: string[] = [];
    renderNight(<Start />, { route: "start", api: (m, p) => void calls.push(`${m} ${p}`) });
    const big = new File(["x"], "CS163_Syllabus.pdf", { type: "application/pdf" });
    Object.defineProperty(big, "size", { value: 34 * 1024 * 1024 });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [big] } });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("This file is 34 MB. The limit is 20 MB.");
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]);
  });

  it("maps the backend's not_a_syllabus to a readable message", async () => {
    renderNight(<Start />, {
      route: "start",
      api: (m, p) => {
        if (m === "POST" && p === "/courses") return COURSE;
        if (p === "/courses/c1/sources") return { file_name: "notes.txt", pages: 1 };
        if (p === "/courses/c1/syllabus:parse") return Response.json({ detail: "not_a_syllabus" }, { status: 422 });
      },
    });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["hello"], "notes.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: "Analyze & build" }));
    expect(await screen.findByText("This doesn’t look like a syllabus.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "No syllabus? Start from a goal →" })).toBeTruthy();
  });
});

describe("Upload pipeline failures", () => {
  it("sends a draft with blocking warnings to review for the new course, not the selected one", async () => {
    localStorage.setItem("pathly.night.course", "c0");
    let created = false;
    renderNight(<Upload />, {
      route: "upload",
      api: (m, p) => {
        if (p === "/me") return ME;
        if (m === "GET" && p === "/courses") return created ? [{ ...COURSE, id: "c0", title: "Old" }, COURSE] : [{ ...COURSE, id: "c0", title: "Old" }];
        if (m === "POST" && p === "/courses") {
          created = true;
          return COURSE;
        }
        if (p === "/courses/c1/sources") return { file_name: "CS163.txt", pages: 1 };
        if (p === "/courses/c1/syllabus:parse")
          return { parsed: { course: {}, outcomes: [], weeks: [], assessments: [], textbooks: [] }, warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } };
        if (/\/roadmaps$/.test(p)) return [];
      },
    });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Week 1"], "CS163.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: /Analyze & build|Create new anyway/ }));
    await waitFor(() => expect(location.hash).toBe("#syllabus/c1"));
    expect(JSON.parse(sessionStorage.getItem("pathly.syllabusDraft.c1") ?? "null")?.file_name).toBe("CS163.txt");
  });

  it("lists a course created before a failed upload and reuses it on retry instead of adding another", async () => {
    const calls: string[] = [];
    let uploads = 0;
    renderNight(<Start />, {
      route: "start",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (m === "GET" && p === "/courses") return calls.includes("POST /courses") ? [COURSE] : [];
        if (m === "POST" && p === "/courses") return COURSE;
        if (p === "/courses/c1/sources") return ++uploads === 1 ? Response.json({ detail: "busy" }, { status: 503 }) : { file_name: "CS163.txt", pages: 1 };
        if (p === "/courses/c1/syllabus:parse") return Response.json({ detail: "not_a_syllabus" }, { status: 422 });
        if (/\/roadmaps$/.test(p)) return [];
      },
    });
    const file = () => new File(["Week 1"], "CS163.txt", { type: "text/plain" });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [file()] } });
    fireEvent.click(screen.getByRole("button", { name: "Analyze & build" }));
    await screen.findByRole("alert");
    await waitFor(() => expect(calls.filter((c) => c === "GET /courses").length).toBeGreaterThan(1));
    fireEvent.click(screen.getByRole("button", { name: "Try another file" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [file()] } });
    fireEvent.click(screen.getByRole("button", { name: /Analyze & build|Create new anyway/ }));
    expect(await screen.findByText("This doesn’t look like a syllabus.")).toBeTruthy();
    expect(calls.filter((c) => c === "POST /courses")).toHaveLength(1);
    expect(uploads).toBe(2);
  });
});

describe("Upload", () => {
  it("asks which kind a document is when it cannot tell, before creating anything (#691)", async () => {
    const calls: string[] = [];
    renderNight(<Upload />, {
      route: "upload",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (m === "POST" && p === "/courses") return COURSE;
        if (p === "/courses/c1/sources") return { file_name: "khung.txt", pages: 1 };
        if (p === "/courses/c1/syllabus:parse") return Response.json({ detail: "not_a_syllabus" }, { status: 422 });
      },
    });
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Toán, Ngữ văn"], "khung_chuong_trinh.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: "Analyze & build" }));
    expect(await screen.findByText("Is this one course or a whole curriculum?")).toBeTruthy();
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "One course" }));
    expect(await screen.findByText("This doesn’t look like a syllabus.")).toBeTruthy();
    expect(calls).toContain("POST /courses");
    expect(screen.queryByText("Is this one course or a whole curriculum?")).toBeNull();
  });

  it("sends the whole of a pasted text whose accents are stored apart from their letters (#638)", async () => {
    let sent = "";
    renderNight(<Upload />, {
      route: "upload",
      api: (m, p, body) => {
        if (m === "POST" && p === "/courses") return COURSE;
        if (p.endsWith("/syllabus:parse")) {
          sent = (body as { text: string }).text;
          return Response.json({ detail: "not_a_syllabus" }, { status: 422 });
        }
      },
    });
    const text = `Tuần 1\n${"ệ".repeat(60000)}`.normalize("NFD"); // 180,000 characters, 60,000 once joined
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.click(screen.getByText("Or paste the text"));
    await userEvent.click(screen.getByLabelText("Syllabus text"));
    await userEvent.paste(text);
    fireEvent.click(screen.getByRole("button", { name: "Map this text" }));
    expect(await screen.findByText("This doesn’t look like a syllabus.")).toBeTruthy();
    expect(sent.normalize("NFC")).toBe(text.normalize("NFC"));
  });

  it("runs the pipeline, plays genesis and opens the new roadmap", async () => {
    let created = false;
    const roadmap = { ...ROADMAP, course_id: "c1" };
    renderNight(<Upload />, {
      route: "upload",
      api: (m, p) => {
        if (p === "/me") return ME;
        if (m === "GET" && p === "/courses") return created ? [COURSE] : [{ ...COURSE, id: "c0", title: "Old" }];
        if (m === "POST" && p === "/courses") {
          created = true;
          return COURSE;
        }
        if (p === "/courses/c1/sources") return { file_name: "CS163.txt", pages: 3 };
        if (p === "/courses/c1/syllabus:parse")
          return { parsed: JSON.parse(SYLLABUS.raw_text), warnings: [], pages: 3, status: "draft", source_pages: { 1: "x" } };
        if (p === "/courses/c1/syllabus") return { id: "s1" };
        if (p === "/courses/c1/roadmap:generate") return roadmap;
        if (p === `/roadmaps/${roadmap.id}/edges`) return EDGES;
        if (p === "/courses/c1/roadmaps") return [roadmap];
        if (p === `/roadmaps/${roadmap.id}/graph`) return { nodes: roadmap.nodes, edges: [] };
        if (p === "/courses/c0/roadmaps") return [];
      },
    });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Week 1"], "CS163.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: /Analyze & build|Create new anyway/ }));
    const skip = await screen.findByRole("button", { name: "Skip animation" }, { timeout: 3000 });
    act(() => fireEvent.click(skip));
    await waitFor(() => expect(location.hash).toBe("#roadmap"), { timeout: 3000 });
    expect(localStorage.getItem("pathly.night.course")).toBe("c1");
  });

  it("places prerequisites before what they unlock", () => {
    const { order } = genesisOrder([{ id: "b" }, { id: "a" }, { id: "c" }], [
      { parent_id: "a", child_id: "b" },
      { parent_id: "b", child_id: "c" },
    ]);
    expect(order.map((n) => n.id)).toEqual(["a", "b", "c"]);
  });
});

describe("Courses", () => {
  it("shows stages due, reviews due and upcoming milestones, and opens a course", async () => {
    const asked: string[] = [];
    renderNight(<Courses />, {
      api: (_m, p) => {
        asked.push(p);
        if (p === "/me") return ME;
        if (p === "/courses") return [COURSE];
        if (p === "/today")
          return { day: "2026-12-10", total_minutes: 60, free_minutes: 60, items: [{ kind: "study", title: "Merge sort", minutes: 45, reason: "", node_id: "n1" }], deferred: [] };
        if (p === "/reviews/due") return [{ item_id: "r1" }, { item_id: "r2" }];
        if (p === "/program-map") return { courses: [{ id: "c1", progress_pct: 50 }] };
        if (p === "/courses/c1/roadmaps")
          return [
            {
              id: "rm1",
              course_id: "c1",
              created_at: "2026-12-01",
              nodes: [
                { id: "n1", type: "topic", title: "Merge sort", status: "available", week: 4, due_at: null },
                { id: "n0", type: "topic", title: "Arrays", status: "done", week: 1, due_at: null },
                { id: "m1", type: "milestone", title: "Midterm · 30%", week: 7, due_at: "2099-01-21T00:00:00Z" },
                { id: "m2", type: "milestone", title: "Final · 40%", week: 1, resolved_week: 15, due_at: null },
              ],
            },
          ];
      },
    });
    const today = await screen.findByRole("region", { name: "Today" });
    expect(await within(today).findByText("Merge sort")).toBeTruthy();
    expect(await within(today).findByText("2 cards")).toBeTruthy();
    expect(await within(today).findByText("Midterm · 30%")).toBeTruthy();
    // An undated Final sits at its resolved_week, never at the raw week 1.
    expect(within(today).getByText("Week 15")).toBeTruthy();
    expect(within(today).queryByText("Week 1")).toBeNull();
    expect(screen.queryByText(/Getting started ·/)).toBeNull();
    expect(localStorage.getItem("pathly.night.guide.hidden")).toBeNull();
    expect(asked).not.toContain("/availability");
    expect(await screen.findByText("50%")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Data Structures" }));
    expect(location.hash).toBe("#roadmap");
  });
  it("hides a course from the ⋯ menu, says so, and shows it again", async () => {
    renderNight(<Courses />, {
      api: (_m, p) => {
        if (p === "/me") return ME;
        if (p === "/courses") return [COURSE];
        if (p === "/today") return { day: "2026-12-10", total_minutes: 0, free_minutes: 0, items: [], deferred: [] };
        if (p === "/reviews/due") return [];
        if (p === "/courses/c1/roadmaps") return [];
        if (p === "/availability") return [];
      },
    });
    const menu = await screen.findByRole("button", { name: "Course options: CS163 · Data Structures" });
    fireEvent.click(menu);
    fireEvent.click(screen.getByRole("menuitem", { name: "Hide" }));
    expect(screen.queryByRole("button", { name: "Data Structures" })).toBeNull();
    expect(screen.getByText("Course hidden.")).toBeTruthy();
    expect(JSON.parse(localStorage.getItem("pathly.night.hiddenCourses") || "[]")).toEqual(["c1"]);
    fireEvent.click(screen.getByRole("button", { name: "1 hidden course" }));
    fireEvent.click(screen.getByRole("button", { name: "Show" }));
    expect(await screen.findByRole("button", { name: "Data Structures" })).toBeTruthy();
  });
  it("selects the course that owns a stage due today before opening it", async () => {
    localStorage.setItem("pathly.night.course", "c1");
    const OTHER = { ...COURSE, id: "c2", title: "MTH101 · Calculus", code: "MTH101" };
    const rm = (course: string, id: string, title: string) => [
      { id: "rm-" + course, course_id: course, created_at: "2026-12-01", nodes: [{ id, type: "topic", title, status: "available", week: 1, due_at: null }] },
    ];
    renderNight(<Courses />, {
      api: (_m, p) => {
        if (p === "/me") return ME;
        if (p === "/courses") return [COURSE, OTHER];
        if (p === "/today")
          return { day: "2026-12-10", total_minutes: 30, free_minutes: 60, items: [{ kind: "study", title: "Limits", minutes: 30, reason: "", node_id: "n9" }], deferred: [] };
        if (p === "/reviews/due") return [];
        if (p === "/courses/c1/roadmaps") return rm("c1", "n1", "Merge sort");
        if (p === "/courses/c2/roadmaps") return rm("c2", "n9", "Limits");
        if (p === "/availability") return [];
      },
    });
    const today = await screen.findByRole("region", { name: "Today" });
    fireEvent.click(await within(today).findByText("Limits"));
    await waitFor(() => expect(location.hash).toBe("#stage/n9"));
    expect(localStorage.getItem("pathly.night.course")).toBe("c2");
  });
});

describe("Uploader checks and continuations", () => {
  it("refuses a file over 20 MB before reading it to detect its kind", async () => {
    const calls: string[] = [];
    renderNight(<Start />, { route: "start", api: (m, p) => void calls.push(`${m} ${p}`) });
    const big = new File(["x"], "syllabus.pdf", { type: "application/pdf" });
    Object.defineProperty(big, "size", { value: 34 * 1024 * 1024 });
    // "Detect for me" is the default kind.
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [big] } });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("This file is 34 MB. The limit is 20 MB.");
    expect(readPages).not.toHaveBeenCalled();
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]);
  });

  it("does not open the syllabus page once the learner has left during the list reload", async () => {
    localStorage.setItem("pathly.night.course", "c0");
    let created = false;
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    let leave!: () => void;
    function Host() {
      const [on, setOn] = useState(true);
      leave = () => setOn(false);
      return on ? <Upload /> : <p>Settings</p>;
    }
    renderNight(<Host />, {
      route: "upload",
      api: async (m, p) => {
        if (p === "/me") return ME;
        if (m === "GET" && p === "/courses") {
          if (!created) return [{ ...COURSE, id: "c0", title: "Old" }];
          await gate;
          return [{ ...COURSE, id: "c0", title: "Old" }, COURSE];
        }
        if (m === "POST" && p === "/courses") {
          created = true;
          return COURSE;
        }
        if (p === "/courses/c1/sources") return { file_name: "CS163.txt", pages: 1 };
        if (p === "/courses/c1/syllabus:parse")
          return { parsed: { course: {}, outcomes: [], weeks: [], assessments: [], textbooks: [] }, warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } };
        if (/\/roadmaps$/.test(p)) return [];
      },
    });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Week 1"], "CS163.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: /Analyze & build|Create new anyway/ }));
    await waitFor(() => expect(created).toBe(true));
    // The draft needs review: the uploader now waits on the course list.
    await waitFor(() => expect(sessionStorage.getItem("pathly.syllabusDraft.c1")).not.toBeNull());
    act(() => {
      location.hash = "#settings";
      leave();
    });
    await act(async () => {
      release();
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(location.hash).toBe("#settings");
    expect(localStorage.getItem("pathly.night.course")).toBe("c0");
  });

  it("leaves the busy state with a Retry when the reloaded list lacks the new course", async () => {
    let created = false;
    let listOk = false;
    const roadmap = { ...ROADMAP, course_id: "c1" };
    renderNight(<Start />, {
      route: "start",
      api: (m, p) => {
        if (p === "/me") return ME;
        if (m === "GET" && p === "/courses") {
          if (!created) return [];
          return listOk ? [COURSE] : Response.json({ detail: "busy" }, { status: 503 });
        }
        if (m === "POST" && p === "/courses") {
          created = true;
          return COURSE;
        }
        if (p === "/courses/c1/sources") return { file_name: "CS163.txt", pages: 3 };
        if (p === "/courses/c1/syllabus:parse")
          return { parsed: JSON.parse(SYLLABUS.raw_text), warnings: [], pages: 3, status: "draft", source_pages: { 1: "x" } };
        if (p === "/courses/c1/syllabus") return { id: "s1" };
        if (p === "/courses/c1/roadmap:generate") return roadmap;
        if (p === `/roadmaps/${roadmap.id}/edges`) return EDGES;
        if (p === "/courses/c1/roadmaps") return [roadmap];
        if (p === `/roadmaps/${roadmap.id}/graph`) return { nodes: roadmap.nodes, edges: [] };
      },
    });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Week 1"], "CS163.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: "Analyze & build" }));
    const skip = await screen.findByRole("button", { name: "Skip animation" }, { timeout: 3000 });
    act(() => fireEvent.click(skip));
    expect(await screen.findByText("Your course was created, but the course list did not load.", undefined, { timeout: 3000 })).toBeTruthy();
    // The controls are usable again.
    expect((screen.getByRole("button", { name: "Choose a file" }) as HTMLButtonElement).disabled).toBe(false);
    listOk = true;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(location.hash).toBe("#roadmap"), { timeout: 3000 });
    expect(localStorage.getItem("pathly.night.course")).toBe("c1");
  });

  it("resumes a failed import only for the same document: another file with the same name starts a new course", async () => {
    const calls: string[] = [];
    let n = 0;
    renderNight(<Start />, {
      route: "start",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (m === "GET" && p === "/courses") return [];
        if (m === "POST" && p === "/courses") return { ...COURSE, id: `c${++n}` };
        if (/^\/courses\/c\d\/sources$/.test(p)) return Response.json({ detail: "busy" }, { status: 503 });
        if (/\/roadmaps$/.test(p)) return [];
      },
    });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Week 1 · first"], "syllabus.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: "Analyze & build" }));
    await screen.findByRole("alert");
    // Retry resumes the same run: same course.
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(calls.filter((c) => c === "POST /courses/c1/sources")).toHaveLength(2));
    await screen.findByRole("alert");
    expect(calls.filter((c) => c === "POST /courses")).toHaveLength(1);
    // A different document that happens to share the name is a new import.
    fireEvent.click(screen.getByRole("button", { name: "Try another file" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Week 1 · other"], "syllabus.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: "Analyze & build" }));
    await waitFor(() => expect(calls.filter((c) => c === "POST /courses")).toHaveLength(2));
    await waitFor(() => expect(calls).toContain("POST /courses/c2/sources"));
  });
});

describe("Course cards and Today stages", () => {
  const today = (items: unknown[] = []) => ({ day: "2026-12-10", total_minutes: 0, free_minutes: 0, items, deferred: [] });
  const card = (nodes: unknown[], programMap?: unknown) =>
    renderNight(<Courses />, {
      api: (_m, p) => {
        if (p === "/me") return ME;
        if (p === "/courses") return [COURSE];
        if (p === "/today") return today();
        if (p === "/reviews/due") return [];
        if (p === "/availability") return [];
        if (p === "/program-map") return programMap;
        if (p === "/courses/c1/roadmaps") return [{ id: "rm1", course_id: "c1", created_at: "2026-12-01", nodes }];
      },
    });

  it("marks the stages that do not fit today, so the card never suggests them for today (#679)", async () => {
    const stage = (title: string, minutes: number, node_id: string) => ({ kind: "study", title, minutes, reason: "", node_id });
    renderNight(<Courses />, {
      api: (_m, p) => (p === "/me" ? ME : p === "/today" ? { ...today([stage("Arrays", 120, "n0")]), free_minutes: 300, deferred: [stage("Graphs", 275, "n1")] } : []),
    });
    const region = await screen.findByRole("region", { name: "Today" });
    const row = async (title: string) => (await within(region).findByText(title)).closest("a")!.textContent;
    expect(await row("Arrays")).toBe("Arrays120 min");
    expect(await row("Graphs")).toBe("Graphs275 min · later");
  });

  it("marks a saved AI outline as an unverified draft (#588)", async () => {
    renderNight(<Courses />, {
      api: (_m, p) => (p === "/me" ? ME : p === "/courses" ? [{ ...COURSE, code: "", title: "Chess", origin: "ai_draft" }] : p === "/today" ? today() : []),
    });
    expect(await screen.findByText(/AI draft, unverified/)).toBeTruthy();
  });

  it("shows the backend's canonical progress, not a share of topic statuses", async () => {
    card(
      [
        { id: "n0", type: "topic", title: "Arrays", status: "done", week: 1, due_at: null },
        { id: "m1", type: "milestone", title: "Midterm", status: "available", week: 7, due_at: null },
      ],
      { courses: [{ id: "c1", progress_pct: 50 }] },
    );
    expect(await screen.findByText("50%")).toBeTruthy();
    expect(screen.queryByText("100%")).toBeNull();
    expect(screen.getByText("Next: Midterm")).toBeTruthy();
  });

  it("without the program map, counts every canonical stage and leaves the learner's own topics out", async () => {
    card([
      { id: "n0", type: "topic", title: "Arrays", status: "done", week: 1, due_at: null },
      { id: "m1", type: "milestone", title: "Midterm", status: "available", week: 7, due_at: null },
      { id: "u1", type: "topic", title: "My notes", status: "done", origin: "user_custom", week: 2, due_at: null },
    ]);
    expect(await screen.findByText("50%")).toBeTruthy();
  });

  it("says the remaining stages are locked instead of every stage done", async () => {
    card(
      [
        { id: "p", type: "topic", title: "Prerequisite", status: "self_marked", week: 1, due_at: null },
        { id: "t", type: "topic", title: "Child", status: "locked", gate_locked: true, week: 2, due_at: null },
      ],
      { courses: [{ id: "c1", progress_pct: 50 }] },
    );
    expect(await screen.findByText("The remaining stages are locked")).toBeTruthy();
    expect(screen.queryByText("Every stage done")).toBeNull();
  });

  it("names the stage's own course in its link, for a new tab", async () => {
    localStorage.setItem("pathly.night.course", "c1");
    const OTHER = { ...COURSE, id: "c2", title: "MTH101 · Calculus", code: "MTH101" };
    renderNight(<Courses />, {
      api: (_m, p) => {
        if (p === "/me") return ME;
        if (p === "/courses") return [COURSE, OTHER];
        if (p === "/today") return today([{ kind: "study", title: "Limits", minutes: 30, reason: "", node_id: "n9" }]);
        if (p === "/reviews/due") return [];
        if (p === "/availability") return [];
        if (p === "/courses/c1/roadmaps") return [{ id: "rm-c1", course_id: "c1", created_at: "2026-12-01", nodes: [] }];
        if (p === "/courses/c2/roadmaps")
          return [{ id: "rm-c2", course_id: "c2", created_at: "2026-12-01", nodes: [{ id: "n9", type: "topic", title: "Limits", status: "available", week: 1, due_at: null }] }];
      },
    });
    const region = await screen.findByRole("region", { name: "Today" });
    const link = (await within(region).findByText("Limits")).closest("a")!;
    await waitFor(() => expect(link.getAttribute("href")).toMatch(/\?course=c2#stage\/n9$/));
  });

  it("drops a stage lookup that finishes after the learner left the screen", async () => {
    localStorage.setItem("pathly.night.course", "c1");
    const OTHER = { ...COURSE, id: "c2", title: "MTH101 · Calculus", code: "MTH101" };
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const view = renderNight(<Courses />, {
      api: async (_m, p) => {
        if (p === "/me") return ME;
        if (p === "/courses") return [COURSE, OTHER];
        if (p === "/today") return today([{ kind: "study", title: "Limits", minutes: 30, reason: "", node_id: "n9" }]);
        if (p === "/reviews/due") return [];
        if (p === "/availability") return [];
        if (p === "/courses/c1/roadmaps") return [{ id: "rm-c1", course_id: "c1", created_at: "2026-12-01", nodes: [] }];
        if (p === "/courses/c2/roadmaps") {
          await gate;
          return [{ id: "rm-c2", course_id: "c2", created_at: "2026-12-01", nodes: [{ id: "n9", type: "topic", title: "Limits", status: "available", week: 1, due_at: null }] }];
        }
      },
    });
    const region = await screen.findByRole("region", { name: "Today" });
    fireEvent.click(await within(region).findByText("Limits"));
    act(() => {
      location.hash = "#settings";
      view.unmount();
    });
    await act(async () => {
      release();
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(location.hash).toBe("#settings");
    expect(localStorage.getItem("pathly.night.course")).toBe("c1");
  });
});

describe("Staged upload, duplicates, and level warning (#443)", () => {
  it("stages an attached file so the learner can remove it before uploading", async () => {
    const calls: string[] = [];
    renderNight(<Start />, { route: "start", api: (m, p) => { calls.push(`${m} ${p}`); return p === "/courses" ? [] : undefined; } });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Week 1"], "CS201.txt", { type: "text/plain" })] } });
    expect(await screen.findByText("CS201.txt")).toBeTruthy();
    expect(calls.some((c) => c.startsWith("POST"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(screen.queryByText("CS201.txt")).toBeNull();
    expect(screen.getByRole("button", { name: "Choose a file" })).toBeTruthy();
  });

  it("warns on duplicate syllabus upload and can update the existing course instead of creating a new one", async () => {
    const calls: string[] = [];
    renderNight(<Upload />, {
      route: "upload",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (p === "/me") return ME;
        if (m === "GET" && p === "/courses") return [COURSE];
        if (p === "/courses/c1/sources") return { file_name: "CS163.txt", pages: 1 };
        if (p === "/courses/c1/syllabus:parse")
          return { parsed: { course: {}, outcomes: [], weeks: [], assessments: [], textbooks: [] }, warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } };
        if (/\/roadmaps$/.test(p)) return [];
      },
    });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Week 1"], "CS163.txt", { type: "text/plain" })] } });
    expect(await screen.findByText(/already exists\./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Update existing" }));
    await waitFor(() => expect(location.hash).toBe("#syllabus/c1"));
    expect(calls.filter((c) => c === "POST /courses")).toHaveLength(0);
    expect(calls).toContain("POST /courses/c1/sources");
  });

  it("shows a soft non-blocking warning when a K-12 learner stages a university syllabus", async () => {
    renderNight(<Upload />, {
      route: "upload",
      api: (_m, p) => {
        if (p === "/me") return { ...ME, account_level: "k12" };
        if (p === "/courses") return [];
      },
    });
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Week 1"], "University_CS301.txt", { type: "text/plain" })] } });
    expect(await screen.findByText(/đề cương Đại học/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Phân tích & tạo lộ trình" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("maps garbled_syllabus 422 to readable font and DOCX/TXT guidance", () => {
    const err = new BackendError(422, "garbled_syllabus");
    expect(syllabusError(err)).toMatch(/DOCX.*embedded fonts/i);
    const en = describeProblem(err, { vi: false });
    expect(en.kind).toBe("corrupt");
    expect(en.detail).toMatch(/DOCX.*embedded fonts/i);
    const vi = describeProblem(err, { vi: true });
    expect(vi.kind).toBe("corrupt");
    expect(vi.detail).toMatch(/DOCX\/TXT.*nhúng font/i);
  });
});

it("reads each course's roadmap once for the course cards and the Today card (#524)", async () => {
  const gets: string[] = [];
  const topic = (id: string, title: string) => ({ id, title, type: "topic", status: "available", week: 1 });
  renderNight(<Courses />, {
    route: "courses",
    api: (m, p) => {
      if (m === "GET") gets.push(p);
      if (p === "/me") return ME;
      if (p === "/courses") return [{ id: "c1", title: "Data Structures", code: "CS163" }, { id: "c2", title: "Operating Systems", code: "CS202" }];
      if (p === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", created_at: "2026-12-01T00:00:00Z", nodes: [topic("a1", "Arrays")] }];
      if (p === "/courses/c2/roadmaps") return [{ id: "r2", course_id: "c2", created_at: "2026-12-01T00:00:00Z", nodes: [topic("p1", "Paging")] }];
      if (p === "/today") return { day: "2026-12-10", total_minutes: 30, free_minutes: 60, items: [{ title: "Paging", minutes: 30, reason: "", kind: "study", node_id: "p1" }], deferred: [] };
      if (p.startsWith("/reviews/due") || p === "/availability") return [];
      if (p === "/program-map") return { courses: [] };
      return undefined;
    },
  });
  expect(await screen.findByText("Next: Paging")).toBeTruthy();
  expect(await screen.findByText("Next: Arrays")).toBeTruthy();
  // The Today card finds the stage's course from the same reads: its link opens that course.
  await waitFor(() => expect(document.querySelector(".today-item")?.getAttribute("href")).toContain("course=c2"));
  expect(gets.filter((p) => p === "/courses/c1/roadmaps")).toHaveLength(1);
  expect(gets.filter((p) => p === "/courses/c2/roadmaps")).toHaveLength(1);
});

it("does not immediately retry a failed course roadmap in TodayCard (#524)", async () => {
  const gets: string[] = [];
  const topic = (id: string, title: string) => ({ id, title, type: "topic", status: "available", week: 1 });
  renderNight(<Courses />, {
    route: "courses",
    api: (m, p) => {
      if (m === "GET") gets.push(p);
      if (p === "/me") return ME;
      if (p === "/courses") return [{ id: "c1", title: "Data Structures", code: "CS163" }, { id: "c2", title: "Operating Systems", code: "CS202" }];
      if (p === "/courses/c1/roadmaps") return [{ id: "r1", course_id: "c1", created_at: "2026-12-01T00:00:00Z", nodes: [topic("a1", "Arrays")] }];
      if (p === "/courses/c2/roadmaps") return Response.json({ detail: "boom" }, { status: 503 });
      if (p === "/today") return { day: "2026-12-10", total_minutes: 30, free_minutes: 60, items: [{ title: "Paging", minutes: 30, reason: "", kind: "study", node_id: "p1" }], deferred: [] };
      if (p.startsWith("/reviews/due") || p === "/availability") return [];
      if (p === "/program-map") return { courses: [] };
      return undefined;
    },
  });
  expect(await screen.findByText("Next: Arrays")).toBeTruthy();
  const today = await screen.findByRole("region", { name: "Today" });
  expect(await within(today).findByText("Paging")).toBeTruthy();
  await new Promise((r) => setTimeout(r, 30));
  expect(gets.filter((p) => p === "/courses/c2/roadmaps")).toHaveLength(1);
  // Clicking the unresolved item retries the failed roadmap lookup.
  fireEvent.click(within(today).getByText("Paging"));
  await waitFor(() => expect(gets.filter((p) => p === "/courses/c2/roadmaps")).toHaveLength(2));
});

describe("Update existing progress preservation and refused-file cleanup (bugs 1 & 2)", () => {
  it("preserves progress via syllabus-changes:apply and toasts when updating an existing course with a roadmap", async () => {
    const calls: string[] = [];
    const roadmap = { ...ROADMAP, id: "r-existing", course_id: "c1" };
    renderNight(<Upload />, {
      route: "upload",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (p === "/me") return ME;
        if (m === "GET" && p === "/courses") return [COURSE];
        if (p === "/courses/c1/sources") return { file_name: "CS163.txt", pages: 2 };
        if (p === "/courses/c1/syllabus:parse")
          return { parsed: JSON.parse(SYLLABUS.raw_text), warnings: [], pages: 2, status: "draft", source_pages: { 1: "x" } };
        if (p === "/courses/c1/syllabus") return { id: "s-updated" };
        if (p === "/courses/c1/roadmaps") return [roadmap];
        if (p === "/roadmaps/r-existing/syllabus-changes")
          return {
            roadmap_id: "r-existing",
            changes: [{ key: "chg1", action: "add", kind: "topic", title: "Tries", week: 5, node_id: null, before_title: null, before_week: null }],
            schedule: { moved: [], added: [], dropped: [] },
            can_undo: false,
          };
        if (p === "/roadmaps/r-existing/syllabus-changes:apply") return roadmap;
        if (p === "/roadmaps/r-existing/edges") return EDGES;
        if (p === "/roadmaps/r-existing/graph") return { nodes: roadmap.nodes, edges: [] };
      },
    });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["Week 1"], "CS163.txt", { type: "text/plain" })] } });
    fireEvent.click(await screen.findByRole("button", { name: "Update existing" }));
    expect(await screen.findByText(/earned progress was kept/i)).toBeTruthy();
    const skip = await screen.findByRole("button", { name: "Skip animation" }, { timeout: 3000 });
    act(() => fireEvent.click(skip));
    await waitFor(() => expect(location.hash).toBe("#roadmap"), { timeout: 3000 });
    expect(calls).toContain("POST /roadmaps/r-existing/syllabus-changes:apply");
    expect(calls).not.toContain("POST /courses/c1/roadmap:generate");
  });

  it("deletes the empty course and hides Retry on definitive refusal, but keeps Retry on 503", async () => {
    const calls: string[] = [];
    renderNight(<Start />, {
      route: "start",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (m === "POST" && p === "/courses") return COURSE;
        if (p === "/courses/c1/sources") return { file_name: "notes.txt", pages: 1 };
        if (p === "/courses/c1/syllabus:parse") return Response.json({ detail: "not_a_syllabus" }, { status: 422 });
        if (m === "DELETE" && p === "/courses/c1") return new Response(null, { status: 204 });
      },
    });
    fireEvent.click(screen.getByRole("radio", { name: "One course" }));
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["hello"], "notes.txt", { type: "text/plain" })] } });
    fireEvent.click(screen.getByRole("button", { name: "Analyze & build" }));
    expect(await screen.findByText("This doesn’t look like a syllabus.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(calls).toContain("DELETE /courses/c1");
  });
});

describe("A syllabus for a course the learner already has (#694)", () => {
  const MINE = { ...COURSE, id: "c1", title: "Discrete Structures I", code: "CS 250" };
  const parsed = {
    course: { title: { value: "discrete structures I", source_page: 1 }, code: { value: "CS-250", source_page: 1 } },
    outcomes: [],
    weeks: [],
    assessments: [],
    textbooks: [],
  };

  /** Uploads Syllabus.docx: its name says nothing, its text names CS 250. */
  async function upload(lang: "en" | "vi" = "en") {
    const calls: string[] = [];
    const list = [MINE];
    renderNight(<Upload />, {
      route: "upload",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (p === "/me") return { ...ME, language: lang };
        if (m === "GET" && p === "/courses") return [...list];
        if (m === "POST" && p === "/courses") {
          const made = { ...COURSE, id: `c${calls.filter((c) => c === "POST /courses").length + 1}`, title: "Syllabus", code: null as unknown as string };
          list.push(made);
          return made;
        }
        const id = p.split("/")[2];
        if (m === "DELETE") {
          list.splice(list.findIndex((c) => c.id === id), 1);
          return new Response(null, { status: 204 });
        }
        if (m === "PATCH") return { ...list.find((c) => c.id === id)!, title: "Discrete Structures I", code: "CS-250" };
        if (p.endsWith("/sources")) return { file_name: "Syllabus.docx", pages: 1 };
        if (p.endsWith("/syllabus:parse")) return { parsed, warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } };
        if (p.endsWith("/roadmaps")) return [];
      },
    });
    fireEvent.click(screen.getAllByRole("radio")[1]);
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["x"], "Syllabus.docx")] } });
    fireEvent.click(await screen.findByRole("button", { name: lang === "vi" ? "Phân tích & tạo lộ trình" : "Analyze & build" }));
    await screen.findByText(lang === "vi" ? /đã tồn tại\./ : /already exists\./);
    return { calls, list };
  }

  it("asks instead of adding a copy, and leaves no extra course behind", async () => {
    const { calls, list } = await upload();
    expect(list).toEqual([MINE]);
    expect(calls).toContain("DELETE /courses/c2");
    expect(calls).not.toContain("DELETE /courses/c1");
    expect(calls.some((c) => /^PATCH|\/syllabus$|roadmap:generate$/.test(c))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Open existing" }));
    expect(location.hash).toBe("#syllabus/c1");
  });

  it("updates the course the learner already has", async () => {
    const { calls, list } = await upload();
    fireEvent.click(screen.getByRole("button", { name: "Update existing" }));
    await waitFor(() => expect(location.hash).toBe("#syllabus/c1"));
    expect(calls).toContain("POST /courses/c1/sources");
    expect(calls.filter((c) => c === "POST /courses")).toHaveLength(1);
    expect(list).toEqual([MINE]);
  });

  it("creates a separate course without asking twice, in Vietnamese too", async () => {
    const { calls, list } = await upload("vi");
    fireEvent.click(screen.getByRole("button", { name: "Vẫn tạo môn mới" }));
    await waitFor(() => expect(location.hash).toBe("#syllabus/c3"));
    expect(calls.filter((c) => c === "POST /courses")).toHaveLength(2);
    expect(list.map((c) => c.id)).toEqual(["c1", "c3"]);
  });

  it("keeps the choice of a separate course while asking which kind the document is (#691)", async () => {
    const calls: string[] = [];
    renderNight(<Upload />, {
      route: "upload",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (p === "/me") return ME;
        if (m === "GET" && p === "/courses") return [MINE];
        if (m === "POST" && p === "/courses") return { ...COURSE, id: "c2", title: "Syllabus" };
        if (p.endsWith("/sources")) return { file_name: "x.docx", pages: 1 };
        if (p.endsWith("/syllabus:parse")) return { parsed, warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } };
        if (p.endsWith("/roadmaps")) return [];
      },
    });
    // The code in the name matches CS 250, and the rest of it says curriculum.
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [new File(["x"], "CS250_khung_chuong_trinh.docx")] } });
    fireEvent.click(await screen.findByRole("button", { name: "Create new anyway" }));
    fireEvent.click(await screen.findByRole("button", { name: "One course" }));
    await waitFor(() => expect(location.hash).toBe("#syllabus/c2"));
    expect(calls.some((c) => c.startsWith("DELETE"))).toBe(false);
  });

  it("removes a leftover temp course when a retried upload matches an existing course", async () => {
    const calls: string[] = [];
    const list = [MINE];
    let parses = 0;
    const file = new File(["x"], "Syllabus.docx");
    renderNight(<Upload />, {
      route: "upload",
      api: (m, p) => {
        calls.push(`${m} ${p}`);
        if (p === "/me") return { ...ME, language: "en" };
        if (m === "GET" && p === "/courses") return [...list];
        if (m === "POST" && p === "/courses") {
          const made = { ...COURSE, id: `c${calls.filter((c) => c === "POST /courses").length + 1}`, title: "Syllabus", code: null as unknown as string };
          list.push(made);
          return made;
        }
        const id = p.split("/")[2];
        if (m === "DELETE") {
          list.splice(list.findIndex((c) => c.id === id), 1);
          return new Response(null, { status: 204 });
        }
        if (p.endsWith("/sources")) return { file_name: "Syllabus.docx", pages: 1 };
        if (p.endsWith("/syllabus:parse")) {
          parses += 1;
          if (parses === 1) return new Response(JSON.stringify({ detail: "boom" }), { status: 500, headers: { "Content-Type": "application/json" } });
          return { parsed, warnings: [], pages: 1, status: "draft", source_pages: { 1: "x" } };
        }
        if (p.endsWith("/roadmaps")) return [];
      },
    });
    fireEvent.click(screen.getAllByRole("radio")[1]);
    fireEvent.change(screen.getByTestId("entry-file"), { target: { files: [file] } });
    fireEvent.click(await screen.findByRole("button", { name: "Analyze & build" }));
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await screen.findByText(/already exists\./);

    expect(calls.filter((c) => c === "POST /courses")).toHaveLength(1);
    expect(calls).toContain("DELETE /courses/c2");
    expect(calls).not.toContain("DELETE /courses/c1");
    expect(list).toEqual([MINE]);
  });
});
