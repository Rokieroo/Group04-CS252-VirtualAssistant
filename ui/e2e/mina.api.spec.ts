import { expect, test, type Page, type Route } from "@playwright/test";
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

test("quick changes to Mina's settings survive a reload straight after the last click (#682)", async ({ page }) => {
  const { api } = await newLearner(page);
  await importCourse(page);
  await page.goto("/#settings");
  const mode = page.getByRole("radiogroup", { name: "Mina's mode" });
  const personality = page.getByRole("radiogroup", { name: "Mina's personality" });
  await expect(mode.getByRole("radio", { name: "Study buddy" })).toBeChecked();
  // A slow connection: nothing is saved yet when the page reloads.
  const slow = async (route: Route) => {
    if (route.request().method() === "PATCH") await new Promise((r) => setTimeout(r, 1_500));
    await route.continue().catch(() => {}); // the reload may have dropped it
  };
  await page.route("**/api/v1/me", slow);
  await mode.getByRole("radio", { name: "Study buddy" }).click();
  await mode.getByRole("radio", { name: "Mentor" }).click();
  await personality.getByRole("radio", { name: "Playful" }).click();
  await personality.getByRole("radio", { name: "Direct" }).click();
  await page.getByRole("group", { name: "Mood" }).getByRole("button", { name: "Happy" }).click();
  await expect(personality.getByRole("radio", { name: "Direct" })).toBeChecked();
  await page.reload();
  await expect(mode.getByRole("radio", { name: "Mentor" })).toBeChecked();
  await expect(personality.getByRole("radio", { name: "Direct" })).toBeChecked();
  await expect(page.getByRole("button", { name: "Happy" })).toHaveAttribute("aria-pressed", "true");
  await expect.poll(() => api("/me"), { timeout: 15_000 }).toMatchObject({ companion_mode: "mentor", personality: "direct" });
  await page.unroute("**/api/v1/me", slow);
  await page.reload();
  await expect(personality.getByRole("radio", { name: "Direct" })).toBeChecked();
  await expect(mode.getByRole("radio", { name: "Mentor" })).toBeChecked();
});
