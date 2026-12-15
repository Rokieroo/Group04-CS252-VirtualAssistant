// @vitest-environment jsdom
import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { PathlyLogo } from "./PathlyLogo";

afterEach(cleanup);

it("renders the Pathly logo asset decoratively with requested dimensions", () => {
  const { container } = render(<PathlyLogo size={32} className="brand-mark" />);
  const img = container.querySelector("img");
  expect(img).not.toBeNull();
  expect(img?.getAttribute("src")).toMatch(/pathly\.png$/);
  expect(img?.getAttribute("alt")).toBe("");
  expect(img?.getAttribute("aria-hidden")).toBe("true");
  expect(img?.getAttribute("width")).toBe("32");
  expect(img?.getAttribute("height")).toBe("32");
  expect(img?.className).toBe("brand-mark");
});
