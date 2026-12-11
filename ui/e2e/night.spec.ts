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

test("the rail has only the three tabs and Settings", async ({ page }) => {
  await page.goto("/#courses");
  const rail = page.getByRole("complementary", { name: "Primary" });
  await expect(rail.locator("nav a")).toHaveText([/Roadmap/, /Library/, /Schedule/]);
  await expect(rail.getByRole("link", { name: /Settings/ })).toBeVisible();
});

test("self-study gate: goal → level → cited entry test → your roadmap", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/?fresh=1");
  await expect(page).toHaveURL(/#start$/);
  await page.getByRole("button", { name: /Start from a goal/ }).click();
  await page.getByLabel("Your goal").fill("Strong CS fundamentals for backend work");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("radio", { name: /Some experience/ }).click();
  await page.getByRole("button", { name: "Start the test" }).click();
  await expect(page.getByText(/Source: .+ · p\.\d+/)).toBeVisible();
  await page.locator(".en-choice").nth(1).click();
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Not sure" }).click();
  await page.getByRole("button", { name: "See my roadmap" }).click();
  await page.getByRole("button", { name: "Skip animation" }).click();
  await expect(page).toHaveURL(/#program$/, { timeout: 15000 });
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Your roadmap");
  expect(errors).toEqual([]);
});

test("programme roadmap: tiers, real progress, and an action on every card", async ({ page }) => {
  await page.goto("/#program");
  await expect(page.getByRole("heading", { name: /Tier 1 · Foundation/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Tier 2 · Core/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Tier 3 · Advanced/ })).toBeVisible();
  const cards = page.locator("article[data-course]");
  await expect(cards).toHaveCount(4);
  for (const card of await cards.all()) await expect(card.locator("button:not([disabled])").first()).toBeVisible();
  const locked = page.locator('article[data-course="crs_cs205"]');
  await expect(locked).toContainText(/Locked · take CS163 first/);
  await page.locator('article[data-course="crs_cs163"]').getByRole("button", { name: /^Open roadmap/ }).click();
  await expect(page).toHaveURL(/#roadmap$/);
});
