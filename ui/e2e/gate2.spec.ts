import { test, expect, type Page } from "@playwright/test";

function trackErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  return errors;
}

test("Gate 2: whole curriculum import links courses with prerequisite edges (#318)", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/?fresh=1");
  await expect(page).toHaveURL(/#start$/);

  await page.getByRole("radio", { name: "Whole curriculum" }).click();
  await page.getByTestId("entry-file").setInputFiles({
    name: "hcmus_apcs_curriculum.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("HCMUS APCS Curriculum\nCSC10014 Problem Framing\nCS163 Data Structures\nCS205 Algorithms\n"),
  });
  await page.getByRole("button", { name: "Analyze & build" }).click();
  await expect(page.locator(".genesis")).toBeVisible();
  await page.keyboard.press("Escape");

  await expect(page).toHaveURL(/#program$/, { timeout: 15000 });
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/Your roadmap/);
  await expect(page.locator("article[data-course]")).toHaveCount(4);
  await expect(page.locator('article[data-course="crs_cs205"]')).toContainText(/Locked · take CS163 first/);
  expect(errors).toEqual([]);
});

test("Gate 2: Final Exam milestone stays at its resolved week, never Week 1 (#318)", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/#roadmap");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/Problem Framing/);
  await page.getByRole("tab", { name: "Weeks" }).click();

  const weekOne = page.locator('details.week[data-wk="1"]').first();
  await expect(weekOne).toBeVisible();
  await expect(weekOne).not.toContainText(/Final Exam/i);

  const finalExam = page.locator('details.week[data-state="exam"]').filter({ hasText: /Final/i }).first();
  await expect(finalExam).toBeVisible();
  expect(await finalExam.getAttribute("data-wk")).not.toBe("1");
  expect(errors).toEqual([]);
});
