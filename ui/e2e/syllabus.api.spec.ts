import { expect, test, type Page } from "@playwright/test";
import { expectNoAxeViolations, expectNoSideScroll, FRAMING, newLearner, syllabusText, textFile, uploadSyllabus } from "./night.api.helpers";

type Saved = { textbooks: { title: string }[]; assessments: { name: string; weight: number }[] };

/** Weights add up to 90%, so the import stops at the review instead of building. */
const offByTen = syllabusText(FRAMING).replace("Defense: 50%", "Defense: 40%");
const tab = (page: Page, name: RegExp) => page.getByRole("tab", { name });

async function openReview(page: Page) {
  await uploadSyllabus(page, textFile("review.txt", offByTen));
  await expect(page).toHaveURL(/#syllabus\//, { timeout: 30_000 });
  await expect(page.getByRole("heading", { level: 1, name: "Check what we found" })).toBeVisible();
}

test("a blocked import is reviewed, corrected, saved and built", async ({ page }) => {
  const { api } = await newLearner(page);
  await openReview(page);
  const confirm = page.getByRole("button", { name: "Confirm syllabus" });
  await expect(confirm).toBeDisabled();

  // Every row names the page it came from, and the sections work from the keyboard.
  await tab(page, /^Weeks & topics/).click();
  await expect(page.getByRole("tabpanel").getByText("p.1").first()).toBeVisible();
  await page.keyboard.press("ArrowRight");
  await expect(tab(page, /^Assessments/)).toBeFocused();
  await expect(tab(page, /^Assessments/)).toHaveAttribute("aria-selected", "true");

  await page.getByRole("spinbutton", { name: /^Weight · Final Capstone/ }).fill("50");
  await tab(page, /^Textbooks/).click();
  await page.getByRole("button", { name: "Add textbook" }).click();
  await page.getByRole("textbox", { name: "Textbook 1" }).fill("Inspired");
  await expectNoSideScroll(page);
  await confirm.click();
  await page.getByRole("button", { name: "Build roadmap" }).click();
  await expect(page).toHaveURL(/#roadmap/, { timeout: 30_000 });

  const [course] = await api<{ id: string; title: string }[]>("/courses");
  expect(course.title).toContain("Problem Framing");
  const saved = await api<Saved>(`/courses/${course.id}/syllabus`);
  expect(saved.assessments.find((a) => a.name.includes("Final"))?.weight).toBe(50);
  expect(saved.textbooks[0].title).toBe("Inspired");
});

test("an unconfirmed review survives other pages and a reload (#290)", async ({ page }) => {
  await newLearner(page);
  await openReview(page);
  const review = new URL(page.url()).hash;
  const outcome = page.getByRole("textbox", { name: "Outcome CLO1" });
  await tab(page, /^Outcomes/).click();
  await outcome.fill("Kept outcome");
  await page.getByRole("link", { name: "Library" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Library");
  await page.goBack();
  await tab(page, /^Outcomes/).click();
  await expect(outcome).toHaveValue("Kept outcome");
  await page.reload();
  expect(new URL(page.url()).hash).toBe(review);
  await tab(page, /^Outcomes/).click();
  await expect(outcome).toHaveValue("Kept outcome");
});

test("a pasted syllabus becomes a roadmap using only the keyboard", async ({ page }) => {
  await newLearner(page);
  // A learner with no course gets the first-run box on #start; paste lives on the upload page.
  await page.goto("/#upload");
  const press = async (key: string, target: ReturnType<Page["locator"]>) => {
    for (let i = 0; i < 40 && !(await target.evaluate((el) => el === document.activeElement)); i++) await page.keyboard.press("Tab");
    await expect(target).toBeFocused();
    await page.keyboard.press(key);
  };
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await press("Space", page.getByRole("radio", { name: "Detect for me" }));
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("radio", { name: "One course" })).toBeChecked();
  await press("Enter", page.getByText("Or paste the text"));
  await page.keyboard.press("Tab");
  await expect(page.getByRole("textbox", { name: "Syllabus text" })).toBeFocused();
  await page.keyboard.insertText(syllabusText(FRAMING));
  await press("Enter", page.getByRole("button", { name: "Map this text" }));
  await expect(page).toHaveURL(/#roadmap/, { timeout: 30_000 });
});

test("the upload and review pages have no axe violations in either theme", async ({ page }) => {
  await newLearner(page);
  await page.goto("/#upload");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expectNoAxeViolations(page);
  await openReview(page);
  for (const name of [/^Outcomes/, /^Weeks/, /^Assessments/, /^Textbooks/]) {
    await tab(page, name).click();
    await expectNoAxeViolations(page);
  }
});

test("a refused document is explained, leaves no course, and another one works", async ({ page }) => {
  const { api } = await newLearner(page);
  await uploadSyllabus(page, textFile("recipe.txt", "Mix the flour with two eggs, then bake for forty minutes until golden. ".repeat(12)));
  const alert = page.getByRole("alert");
  await expect(alert).toContainText(/syllabus/i);
  await expect.poll(() => api<unknown[]>("/courses")).toEqual([]);

  // Refused in the browser: the wrong kind of file never reaches the server.
  await page.getByTestId("entry-file").setInputFiles(textFile("setup.exe", "MZ"));
  await expect(alert).toContainText(/PDF, DOCX or TXT/);

  await uploadSyllabus(page, textFile("framing.txt", syllabusText(FRAMING)));
  await expect(page).toHaveURL(/#roadmap/, { timeout: 30_000 });
});

test("a slow, failed parse is sent once and retried into the same course", async ({ page }) => {
  const { api } = await newLearner(page);
  let release!: () => void;
  const held = new Promise<void>((r) => (release = r));
  let parses = 0;
  await page.route("**/syllabus:parse**", async (route) => {
    if (route.request().method() !== "POST" || ++parses > 1) return route.continue();
    await held;
    await route.fulfill({ status: 503, json: { detail: "unavailable" }, headers: { "Access-Control-Allow-Origin": "*" } });
  });
  await uploadSyllabus(page, textFile("framing.txt", syllabusText(FRAMING)));
  await expect.poll(() => parses).toBe(1);
  // Nothing on the page can send the same document again while it is being read.
  await expect(page.getByRole("button", { name: "Analyze & build" })).toHaveCount(0);
  await expect(page.getByTestId("entry-file")).toHaveCount(0);
  release();
  await page.getByRole("alert").getByRole("button", { name: "Retry", exact: true }).click();
  await expect(page).toHaveURL(/#roadmap/, { timeout: 30_000 });
  expect(parses).toBe(2);
  expect(await api<unknown[]>("/courses")).toHaveLength(1);
});

test("a syllabus for a course the learner already has asks before adding a copy (#694)", async ({ page }) => {
  const { api } = await newLearner(page);
  // The file's name says nothing about the course; only its text does.
  const again = () => uploadSyllabus(page, textFile("Syllabus.txt", syllabusText(FRAMING)));
  const courses = () => api<{ id: string }[]>("/courses");
  const opened = async () => {
    await expect(page).toHaveURL(/#roadmap/, { timeout: 30_000 });
    await expect(page.locator("#rmGraph [role=button]").first()).toBeVisible({ timeout: 15_000 });
  };
  await again();
  await opened();
  const [first] = await courses();
  const roadmaps = await api<{ id: string }[]>(`/courses/${first.id}/roadmaps`);

  await again();
  const notice = page.getByRole("status").filter({ hasText: "already exists." });
  await expect(notice).toBeVisible({ timeout: 30_000 });
  expect((await courses()).map((c) => c.id)).toEqual([first.id]);
  await expectNoSideScroll(page);
  await expectNoAxeViolations(page);

  await notice.getByRole("button", { name: "Update existing" }).click();
  await opened();
  expect((await courses()).map((c) => c.id)).toEqual([first.id]);
  expect((await api<{ id: string }[]>(`/courses/${first.id}/roadmaps`)).map((r) => r.id)).toEqual(roadmaps.map((r) => r.id));

  await again();
  await notice.getByRole("button", { name: "Create new anyway" }).click();
  await opened();
  expect(await courses()).toHaveLength(2);
});
