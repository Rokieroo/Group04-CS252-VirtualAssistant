// @vitest-environment jsdom
import { act, cleanup, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { renderNight } from "../test/renderNight";
import { useApp } from "./AppData";

vi.mock("../../api/backend", async (orig) => ({ ...(await orig<typeof import("../../api/backend")>()), backendEnabled: true }));

afterEach(() => {
  cleanup();
  localStorage.removeItem("pathly.night.course");
});

const roadmap = (course: string) => ({ id: `r-${course}`, course_id: course, title: course, created_at: "2026-11-01T00:00:00Z", nodes: [] });

it.each([
  ["another roadmap", [roadmap("c0")]],
  ["no roadmap", []],
])("a course switched to from one with %s starts as loading, never with the old answer", async (_name, before) => {
  localStorage.setItem("pathly.night.course", "c0");
  const seen: string[] = [];
  let select: (id: string) => void = () => {};
  function Probe() {
    const { course, roadmap: shown, setCourseId } = useApp();
    select = setCourseId;
    const text = `${course?.id}: ${shown === undefined ? "loading" : (shown?.id ?? "none")}`;
    seen.push(text);
    return <p>{text}</p>;
  }
  renderNight(<Probe />, {
    route: "stage",
    api: (_method, path) => {
      if (path === "/me") return { name: "Student", account_level: "university" };
      if (path === "/courses") return [{ id: "c0", title: "CS101" }, { id: "c1", title: "CS163" }];
      if (path === "/courses/c0/roadmaps") return before;
      if (path === "/courses/c1/roadmaps") return [roadmap("c1")];
      return undefined;
    },
  });
  await screen.findByText(before.length ? "c0: r-c0" : "c0: none");
  act(() => select("c1"));
  await screen.findByText("c1: r-c1");
  expect([...new Set(seen.filter((s) => s.startsWith("c1")))]).toEqual(["c1: loading", "c1: r-c1"]);
});
