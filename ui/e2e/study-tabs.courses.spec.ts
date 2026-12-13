import AxeBuilder from "@axe-core/playwright";
import { test, expect, type Page } from "@playwright/test";
import { navigate } from "./helpers";

const courses = [
  { id: "a", title: "Algorithms", level: "university" },
  { id: "b", title: "Networks", level: "university" },
];

async function installRoutes(
  page: Page,
  accountLevel: "university" | "k12" = "university",
) {
  await page.addInitScript(() =>
    sessionStorage.setItem("pathly.session", "test-session"),
  );
  const tasks: Record<string, unknown>[] = [];
  const files: Record<string, unknown>[] = [];
  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.slice(7);
    const send = (json: unknown) => route.fulfill({ json });
    switch (path) {
      case "/me":
        return send({
          id: "student",
          timezone: "Asia/Ho_Chi_Minh",
          companion_mode: "off",
          account_level: accountLevel,
        });
      case "/courses":
        return send(courses);
      case "/library":
        return send({
          items: [
            {
              id: "lab",
              title: "Packet lab",
              course_id: "b",
              kind: "external",
              proficiency_level: "advanced",
            },
            {
              id: "book",
              title: "Graph algorithms",
              course_id: "a",
              kind: "textbook",
              proficiency_level: "basic",
            },
            {
              id: "slides",
              title: "Week 2 slides",
              course_id: "a",
              kind: "user_material",
            },
            ...files.map((f) => ({
              id: f.id,
              title: f.file_name,
              course_id: "a",
              kind: "user_material",
            })),
          ],
        });
      case "/courses/a/sources":
        if (req.method() === "POST") {
          files.push({
            id: "f",
            file_name: "Lecture.txt",
            kind: "material",
            page: 1,
            text: "Lecture",
          });
          return send({});
        }
        return send(files);
      case "/courses/a/insights":
      case "/courses/b/insights":
        return send({
          course_id: path.split("/")[2],
          total_stages: path.includes("/a/") ? 12 : 4,
          verified_passed_count: path.includes("/a/") ? 3 : 1,
          self_marked_count: 2,
          last_test_score_pct: 0,
          tone: "nudge",
          message_vi: "Ôn tập hôm nay",
        });
      case "/today":
        return send({
          day: "2026-12-06",
          free_minutes: 60,
          total_minutes: 30,
          items: [
            {
              kind: "study",
              title: "Study graphs",
              minutes: 30,
              reason: "Due today",
              node_id: "n1",
            },
          ],
          deferred: [
            {
              kind: "study",
              title: "Practice sorting",
              minutes: 45,
              reason: "No time remaining",
            },
          ],
        });
      case "/reports/weekly":
        return send({
          start_date: "2026-12-01",
          end_date: "2026-12-07",
          total_tasks: 2,
          completed_tasks: 1,
          completed_minutes: 25,
          planned_minutes: 45,
          missed_sessions: 0,
          review_count: 0,
        });
      case "/tasks":
        if (req.method() === "POST") {
          tasks.push({
            id: "t",
            ...req.postDataJSON(),
            completed_minutes: 0,
            status: "pending",
          });
          return send(tasks[0]);
        }
        return send(tasks);
      case "/tasks/t":
        Object.assign(tasks[0], req.postDataJSON());
        return send(tasks[0]);
      case "/me/learning-preferences":
        return send({ guide_enabled: false, weekly_reminder: false });
      default:
        return send([]);
    }
  });
}

