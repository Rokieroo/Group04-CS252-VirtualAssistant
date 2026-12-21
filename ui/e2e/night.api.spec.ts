import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";
import { trackPageErrors } from "./helpers";

const syllabusPath = resolve(
  dirname(fileURLToPath(import.meta.url)),
  "../../eval/syllabus/01_csc10014_problem_framing.txt",
);

async function openMinaChat(page: Page) {
  await expect(page.locator('button.mina-launcher[data-ready="true"]')).toBeVisible({ timeout: 15_000 });
  // Walking over a control, Mina lets clicks through to it; she takes them again once past it.
  const launcher = page.locator('.mina-path[data-avoiding="false"] button.mina-launcher');
  const openChat = page.getByRole("button", { name: "Open chat", exact: true });
  await expect(async () => {
    await launcher.press("ArrowDown", { timeout: 1_000 });
    await expect(openChat).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 20_000 });
  await openChat.click();
  await expect(page.locator("#mina-panel")).toBeVisible();
}

test("Night UI (API mode): register, import syllabus, view roadmap, chat with Mina, and sign back in", async ({
  page,
}) => {
  test.setTimeout(60_000);
  const errors = trackPageErrors(page);
  const email = `night-api-${Date.now()}-${Math.random().toString(36).slice(2, 7)}@example.com`;
  const password = "NightApiPass123";

  // 1. Register a new account against FastAPI.
  await page.goto("/");
  await expect(page).toHaveURL(/#signin$/);
  await page.getByRole("tab", { name: "Create account", exact: true }).click();
  const registerForm = page.getByRole("form", { name: "Create account" });
  await registerForm.getByLabel("Email", { exact: true }).fill(email);
  await registerForm.getByLabel("Password", { exact: true }).fill(password);
  await registerForm.getByLabel("Birth year", { exact: true }).fill("2002");
  await registerForm.getByRole("button", { name: "Create account", exact: true }).click();

  // New user has no courses, so Night routes to #start.
  await expect(page).toHaveURL(/#start$/, { timeout: 15_000 });

  // 2. Import a real syllabus file via the upload pipeline (LLM_PROVIDER=fake).
  await page.getByRole("radio", { name: "One course" }).click();
  await page.getByTestId("entry-file").setInputFiles({
    name: "CSC10014_Problem_Framing.txt",
    mimeType: "text/plain",
    buffer: readFileSync(syllabusPath),
  });
  await page.getByRole("button", { name: "Analyze & build" }).click();

  // If the parser flags any blocking warning it lands on #syllabus/<id> for confirmation;
  // otherwise genesis runs and opens #roadmap directly.
  await expect(page).toHaveURL(/#(roadmap|syllabus\/)/, { timeout: 30_000 });
  if (page.url().includes("#syllabus/")) {
    await page.getByRole("button", { name: "Confirm syllabus" }).click();
    await page.getByRole("button", { name: /Build roadmap/ }).click();
  }

  // 3. Verify the roadmap view renders graph and weeks from the real backend.
  await expect(page).toHaveURL(/#roadmap/, { timeout: 20_000 });
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/CSC10014|Problem Framing/i);
  await expect(page.locator("#rmGraph [role=button]").first()).toBeVisible();
  await page.getByRole("tab", { name: "Weeks" }).click();
  await expect(page.locator("details.week").first()).toBeVisible();

  // 4. Open Mina chat and verify a real backend /ai/chat round-trip.
  await openMinaChat(page);
  const input = page.getByRole("textbox", { name: "Message Mina" });
  await expect(input).toBeEditable();
  await input.fill("How is my study week looking?");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const log = page.getByRole("log", { name: "Conversation with Mina" });
  await expect(log).toContainText("How is my study week looking?");
  const reply = log.locator(".bubble:not(.me):not(.typing)").first();
  await expect(reply).toBeVisible({ timeout: 15_000 });
  await expect(reply).toContainText(/0\/10|Problem Framing/i);

  // 5. Sign out and log back in to confirm persisted account + course in the backend DB.
  await page.getByRole("button", { name: "Minimise Mina" }).click();
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/#signin$/);

  const loginForm = page.getByRole("form", { name: "Sign in" });
  await loginForm.getByLabel("Email", { exact: true }).fill(email);
  await loginForm.getByLabel("Password", { exact: true }).fill(password);
  await loginForm.getByRole("button", { name: "Sign in", exact: true }).click();

  await expect(page).toHaveURL(/#(courses|roadmap)/, { timeout: 15_000 });
  await expect(page.getByText(/CSC10014|Problem Framing/i).first()).toBeVisible();
  expect(errors).toEqual([]);
});
