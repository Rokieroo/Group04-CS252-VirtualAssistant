import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { k12MinorBirthYear } from "./helpers";

/** The FastAPI server the night-api projects start (playwright.config.ts). */
export const API = "http://127.0.0.1:8012/api/v1";

const syllabi = resolve(dirname(fileURLToPath(import.meta.url)), "../../eval/syllabus");
export const syllabusText = (name: string) => readFileSync(resolve(syllabi, name), "utf8");
export const FRAMING = "01_csc10014_problem_framing.txt";
export const DATABASES = "02_cs102_database_systems.txt";

export const textFile = (name: string, text: string) => ({ name, mimeType: "text/plain", buffer: Buffer.from(text) });

/** Register a fresh learner on the real backend and sign this browser in as them. */
export async function newLearner(page: Page, level: "university" | "k12" = "university") {
  // Genesis and Mina's walk are not under test here.
  await page.emulateMedia({ reducedMotion: "reduce" });
  const registered = await page.request.post(`${API}/auth/register`, {
    data: {
      email: `night-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`,
      password: "NightApiPass123",
      name: "Night Learner",
      birth_year: level === "k12" ? k12MinorBirthYear() : new Date().getFullYear() - 22,
      account_level: level,
      parental_consent: level === "k12",
    },
  });
  expect(registered.ok(), await registered.text()).toBe(true);
  const token = (await registered.json()).access_token as string;
  // Any page of the app's origin will do; the token must be stored before the app itself loads.
  await page.route("**/__signin", (route) => route.fulfill({ contentType: "text/html", body: "" }));
  await page.goto("/__signin");
  await page.evaluate((t) => localStorage.setItem("pathly.session", t), token);
  return {
    /** Read the backend directly, to check what a flow really saved; `data` posts instead, to set one up. */
    api: async <T>(path: string, data?: object): Promise<T> => {
      const res = await page.request.fetch(API + path, {
        method: data ? "POST" : "GET",
        data,
        headers: { Authorization: `Bearer ${token}` },
      });
      expect(res.ok(), `${path}: ${await res.text()}`).toBe(true);
      return res.json();
    },
  };
}

/** Attach a file on #upload as one course and start the import. */
export async function uploadSyllabus(page: Page, file: ReturnType<typeof textFile>) {
  await page.goto("/#upload");
  // Labels follow the account: Vietnamese for K-12.
  await page.getByRole("radio", { name: /^(One course|Một môn)$/ }).click();
  await page.getByTestId("entry-file").setInputFiles(file);
  await page.getByRole("button", { name: /^(Analyze & build|Phân tích & tạo lộ trình)$/ }).click();
}

/** Import a syllabus the parser accepts as is, and wait for its roadmap. */
export async function importCourse(page: Page, name = FRAMING) {
  await uploadSyllabus(page, textFile(name, syllabusText(name)));
  await expect(page).toHaveURL(/#roadmap/, { timeout: 30_000 });
  await expect(page.locator("#rmGraph [role=button]").first()).toBeVisible({ timeout: 15_000 });
}

/** No serious or critical axe violation on the page, in the dark and the light theme (#318). */
export async function expectNoAxeViolations(page: Page, exclude: string[] = []) {
  const setTheme = (theme: string | null) =>
    page.evaluate((t) => {
      if (t === null) document.documentElement.removeAttribute("data-theme");
      else document.documentElement.setAttribute("data-theme", t);
    }, theme);
  const before = await page.evaluate(() => document.documentElement.getAttribute("data-theme"));
  try {
    for (const theme of ["dark", "light"]) {
      await setTheme(theme);
      const axe = new AxeBuilder({ page });
      exclude.forEach((selector) => axe.exclude(selector));
      const serious = (await axe.analyze()).violations.filter((v) => v.impact === "serious" || v.impact === "critical");
      expect(serious.map((v) => `${theme} ${v.id}: ${v.nodes.map((n) => n.target).join(", ")}`)).toEqual([]);
    }
  } finally {
    await setTheme(before);
  }
}

export async function expectNoSideScroll(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
}

export async function openMinaChat(page: Page) {
  await expect(page.locator('button.mina-launcher[data-ready="true"]')).toBeVisible({ timeout: 15_000 });
  // By keyboard: while she stands over a control, Mina lets mouse clicks through to it.
  const launcher = page.locator("button.mina-launcher");
  const openChat = page.getByRole("button", { name: "Open chat", exact: true });
  await expect(async () => {
    await launcher.press("ArrowDown", { timeout: 1_000 });
    await expect(openChat).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 20_000 });
  await openChat.click();
  await expect(page.locator("#mina-panel")).toBeVisible();
}
