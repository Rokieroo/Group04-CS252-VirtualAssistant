import fixture from "../src/demo-data/pathly-v1-mock.json" with { type: "json" };
import { expect, test, type Locator, type Page } from "@playwright/test";
import { navigate } from "./helpers";
import AxeBuilder from "@axe-core/playwright";

// API-contract fixtures, not production persistence. Server ownership is covered in pytest.
async function backend(page: Page) {
  const requested: string[] = [];
  let failList = true;
  let courses = [
    { id: "course-a", title: "Same title", level: "university" },
    { id: "course-b", title: "Same title", level: "k12" },
  ];
  const saved = (id: string) => ({
    id,
    course_id: "course-a",
    title: id === "new" ? "Latest roadmap" : "Earlier roadmap",
    created_at: "2026-11-11T00:00:00Z",
    nodes: [],
    edges: [],
  });
  await page.addInitScript(() =>
    sessionStorage.setItem("pathly.session", "fixture-token"),
  );
  await page.route("**/api/v1/**", async (route) => {
    const req = route.request(),
      path = new URL(req.url()).pathname;
    requested.push(`${req.method()} ${path}`);
    if (path.endsWith("/courses") && req.method() === "POST") {
      const course = {
        id: "created-course",
        level: "university",
        ...req.postDataJSON(),
      };
      courses.push(course);
      return route.fulfill({ status: 201, json: course });
    }
    if (path.endsWith("/courses")) {
      if (failList) {
        return route.fulfill({
          status: 503,
          json: { detail: "Temporarily unavailable" },
        });
      }
      return route.fulfill({ json: courses });
    }
    if (path.endsWith("/course-a/syllabus"))
      return route.fulfill({
        json: {
          id: "saved-a",
          course_id: "course-a",
          raw_text: "Stored personal syllabus",
          learning_outcomes: [],
          assessments: [],
        },
      });
    if (path.endsWith("/course-a/roadmaps"))
      return route.fulfill({ json: [saved("new"), saved("old")] });
    if (path.endsWith("/course-b/roadmaps")) return route.fulfill({ json: [] });
    if (/\/roadmaps\/(old|new)$/.test(path))
      return route.fulfill({
        json: saved(path.endsWith("old") ? "old" : "new"),
      });
    if (path.endsWith("/learning-preferences"))
      return route.fulfill({
        json: { guide_enabled: true, weekly_reminder: true },
      });
    if (path.endsWith("/edges")) return route.fulfill({ json: [] });
    if (path.endsWith("/graph/layout"))
      return route.fulfill({ json: { positions: [] } });
    if (path.endsWith("/graph"))
      return route.fulfill({ json: { nodes: [], edges: [] } });
    return route.fulfill({ status: 404, json: { detail: "Not found" } });
  });
  return {
    requested,
    recover: () => {
      failList = false;
    },
  };
}

async function openList(page: Page, recover: () => void) {
  await page.goto("/");
  await expect(page.getByRole("alert")).toContainText(
    "Temporarily unavailable",
  );
  recover();
  await page.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(page.locator(".course-library-card")).toHaveCount(2);
}

test("owned courses retry, discover every saved roadmap, reopen and reload", async ({
  page,
}) => {
  const { requested, recover } = await backend(page);
  await openList(page, recover);
  const cards = page.locator(".course-library-card");
  await cards.nth(1).getByRole("button", { name: "Saved roadmaps" }).click();
  await expect(cards.nth(1)).toContainText("No saved roadmaps yet");
  await cards.first().getByRole("button", { name: "Saved roadmaps" }).click();
  await expect(cards.first().locator("li")).toHaveCount(2);
  await page.screenshot({
    path: test.info().outputPath("saved-roadmaps.png"),
    fullPage: true,
  });
  await cards
    .first()
    .locator("li")
    .filter({ hasText: "Earlier roadmap" })
    .getByRole("button", { name: "Open roadmap" })
    .click();
  await expect(page).toHaveURL(/course=course-a.*kg_roadmap=old.*#roadmap/);
  await expect
    .poll(() => requested.includes("GET /api/v1/roadmaps/old/graph"))
    .toBe(true);
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Edit course syllabus", exact: true }),
  ).toBeVisible();
  expect(
    requested.filter((r) => r === "GET /api/v1/roadmaps/old").length,
  ).toBeGreaterThanOrEqual(2);
  expect(requested.some((r) => r.startsWith("POST"))).toBe(false);
});

