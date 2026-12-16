// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it } from "vitest";
import { useApp } from "../data/AppData";
import { parseHash } from "../router";
import { Modal, Seg } from "../ui/kit";
import { renderNight } from "./renderNight";

afterEach(() => {
  cleanup();
  localStorage.clear();
});

const deferred = <T,>() => {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
};

const roadmap = (id: string) => ({ id, created_at: "2026-01-01T00:00:00Z", nodes: [], edges: [] });
const graphOf = (title: string) => ({ nodes: [{ id: title, type: "topic", title }], edges: [] });

function Probe() {
  const app = useApp();
  return (
    <div>
      <span data-testid="course">{app.course?.id ?? "-"}</span>
      <span data-testid="graph">{app.graph?.nodes.map((n) => n.title).join(",") ?? "none"}</span>
      <button onClick={() => app.setCourseId("b")}>to b</button>
      <button onClick={() => void app.reloadCourses()}>reload courses</button>
    </div>
  );
}

it("a slow roadmap reply for the previous course does not overwrite the new course", async () => {
  const slowA = deferred<unknown>();
  renderNight(<Probe />, {
    api: (_m, p) => {
      if (p === "/me") return { name: "A", account_level: "university" };
      if (p === "/courses") return [{ id: "a", title: "Course A" }, { id: "b", title: "Course B" }];
      if (p === "/courses/a/roadmaps") return slowA.promise;
      if (p === "/courses/b/roadmaps") return [roadmap("rb")];
      if (p === "/roadmaps/rb/graph") return graphOf("B topic");
      if (p === "/roadmaps/ra/graph") return graphOf("A topic");
      return undefined;
    },
  });
  await waitFor(() => expect(screen.getByTestId("course").textContent).toBe("a"));
  fireEvent.click(screen.getByText("to b"));
  await waitFor(() => expect(screen.getByTestId("graph").textContent).toBe("B topic"));
  await act(async () => {
    slowA.resolve([roadmap("ra")]);
    await new Promise((r) => setTimeout(r, 20));
  });
  expect(screen.getByTestId("graph").textContent).toBe("B topic");
});

it("reloading the course list does not refetch the roadmap of the same course", async () => {
  let roadmapReads = 0;
  renderNight(<Probe />, {
    api: (_m, p) => {
      if (p === "/me") return { name: "A", account_level: "university" };
      if (p === "/courses") return [{ id: "a", title: "Course A" }];
      if (p === "/courses/a/roadmaps") {
        roadmapReads++;
        return [roadmap("ra")];
      }
      if (p === "/roadmaps/ra/graph") return graphOf("A topic");
      return undefined;
    },
  });
  await waitFor(() => expect(screen.getByTestId("graph").textContent).toBe("A topic"));
  const before = roadmapReads;
  fireEvent.click(screen.getByText("reload courses"));
  await act(() => new Promise((r) => setTimeout(r, 20)));
  expect(roadmapReads).toBe(before);
  expect(screen.getByTestId("graph").textContent).toBe("A topic");
});

it("Modal keeps focus where the user is when its parent re-renders, and Tab wraps inside it", () => {
  function Parent() {
    const [text, setText] = useState("");
    return (
      <>
        <button>outside</button>
        <Modal title="Edit" onClose={() => {}}>
          <input aria-label="first" />
          <input aria-label="second" value={text} onChange={(e) => setText(e.target.value)} />
          <button>last</button>
        </Modal>
      </>
    );
  }
  render(<Parent />);
  const second = screen.getByLabelText("second");
  second.focus();
  fireEvent.change(second, { target: { value: "abc" } });
  expect(document.activeElement).toBe(second);
  screen.getByText("last").focus();
  fireEvent.keyDown(document, { key: "Tab" });
  expect(document.activeElement).toBe(screen.getByLabelText("first"));
  fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
  expect(document.activeElement).toBe(screen.getByText("last"));
});

it("a malformed escape in the hash does not throw", () => {
  expect(parseHash("#stage/%E0%A4")).toEqual({ id: "stage", arg: "%E0%A4" });
  expect(parseHash("#stage/n%201")).toEqual({ id: "stage", arg: "n 1" });
});

it("Seg radios and tabs carry aria-checked / aria-selected only, never aria-pressed (#505, axe aria-allowed-attr)", () => {
  const opts = [["a", "A"], ["b", "B"]] as const;
  const { container, rerender } = render(<Seg label="Pick" options={opts} value="a" onChange={() => {}} />);
  expect(screen.getByRole("radio", { name: "A" }).getAttribute("aria-checked")).toBe("true");
  rerender(<Seg label="Pick" options={opts} value="a" onChange={() => {}} tabs />);
  expect(screen.getByRole("tab", { name: "A" }).getAttribute("aria-selected")).toBe("true");
  expect(container.querySelector("[aria-pressed]")).toBeNull();
});