test("Library prioritizes uploads, filters by course and level, and refreshes after upload", async ({
  page,
}) => {
  await installRoutes(page);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/#sources");
  const library = page.getByRole("region", { name: "Course resources" });
  await expect(library.locator("article").first()).toContainText(
    "Week 2 slides",
  );
  await expect(library.locator("article").nth(1)).toContainText("Packet lab");
  await expect(library.locator("article").nth(2)).toContainText("Graph algorithms");
  const upload = library.getByRole("button", {
    name: "Upload or manage materials",
  });
  await expect(upload).toBeDisabled();
  await library
    .getByRole("combobox", { name: "Course", exact: true })
    .selectOption("a");
  await library.getByLabel("Resource type").selectOption("textbook");
  await library.getByLabel("Proficiency").selectOption("basic");
  await expect(library.locator("article")).toHaveCount(1);
  await expect(library.locator("article")).toContainText("Graph algorithms");
  await library.getByLabel("Resource type").selectOption("");
  await library.getByLabel("Proficiency").selectOption("");
  await upload.click();
  const file = page.getByLabel("Upload or replace a course file");
  await expect(file).toBeEnabled();
  await file.setInputFiles({
    name: "Lecture.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Lecture"),
  });
  await expect(library.getByText("Lecture.txt")).toBeVisible();
  const opened = page.waitForRequest(req =>
    req.method() === "POST" && new URL(req.url()).pathname === "/api/v1/library/f:open",
  );
  await library.locator("article").filter({ hasText: "Lecture.txt" })
    .getByRole("button", { name: "Read material" }).click();
  const reader = page.getByRole("dialog");
  await expect(reader).toHaveCount(1);
  await expect(reader.getByText("Lecture", { exact: true })).toBeVisible();
  await opened;
  await page.keyboard.press("Escape");
  await expect(reader).toHaveCount(0);
  await library
    .getByRole("combobox", { name: "Course", exact: true })
    .selectOption("b");
  await expect(library.getByText("Packet lab")).toBeVisible();
  await expect(library.getByText("Lecture.txt")).toHaveCount(0);
  await expect(file).toBeHidden();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("Schedule shares the login, shows today's work and persists personal task edits", async ({
  page,
}) => {
  await installRoutes(page);
  await page.goto("/#schedule");
  await expect(
    page.getByRole("progressbar", { name: "Overall progress" }),
  ).toHaveAttribute("value", "4");
  await expect(page.getByText("25% verified · 4/16 stages")).toBeVisible();
  await expect(page.getByText("Study graphs")).toBeVisible();
  await page.getByText("Deferred activities (1)").click();
  await expect(page.getByText("Practice sorting")).toBeVisible();
  await expect(page.getByLabel("Password")).toHaveCount(0);
  await page.getByLabel("Task title").fill("Read chapter");
  await page.getByRole("button", { name: "Add task", exact: true }).click();
  const task = page.locator("li").filter({ hasText: "Read chapter" });
  await task.locator("summary").click();
  await task.getByLabel("Title", { exact: true }).fill("Read chapter two");
  await task.getByRole("button", { name: "Save task" }).click();
  await expect(
    page.getByText("Read chapter two", { exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(
    page.getByText("Read chapter two", { exact: true }),
  ).toBeVisible();
  await navigate(page, "Library");
  await expect(
    page.getByRole("region", { name: "Course resources" }),
  ).toBeVisible();
});

test("Today opens the owning roadmap even with a different course selected", async ({
  page,
}) => {
  await installRoutes(page);
  await page.route("**/courses/b/roadmaps", (route) =>
    route.fulfill({
      json: [
        {
          id: "map-b",
          course_id: "b",
          nodes: [{ id: "n1", type: "topic", title: "Study graphs", week: 1 }],
        },
      ],
    }),
  );
  await page.goto("/?course=a#schedule");
  await page.getByRole("button", { name: "Open stage", exact: true }).click();
  await expect(page).toHaveURL(/course=b&kg_roadmap=map-b&kg_node=n1#roadmap/);
});

test("Library and Schedule have no axe violations in light or dark theme", async ({
  page,
}) => {
  const setColorScheme = async (colorScheme: "light" | "dark") => {
    await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
  };
  await installRoutes(page);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/#sources");
  await expect(page.getByText("Week 2 slides")).toBeVisible();
  for (const colorScheme of ["light", "dark"] as const) {
    await setColorScheme(colorScheme);
    const result = await new AxeBuilder({ page })
      .include(".resource-library")
      .analyze();
    expect(result.violations).toEqual([]);
  }

  await page.goto("/#schedule");
  await expect(page.getByText("25% verified · 4/16 stages")).toBeVisible();
  await expect(page.getByText("Study graphs")).toBeVisible();
  for (const colorScheme of ["light", "dark"] as const) {
    await setColorScheme(colorScheme);
    const result = await new AxeBuilder({ page })
      .include(".live-workspace")
      .analyze();
    expect(result.violations).toEqual([]);
  }
});

test("K-12 accounts see Vietnamese Library and Schedule labels", async ({
  page,
}) => {
  await installRoutes(page, "k12");
  await page.goto("/#sources");
  await expect(
    page.getByRole("heading", { name: "Thư viện", exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel("Môn học")).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Sách giáo khoa", exact: true }),
  ).toBeVisible();

  await page.goto("/#schedule");
  await expect(
    page.getByRole("heading", { name: "Lịch học", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Tiến độ học tập", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Hôm nay", exact: true }),
  ).toBeVisible();
});

test("saved upload controls stay scoped to the selected course and page (#412)", async ({ page }) => {
  await installRoutes(page);
  const source = {
    course_id: "a", course_title: "Algorithms", node_id: "n1", roadmap_id: "r1",
    node_title: "Trees", source_key: "p7", title: "Lecture.pdf", page: 7,
    state: "pinned", note: "Review trees",
  };
  await page.route("**/api/v1/me/library", route => route.fulfill({ json: [
    source,
    { ...source, course_id: "b", node_id: "n2", source_key: "p8", note: "Other course" },
    { ...source, source_key: "web", url: "https://example.org", page: null, note: "Web note" },
  ] }));
  await page.route("**/api/v1/concepts/n1/library", route => {
    const change = route.request().postDataJSON();
    expect(change.source_key).toBe("p7");
    Object.assign(source, change);
    return route.fulfill({ status: 204 });
  });
  await page.goto("/#sources");
  const saved = page.getByRole("region", { name: "Personal library" });
  const kind = page.getByLabel("Resource type");
  await page.getByRole("combobox", { name: "Course", exact: true }).selectOption("a");
  await kind.selectOption("user_material");
  await expect(saved.locator("textarea")).toHaveValue("Review trees");
  await saved.locator("textarea").fill("Read again");
  await saved.getByText("Save note").click();
  await saved.getByText("Unpin").click();
  await saved.getByText("Pin source").click();
  await expect(saved.getByText("Unpin")).toBeVisible();
  await saved.getByText("Hide source").click();
  await saved.getByText("Show again").click();
  await expect(saved.getByText("Hide source")).toBeVisible();
  await kind.selectOption("external");
  await expect(saved.locator("textarea")).toHaveValue("Web note");
  await kind.selectOption("textbook");
  await expect(saved).toHaveCount(0);
  await page.reload();
  await kind.selectOption("user_material");
  await expect(saved.locator("textarea").nth(0)).toHaveValue("Read again");
  await expect(saved.locator("textarea").nth(1)).toHaveValue("Other course");
});