test("duplicate titles retain distinct IDs and course creation uses the chosen ID", async ({
  page,
}) => {
  const { requested, recover } = await backend(page);
  await openList(page, recover);
  await page
    .locator(".course-library-card")
    .nth(1)
    .getByRole("button", { name: "Open syllabus", exact: true })
    .click();
  await expect(page).toHaveURL(/course=course-b/);
  await expect(page.locator(".core-upload")).toBeVisible();
  await expect
    .poll(() => requested.includes("GET /api/v1/courses/course-b/syllabus"))
    .toBe(true);
  await page.getByRole("button", { name: "Switch course", exact: true }).click();
  await page
    .getByLabel("New course name", { exact: true })
    .fill("New personal course");
  await page.getByRole("button", { name: "Create course", exact: true }).click();
  await expect(page).toHaveURL(/course=created-course/);
  await expect(page.locator(".core-upload")).toBeVisible();
  expect(requested.filter((r) => r === "POST /api/v1/courses")).toHaveLength(1);
});

test("onboarding can be skipped and resumed after reload", async ({ page }) => {
  const { recover } = await backend(page);
  let enabled = true;
  await page.route("**/me/learning-preferences", (route) => {
    if (route.request().method() === "PATCH")
      enabled = route.request().postDataJSON().guide_enabled;
    return route.fulfill({
      json: { guide_enabled: enabled, weekly_reminder: true },
    });
  });
  await openList(page, recover);
  const guide = page.getByRole("region", { name: "Getting started guide" });
  await expect(guide).toContainText("Step 1/5");
  expect(
    (await new AxeBuilder({ page }).include(".learning-guide").analyze())
      .violations,
  ).toEqual([]);
  const skip = guide.getByRole("button", { name: "Dismiss guide" });
  await skip.focus();
  await page.keyboard.press("Enter");
  await expect(
    guide.getByRole("button", { name: "Show guide" }),
  ).toBeVisible();
  await page.reload();
  await guide.getByRole("button", { name: "Show guide" }).click();
  await expect(guide).toContainText("Step 1/5");
});

test("weekly summary shows review data, saves a goal and disables reminders", async ({
  page,
}) => {
  await page.addInitScript(() =>
    sessionStorage.setItem("pathly.session", "fixture"),
  );
  let reminder = true;
  const goals: { id: string; title: string; due_at: string }[] = [];
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/me"))
      return route.fulfill({
        json: { id: "u", name: "Mai", timezone: "Asia/Ho_Chi_Minh" },
      });
    if (path.endsWith("/learning-preferences")) {
      reminder = route.request().postDataJSON().weekly_reminder;
      return route.fulfill({
        json: { weekly_reminder: reminder, guide_enabled: true },
      });
    }
    if (path.endsWith("/weekly"))
      return route.fulfill({
        json: {
          start_date: "2026-11-09",
          end_date: "2026-11-15",
          total_tasks: 2,
          completed_tasks: 1,
          completed_nodes: 1,
          overdue_nodes: 0,
          completed_minutes: 30,
          planned_minutes: 60,
          review_count: 4,
          missed_sessions: 0,
          reminder_enabled: reminder,
          next_week_deadline: "2026-11-22T23:59:59+07:00",
        },
      });
    if (path.endsWith("/goals") && route.request().method() === "POST") {
      goals.push({ id: "g", ...route.request().postDataJSON() });
      return route.fulfill({ status: 201, json: goals[0] });
    }
    return route.fulfill({ json: path.endsWith("/goals") ? goals : [] });
  });
  await page.route("**/ai/messages", route =>
    route.fulfill({ status: 503, json: { detail: "Chat temporarily unavailable" } }),
  );
  await page.route("**/reports/weekly", route =>
    route.fulfill({ status: 503, json: { detail: "Report temporarily unavailable" } }),
  );
  await page.goto("/#schedule");
  await expect(page.getByRole("button", { name: "Retry weekly summary" })).toBeVisible();
  await page.unroute("**/reports/weekly");
  await page.getByRole("button", { name: "Retry weekly summary" }).click();
  const report = page.getByRole("region", { name: "Weekly summary" });
  await expect(report).toContainText("4 reviews");
  expect(
    (await new AxeBuilder({ page }).include(".weekly-summary").analyze())
      .violations,
  ).toEqual([]);
  await report.getByLabel("Goal name").fill("Review chapter one");
  await report.getByRole("button", { name: "Save goal" }).click();
  await expect.poll(() => goals.length).toBe(1);
  await report.getByRole("button", { name: /Turn off/ }).click();
  await page.reload();
  await expect(report.getByRole("button", { name: /Turn on/ })).toBeVisible();
  await expect(
    report.getByRole("option", { name: "Review chapter one" }),
  ).toHaveCount(1);
});

