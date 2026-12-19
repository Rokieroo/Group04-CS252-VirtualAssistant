// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { installSampleTransport } from "../../api/backend";
import NightApp from "../NightApp";

afterEach(() => {
  cleanup();
  installSampleTransport();
  localStorage.clear();
  sessionStorage.clear();
  window.location.hash = "";
});

function app(api: (path: string) => unknown) {
  installSampleTransport(async (url) => {
    const path = new URL(url, "http://x").pathname.split("/api/v1")[1] ?? "";
    const out = await api(path);
    if (out instanceof Response) return out;
    return out === undefined ? Response.json({ detail: "not_found" }, { status: 404 }) : Response.json(out);
  }, true);
  if (typeof window.matchMedia !== "function")
    window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  return render(<NightApp />);
}

const COURSES = [{ id: "c1", title: "Data Structures", code: "CS163" }];

it("a failed GET /me says so with a retry instead of loading forever (#524)", async () => {
  let fail = true;
  let reads = 0;
  window.location.hash = "#courses";
  app((p) => {
    if (p === "/me") {
      reads++;
      return fail ? Response.json({ detail: "bad_gateway" }, { status: 502 }) : { name: "A", account_level: "university", role: "learner" };
    }
    if (p === "/courses") return COURSES;
    if (p.endsWith("/roadmaps")) return [];
    return undefined;
  });
  expect(await screen.findByText("Your account details could not be loaded.")).toBeTruthy();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(screen.queryByText("Your account details could not be loaded.")).toBeNull());
  expect(reads).toBe(2);
});

it("a failed GET /me does not open the staff screens (#524)", async () => {
  window.location.hash = "#catalog";
  app((p) => {
    if (p === "/me") return Response.json({ detail: "bad_gateway" }, { status: 502 });
    if (p === "/courses") return COURSES;
    if (p.endsWith("/roadmaps")) return [];
    return undefined;
  });
  expect(await screen.findByText("Your account details could not be loaded.")).toBeTruthy();
  await waitFor(() => expect(window.location.hash).toBe("#courses"));
});
