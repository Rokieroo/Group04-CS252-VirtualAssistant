import AxeBuilder from "@axe-core/playwright";
import { test, expect } from "@playwright/test";
import { trackPageErrors } from "./helpers";

test("Schedule & Insights: today tasks, custom task creation, and study-test insight (#318)", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.goto("/#schedule");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Schedule");
  await expect(page.getByRole("button", { name: "Set free time", exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Your tasks" })).toBeVisible();

  await page.getByRole("button", { name: "Add task" }).click();
  const modal = page.getByRole("dialog");
  await expect(modal).toBeVisible();
  await modal.locator('input[name="title"]').fill("Review Week 2 notes");
  await modal.getByRole("button", { name: "Add task" }).click();
  await expect(modal).toHaveCount(0, { timeout: 10000 });

  await expect(page.getByRole("region", { name: "Your tasks" })).toContainText("Review Week 2 notes");

  await page.goto("/#insights");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/Insights/);
  expect(errors).toEqual([]);
});

for (const route of ["roadmap", "library", "schedule"] as const) {
  test(`Accessibility: #${route} has zero serious/critical axe violations (#318)`, async ({ page }) => {
    await page.goto(`/#${route}`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

    const result = await new AxeBuilder({ page }).analyze();
    const blocking = result.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(blocking, `axe violations on #${route}: ${JSON.stringify(blocking.map((v) => v.id))}`).toEqual([]);
  });
}