test("course list fits the viewport and exposes accessible controls", async ({
  page,
}) => {
  const { recover } = await backend(page);
  await openList(page, recover);
  if (test.info().project.name.endsWith("mobile"))
    await page.setViewportSize({ width: 360, height: 844 });
  await expect(page.locator(".course-library")).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  expect(
    (await new AxeBuilder({ page }).include(".course-library").analyze())
      .violations,
  ).toEqual([]);
  await page.screenshot({
    path: test.info().outputPath("courses.png"),
    fullPage: true,
  });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.evaluate(async () => {
    await Promise.all(
      document
        .getAnimations()
        .filter((a) =>
          Number.isFinite(Number(a.effect?.getComputedTiming().endTime)),
        )
        .map((a) => a.finished.catch(() => {})),
    );
  });
  expect(
    (await new AxeBuilder({ page }).include(".course-library").analyze())
      .violations,
  ).toEqual([]);
});

test("saved syllabus resumes from the selected course after reload", async ({
  page,
}) => {
  const { requested, recover } = await backend(page);
  await openList(page, recover);
  await page
    .locator(".course-library-card")
    .first()
    .getByRole("button", { name: "Open syllabus", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Review your syllabus", exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Review your syllabus", exact: true }),
  ).toBeVisible();
  expect(
    requested.filter((r) => r === "GET /api/v1/courses/course-a/syllabus")
      .length,
  ).toBeGreaterThanOrEqual(2);
  expect(requested.some((r) => r.startsWith("POST"))).toBe(false);
});

