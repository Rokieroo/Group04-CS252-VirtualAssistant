import { expect, test, type Page } from "@playwright/test";

// The GitHub Pages build (#235): the Night UI on recorded sample data, served from a
// sub-path with no backend. Every test also checks that nothing leaves /course-demo/.

async function watchOfflineNetwork(page: Page, baseURL: string) {
  const unexpected: string[] = [];
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(String(err)));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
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

const SCREENS = [
  ["courses", /Good (morning|afternoon|evening)/],
  ["roadmap", /Problem Framing/],
  ["program", /Your roadmap/],
  ["schedule", /Schedule/],
  ["insights", /Insights/],
  ["library", /Library/],
  ["settings", /Settings/],
] as const;

test("every main screen of the built demo renders offline (#235)", async ({
  page,
  baseURL,
}) => {
  const { unexpected, errors } = await watchOfflineNetwork(page, baseURL!);
  for (const [route, heading] of SCREENS) {
    await page.goto(`./#${route}`);
    await expect(page.getByRole("heading", { level: 1 })).toContainText(
      heading,
    );
  }
  await page.goto("./#graph");
  await expect(page.locator("#view svg").first()).toBeVisible();
  expect(unexpected).toEqual([]);
  expect(errors).toEqual([]);
});

test("a syllabus upload builds the course graph and opens its roadmap offline (#235)", async ({
  page,
  baseURL,
}) => {
  const { unexpected, errors } = await watchOfflineNetwork(page, baseURL!);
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
  expect(unexpected).toEqual([]);
  expect(errors).toEqual([]);
});

test("a recorded stage opens from the roadmap and its stage check works offline (#235)", async ({
  page,
  baseURL,
}) => {
  const { unexpected, errors } = await watchOfflineNetwork(page, baseURL!);
  await page.goto("./#roadmap");
  await page
    .getByRole("tab", { name: "Graph" })
    .or(page.getByRole("button", { name: "Graph", exact: true }))
    .first()
    .click();
  const node = page.locator("#rmGraph [role=button]").first();
  const before = await node.getAttribute("aria-label");
  await node.click();
  await page
    .getByRole("dialog", { name: /Stage preview/ })
    .getByRole("link", { name: /Open stage/ })
    .click();
  await expect(page).toHaveURL(/#stage\//);
  await expect(
    page.getByRole("button", { name: "Mark as studied" }),
  ).toBeDisabled();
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
  await page.goto("./#roadmap");
  await page
    .getByRole("tab", { name: "Graph" })
    .or(page.getByRole("button", { name: "Graph", exact: true }))
    .first()
    .click();
  await expect(page.locator("#rmGraph [role=button]").first()).not.toHaveAttribute(
    "aria-label",
    before!,
  );
  expect(unexpected).toEqual([]);
  expect(errors).toEqual([]);
});
