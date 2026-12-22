import { expect, test } from "@playwright/test";
import { DATABASES, expectNoAxeViolations, expectNoSideScroll, importCourse, newLearner, textFile } from "./night.api.helpers";

test("Library: a course file is stored, a broken one is explained, and textbooks stay apart", async ({ page }) => {
  const { api } = await newLearner(page);
  await importCourse(page);
  await page.goto("/#library");
  await page.getByRole("tab", { name: /^My materials/ }).click();
  const upload = page.locator('input[type="file"]');
  await expect(page.getByRole("button", { name: "Upload materials" })).toBeEnabled();
  await upload.setInputFiles(textFile("week-1-notes.txt", "Problem framing separates functional from non-functional requirements."));
  const file = page.locator(".lib-row").filter({ hasText: "week-1-notes.txt" });
  await expect(file).toBeVisible();

  await upload.setInputFiles({ name: "broken.pdf", mimeType: "application/pdf", buffer: Buffer.from("not a pdf") });
  await expect(page.getByRole("alert")).toBeVisible();
  await expect(page.locator(".lib-row").filter({ hasText: "broken.pdf" })).toHaveCount(0);

  await page.reload();
  await page.getByRole("tab", { name: /^My materials/ }).click();
  await expect(file).toBeVisible();
  await expectNoSideScroll(page);
  await expectNoAxeViolations(page);
  const [course] = await api<{ id: string }[]>("/courses");
  const sources = JSON.stringify(await api<unknown>(`/courses/${course.id}/sources`));
  expect(sources).toContain("week-1-notes.txt");
  expect(sources).not.toContain("broken.pdf");
});

test("Library: a file belongs to the course it was uploaded to", async ({ page }) => {
  await newLearner(page);
  await importCourse(page);
  await importCourse(page, DATABASES);
  await page.goto("/#library");
  await page.getByRole("tab", { name: /^My materials/ }).click();
  await page.getByRole("button", { name: /^Open .*Database/ }).click();
  await expect(page.getByRole("button", { name: "Upload materials" })).toBeEnabled();
  await page.locator('input[type="file"]').setInputFiles(textFile("sql.txt", "Relational algebra and SQL joins."));
  const file = page.locator(".lib-row").filter({ hasText: "sql.txt" });
  await expect(file).toBeVisible();
  const course = page.getByRole("combobox", { name: "Course", exact: true });
  await course.selectOption({ label: await course.locator("option").filter({ hasText: /Framing|CSC10014/ }).innerText() });
  await expect(page.getByText("No materials yet")).toBeVisible();
  await expect(file).toHaveCount(0);
});

test("Schedule: a task is saved, edited and still there after a reload", async ({ page }) => {
  await newLearner(page);
  await importCourse(page);
  await page.goto("/#schedule");
  const tasks = page.getByRole("region", { name: "Your tasks" });
  await tasks.getByRole("button", { name: "Add task" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Title").fill("Read chapter");
  await dialog.getByRole("button", { name: "Add task" }).click();
  await expect(tasks).toContainText("Read chapter");
  await page.reload();
  await expect(tasks).toContainText("Read chapter");
  await expectNoSideScroll(page);
  await expectNoAxeViolations(page);
});

test("Today opens a stage in the course that owns it", async ({ page }) => {
  await newLearner(page);
  await importCourse(page);
  await importCourse(page, DATABASES);
  await page.goto("/#courses");
  // The database course is selected; the other course's stage must still open under its own course.
  await page.getByRole("region", { name: "Today" }).getByRole("link", { name: /^Orientation/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/^Orientation/);
  await expect(page.getByRole("banner")).toContainText("CSC10014");
});

test("K-12 learners get Vietnamese Library and Schedule pages", async ({ page }) => {
  await newLearner(page, "k12");
  await importCourse(page);
  await page.goto("/#library");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Thư viện");
  await expect(page.getByRole("tab", { name: /^Sách giáo khoa/ })).toBeVisible();
  await page.goto("/#schedule");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Lịch học");
  await expect(page.getByText("Hôm nay").first()).toBeVisible();
});
