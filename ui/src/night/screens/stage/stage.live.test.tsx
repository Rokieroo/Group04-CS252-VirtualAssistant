// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { renderNight } from "../../test/renderNight";
import Stage from "./Stage";

// Live mode: uploads really go to the server (preview keeps names only).
vi.mock("../../../api/backend", async (orig) => ({ ...(await orig<typeof import("../../../api/backend")>()), backendEnabled: true }));

afterEach(cleanup);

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

/** #stage/n1 of c1 opened while c0 is selected; `over` replaces an answer (a Promise keeps it waiting). */
function openFromOtherCourse(over: (path: string, nth: number) => unknown = () => undefined, { arg = "n1", course = "c0" } = {}) {
  localStorage.setItem("pathly.night.course", course);
  const asked: Record<string, number> = {};
  const view = renderNight(<Stage arg={arg} />, {
    route: "stage",
    api: (_method, path) => {
      const out = over(path, (asked[path] = (asked[path] ?? 0) + 1));
      if (out !== undefined) return out;
      if (path === "/me") return { name: "Minh Anh", account_level: "university" };
      if (path === "/courses") return [{ id: "c0", title: "Intro", code: "CS101" }, { id: "c1", title: "Algorithms", code: "CS163" }];
      if (path === "/courses/c0/roadmaps") return [{ ...ROADMAP, id: "r0", course_id: "c0", nodes: [{ ...NODE, id: "n0", title: "Loops" }] }];
      if (path === "/courses/c1/roadmaps") return [ROADMAP];
      return undefined;
    },
  });
  return { ...view, asked };
}
const selected = () => localStorage.getItem("pathly.night.course");
const NOT_FOUND = "This stage is not on your roadmap.";

it("opens a stage of another course and selects that course, never showing the message (#681)", async () => {
  const seen: string[] = [];
  const watch = new MutationObserver(() => seen.push(document.body.textContent ?? ""));
  watch.observe(document.body, { childList: true, subtree: true, characterData: true });
  const { asked } = openFromOtherCourse();
  expect(await screen.findByRole("heading", { level: 1, name: "Merge sort" })).toBeTruthy();
  watch.disconnect();
  expect(selected()).toBe("c1");
  expect(document.getElementById("crumb")!.textContent).toContain("CS163");
  expect(seen.filter((text) => /not on your roadmap|No roadmap/.test(text))).toEqual([]);
  // One lookup, then the course's own load: no selection loop.
  expect(asked["/courses/c1/roadmaps"]).toBe(2);
});

it("opens another course's stage when the selected course has no roadmap (#681)", async () => {
  openFromOtherCourse((path) => (path === "/courses/c0/roadmaps" ? [] : undefined));
  expect(await screen.findByRole("heading", { level: 1, name: "Merge sort" })).toBeTruthy();
});

it("shows a loading state while the course is looked up, and drops the answer once the learner left (#681)", async () => {
  let answer: () => void = () => {};
  const { container, asked, unmount } = openFromOtherCourse((path) => (path === "/courses/c1/roadmaps" ? new Promise((r) => (answer = () => r([ROADMAP]))) : undefined));
  await waitFor(() => expect(asked["/courses/c1/roadmaps"]).toBe(1));
  expect(container.querySelector('[aria-busy="true"]')).toBeTruthy();
  expect(screen.queryByText(NOT_FOUND)).toBeNull();
  unmount();
  answer();
  await new Promise((r) => setTimeout(r, 20));
  expect(selected()).toBe("c0");
});

it("does not look through other courses for a stage of the selected one (#681)", async () => {
  const { asked } = openFromOtherCourse(undefined, { course: "c1" });
  expect(await screen.findByRole("heading", { level: 1, name: "Merge sort" })).toBeTruthy();
  expect(asked["/courses/c0/roadmaps"]).toBeUndefined();
});

it("keeps the message for a stage of none of the learner's courses (#681)", async () => {
  openFromOtherCourse(undefined, { arg: "gone" });
  expect(await screen.findByText(NOT_FOUND)).toBeTruthy();
  expect(selected()).toBe("c0");
});

// With c1 selected its own load is the first request, and the lookup the second.
it.each([["another course", "c0", 1], ["the selected course", "c1", 2]])("offers a retry when %s's roadmap cannot be read (#681)", async (_name, course, failures) => {
  openFromOtherCourse((path, nth) => (path === "/courses/c1/roadmaps" && nth <= failures ? new Response("{}", { status: 503 }) : undefined), { course });
  const retry = await screen.findByRole("button", { name: "Retry" });
  expect(screen.queryByText(NOT_FOUND)).toBeNull();
  fireEvent.click(retry);
  expect(await screen.findByRole("heading", { level: 1, name: "Merge sort" })).toBeTruthy();
  expect(selected()).toBe("c1");
});
