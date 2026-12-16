import { expect, type Page } from "@playwright/test";

export async function signIn(page: Page) {
  await expect(
    page.getByRole("heading", { name: "Sign in", exact: true }),
  ).toBeVisible();
  await page.getByLabel("Email", { exact: true }).fill("student@example.test");
  await page.getByLabel("Password", { exact: true }).fill("demo-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.locator(".topbar")).toBeVisible();
}

export async function navigate(page: Page, name: string) {
  // Courses is not a tab: the breadcrumb's first segment opens it (#415).
  if (name === "Courses") {
    await page
      .getByRole("navigation", { name: "Breadcrumb", exact: true })
      .getByRole("link", { name: "Pathly", exact: true })
      .click();
    return;
  }
  const mobile = page.getByRole("navigation", {
    name: "Main navigation (mobile)",
    exact: true,
  });
  const navigation = (await mobile.isVisible())
    ? mobile
    : page.getByRole("navigation", { name: "Main navigation", exact: true });
  await navigation.getByRole("button", { name, exact: true }).click();
}

/** Mastery opens from a course goal in the sidebar (behind the menu button on phones). */
export async function openGoal(page: Page, course: string) {
  const menu = page.getByRole("button", { name: "Toggle navigation" });
  if (await menu.isVisible()) await menu.click();
  await page
    .locator(".goals")
    .getByRole("button", { name: new RegExp(course) })
    .click();
}

/** Collect uncaught page errors and console.error messages for the life of a test. */
export function trackPageErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  return errors;
}

/** Rolling K-12 minor birth year (age 16) so under-18 safety specs never age out. */
export function k12MinorBirthYear(): number {
  return new Date().getFullYear() - 16;
}
