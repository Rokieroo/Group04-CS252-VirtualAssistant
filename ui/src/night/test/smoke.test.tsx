// @vitest-environment jsdom
import { cleanup, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { renderNight } from "./renderNight";

afterEach(cleanup);

it("renders a screen inside the Night shell with the three tabs", async () => {
  renderNight(<p>hello</p>, { api: (_m, p) => (p === "/courses" ? [] : p === "/me" ? { name: "Minh Anh", account_level: "university" } : undefined) });
  expect(screen.getByText("hello")).toBeTruthy();
  expect(screen.getByRole("link", { name: /Roadmap/ })).toBeTruthy();
  expect(screen.getByRole("link", { name: /Library/ })).toBeTruthy();
  expect(screen.getByRole("link", { name: /Schedule/ })).toBeTruthy();
  expect(await screen.findByTitle("Minh Anh")).toBeTruthy();
});

it("has exactly four tabs (Insights after Schedule), and Add a course belongs to the Roadmap tab", () => {
  renderNight(<p>upload</p>, { route: "upload", api: (_m, p) => (p === "/courses" ? [] : undefined) });
  const nav = screen.getByRole("complementary", { name: "Primary" }).querySelector("nav")!;
  expect([...nav.querySelectorAll("a")].map((a) => a.textContent)).toEqual(["Roadmap", "Library", "Schedule", "Insights"]);
  expect(screen.getByRole("link", { name: /Roadmap/ }).getAttribute("aria-current")).toBe("page");
});