test("browser back restores the previous course instead of keeping another course's editor", async ({
  page,
}) => {
  const { recover } = await backend(page);
  await openList(page, recover);
  await page
    .locator(".course-library-card")
    .first()
    .getByRole("button", { name: "Open syllabus", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Review your syllabus", exact: true }),
  ).toBeVisible();
  await navigate(page, "Roadmap");
  await navigate(page, "Courses");
  await page.getByRole("button", { name: "Switch course", exact: true }).click();
  await page
    .locator(".course-library-card")
    .nth(1)
    .getByRole("button", { name: "Open syllabus", exact: true })
    .click();
  await expect(page.locator(".core-upload")).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/course=course-a.*#roadmap/);
  await navigate(page, "Courses");
  await expect(
    page.getByRole("heading", { name: "Review your syllabus", exact: true }),
  ).toBeVisible();
});

test("creating a course preserves every path and switching graphs survives reload", async ({
  page,
}) => {
  const { recover, requested } = await backend(page);
  await page.route("**/course-b/roadmaps", (route) =>
    route.fulfill({
      json: [
        {
          id: "b-map",
          course_id: "course-b",
          nodes: [{ id: "b1", title: "B checkpoint" }],
        },
      ],
    }),
  );
  await page.route("**/roadmaps/b-map", (route) =>
    route.fulfill({
      json: {
        id: "b-map",
        course_id: "course-b",
        title: "B roadmap",
        nodes: [{ id: "b1", title: "B checkpoint" }],
      },
    }),
  );
  await page.route("**/created-course/roadmaps", (route) =>
    route.fulfill({ json: [] }),
  );
  await openList(page, recover);
  await page.getByLabel("New course name", { exact: true }).fill("Third course");
  await page.getByRole("button", { name: "Create course", exact: true }).click();
  await expect(page).toHaveURL(/course=created-course/);
  await navigate(page, "Roadmap");
  const cards = page.locator(".root-course-card");
  await expect(page.locator("[data-course-path]")).toHaveCount(3);
  await expect(cards.nth(2)).toContainText("Continue course setup");
  for (const [index, id] of [
    [1, "b-map"],
    [0, "new"],
  ] as const) {
    await cards.nth(index).click();
    await expect(page).toHaveURL(new RegExp("kg_roadmap=" + id));
    await expect
      .poll(() => requested.includes("GET /api/v1/roadmaps/" + id + "/graph"))
      .toBe(true);
    await expect(page.locator("[data-course-path]")).toHaveCount(3);
  }
  await page.reload();
  await expect(page.locator("[data-course-path]")).toHaveCount(3);
  await expect(
    page.getByRole("button", { name: "Edit course syllabus" }),
  ).toBeVisible();
  await expect(cards.first()).toHaveAttribute("aria-pressed", "true");
});

test("My materials supports keyboard correction and reopening the cited page", async ({page}) => {
  await backend(page);
  const nodes=[{id:"a",title:"Problem framing"},{id:"b",title:"Evaluation"}];
  let selected="a";
  await page.route("**/courses/course-a/roadmaps",r=>r.fulfill({json:[{id:"r",nodes:nodes.map(n=>({...n,type:"topic"}))}]}));
  await page.route("**/roadmap-nodes/*/materials",r=>r.fulfill({json:{files:r.request().url().includes("/"+selected+"/")?[{file_name:"Practice.txt",status:"suggested",pages:[{source_id:"p1",page:1,confidence:0.41}]}]:[]}}));
  await page.route("**/materials/p1",r=>{
    if(r.request().postDataJSON().attached) selected=r.request().url().split("/").at(-3)!;
    return r.fulfill({status:204});
  });
  await page.route("**/courses/course-a/sources",route=>route.fulfill({json:[
    {id:"p1",file_name:"Practice.txt",page:1,text:"Trace the source.",kind:"material"}
  ]}));
  // A job id left from an earlier session that the server no longer knows must not hide the list.
  await page.addInitScript(()=>sessionStorage.setItem("materials.jobs:/courses/course-a",JSON.stringify({"Practice.txt":"gone"})));
  await page.route("**/jobs/gone",r=>r.fulfill({status:404,json:{detail:"Job not found"}}));
  await page.goto("/?course=course-a#library");
  const region=page.getByRole("region",{name:"My materials"});
  await region.locator("summary").press("Enter");
  await region.getByLabel("Stage for page 1").selectOption("b");
  await region.getByRole("button",{name:"Save page assignment"}).press("Enter");
  await expect.poll(()=>selected).toBe("b");
  expect((await new AxeBuilder({page}).include('section[aria-label="My materials"]').analyze()).violations).toEqual([]);
  await region.getByRole("button",{name:"Read page 1"}).press("Enter");
  await expect(page.getByRole("dialog")).toContainText("Trace the source.");
});

/** Course-a sources whose upload answers only once `release` is called (#285). */
async function heldUpload(page: Page, statuses: number[], away: (region: Locator) => Promise<void>) {
  await backend(page);
  const sources: object[] = [];
  let posts = 0;
  let release = () => {};
  await page.route("**/courses/course-a/sources", async (route) => {
    if (route.request().method() !== "POST") return route.fulfill({ json: sources });
    const status = statuses[posts++] ?? 201;
    if (posts === 1) await new Promise<void>((r) => (release = r));
    if (status < 300)
      sources.push({ id: "w1", file_name: "Week1.txt", page: 1, text: "Week one", kind: "material" });
    return route.fulfill({
      status,
      json: status < 300 ? { mapping_job_id: "j1" } : { detail: "server_error" },
    });
  });
  // "Ready" needs the job id from the upload response, which an aborted upload never reads.
  await page.route("**/jobs/j1", (route) => route.fulfill({ json: { status: "done" } }));
  await page.goto("/?course=course-a#library");
  const region = page.getByRole("region", { name: "My materials" });
  await expect(region.getByText("No course materials yet.")).toBeVisible();
  await region.getByLabel("Upload or replace a course file").setInputFiles({
    name: "Week1.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Week one"),
  });
  await expect.poll(() => posts).toBe(1);
  // Leave while the server still holds the upload, let it answer, then come back.
  await navigate(page, "Roadmap");
  await expect(region).toBeHidden();
  release();
  // It must settle while My materials is hidden, not once the learner is back.
  await away(page.getByRole("region", { name: "My materials", includeHidden: true }));
  await navigate(page, "Courses");
  return { region, posts: () => posts };
}

