import { expect, test, type Page } from "@playwright/test";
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

test("Library: courses with the same name keep their own files", async ({ page }) => {
  const { api } = await newLearner(page);
  const first = await api<{ id: string }>("/courses", { title: "Algorithms" });
  const second = await api<{ id: string }>("/courses", { title: "Algorithms" });
  await page.goto("/#library");
  await page.getByRole("tab", { name: /^My materials/ }).click();
  await page.getByRole("button", { name: /^Open .*Algorithms/ }).first().click();
  await page.getByRole("combobox", { name: "Course", exact: true }).selectOption(second.id);
  await expect(page.getByRole("button", { name: "Upload materials" })).toBeEnabled();
  await page.locator('input[type="file"]').setInputFiles(textFile("sorting.txt", "Merge sort splits the list in half."));
  await expect(page.locator(".lib-row").filter({ hasText: "sorting.txt" })).toBeVisible();
  expect(JSON.stringify(await api(`/courses/${second.id}/sources`))).toContain("sorting.txt");
  expect(await api(`/courses/${first.id}/sources`)).toEqual([]);
});

/** Start a My materials upload, leave the Library while the server holds it, then let it answer. */
async function uploadThenLeave(page: Page, fail: boolean) {
  await newLearner(page);
  await importCourse(page);
  let posts = 0;
  let release!: () => void;
  const held = new Promise<void>((r) => (release = r));
  await page.route("**/courses/*/sources", async (route) => {
    if (route.request().method() !== "POST" || ++posts > 1) return route.continue();
    await held;
    return fail
      ? route.fulfill({ status: 503, json: { detail: "Storage is unavailable" }, headers: { "Access-Control-Allow-Origin": "*" } })
      : route.continue();
  });
  const upload = async () => {
    await page.goto("/#library");
    await page.getByRole("tab", { name: /^My materials/ }).click();
    await expect(page.getByRole("button", { name: "Upload materials" })).toBeEnabled();
    await page.locator('input[type="file"]').setInputFiles(textFile("notes.txt", "Problem framing notes."));
  };
  await upload();
  await expect.poll(() => posts).toBe(1);
  await page.goto("/#schedule");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Schedule");
  release();
  return { upload, posts: () => posts, file: page.locator(".lib-row").filter({ hasText: "notes.txt" }) };
}

test("Library: an upload finishes after the learner leaves the page (#285)", async ({ page }) => {
  const { posts, file } = await uploadThenLeave(page, false);
  await expect(page.locator(".toast")).toContainText("Uploaded.");
  await page.goto("/#library");
  await page.getByRole("tab", { name: /^My materials/ }).click();
  await expect(file).toBeVisible();
  expect(posts()).toBe(1);
});

test("Library: an upload that fails after the learner leaves says so and can be sent again (#285)", async ({ page }) => {
  const { upload, posts, file } = await uploadThenLeave(page, true);
  await expect(page.locator(".toast")).toContainText("Storage is unavailable");
  await upload();
  await expect(file).toBeVisible();
  expect(posts()).toBe(2);
});

test("Recap: next week's goal and the reminder setting are saved", async ({ page }) => {
  const { api } = await newLearner(page);
  await importCourse(page);
  // Something due this week, or the recap shows its first-week page instead.
  await api("/tasks", { title: "Read chapter", duration_minutes: 30, due_at: new Date(Date.now() + 60_000).toISOString() });
  await page.goto("/#recap");
  await page.getByRole("textbox", { name: "Next week's goal" }).fill("Review chapter one");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect.poll(async () => (await api<{ title: string }[]>("/goals")).map((g) => g.title)).toEqual(["Review chapter one"]);

  const reminder = page.getByRole("switch", { name: "Weekly recap reminder" });
  const before = await reminder.isChecked();
  await reminder.click();
  await expect.poll(async () => (await api<{ reminder_enabled: boolean }>("/reports/weekly")).reminder_enabled).toBe(!before);
  await page.reload();
  await expect(reminder).toBeChecked({ checked: !before });
  await expectNoAxeViolations(page);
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
  await tasks.getByRole("button", { name: "Edit Read chapter" }).click();
  await dialog.getByLabel("Title").fill("Read chapter two");
  await expectNoAxeViolations(page);
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(tasks).toContainText("Read chapter two");
  await page.reload();
  await expect(tasks).toContainText("Read chapter two");
  await expectNoSideScroll(page);
  await expectNoAxeViolations(page);
});

