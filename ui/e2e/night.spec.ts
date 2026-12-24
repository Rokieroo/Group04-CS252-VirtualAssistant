import { test, expect, type Page } from "@playwright/test";

// The Night UI (the default) in preview mode: recorded sample data, no backend.

function trackErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  return errors;
}

const SCREENS = [
  ["courses", /Good (morning|afternoon|evening)/],
  ["roadmap", /Problem Framing/],
  ["program", /Your roadmap/],
  ["schedule", /Schedule/],
  ["insights", /Insights/],
  ["library", /Library/],
  ["settings", /Settings/],
  ["catalog", /Catalog review/],
  ["costs", /Costs/],
] as const;

test("every main screen renders without errors", async ({ page }) => {
  const errors = trackErrors(page);
  for (const [route, heading] of SCREENS) {
    await page.goto(`/?staff=1#${route}`);
    await expect(page.getByRole("heading", { level: 1 })).toContainText(heading);
  }
  await page.goto("/?staff=1#graph");
  await expect(page.locator("#view svg").first()).toBeVisible();
  expect(errors).toEqual([]);
});

test("a fresh preview starts on the blank upload page", async ({ page }) => {
  await page.goto("/?fresh=1");
  await expect(page).toHaveURL(/#start$/);
});

test("marking a stage studied shows on the roadmap graph", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/#roadmap");
  await page.getByRole("tab", { name: "Graph" }).or(page.getByRole("button", { name: "Graph", exact: true })).first().click();
  const node = page.locator("#rmGraph [role=button]").first();
  const before = await node.getAttribute("aria-label");
  // A node opens its preview; Open stage moves on to the stage page.
  await node.click();
  await page.getByRole("dialog", { name: /Stage preview/ }).getByRole("link", { name: /Open stage/ }).click();
  await expect(page).toHaveURL(/#stage\//);
  // Mark as studied stays locked until the stage check passes: Test me, answer the four kinds.
  await expect(page.getByRole("button", { name: "Mark as studied" })).toBeDisabled();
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

test("schedule shows the free time the learner set, and offers to set it when there is none", async ({ page }) => {
  await page.goto("/#schedule");
  // No windows yet: the Settings budget must not be shown as if it were bookable time (#581).
  await expect(page.getByText(/h\/week/)).toHaveCount(0);
  await page.getByRole("button", { name: "Set free time", exact: true }).first().click();
  const dialog = page.getByRole("dialog", { name: "Free time" });
  await dialog.getByRole("button", { name: "Add range for Monday" }).click();
  await dialog.getByLabel("Monday range 1 start").fill("19:00");
  await dialog.getByLabel("Monday range 1 end").fill("21:00");
  await dialog.getByRole("button", { name: "Copy to weekdays" }).click();
  await dialog.getByRole("button", { name: "Save", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await page.getByRole("button", { name: "Next week" }).click();
  await expect(page.getByRole("button", { name: "Free time: 10 h/week" })).toBeVisible();
});

test("the rail has only the four tabs and Settings", async ({ page }) => {
  await page.goto("/#courses");
  const rail = page.getByRole("complementary", { name: "Primary" });
  await expect(rail.locator("nav a")).toHaveText([/Roadmap/, /Library/, /Schedule/, /Insights/]);
  await expect(rail.getByRole("link", { name: /Settings/ })).toBeVisible();
});

test("light theme switches cleanly, persists on reload, and renders main screens without errors", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/#courses");
  await page.getByRole("button", { name: "Switch to light theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect.poll(() => page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe("rgb(246, 245, 251)");

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  for (const [route, heading] of [
    ["roadmap", /Problem Framing/],
    ["library", /Library/],
    ["schedule", /Schedule/],
    ["settings", /Settings/],
  ] as const) {
    await page.goto(`/#${route}`);
    await expect(page.getByRole("heading", { level: 1 })).toContainText(heading);
  }
  await page.getByRole("group", { name: "Theme" }).getByRole("button", { name: /Night/ }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect(errors).toEqual([]);
});

test("self-study gate: goal → level → cited entry test → your roadmap", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/?fresh=1");
  await expect(page).toHaveURL(/#start$/);
  await page.getByRole("button", { name: /Start from a goal/ }).click();
  await page.getByLabel("Your goal").fill("Strong CS fundamentals for backend work");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("radio", { name: /Some experience/ }).click();
  await page.getByRole("button", { name: "Start the test" }).click();
  await expect(page.getByText(/Source: .+ · p\.\d+/)).toBeVisible();
  await page.locator(".en-choice").nth(1).click();
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Not sure" }).click();
  await page.getByRole("button", { name: "Review my answers" }).click();
  await page.getByRole("button", { name: "See my roadmap" }).click();
  await page.getByRole("button", { name: "Skip animation" }).click();
  await expect(page).toHaveURL(/#program$/, { timeout: 15000 });
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Your roadmap");
  expect(errors).toEqual([]);
});

test("programme roadmap: tiers, real progress, and an action on every card", async ({ page }) => {
  await page.goto("/#program");
  await expect(page.getByRole("heading", { name: /Tier 1 · Foundation/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Tier 2 · Core/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Tier 3 · Advanced/ })).toBeVisible();
  const cards = page.locator("article[data-course]");
  await expect(cards).toHaveCount(4);
  for (const card of await cards.all()) await expect(card.locator("button:not([disabled])").first()).toBeVisible();
  const locked = page.locator('article[data-course="crs_cs205"]');
  await expect(locked).toContainText(/Locked · take CS163 first/);
  await page.locator('article[data-course="crs_cs163"]').getByRole("button", { name: /^Open roadmap/ }).click();
  await expect(page).toHaveURL(/#roadmap$/);
});

// ---- the living graph (#416, #417, #420) ----

const backdropNodes = (page: Page) => page.locator("#backdrop .gx");

test("a syllabus upload builds the course graph node by node, then opens its roadmap (#417)", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/?fresh=1");
  await expect(page).toHaveURL(/#start$/);
  await expect(backdropNodes(page)).toHaveCount(0); // no documents: an empty background
  await page.getByRole("radio", { name: "One course" }).click();
  await page.getByTestId("entry-file").setInputFiles({ name: "CS163_syllabus.txt", mimeType: "text/plain", buffer: Buffer.from("CS163 syllabus\nWeek 1 Arrays\n") });
  await page.getByRole("button", { name: "Analyze & build" }).click();
  const overlay = page.locator(".genesis");
  await expect(overlay).toBeVisible();
  await expect(overlay.getByRole("button", { name: "Skip animation" })).toBeVisible();
  // The graph grows while the overlay narrates: the hub first, then the concepts.
  await expect(page.locator("#backdrop .gx.hub")).toHaveCount(1);
  await expect.poll(() => backdropNodes(page).count()).toBeGreaterThan(3);
  await expect(page).toHaveURL(/#roadmap$/, { timeout: 20000 });
  await expect(overlay).toHaveCount(0);
  // The roadmap's background is the graph the build left behind: hub + 10 week stages.
  await expect(backdropNodes(page)).toHaveCount(11);
  expect(errors).toEqual([]);
});

test("a curriculum upload builds the programme graph, then opens the programme roadmap (#417)", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/?fresh=1");
  await page.getByRole("radio", { name: "Whole curriculum" }).click();
  await page.getByTestId("entry-file").setInputFiles({ name: "curriculum.txt", mimeType: "text/plain", buffer: Buffer.from("BSc Computer Science\nCS161\nCS162\n") });
  await page.getByRole("button", { name: "Analyze & build" }).click();
  await expect(page.locator(".genesis")).toBeVisible();
  await expect(page.locator("#backdrop .gx.hub")).toHaveCount(1);
  await expect.poll(() => page.locator("#backdrop .gx.course").count()).toBeGreaterThan(1);
  // Esc skips the rest of the build and still leaves the whole programme behind.
  await page.keyboard.press("Escape");
  await expect(page).toHaveURL(/#program$/, { timeout: 10000 });
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/Your roadmap/);
  await expect.poll(() => page.locator("#backdrop .gx.course").count()).toBeGreaterThan(3);
  expect(errors).toEqual([]);
});

test("leaving the page during a build cancels it cleanly (#417)", async ({ page }) => {
  await page.goto("/?fresh=1");
  await page.getByRole("radio", { name: "One course" }).click();
  await page.getByTestId("entry-file").setInputFiles({ name: "CS163_syllabus.txt", mimeType: "text/plain", buffer: Buffer.from("CS163 syllabus\n") });
  await page.getByRole("button", { name: "Analyze & build" }).click();
  await expect(page.locator(".genesis")).toBeVisible();
  await page.evaluate(() => (location.hash = "#settings"));
  await expect(page.locator(".genesis")).toHaveCount(0, { timeout: 3000 });
  await page.waitForTimeout(4000);
  await expect(page).toHaveURL(/#settings$/); // the finished build does not pull the learner back
});

test("explore mode: drag a node, open a stage from its card, and return to the page as it was (#420)", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/#library");
  const search = page.getByLabel("Search resources");
  await search.fill("graph");
  await expect(backdropNodes(page)).toHaveCount(11);
  // On: the topbar button (or G); the page fades back and is out of reach.
  await page.getByRole("button", { name: /Knowledge map/ }).click();
  await expect(page.locator("body")).toHaveClass(/exploring/);
  await expect(page.getByText("Drag to arrange · click a node to open it")).toBeVisible();
  await page.waitForTimeout(600);
  // Drag a node: it follows the pointer and stays pinned where it was dropped.
  const dot = page.locator("#backdrop .gx.concept .dot").nth(2);
  const a = (await dot.boundingBox())!;
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
  await page.mouse.down();
  await page.mouse.move(a.x + 140, a.y + 80, { steps: 12 });
  await page.mouse.up();
  await page.waitForTimeout(500);
  const b = (await dot.boundingBox())!;
  expect(Math.hypot(b.x - a.x, b.y - a.y)).toBeGreaterThan(60);
  // Esc leaves; the page is back as it was.
  await page.keyboard.press("Escape");
  await expect(page.locator("body")).not.toHaveClass(/exploring/);
  await expect(search).toHaveValue("graph");
  // G turns it on again; the keyboard reaches the nodes; Enter opens the card, Open stage leaves.
  await page.keyboard.press("g");
  await expect(page.locator("body")).toHaveClass(/exploring/);
  const node = page.getByRole("group", { name: "Graph nodes" }).getByRole("button", { name: /^Orientation, Problem Framing/ });
  await node.focus();
  await page.keyboard.press("Enter");
  const card = page.getByRole("dialog", { name: /Orientation, Problem Framing/ });
  await expect(card).toBeVisible();
  await expect(card.getByRole("button", { name: "View in full graph" })).toBeVisible();
  await card.getByRole("button", { name: "Open stage" }).click();
  await expect(page).toHaveURL(/#stage\//);
  await expect(page.locator("body")).not.toHaveClass(/exploring/);
  expect(errors).toEqual([]);
});

test.describe("explore mode on a narrow phone screen", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("explore mode on a phone: Tab shows the node's focus ring on screen and Enter opens its card on screen", async ({ page }) => {
    const errors = trackErrors(page);
    const inView = async (el: import("@playwright/test").Locator) => {
      const b = await el.boundingBox();
      return Boolean(b && b.width > 0 && b.x >= 0 && b.y >= 0 && b.x + b.width <= 390 && b.y + b.height <= 844);
    };
    await page.goto("/#roadmap");
    await expect(page.getByRole("heading", { level: 1 })).toContainText(/Problem Framing/);
    await expect(backdropNodes(page).first()).toBeAttached();
    await page.keyboard.press("g");
    await expect(page.locator("body")).toHaveClass(/exploring/);
    const done = page.getByRole("button", { name: "Done" });
    await expect(done).toBeFocused();
    // Tab from Done walks every node. The whole graph is fitted to the viewport, so each
    // node's focus ring shows on screen, not just the ones near the middle.
    const keys = await page.locator(".gx-key").count();
    expect(keys).toBeGreaterThan(3);
    const key = page.locator(".gx-key:focus");
    for (let i = 0; i < keys; i++) {
      await page.keyboard.press("Tab");
      await expect(key).toHaveCount(1);
      await expect(key).toHaveCSS("opacity", "1");
      await expect.poll(() => inView(key), { message: `node ${i + 1} of ${keys} is on screen` }).toBe(true);
    }
    await expect(key).toHaveAttribute("aria-label", /concept|stage|Week/i);
    await page.keyboard.press("Enter");
    const card = page.locator(".gx-card");
    await expect(card).toBeVisible();
    await expect.poll(() => inView(card)).toBe(true);
    expect(errors).toEqual([]);
  });
});

for (const vp of [
  { width: 1366, height: 768 },
  { width: 1920, height: 1080 },
]) {
  test(`desktop screens fit cleanly at ${vp.width}x${vp.height} without horizontal overflow (#342)`, async ({ page }) => {
    const errors = trackErrors(page);
    await page.setViewportSize(vp);
    for (const [route, heading] of SCREENS) {
      await page.goto(`/?staff=1#${route}`);
      await expect(page.getByRole("heading", { level: 1 })).toContainText(heading);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
      expect(overflow, `route #${route} at ${vp.width}x${vp.height}`).toBe(false);
    }
    expect(errors).toEqual([]);
  });
}

// ---- Mina never takes a click meant for a control (#683) ----

/**
 * The controls whose centre Mina takes the click from and, while she stands still, whether she
 * covers a control although a clear spot exists at her height.
 */
const minaInTheWay = (page: Page) =>
  page.evaluate(() => {
    const mina = document.querySelector(".mina-path")!;
    const her = mina.querySelector(".mina-launcher")!.getBoundingClientRect();
    const view = document.getElementById("view")!.getBoundingClientRect();
    const controls = [...document.querySelectorAll<HTMLElement>("#app :is(button, a[href], input, select, textarea, summary, [role=button])")]
      .filter((el) => !mina.contains(el) && el.checkVisibility({ visibilityProperty: true, opacityProperty: true }) && getComputedStyle(el).pointerEvents !== "none")
      .map((el) => ({ el, box: el.getBoundingClientRect() }));
    const taken = controls
      .filter(({ box }) => mina.contains(document.elementFromPoint((box.left + box.right) / 2, (box.top + box.bottom) / 2)))
      .map(({ el }) => el.getAttribute("aria-label") || el.textContent);
    const beside = controls.map((c) => c.box).filter((b) => b.width > 1 && b.top < Math.min(her.bottom, view.bottom) && b.bottom > Math.max(her.top, view.top));
    const clear = (left: number) => beside.every((b) => b.right <= left || b.left >= left + her.width);
    let clearSpot = false;
    for (let x = view.left; x + her.width <= view.right; x += 4) clearSpot ||= clear(x);
    return { taken, coversWithRoomBeside: clearSpot && !clear(her.left) };
  });

/** Scroll the page to a fraction of its height and give it two frames, as fast as a real click can follow. */
const scrollView = (page: Page, part: number) =>
  page.evaluate(async (f) => {
    const view = document.getElementById("view")!;
    view.scrollTop = (view.scrollHeight - view.clientHeight) * f;
    await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
  }, part);

for (const [device, viewport] of [["desktop", { width: 1440, height: 900 }], ["phone", { width: 390, height: 844 }]] as const)
  for (const screen of ["settings", "courses", "program", "schedule", "insights"])
    test(`Mina leaves every control on #${screen} clickable on a ${device}`, async ({ page }) => {
      test.slow(); // four page loads
      await page.setViewportSize(viewport);
      const open = async (pose: "walking" | "seated", x: number) => {
        await page.goto("/__empty");
        await page.evaluate((spot) => localStorage.setItem("pathly.mina.launcher", JSON.stringify(spot)), { pose, x });
        await page.goto(`/#${screen}`);
        await expect(page.locator('.mina-launcher[data-ready="true"]')).toBeVisible();
      };
      // Standing still, wherever she was left: also right after the page opens, before any scroll.
      for (const [motion, x] of [["reduce", 5], ["reduce", 50], ["no-preference", 90]] as const) {
        await page.emulateMedia({ reducedMotion: motion });
        await open("seated", x);
        await expect.poll(() => minaInTheWay(page)).toEqual({ taken: [], coversWithRoomBeside: false });
        for (const part of [0.3, 0.6, 1]) {
          await scrollView(page, part);
          expect(await minaInTheWay(page), `seated at ${x}, scrolled ${part}`).toEqual({ taken: [], coversWithRoomBeside: false });
        }
      }
      // Walking, she only yields the control under her, also right after the page moved.
      await open("walking", 50);
      for (let step = 0; step <= 20; step++) {
        await scrollView(page, step / 20);
        expect((await minaInTheWay(page)).taken, `walking, scrolled ${step / 20}`).toEqual([]);
      }
      // She can still be reached herself.
      await page.locator(".mina-launcher").press("ArrowDown");
      await expect(page.getByRole("button", { name: "Open chat", exact: true })).toBeVisible();
    });

test("overview tabs and Knowledge map retain the same programme and pins (#689)", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/?fresh=1");
  await page.getByRole("radio", { name: "Whole curriculum" }).click();
  await page.getByTestId("entry-file").setInputFiles({
    name: "curriculum.txt", mimeType: "text/plain", buffer: Buffer.from("BSc Computer Science\nCS161\nCS162\n"),
  });
  await page.getByRole("button", { name: "Analyze & build" }).click();
  await expect(page.locator(".genesis")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page).toHaveURL(/#program$/);
  const nodes = backdropNodes(page);
  await expect(nodes).toHaveCount(19);
  const original = await nodes.elementHandles();
  const toggle = page.getByRole("button", { name: /Knowledge map/ });
  await toggle.click();
  const dot = page.locator('#backdrop [data-id="c:crs_cs161"] .dot');
  await expect(dot).toBeVisible();
  const box = (await dot.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(280, 220, { steps: 10 });
  await page.mouse.up();
  await page.keyboard.press("Escape");

  for (const tab of ["courses", "library", "schedule", "insights", "settings", "program"]) {
    await page.evaluate((id) => { location.hash = id; }, tab);
    await expect(page.locator("body")).toHaveAttribute("data-screen", tab);
    await expect(nodes).toHaveCount(19);
    await toggle.click();
    await expect(page.locator(".gx-key")).toHaveCount(19);
    expect(await page.evaluate((els) => els.every((el) => el.isConnected), original)).toBe(true);
    const pinned = page.locator('.gx-key[data-id="c:crs_cs161"]');
    await pinned.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: "Unpin" })).toBeVisible();
    await page.keyboard.press("Escape");
    await page.keyboard.press("Escape");
  }
  await page.evaluate(() => { location.hash = "library"; });
  await expect(page.locator("body")).toHaveAttribute("data-screen", "library");
  await toggle.click();
  await page.locator('.gx-key[data-id="c:crs_cs162"]').focus();
  await page.keyboard.press("Enter");
  await page.getByRole("dialog").getByRole("button", { name: "Open roadmap" }).click();
  await expect(page).toHaveURL(/#roadmap$/);
  await expect(page.locator('#backdrop .hub[data-id="hub:crs_cs162"]')).toHaveCount(1);
  await toggle.click();
  await expect(page.locator(".gx-key[data-id='hub:crs_cs162']")).toHaveCount(1);
  await expect(page.locator("#backdrop .gx.course")).toHaveCount(0);
  expect(errors).toEqual([]);
});
