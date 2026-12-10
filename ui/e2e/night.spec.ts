import { test, expect, type Page } from "@playwright/test";

// The Night UI (the default) in preview mode: recorded sample data, no backend.

function trackErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  return errors;
}

const SCREENS = [
  ["courses", /Good (morning|afternoon|evening)/],
  ["roadmap", /Problem Framing/],
  ["program", /Your roadmap/],
  ["schedule", /Schedule/],
  ["library", /Library/],
  ["settings", /Settings/],
  ["catalog", /Catalog review/],
  ["costs", /Costs/],
] as const;

test("every main screen renders without errors", async ({ page }) => {
  const errors = trackErrors(page);
  for (const [route, heading] of SCREENS) {
    await page.goto(`/?staff=1#${route}`);
    await expect(page.getByRole("heading", { level: 1 })).toContainText(heading);
  }
  await page.goto("/?staff=1#graph");
  await expect(page.locator("#view svg").first()).toBeVisible();
  expect(errors).toEqual([]);
});

test("a fresh preview starts on the blank upload page", async ({ page }) => {
  await page.goto("/?fresh=1");
  await expect(page).toHaveURL(/#start$/);
});

test("marking a stage studied shows on the roadmap graph", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/#roadmap");
  await page.getByRole("tab", { name: "Graph" }).or(page.getByRole("button", { name: "Graph", exact: true })).first().click();
  const node = page.locator("#rmGraph [role=button]").first();
  const before = await node.getAttribute("aria-label");
  await node.click();
  await expect(page).toHaveURL(/#stage\//);
  await page.getByRole("button", { name: "Mark as studied" }).click();
  await expect(page.getByRole("button", { name: /Studied · undo/ })).toBeVisible();
  await page.goto("/#roadmap");
  await page.getByRole("tab", { name: "Graph" }).or(page.getByRole("button", { name: "Graph", exact: true })).first().click();
  await expect(page.locator("#rmGraph [role=button]").first()).not.toHaveAttribute("aria-label", before!);
  expect(errors).toEqual([]);
});

test("schedule shows the free time budget from Settings", async ({ page }) => {
  await page.goto("/#schedule");
  await expect(page.getByText(/Free time: [1-9][\d.]* h\/week/)).toBeVisible();
});
