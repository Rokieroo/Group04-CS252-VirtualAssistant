import { expect, test, type Page } from "@playwright/test";

async function watchOfflineNetwork(page: Page, baseURL: string) {
  const unexpected: string[] = [];
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(String(err)));
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (
      url.origin !== new URL(baseURL).origin ||
      !url.pathname.startsWith("/course-demo/") ||
      url.pathname.includes("/api/")
    ) {
      unexpected.push(url.href);
      return route.abort();
    }
    return route.continue();
  });
  return { unexpected, errors };
}

test("continuous offline journey from syllabus upload through weekly summary stays offline (#235)", async ({
  page,
  baseURL,
}) => {
  const { unexpected, errors } = await watchOfflineNetwork(page, baseURL!);

  // 0. Syllabus preview Today screen stays isolated from recorded due reviews
  await page.goto("./#home");
  await expect(page.getByText(/Loading today's study plan/)).toBeHidden();
  await expect(
    page.getByRole("region", { name: "Due FSRS reviews" }),
  ).not.toContainText("Identify the stakeholders");

  await page.goto("./");

  // 1. Syllabus preview: upload/paste -> review -> graph -> roadmap
  await page.getByRole("button", { name: /Prefer text/ }).click();
  await page
    .getByRole("textbox", { name: "Syllabus text" })
    .fill(
      "Week 1: Problem framing\nWeek 2: Retrieval\nMidterm: 40%, week 1\nFinal: 60%, week 2",
    );
  await page.getByRole("button", { name: "Continue to review →" }).click();
  await expect(
    page.getByRole("heading", { name: "Review syllabus" }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Confirm syllabus", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Confirmed", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Generate roadmap →", exact: true })
    .click();
  await page.getByRole("tab", { name: "Prerequisite graph" }).click();
  await page
    .getByRole("button", { name: "Approve roadmap", exact: true })
    .click();
  await page
    .getByRole("button", { name: "View roadmap →", exact: true })
    .click();

  // 2. Switch into recorded CSC10014 course -> graph -> stage -> Today -> FSRS review -> weekly summary
  await page
    .getByRole("button", { name: "Explore recorded sample course" })
    .click();
  await page
    .getByRole("article", { name: /CSC10014/ })
    .getByRole("button", { name: "Saved roadmaps" })
    .click();
  await page
    .getByRole("button", { name: "Open roadmap", exact: true })
    .first()
    .click();
  await expect(page).toHaveURL(/kg_roadmap=/);
  const graphUrl = new URL(page.url());
  graphUrl.searchParams.set("kg_viewMode", "list");
  await page.goto(graphUrl.href);
  await page
    .getByRole("button", { name: /^Select stage / })
    .first()
    .click();
  await page.getByRole("button", { name: /Stage page/ }).click();
  const stage = page.getByRole("dialog").last();
  await expect(stage).toContainText("Practice.txt");
  await stage.getByRole("button", { name: "Find answer in material" }).click();
  await expect(
    stage
      .getByRole("status")
      .filter({ hasText: /end users.*Practice\.txt, p\. 1/i }),
  ).toBeVisible();
  await stage.getByRole("button", { name: "Show hint" }).click();
  await expect(
    stage.getByRole("status").filter({ hasText: "p. 1" }),
  ).toBeVisible();
  await page.goto("./?sample=1#home");
  await expect(page.getByText(/Loading today's study plan/)).toBeHidden();
  const due = page.getByRole("region", { name: "Due FSRS reviews" });
  await expect(due).toContainText("Identify the stakeholders");
  await due.getByRole("button", { name: "Good", exact: true }).click();
  await expect(page.getByText(/Loading today's study plan/)).toBeHidden();
  await expect(due).toContainText("completed all FSRS");
  await page.reload();
  await expect(page.getByText(/Loading today's study plan/)).toBeHidden();
  await expect(due).toContainText("completed all FSRS");
  await page.goto("./?sample=1#schedule");
  await expect(
    page.getByRole("region", { name: "Weekly summary" }),
  ).toBeVisible();
  expect(unexpected).toEqual([]);
  expect(errors).toEqual([]);
});

test("remaining sample screens and server-only actions work cleanly offline (#235)", async ({
  page,
  baseURL,
}) => {
  const { unexpected, errors } = await watchOfflineNetwork(page, baseURL!);
  await page.goto("./?sample=1");

  await page
    .getByRole("article", { name: /CSC10014/ })
    .getByRole("button", { name: "Saved roadmaps" })
    .click();
  await page
    .getByRole("button", { name: "Open roadmap", exact: true })
    .first()
    .click();
  await expect(page).toHaveURL(/kg_roadmap=/);

  // Recorded Placement check renders cleanly and updates without network requests
  await page.getByRole("button", { name: "Placement check" }).click();
  const placement = page.getByRole("dialog", { name: "Placement check" });
  await expect(placement.getByRole("status")).toContainText(
    "Known stages are marked on the graph",
  );
  await placement.getByRole("button", { name: "View graph" }).click();

  // Pin a source on the node -> verify in Personal Library (#sources) + note persistence + stage link
  const graphUrl = new URL(page.url());
  graphUrl.searchParams.set("kg_viewMode", "list");
  await page.goto(graphUrl.href);
  await page.getByRole("button", { name: /^Select stage / }).first().click();
  await page.getByRole("button", { name: /📌 Pin/ }).first().click();

  await page.goto("./?sample=1#sources");
  await expect(
    page.getByRole("heading", { name: "Practice.txt" }),
  ).toBeVisible();
  await page
    .getByLabel("Notes for this source in this stage")
    .fill("Saved in offline sample library");
  await page.getByRole("button", { name: "Save note", exact: true }).click();
  await page.reload();
  await expect(
    page.getByLabel("Notes for this source in this stage"),
  ).toHaveValue("Saved in offline sample library");

  const stageLink = page
    .getByRole("region", { name: "Personal library" })
    .getByRole("link")
    .first();
  await stageLink.click();
  await expect(page).toHaveURL(/sample=1/);
  await expect(page).toHaveURL(/kg_roadmap=/);

  // Courses / materials screen opens cleanly offline
  await page.goto("./?sample=1#library");
  await expect(
    page.getByRole("heading", { name: /Continue your learning journey/ }),
  ).toBeVisible();

  expect(unexpected).toEqual([]);
  expect(errors).toEqual([]);
});
