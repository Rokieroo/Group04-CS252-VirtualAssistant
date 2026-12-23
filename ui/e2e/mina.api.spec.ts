import { expect, test, type Page } from "@playwright/test";
import { DATABASES, importCourse, newLearner, openMinaChat } from "./night.api.helpers";

/** Send the message and return what the backend was asked. */
async function ask(page: Page, text: string) {
  const sent = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/ai/chat"));
  await page.getByRole("textbox", { name: "Message Mina" }).fill(text);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const body = (await sent).postDataJSON() as { course_id?: string };
  await expect(page.getByRole("textbox", { name: "Message Mina" })).toHaveValue("");
  await expect(page.getByRole("log", { name: "Conversation with Mina" }).locator(".typing")).toHaveCount(0, { timeout: 15_000 });
  return body;
}

test("Mina follows the selected course and keeps an unsent draft across pages", async ({ page }) => {
  const { api } = await newLearner(page);
  await importCourse(page);
  await importCourse(page, DATABASES);
  const courses = await api<{ id: string; title: string }[]>("/courses");
  const id = (title: string) => courses.find((c) => c.title.includes(title))!.id;

  await openMinaChat(page);
  expect((await ask(page, "What is next?")).course_id).toBe(id("Database"));

  const box = page.getByRole("textbox", { name: "Message Mina" });
  await box.fill("Keep this draft");
  await page.getByRole("button", { name: "Minimise Mina" }).click();
  await page.goto("/#courses");
  await page.getByRole("list", { name: "Your courses" }).getByRole("button", { name: /^Problem Framing/ }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/^Problem Framing/);
  await openMinaChat(page);
  await expect(box).toHaveValue("Keep this draft");
  expect((await ask(page, "What is next here?")).course_id).toBe(id("Problem Framing"));
});
