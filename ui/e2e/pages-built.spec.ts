import { expect, test as base, type Locator, type Page } from "@playwright/test";

import { trackPageErrors } from "./helpers";

// The GitHub Pages build (#235): the Night UI on recorded sample data, served from a
// sub-path with no backend. The auto-fixture guarantees every test stays strictly
// within baseURL's sub-path, never hits /api/, and emits no page or console errors.

const test = base.extend<{ offlineGuard: void }>({
  offlineGuard: [
    async ({ page, baseURL }, use) => {
      const base = new URL(baseURL!);
      const unexpected: string[] = [];
      const errors = trackPageErrors(page);
      await page.route("**/*", async (route) => {
        const url = new URL(route.request().url());
        if (
          url.origin !== base.origin ||
          !url.pathname.startsWith(base.pathname) ||
          url.pathname.includes("/api/")
        ) {
          unexpected.push(`${route.request().method()} ${url.href}`);
          await route.abort();
          return;
        }
        await route.continue();
      });
      await use();
      expect(unexpected, "unexpected network requests").toEqual([]);
      expect(errors, "page or console errors").toEqual([]);
    },
    { auto: true },
  ],
});

const SCREENS = [
  ["courses", /Good (morning|afternoon|evening)/],
  ["roadmap", /Problem Framing/],
  ["program", /Your roadmap/],
  ["schedule", /Schedule/],
  ["insights", /Insights/],
  ["library", /Library/],
  ["settings", /Settings/],
] as const;

async function openRoadmapGraph(page: Page): Promise<Locator> {
  await page.goto("./#roadmap");
  await page
    .getByRole("tab", { name: "Graph" })
    .or(page.getByRole("button", { name: "Graph", exact: true }))
    .first()
    .click();
  return page.locator("#rmGraph [role=button]").first();
}

async function passRecordedStageCheck(page: Page): Promise<void> {
  await page.getByRole("button", { name: "Test me" }).click();
  await page.getByRole("radio", { name: /End users, operational staff/ }).click();
  await page.getByRole("radio", { name: "True" }).click();
  await page
    .getByRole("textbox", { name: "Fill in the blank" })
    .fill("regulators");
  await page
    .getByRole("textbox", { name: "Your answer" })
    .fill("So the solution serves every user and regulator it affects.");
  await page.getByRole("button", { name: "Submit answers" }).click();
  await expect(page.getByRole("heading", { name: "Mastered" })).toBeVisible();
}

test("every main screen of the built demo renders offline (#235)", async ({
  page,
}) => {
  for (const [route, heading] of SCREENS) {
    await page.goto(`./#${route}`);
    await expect(page.getByRole("heading", { level: 1 })).toContainText(
      heading,
    );
  }
  await page.goto("./#graph");
  await expect(page.locator("#view svg").first()).toBeVisible();
});

test("a syllabus upload builds the course graph and opens its roadmap offline (#235)", async ({
  page,
}) => {
  await page.goto("./?fresh=1");
  await expect(page).toHaveURL(/#start$/);
  await page.getByRole("radio", { name: "One course" }).click();
  await page.getByTestId("entry-file").setInputFiles({
    name: "CS163_syllabus.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("CS163 syllabus\nWeek 1 Arrays\n"),
  });
  await page.getByRole("button", { name: "Analyze & build" }).click();
  await expect(page.locator(".genesis")).toBeVisible();
  await expect(page).toHaveURL(/#roadmap$/, { timeout: 20000 });
  await expect(page.locator(".genesis")).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 1 })).toContainText(
    /Problem Framing/,
  );
});

test("a recorded stage opens from the roadmap and its stage check works offline (#235)", async ({
  page,
}) => {
  const firstNode = await openRoadmapGraph(page);
  const before = await firstNode.getAttribute("aria-label");
  expect(before).toBeTruthy();

  await firstNode.click();
  await page
    .getByRole("dialog", { name: /Stage preview/ })
    .getByRole("link", { name: /Open stage/ })
    .click();
  await expect(page).toHaveURL(/#stage\//);
  await expect(
    page.getByRole("button", { name: "Mark as studied" }),
  ).toBeDisabled();

  await passRecordedStageCheck(page);

  const updatedNode = await openRoadmapGraph(page);
  await expect(updatedNode).not.toHaveAttribute("aria-label", before as string);
});
