// @vitest-environment jsdom
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { renderNight } from "../../test/renderNight";
import Stage from "./Stage";

// Live mode: uploads really go to the server (preview keeps names only).
vi.mock("../../../api/backend", async (orig) => ({ ...(await orig<typeof import("../../../api/backend")>()), backendEnabled: true }));

afterEach(() => {
  cleanup();
  localStorage.removeItem("pathly.night.course");
});

const NODE = { id: "n1", roadmap_id: "r1", type: "topic", kind: "topic", title: "Merge sort", week: 4, resolved_week: 4, status: "available", gate_locked: false, covers: [] };
const ROADMAP = { id: "r1", course_id: "c1", user_id: "u1", title: "CS163", created_at: "2026-11-01T00:00:00Z", nodes: [NODE] };

it("attaches an upload to the stage under the file name the server stored", async () => {
  let uploaded = false;
  const calls: { method: string; path: string; body: unknown }[] = [];
  renderNight(<Stage arg="n1" />, {
    route: "stage",
    api: (method, path, body) => {
      calls.push({ method, path, body });
      if (path === "/me") return { name: "Minh Anh", account_level: "university" };
      if (path === "/courses") return [{ id: "c1", title: "Algorithms", code: "CS163" }];
      if (path === "/courses/c1/roadmaps") return [ROADMAP];
      if (path === "/roadmap-nodes/n1/materials" && method === "GET") return { node_id: "n1", files: [] };
      if (method === "POST" && path === "/courses/c1/sources") {
        uploaded = true;
        // The server sanitises "My notes.pdf" and stores its pages under this name.
        return { file_name: "My_notes.pdf", pages: 1, status: "processed", kind: "material" };
      }
      if (method === "GET" && path === "/courses/c1/sources") return uploaded ? [{ id: "pg1", file_name: "My_notes.pdf", kind: "material", page: 1, text: "x" }] : [];
      if (method === "POST" && path === "/roadmap-nodes/n1/materials") return { ok: true };
      return undefined;
    },
  });
  fireEvent.click(await screen.findByRole("tab", { name: /My files/ }));
  const input = (await screen.findByLabelText("Choose files", { selector: "input" })) as HTMLInputElement;
  await waitFor(() => expect(screen.getByRole("button", { name: "Choose files" }).hasAttribute("disabled")).toBe(false));
  fireEvent.change(input, { target: { files: [new File(["%PDF"], "My notes.pdf", { type: "application/pdf" })] } });
  await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.path === "/roadmap-nodes/n1/materials")?.body).toEqual({ source_id: "pg1" }));
});

const COURSE_KEY = "pathly.night.course";
const missing = "This stage is not on your roadmap.";

function openLink(id: string, lookup: () => unknown, current: unknown[] | (() => unknown[]) = []) {
  return renderNight(<Stage arg={id} />, {
    route: "stage",
    api: (_, path) => {
      if (path === "/me") return { name: "Student", account_level: "university" };
      if (path === "/courses") return [{ id: "c0", title: "CS101" }, { id: "c1", title: "CS163" }];
      if (path === "/courses/c0/roadmaps") return typeof current === "function" ? current() : current;
      if (path === "/courses/c1/roadmaps") return lookup();
    },
  });
}

it("resolves a direct link from another course, then uses the saved course on reload", async () => {
  localStorage.setItem(COURSE_KEY, "c0");
  let finish!: (maps: unknown[]) => void;
  const pending = new Promise<unknown[]>((resolve) => { finish = resolve; });
  const lookup = vi.fn(() => pending);
  const first = openLink("n1", lookup, [{ ...ROADMAP, course_id: "c0", id: "r0", nodes: [] }]);
  await waitFor(() => expect(lookup).toHaveBeenCalled());
  expect(first.container.querySelector('[aria-busy="true"]')).toBeTruthy();
  expect(screen.queryByText(missing)).toBeNull();
  finish([ROADMAP]);
  await screen.findByRole("heading", { name: NODE.title });
  expect(localStorage.getItem(COURSE_KEY)).toBe("c1");
  first.unmount();

  const previousCourse = vi.fn(() => []);
  openLink("n1", () => [ROADMAP], previousCourse);
  await screen.findByRole("heading", { name: NODE.title });
  expect(previousCourse).not.toHaveBeenCalled();
  expect(localStorage.getItem(COURSE_KEY)).toBe("c1");
});

it("does not look up other courses for a stage on the current roadmap", async () => {
  const lookup = vi.fn(() => []);
  openLink("n1", lookup, [{ ...ROADMAP, course_id: "c0" }]);
  await screen.findByRole("heading", { name: NODE.title });
  expect(lookup).not.toHaveBeenCalled();
});

it("reports an unknown link only after checking other courses, even without a current map", async () => {
  const lookup = vi.fn(() => [ROADMAP]);
  openLink("unknown", lookup);
  await screen.findByText(missing);
  expect(lookup).toHaveBeenCalled();
  expect(localStorage.getItem(COURSE_KEY)).toBeNull();
});

it("allows retry when the other roadmap could not be checked", async () => {
  let failed = true;
  const lookup = () => failed ? Response.json({}, { status: 503 }) : [ROADMAP];
  openLink("n1", lookup);
  await screen.findByText("Could not check your roadmaps. Please try again.");
  expect(screen.queryByText(missing)).toBeNull();
  failed = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByRole("heading", { name: NODE.title });
});

it("does not switch course after leaving a pending stage link", async () => {
  let finish!: (maps: unknown[]) => void;
  const lookup = vi.fn(() => new Promise<unknown[]>((resolve) => { finish = resolve; }));
  const first = openLink("n1", lookup);
  await waitFor(() => expect(lookup).toHaveBeenCalled());
  first.unmount();
  await act(async () => { finish([ROADMAP]); });
  expect(localStorage.getItem(COURSE_KEY)).toBeNull();
});