test("a My materials upload finishes across page switches without a second upload (#285)", async ({ page }) => {
  const ready = (region: Locator) => region.locator("summary", { hasText: "Week1.txt · Ready" });
  const { region, posts } = await heldUpload(page, [201], (hidden) => expect(ready(hidden)).toHaveCount(1));
  await expect(ready(region)).toBeVisible();
  expect(posts()).toBe(1);
});

test("a My materials upload that fails while away can be retried on return (#285)", async ({ page }) => {
  const { region, posts } = await heldUpload(page, [500, 201], (hidden) =>
    expect(hidden.getByRole("alert", { includeHidden: true })).toContainText("Upload failed"),
  );
  await expect(region.getByRole("alert")).toContainText("Upload failed");
  await region.getByRole("button", { name: "Retry Week1.txt" }).click();
  await expect(region.locator("summary", { hasText: "Week1.txt · Ready" })).toHaveCount(1);
  expect(posts()).toBe(2);
});


test("weekly workspace switches courses, reloads and opens the course textbooks", async ({ page }) => {
  await backend(page);
  const workspaces = fixture.course_workspaces;
  await page.route("**/api/v1/courses", route => route.fulfill({ json: Object.values(workspaces).map(w => ({
    id: w.course_info.id, title: w.course_info.title, level: "university",
  })) }));
  for (const w of Object.values(workspaces)) {
    await page.route(`**/api/v1/courses/${w.course_info.id}/roadmaps`, route => route.fulfill({
      json: [{ id: w.roadmap_id, course_id: w.course_info.id, nodes: [], edges: [] }],
    }));
    await page.route(`**/api/v1/roadmaps/${w.roadmap_id}`, route => route.fulfill({
      json: { id: w.roadmap_id, course_id: w.course_info.id, nodes: [], edges: [] },
    }));
    await page.route(`**/api/v1/courses/${w.course_info.id}/workspace`, route => route.fulfill({ json: w }));
  }
  await page.route("**/api/v1/library?*", route => {
    expect(new URL(route.request().url()).searchParams.get("course_id")).toBe("crs_cs163");
    return route.fulfill({ json: { items: fixture.library.items.filter(x => x.kind === "textbook") } });
  });
  await page.goto("/#roadmap");
  const dsa = workspaces.crs_cs163.course_info.title;
  await page.getByRole("button", { name: new RegExp(dsa) }).first().click();
  await expect(page.getByRole("heading", { name: dsa })).toBeVisible();
  await page.getByText("Week 13", { exact: true }).click();
  await expect(page.getByText("Final Exam", { exact: true })).toBeVisible();
  await page.getByText("Textbook", { exact: true }).click();
  await page.getByRole("button", { name: "Open course Library" }).click();
  await expect(page.getByText("Introduction to Algorithms (CLRS)", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Back to course", exact: true }).click();
  await page.getByRole("button", { name: "Back to roadmap overview" }).click();
  const math = workspaces.crs_toan11_k12.course_info.title;
  await page.getByRole("button", { name: new RegExp(math.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")) }).first().click();
  await expect.poll(() => new URL(page.url()).searchParams.get("course")).toBe("crs_toan11_k12");
  await page.reload();
  await expect(page.getByRole("heading", { name: math })).toBeVisible();
});

test("reload a workspace without a workspace endpoint or roadmap hint", async ({ page }) => {
  await backend(page);
  await page.goto("/?course_detail=course-a#roadmap");
  await expect(page).toHaveURL(/kg_roadmap=new/);
  await expect(page.getByRole("button", { name: "Edit course syllabus", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Open weekly course workspace" }).click();
  await expect(page.getByRole("button", { name: "Edit course syllabus", exact: true })).toBeVisible();
  await expect(page).toHaveURL(/course=course-a/);
});
