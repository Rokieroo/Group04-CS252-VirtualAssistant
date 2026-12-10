// @vitest-environment jsdom
import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { applyAppearance } from "./appearance";
import { StudyTheme } from "./StudyTheme";

afterEach(cleanup);

it("keeps a custom theme on the root after Astryx applies its own mode", () => {
  applyAppearance({ accent: "violet", theme: "night" });
  render(<StudyTheme>page</StudyTheme>);
  expect(document.documentElement.dataset.theme).toBe("night");
});
