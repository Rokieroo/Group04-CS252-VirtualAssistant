// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { domainOf, safeUrl } from "../api/personalLibrary";
import { ExternalLink } from "./ExternalLink";

afterEach(cleanup);

it("links http(s) sources in a new tab and ignores unsafe target/rel overrides", () => {
  render(
    <ExternalLink href="https://visualgo.net/en/hashtable" target="_self" rel="opener">
      VisuAlgo
    </ExternalLink>,
  );
  const a = screen.getByRole("link", { name: "VisuAlgo" });
  expect(a.getAttribute("href")).toBe("https://visualgo.net/en/hashtable");
  expect(a.getAttribute("target")).toBe("_blank");
  expect(a.getAttribute("rel")).toBe("noopener noreferrer");
});

it("never links a javascript:, data: or relative URL (#524)", () => {
  for (const href of ["javascript:alert(1)", " JavaScript:alert(1)", "data:text/html,<script>alert(1)</script>", "//evil.example", "/admin"]) {
    const { container, unmount } = render(
      <ExternalLink href={href} className="acc-title">
        Unsafe
      </ExternalLink>,
    );
    expect(container.querySelector("a")).toBeNull();
    expect(screen.getByText("Unsafe").className).toBe("acc-title");
    unmount();
  }
});

it("reads only http(s) URLs as links and their site", () => {
  expect(safeUrl("javascript:alert(1)")).toBeNull();
  expect(safeUrl("HTTPS://example.org/a")).toBe("HTTPS://example.org/a");
  expect(domainOf("https://www.example.org/a")).toBe("example.org");
  expect(domainOf("javascript://www.example.org/%0aalert(1)")).toBe("");
  expect(domainOf(null)).toBe("");
});
