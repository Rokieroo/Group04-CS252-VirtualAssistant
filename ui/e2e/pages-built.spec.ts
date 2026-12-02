import { expect, test } from "@playwright/test";

test("recorded course opens from the published subpath and stays offline", async ({
  page,
  baseURL,
}) => {
  const unexpected: string[] = [];
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (
      url.origin !== new URL(baseURL!).origin ||
      !url.pathname.startsWith("/course-demo/") ||
      url.pathname.includes("/api/")
    ) {
      unexpected.push(url.href);
      return route.abort();
    }
    return route.continue();
  });
  await page.goto("./#home");
  await expect(
    page.getByRole("region", { name: "Due FSRS reviews" }),
  ).not.toContainText("Identify the stakeholders");
  await page.goto("./");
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
  await page.getByRole("button", { name: /📌 Pin/ }).first().click();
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
  await page.goto("./?sample=1#sources");
  const savedLink = page
    .getByRole("region", { name: "Personal library" })
    .getByRole("link")
    .first();
  await savedLink.click();
  await expect(page).toHaveURL(/sample=1/);
  await expect(page).toHaveURL(/kg_roadmap=/);
  await page.goto("./?sample=1#home");
  const due = page.getByRole("region", { name: "Due FSRS reviews" });
  await expect(due).toContainText("Identify the stakeholders");
  await due.getByRole("button", { name: "Good", exact: true }).click();
  await expect(due).toContainText("completed all FSRS");
  await page.reload();
  await expect(due).toContainText("completed all FSRS");
  await page.goto("./?sample=1#schedule");
  await expect(
    page.getByRole("region", { name: "Weekly summary" }),
  ).toBeVisible();
  expect(unexpected).toEqual([]);
});
