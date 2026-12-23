import { expect, test } from "@playwright/test";
import { DATABASES, expectNoAxeViolations, expectNoSideScroll, FRAMING, importCourse, newLearner, syllabusText, textFile } from "./night.api.helpers";

const FIRST = "Problem Framing and Solution Architecture";
const SECOND = "Database Systems and Architecture";

test("courses open their own roadmap and keep it across reload and browser back", async ({ page }) => {
  await newLearner(page);
  await importCourse(page, FRAMING);
  await importCourse(page, DATABASES);
  const title = page.getByRole("heading", { level: 1 });
  await expect(title).toHaveText(SECOND);

  await page.goto("/#courses");
  const courses = page.getByRole("list", { name: "Your courses" });
  await expect(courses.getByRole("heading", { level: 2 })).toHaveCount(2);
  await expectNoSideScroll(page);
  await expectNoAxeViolations(page);
  await courses.getByRole("button", { name: FIRST, exact: true }).click();
  await expect(title).toHaveText(FIRST);
  await page.reload();
  await expect(title).toHaveText(FIRST);

  await page.goBack();
  await courses.getByRole("button", { name: SECOND, exact: true }).click();
  await expect(title).toHaveText(SECOND);
  await expect(page.locator("#rmGraph")).toContainText(/Relational/);
});

test("the same course again offers to open the one the learner has", async ({ page }) => {
  const { api } = await newLearner(page);
  await importCourse(page);
  await page.goto("/#upload");
  await page.getByRole("radio", { name: "One course" }).click();
  await page.getByTestId("entry-file").setInputFiles(textFile("CSC10014.txt", syllabusText(FRAMING)));
  await expect(page.getByText("already exists.")).toBeVisible();
  await page.getByRole("button", { name: "Open existing" }).click();
  await expect(page).toHaveURL(/#syllabus\//);
  expect(await api<unknown[]>("/courses")).toHaveLength(1);
});

test("a course list that fails to load can be retried", async ({ page }) => {
  await newLearner(page);
  await importCourse(page);
  let down = true;
  await page.route("**/api/v1/courses", (route) =>
    down && route.request().method() === "GET"
      ? route.fulfill({ status: 503, json: { detail: "unavailable" }, headers: { "Access-Control-Allow-Origin": "*" } })
      : route.continue(),
  );
  await page.goto("/#courses");
  await page.reload();
  const retry = page.getByRole("button", { name: "Try again" });
  await expect(retry).toBeVisible();
  down = false;
  await retry.click();
  await expect(page.getByRole("button", { name: FIRST, exact: true })).toBeVisible();
});