test("Schedule: a new task shows without a reload while another request fails (#680)", async ({ page }) => {
  const { api } = await newLearner(page);
  await api("/courses", { title: "Data Structures" });
  await page.goto("/#schedule");
  const tasks = page.getByRole("region", { name: "Your tasks" });
  await expect(tasks).toContainText("No tasks yet", { timeout: 15_000 });
  await page.route("**/api/v1/notifications", (route) =>
    route.fulfill({ status: 503, json: { detail: "unavailable" }, headers: { "Access-Control-Allow-Origin": "*" } }),
  );
  await tasks.getByRole("button", { name: "Add task" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Task title").fill("Read chapter");
  await dialog.getByRole("button", { name: "Add task" }).click();
  await expect(tasks).toContainText("Read chapter");
  await expect(tasks.getByRole("button", { name: "Plan my week" })).toBeEnabled();
});

test("a link to a stage of another course opens it and selects that course (#681)", async ({ page }) => {
  const { api } = await newLearner(page);
  await importCourse(page);
  await importCourse(page, DATABASES);
  const courses = await api<{ id: string; title: string }[]>("/courses");
  const other = courses.find((c) => !/Database/.test(c.title))!;
  const [roadmap] = await api<{ nodes: { id: string; type: string; title: string }[] }[]>(`/courses/${other.id}/roadmaps`);
  const stage = roadmap.nodes.find((n) => n.type !== "milestone")!;
  await page.goto(`/#stage/${stage.id}`);
  const title = page.getByRole("heading", { level: 1 });
  await expect(title).toHaveText(stage.title);
  await expect(page.getByRole("banner")).toContainText("CSC10014");
  await page.reload();
  await expect(title).toHaveText(stage.title);
  await page.goto("/#stage/not-a-stage");
  await expect(page.getByText("This stage is not on your roadmap.")).toBeVisible();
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

test("Practice: flashcards by keyboard, Again returns, and a rated card is scheduled (#633)", async ({ page }) => {
  const { api } = await newLearner(page);
  await importCourse(page);
  const [course] = await api<{ id: string }[]>("/courses");
  const [roadmap] = await api<{ nodes: { id: string; type: string }[] }[]>(`/courses/${course.id}/roadmaps`);
  const stage = roadmap.nodes.find((n) => n.type !== "milestone")!.id;
  await page.goto(`/#stage/${stage}`);
  await page.getByRole("tab", { name: /^My files/ }).click();
  await page.getByRole("tabpanel", { name: "My files" }).locator('input[type="file"]').setInputFiles(
    textFile("quiz.txt", "Problems\nExercise 1: Define a stakeholder.\nExercise 2: Which rung is cheapest?\nA. Manual\nB. Script\nAnswer: A\n"),
  );
  await expect(page.getByRole("tab", { name: /^Practice/ })).toContainText("2", { timeout: 15_000 });
  await page.getByRole("tab", { name: /^Practice/ }).click();

  const card = page.getByRole("article", { name: "Card 1 of 2" });
  await expect(card).toBeVisible();
  await expect(card.getByRole("button", { name: /^Good/ })).toHaveCount(0);
  await expectNoSideScroll(page);
  await expectNoAxeViolations(page);
  const first = await card.locator(".q").innerText();
  await card.getByRole("button", { name: "I don’t know" }).press("Enter");
  const answer = page.getByRole("group", { name: "Answer" });
  await expect(answer).toBeFocused();
  // newLearner asks for reduced motion: the flip must not animate. Without it, it does.
  await expect(answer).toHaveCSS("animation-name", "none");
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect(answer).toHaveCSS("animation-name", "st-flip");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expectNoSideScroll(page);
  await expectNoAxeViolations(page);

  await page.keyboard.press("1");
  await expect(page.getByRole("article", { name: "Card 2 of 2" })).toBeFocused();
  await page.getByRole("button", { name: "I don’t know" }).press("Enter");
  await expect(answer).toBeFocused();
  await page.keyboard.press("3");
  const again = page.getByRole("article", { name: "Once more · 1 left" });
  await expect(again).toBeFocused();
  await expect(again.locator(".q")).toHaveText(first);
  await page.keyboard.press("Space");
  await expect(answer).toBeFocused();
  await page.keyboard.press("4");
  await expect(page.getByTestId("deck-summary")).toBeFocused();
  await expectNoSideScroll(page);

  const { review_cards } = await api<{ review_cards: { due_at: string }[] }>("/me/export");
  expect(review_cards).toHaveLength(2);
});
