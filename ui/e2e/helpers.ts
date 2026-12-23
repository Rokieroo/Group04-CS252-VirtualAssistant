import type { Page } from "@playwright/test";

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
