import { expect, test } from "@playwright/test";
import fixture from "../src/demo-data/pathly-v1-mock.json" with { type: "json" };
import { navigate } from "./helpers";

// Intercepted API contract. No live account or provider required.
test("Mina follows course selection and preserves the draft across tabs", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const workspace = fixture.course_workspaces.crs_cs163;
  const first = workspace.stages[0];
  const id = workspace.course_info.id;
  const turns: Record<string, unknown>[] = [];
  await page.addInitScript(() => sessionStorage.setItem("pathly.session", "mina-fixture"));
  await page.route("**/api/v1/**", route => {
    const request = route.request();
    const path = new URL(request.url()).pathname.slice(7);
    const send = (json: unknown) => route.fulfill({ json });
    if (path.endsWith("/syllabus")) return route.fulfill({ status: 404, json: { detail: "No saved syllabus" } });
    if (path === "/reports/weekly") return send({ start_date: "2026-12-01", end_date: "2026-12-07", total_tasks: 2, completed_tasks: 1, completed_minutes: 25, planned_minutes: 45, missed_sessions: 0, review_count: 0 });
    // Under-18 birth_year must still hide Girlfriend mode even with stale adult access.
    if (path === "/me") return send({
      id: "student", account_level: "university", birth_year: new Date().getFullYear() - 16,
      companion_mode: "buddy", personality: "warm", girlfriend_access: "available",
    });
    if (path === "/ai/status") return send({ mode: "buddy", triggers: [], girlfriend_access: "available" });
    if (path === "/ai/chat") {
      turns.push(request.postDataJSON());
      return send({ reply: "Study reply " + turns.length, provider: "offline" });
    }
    if (path === "/courses") return send([workspace.course_info, { id: "other", title: "Networks" }]);
    if (path.endsWith("/workspace")) return send(workspace);
    if (path.endsWith("/insights")) return send({ course_id: path.split("/")[2], last_test_score_pct: 50 });
    if (path === "/today") return send({ items: [{ title: "Graphs", minutes: 15 }], deferred: [] });
    if (path === "/library") return send({ items: [] });
    return send([]);
  });
  await page.goto("/?course=" + id + "&course_detail=" + id + "#roadmap");
  await expect(page.locator(".mina-notice")).toBeVisible();
  const launcher = page.getByRole("button", { name: "Mina’s options" });
  await expect(launcher).toHaveAttribute("data-ready", "true");
  const left = () => launcher.evaluate(el => el.getBoundingClientRect().left);
  const start = await left();
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect.poll(async () => Math.abs(await left() - start)).toBeGreaterThan(5);
  await launcher.press("Enter");
  await expect(page.getByRole("button", { name: "Stop walking" })).toBeVisible();
  await page.getByRole("button", { name: "Stop walking" }).click();
  await expect(page.locator(".mina-path")).toHaveAttribute("data-pose", "seated");
  await launcher.click();
  await page.getByRole("button", { name: "Resume walking" }).click();
  const resumed = await left();
  await expect.poll(async () => Math.abs(await left() - resumed)).toBeGreaterThan(5);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.getByText("Week " + first.week, { exact: true }).click();
  await page.getByRole("button", { name: "Ask Mina", exact: true }).first().click();
  const panel = page.locator("#mina-panel");
  const input = panel.getByLabel("Message", { exact: true });
  const checkLayout = async () => {
    await expect(page.getByText(/Cannot read properties of undefined/)).toHaveCount(0);
    // The main column reflows a frame after the panel opens, so poll the settled layout.
    await expect.poll(async () => {
      const main = await page.locator("main").boundingBox();
      const box = await panel.boundingBox();
      // The floating chat is capped at 440px and the main column makes room beside it.
      return Boolean(main && box && box.width <= 440 && main.x + main.width <= box.x);
    }).toBe(true);
  };
  await checkLayout();
  const options = panel.getByRole("button", { name: "Chat options" });
  await options.click();
  await expect(panel.getByRole("menuitemradio", { name: /Girlfriend/ })).toHaveCount(0);
  await options.click();
  async function send(text: string) {
    const number = turns.length + 1;
    await input.fill(text);
    await input.press("Enter");
    await expect(panel.getByText("Study reply " + number, { exact: true })).toBeVisible();
    await expect(input).toBeEditable();
  }
  await input.fill("Checkpoint draft");
  await panel.getByLabel("Minimize Mina").click();
  await page.getByRole("button", { name: "Mina’s options" }).click();
  await page.getByRole("button", { name: "Open chat", exact: true }).click();
  await expect(input).toHaveValue("Checkpoint draft");
  await send("Review this checkpoint");
  expect(turns[0]).toMatchObject({ course_id: id, context_snapshot: { active_node_title: first.title } });
  await input.fill("Keep this draft");
  await panel.getByLabel("Minimize Mina").click();
  await navigate(page, "Library");
  await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
  await page.getByRole("button", { name: "Mina’s options" }).click();
  await page.getByRole("button", { name: "Open chat", exact: true }).click();
  await expect(input).toHaveValue("Keep this draft");
  await checkLayout();
  const courses = page.getByRole("region", { name: "Course resources" }).getByRole("combobox", { name: "Course", exact: true });
  await courses.selectOption("other");
  await send("Review networks");
  expect(turns[1].course_id).toBe("other");
  expect(turns[1]).not.toHaveProperty("context_snapshot");
  await navigate(page, "Schedule");
  await checkLayout();
  await expect(panel.getByText(/today's study session for Graphs/)).toBeVisible();
  await send("Plan today");
  expect(turns[2]).not.toHaveProperty("course_id");
  expect(turns[2]).not.toHaveProperty("context_snapshot");
});
