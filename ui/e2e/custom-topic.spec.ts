import { test, expect, type Page } from "@playwright/test";

function trackErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  return errors;
}

test("Custom topic: adding a user_custom topic keeps original syllabus topics intact (#318)", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/#roadmap");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/Problem Framing/);
  await page.getByRole("tab", { name: "Weeks" }).click();

  const firstWeek = page.locator('details.week[data-wk="1"]').first();
  if ((await firstWeek.getAttribute("open")) === null) await firstWeek.locator("summary").click();
  const firstOriginalTitle = await firstWeek.locator(".stage .wiki").first().textContent();
  expect(firstOriginalTitle?.trim().length).toBeGreaterThan(0);

  await page.getByRole("button", { name: "More roadmap actions" }).click();
  await page.getByRole("button", { name: "Review syllabus" }).or(page.getByRole("menuitem", { name: "Review syllabus" })).click();
  const panel = page.getByRole("tabpanel");
  await expect(panel).toBeVisible();

  await panel.getByRole("button", { name: /\+ Add topic/ }).first().click();
  const customInput = panel.getByLabel("Week 1, topic 2");
  await customInput.fill("Custom Graph Practice");

  await expect(panel.getByLabel("Week 1, topic 1")).toHaveValue(firstOriginalTitle!.trim());
  await expect(panel.getByLabel("Week 1, topic 1")).toHaveAttribute("readonly", "");
  await expect(panel.locator(".sy-topic").getByText("Original syllabus").first()).toBeVisible();
  await expect(panel.locator(".sy-topic").getByText("Added by you").first()).toBeVisible();

  await page.getByRole("button", { name: "Confirm syllabus" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Syllabus saved." }).first()).toBeVisible();

  // Reopen Review syllabus after returning to Roadmap to confirm custom + original topics both persisted.
  await page.getByRole("button", { name: "Go to roadmap" }).click();
  await expect(page).toHaveURL(/#roadmap/);
  await page.getByRole("tab", { name: "Weeks" }).click();
  await expect(page.locator("details.week").getByText(firstOriginalTitle!.trim()).first()).toBeVisible();

  await page.getByRole("button", { name: "More roadmap actions" }).click();
  await page.getByRole("button", { name: "Review syllabus" }).or(page.getByRole("menuitem", { name: "Review syllabus" })).click();
  await expect(page.getByLabel("Week 1, topic 1")).toHaveValue(firstOriginalTitle!.trim());
  await expect(page.getByLabel("Week 1, topic 2")).toHaveValue("Custom Graph Practice");
  await expect(page.getByRole("tabpanel").locator(".sy-topic").getByText("Added by you").first()).toBeVisible();
  expect(errors).toEqual([]);
});
