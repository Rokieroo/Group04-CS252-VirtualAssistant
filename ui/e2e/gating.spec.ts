import { test, expect, type Page } from "@playwright/test";

function trackErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  return errors;
}

test("Gating: <70% keeps stage locked & offers review, >=70% unlocks and marks mastered (#318)", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/#roadmap");
  await page.getByRole("tab", { name: "Graph" }).or(page.getByRole("button", { name: "Graph", exact: true })).first().click();

  const node = page.locator("#rmGraph [role=button]").first();
  const before = await node.getAttribute("aria-label");
  await node.click();
  await page.getByRole("dialog", { name: /Stage preview/ }).getByRole("link", { name: /Open stage/ }).click();
  await expect(page).toHaveURL(/#stage\//);

  // Self-marked study cannot bypass the 70% stage gate.
  const markBtn = page.getByRole("button", { name: "Mark as studied" });
  await expect(markBtn).toBeDisabled();

  // Attempt 1: fail (< 70%) keeps stage locked and directs learner to review sources.
  await page.getByRole("button", { name: "Test me" }).click();
  await page.getByRole("radio", { name: "Only the development team" }).click();
  await page.getByRole("radio", { name: "False" }).click();
  await page.getByRole("textbox", { name: "Fill in the blank" }).fill("wrong");
  await page.getByRole("textbox", { name: "Your answer" }).fill("no");
  await page.getByRole("button", { name: "Submit answers" }).click();

  const failResult = page.getByTestId("check-result");
  await expect(failResult).toBeVisible();
  await expect(failResult).toContainText(/0%/);
  await expect(page.getByRole("heading", { name: "Mastered" })).toHaveCount(0);

  // Return to practice via the basic-sources / Back to practice button and verify Mark as studied is still disabled.
  await expect(page.getByTestId("basic-sources")).toBeVisible();
  await page.getByRole("button", { name: "Back to practice" }).click();
  await expect(markBtn).toBeDisabled();

  // Attempt 2: pass (>= 70%) unlocks mastery.
  await page.getByRole("button", { name: "Test me" }).click();
  await page.getByRole("radio", { name: /End users, operational staff/ }).click();
  await page.getByRole("radio", { name: "True" }).click();
  await page.getByRole("textbox", { name: "Fill in the blank" }).fill("regulators");
  await page.getByRole("textbox", { name: "Your answer" }).fill("So the solution serves every user and regulator it affects.");
  await page.getByRole("button", { name: "Submit answers" }).click();

  await expect(page.getByRole("heading", { name: "Mastered" })).toBeVisible();

  await page.goto("/#roadmap");
  await page.getByRole("tab", { name: "Graph" }).or(page.getByRole("button", { name: "Graph", exact: true })).first().click();
  await expect(page.locator("#rmGraph [role=button]").first()).not.toHaveAttribute("aria-label", before!);
  expect(errors).toEqual([]);
});
