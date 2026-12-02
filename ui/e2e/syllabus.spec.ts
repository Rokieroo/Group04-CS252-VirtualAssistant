import { GRADIENTS } from "../src/features/appearance/gradients";
import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { navigate } from "./helpers";
const parsed = {
  course: {
    code: { value: "CSC10014", source_page: 1 },
    title: { value: "Introduction to Virtual Assistants", source_page: 1 },
  },
  outcomes: [
    {
      code: "CLO1",
      text: "Frame the problem",
      bloom_level: "apply",
      source_page: 1,
    },
  ],
  weeks: [
    {
      week: 1,
      topics: ["Problem framing"],
      readings: ["Chapter 1"],
      source_page: 1,
    },
    { week: 2, topics: ["Retrieval"], source_page: 2 },
  ],
  assessments: [
    {
      title: "Final",
      weight: 90,
      due: "week 2",
      kind: "final",
      source_page: 2,
    },
  ],
  textbooks: [
    {
      title: "Course notes",
      authors: "Lecturer",
      required: true,
      source_page: 2,
    },
  ],
};
const pageText = {
  1: "CLO1: Frame the problem. Week 1: Problem framing",
  2: "Week 2: Retrieval. Final: 90%. Course notes by Lecturer",
};
async function backend(
  page: Page,
  options: { status?: number; code?: string; delay?: Promise<void> } = {},
) {
  const requests: { path: string; method: string; body: any }[] = [];
  let fail = options.status;
  await page.addInitScript(() =>
    sessionStorage.setItem("pathly.session", "test-token"),
  );
  await page.route("**/api/v1/**", async (route) => {
    const req = route.request(),
      path = new URL(req.url()).pathname;
    const body = req.headers()["content-type"]?.includes("application/json")
      ? req.postDataJSON()
      : req.postData();
    requests.push({ path, method: req.method(), body });
    if (path.endsWith("/me/learning-preferences"))
      return route.fulfill({
        json: { guide_enabled: false, weekly_reminder: false },
      });
    if (path.endsWith("/courses"))
      return route.fulfill({
        json: [
          {
            id: "owned-csc10014",
            title: "CS252 - Computational Thinking",
          },
        ],
      });
    if (path.endsWith("/sources"))
      return route.fulfill({
        json:
          req.method() === "POST"
            ? {
                file_name: "CSC10014.pdf",
                pages: 2,
                status: "processed",
                kind: "syllabus",
              }
            : Object.entries(pageText).map(([page, text]) => ({
                file_name: "CSC10014.pdf",
                page: Number(page),
                text,
                kind: "syllabus",
              })),
      });
    if (path.endsWith("syllabus:parse")) {
      if (options.delay) await options.delay;
      if (fail) {
        const status = fail;
        fail = undefined;
        return route.fulfill({
          status,
          json: { detail: options.code ?? "failure" },
        });
      }
      return route.fulfill({
        json: {
          parsed,
          pages: 2,
          source_pages: pageText,
          status: "draft",
          warnings: [
            {
              code: "weights_sum",
              message: "Total weight is 90%",
              blocking: true,
              path: "assessments",
            },
          ],
        },
      });
    }
    // The course has no roadmap yet, so generating builds one (#230 updates an existing one).
    if (path.endsWith("/roadmaps")) return route.fulfill({ json: [] });
    if (path.endsWith("/syllabus") && req.method() === "GET")
      return route.fulfill({
        status: 404,
        json: { detail: "Syllabus not found" },
      });
    if (path.endsWith("/syllabus"))
      return route.fulfill({
        status: 201,
        json: {
          id: "saved-syllabus",
          course_id: "owned-csc10014",
          raw_text: JSON.stringify(body.parsed),
          learning_outcomes: body.learning_outcomes,
          assessments: body.assessments,
        },
      });
    return route.fulfill({
      status: 500,
      json: { detail: "Unexpected request: " + path },
    });
  });
  return requests;
}
async function paste(page: Page) {
  await page.getByRole("button", { name: "Prefer text?" }).click();
  await page
    .getByRole("textbox", { name: "Syllabus text" })
    .fill("CSC10014 syllabus");
  await page.getByRole("button", { name: "Continue to review" }).click();
}
async function tabTo(page: Page, locator: ReturnType<Page["getByRole"]>) {
  for (let i = 0; i < 70; i++) {
    if (await locator.evaluate((el) => el === document.activeElement)) return;
    await page.keyboard.press("Tab");
  }
  throw new Error("Keyboard could not reach control");
}
test("PDF → four review tabs → citation → corrected confirmation payload", async ({
  page,
}) => {
  await page.addInitScript(() => {
    localStorage.setItem(
      "pathly.appearance.v1",
      JSON.stringify({
        accent: "visible-spectrum",
        theme: "dark",
      }),
    );
  });
  const requests = await backend(page);
  await page.goto("/");
  await page
    .getByRole("button", { name: "Add syllabus", exact: true })
    .click();
  await page.getByLabel("Syllabus file", { exact: true }).setInputFiles({
    name: "CSC10014.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.7"),
  });
  await page.getByRole("button", { name: "Continue to review" }).click();
  await expect(
    page.getByRole("heading", { name: "Review your syllabus", exact: true }),
  ).toBeFocused();
  await expect(
    page.getByRole("button", { name: "Confirm syllabus", exact: true }),
  ).toBeDisabled();
  const cite = page.getByRole("button", { name: "p. 1", exact: true }).last();
  await cite.click();
  await expect(page.getByRole("dialog")).toContainText("Frame the problem");
  await page.keyboard.press("Escape");
  await expect(cite).toBeFocused();
  await page.getByRole("tab", { name: "Learning outcomes", exact: true }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(
    page.getByRole("tab", { name: "Weeks & topics", exact: true }),
  ).toBeFocused();
  await page.keyboard.press("End");
  await expect(
    page.getByRole("tab", { name: "Textbooks", exact: true }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(
    page
      .getByRole("tab", { name: "Textbooks", exact: true })
      .locator(".astryx-tab-indicator"),
  ).toHaveCSS("background-image", /rgb\(0, 255, 118\)/);
  await page.getByLabel("Author", { exact: true }).fill("Updated lecturer");
  await page.getByRole("tab", { name: "Assessments", exact: true }).click();
  await page.getByLabel("Weight %", { exact: true }).fill("100");
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page
    .getByRole("button", { name: "Confirm syllabus", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Confirmed", exact: true }),
  ).toBeVisible();
  const saved = requests.find((r) => r.path.endsWith("/syllabus"))!;
  expect(saved.body.parsed.textbooks[0].authors).toBe("Updated lecturer");
  expect(saved.body.parsed.weeks[0].readings).toEqual(["Chapter 1"]);
  expect(saved.body.parsed.source_pages[2]).toContain("Final");
  expect(saved.body.assessments[0].weight).toBe(100);
  expect(
    requests.find((r) => r.method === "POST" && r.path.endsWith("/sources"))
      ?.body,
  ).toContain('name="kind"');
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});
test("an unconfirmed review survives a trip to another page (#290)", async ({ page }) => {
  await backend(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Add syllabus", exact: true }).click();
  await paste(page);
  const review = page.getByRole("heading", { name: "Review your syllabus", exact: true });
  await expect(review).toBeVisible();
  await page.getByRole("tab", { name: "Textbooks", exact: true }).click();
  await page.getByLabel("Author", { exact: true }).fill("Kept author");
  await navigate(page, "Roadmap");
  await navigate(page, "Courses");
  await expect(review).toBeVisible();
  // Reopening the course from the list starts a fresh journey; the draft must come back.
  await page.getByRole("button", { name: "Switch course", exact: true }).click();
  await page.getByRole("button", { name: "Open syllabus", exact: true }).click();
  await expect(review).toBeVisible();
  await page.getByRole("tab", { name: "Textbooks", exact: true }).click();
  await expect(page.getByLabel("Author", { exact: true })).toHaveValue("Kept author");
});
test("pasted text can be reviewed and confirmed using only keyboard", async ({
  page,
}) => {
  await backend(page);
  await page.goto("/");
  await page
    .getByRole("button", { name: "Add syllabus", exact: true })
    .click();
  await tabTo(page, page.getByRole("button", { name: "Prefer text?" }));
  await page.keyboard.press("Enter");
  await page.keyboard.press("Tab");
  await page.keyboard.type("CSC10014 syllabus");
  await tabTo(page, page.getByRole("button", { name: "Continue to review" }));
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { name: "Review your syllabus", exact: true }),
  ).toBeFocused();
  await tabTo(
    page,
    page.getByRole("tab", { name: "Learning outcomes", exact: true }),
  );
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await tabTo(
    page,
    page.getByRole("spinbutton", { name: "Weight %", exact: true }),
  );
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.type("100");
  await tabTo(
    page,
    page.getByRole("button", { name: "Confirm syllabus", exact: true }),
  );
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("button", { name: "Confirmed", exact: true }),
  ).toBeVisible();
});
test("onboarding upload and review steps have no axe violations in either theme", async ({
  page,
}) => {
  const violations = async (scope: string) =>
    (await new AxeBuilder({ page }).include(scope).analyze()).violations;
  await backend(page);
  await page.goto("/");
  await page
    .getByRole("button", { name: "Add syllabus", exact: true })
    .click();
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    expect(await violations(".core-upload")).toEqual([]);
  }
  await paste(page);
  await expect(
    page.getByRole("heading", { name: "Review your syllabus", exact: true }),
  ).toBeVisible();
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    expect(await violations(".core-review-form")).toEqual([]);
  }
});
for (const [status, message] of [
  [400, "The file is invalid or corrupted"],
  [413, "File exceeds 20 MB"],
  [415, "Only PDF, DOCX or TXT files are supported"],
  [422, "This does not look like a syllabus"],
] as const) {
  test(`HTTP ${status} shows English error and allows retry`, async ({
    page,
  }) => {
    await backend(page, {
      status,
      code: status === 422 ? "not_a_syllabus" : "failure",
    });
    await page.goto("/");
    await page
      .getByRole("button", { name: "Add syllabus", exact: true })
      .click();
    await paste(page);
    await expect(page.getByRole("alert")).toContainText(message);
    await expect(page.getByRole("alert")).toBeFocused();
    await page.getByRole("button", { name: "Continue to review" }).click();
    await expect(
      page.getByRole("heading", { name: "Review your syllabus", exact: true }),
    ).toBeVisible();
  });
}
test("processing is indeterminate and prevents duplicate submission", async ({
  page,
}) => {
  let release!: () => void;
  const delay = new Promise<void>((r) => (release = r));
  await backend(page, { delay });
  await page.goto("/");
  await page
    .getByRole("button", { name: "Add syllabus", exact: true })
    .click();
  await paste(page);
  await expect(page.getByRole("progressbar")).not.toHaveAttribute("value");
  await expect(
    page.getByRole("button", { name: "Continue to review" }),
  ).toBeDisabled();
  release();
  await expect(
    page.getByRole("heading", { name: "Review your syllabus", exact: true }),
  ).toBeVisible();
});

test("roadmap edits survive approval and schedule opens S7", async ({
  page,
}) => {
  await backend(page);
  const nodes = [
    {
      id: "a",
      title: "Problem framing",
      type: "topic",
      week: 1,
      est_minutes: 90,
      status: "available",
    },
    {
      id: "b",
      title: "Retrieval",
      type: "topic",
      week: 2,
      est_minutes: 90,
      status: "locked",
    },
  ];
  let edges: any[] = [];
  let generated = 0;
  let saved = 0;
  await page.route("**/api/v1/**/roadmap:generate", (route) => {
    generated++;
    return route.fulfill({ json: { id: "rm1", nodes, edges: [] } });
  });
  await page.route("**/api/v1/roadmaps/rm1/edges", (route) => {
    if (route.request().method() === "POST") {
      const edge = {
        ...route.request().postDataJSON(),
        origin: "user",
        confidence: 1,
      };
      edges.push(edge);
      saved++;
      return route.fulfill({ status: 201, json: edge });
    }
    return route.fulfill({ json: edges });
  });
  await page.route("**/api/v1/roadmaps/rm1:schedule", (route) => {
    expect(route.request().postDataJSON()).toEqual({
      weekly_minutes: 300,
      max_daily_minutes: 120,
    });
    return route.fulfill({
      json: {
        tasks: [{ id: "task-a", title: "Problem framing" }],
        sessions: [
          { id: "s1", task_id: "task-a", starts_at: "2030-01-07T09:00:00Z" },
        ],
        unscheduled: [],
        overloaded_weeks: [],
      },
    });
  });
  await page.goto("/");
  await page
    .getByRole("button", { name: "Add syllabus", exact: true })
    .click();
  await paste(page);
  await page.getByRole("tab", { name: "Assessments", exact: true }).click();
  await page.getByLabel("Weight %", { exact: true }).fill("100");
  await page
    .getByRole("button", { name: "Confirm syllabus", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Generate roadmap →", exact: true })
    .click();
  await page.getByRole("tab", { name: "Prerequisite graph" }).click();
  await page.getByLabel("Learn first", { exact: true }).selectOption("a");
  await page.getByLabel("Learn next", { exact: true }).selectOption("b");
  await page.getByRole("button", { name: "Add edge" }).click();
  await page.getByLabel("Learn first", { exact: true }).selectOption("b");
  await page.getByLabel("Learn next", { exact: true }).selectOption("a");
  await page.getByRole("button", { name: "Add edge" }).click();
  await expect(page.getByRole("alert")).toContainText("cycle");
  await page
    .getByRole("button", { name: "Approve roadmap", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "View roadmap →", exact: true }),
  ).toBeVisible();
  expect(generated).toBe(1);
  expect(edges).toHaveLength(1);
  await page
    .getByRole("button", { name: "View roadmap →", exact: true })
    .click();
  await page.getByRole("button", { name: "Add to schedule", exact: true }).click();
  await page.getByRole("button", { name: "Create schedule", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "New roadmap sessions" }),
  ).toBeVisible();
  await expect(page.locator(".core-sessions")).toContainText("Problem framing");
  expect(saved).toBe(1);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
});

test("gradient fills survive scoped styles while account circles stay neutral", async ({
  page,
}) => {
  await backend(page);
  await page.goto("/");
  await page
    .getByRole("button", { name: "Add syllabus", exact: true })
    .click();
  const settings = page.getByRole("button", {
    name: "Account settings",
    exact: true,
  });
  const avatars = page.locator(".avatar");
  const avatarBackgrounds = () =>
    avatars.evaluateAll((elements) =>
      elements.map((element) => getComputedStyle(element).background),
    );
  await settings.click();
  await page.getByText("Light", { exact: true }).click();
  await page.getByText("Violet", { exact: true }).click();
  const neutralLight = await avatarBackgrounds();
  await page.getByText("Visible Spectrum", { exact: true }).click();
  expect(await avatarBackgrounds()).toEqual(neutralLight);
  await page.getByRole("button", { name: "Close dialog" }).click();
  const action = page.locator(".core-drop .primary-action");
  const face = await action.evaluate(
    (element) => getComputedStyle(element).backgroundImage,
  );
  expect(face).toContain("rgb(0, 255, 118)");
  expect(face).toContain("rgb(255, 242, 0)");
  expect(
    await page
      .locator(".core-upload")
      .evaluate((element) => getComputedStyle(element).backgroundImage),
  ).toBe("none");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute(
    "data-accent",
    "visible-spectrum",
  );
  await settings.click();
  await page.getByText("Dark", { exact: true }).click();
  const neutralDark = await avatarBackgrounds();
  await page.getByText("Neon Aura", { exact: true }).click();
  expect(await avatarBackgrounds()).toEqual(neutralDark);
  await page.getByText("Ocean", { exact: true }).click();
  await expect(page.locator("html")).not.toHaveAttribute(
    "data-gradient",
    "true",
  );
  await page.getByRole("button", { name: "Close dialog" }).click();
  expect(
    await page
      .locator(".core-upload")
      .evaluate((element) => getComputedStyle(element).backgroundImage),
  ).toBe("none");
});

test("saved gradients retain every stop, color the brand and upload labels, and preserve avatars", async ({
  page,
}, testInfo) => {
  test.setTimeout(90_000);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await backend(page);
  await page.goto("/");
  await page
    .getByRole("button", { name: "Add syllabus", exact: true })
    .click();
  const settings = page.getByRole("button", {
    name: "Account settings",
    exact: true,
  });
  for (const mode of ["Light", "Dark", "Windy", "Flame"]) {
    await settings.click();
    await page.getByText(mode, { exact: true }).click();
    if (mode === "Windy") {
      const appBg = await page
        .locator(".study-companion")
        .evaluate((el) => getComputedStyle(el).backgroundImage);
      expect(appBg).toContain("rgb(134, 253, 232)");
      expect(appBg).toContain("rgb(172, 182, 229)");
    }
    if (mode === "Flame") {
      const appBg = await page
        .locator(".study-companion")
        .evaluate((el) => getComputedStyle(el).backgroundImage);
      expect(appBg).toContain("rgb(253, 207, 88)");
      expect(appBg).toContain("rgb(255, 0, 0)");
    }
    await page.getByText("Violet", { exact: true }).click();
    const neutral = await page
      .locator(".avatar")
      .evaluateAll((elements) =>
        elements.map((el) => getComputedStyle(el).background),
      );
    for (const gradient of GRADIENTS) {
      await page.getByText(gradient.label, { exact: true }).click();
      const icon = page.locator(".sidebar .brand > span");
      await expect(icon).toHaveCSS("background-image", /^linear-gradient/);
      await expect(icon).toHaveCSS("color", "rgb(16, 21, 30)");
      const treatments = await page
        .locator(
          ".core-setup-progress > strong, .core-upload > h2, .core-upload > .core-text-button",
        )
        .evaluateAll((labels) =>
          labels.map((label) => {
            const css = getComputedStyle(label);
            return { clip: css.backgroundClip, image: css.backgroundImage };
          }),
        );
      expect(treatments).toHaveLength(3);
      for (const { clip, image } of treatments) {
        expect(clip).toMatch(/^text/);
        expect(image).toMatch(/^linear-gradient/);
      }
      expect(
        await page
          .locator(".avatar")
          .evaluateAll((elements) =>
            elements.map((el) => getComputedStyle(el).background),
          ),
      ).toEqual(neutral);
      const face = await page
        .locator(".core-drop .primary-action")
        .evaluate((el) => getComputedStyle(el).backgroundImage);
      for (const hex of gradient.colors) {
        const rgb = [1, 3, 5].map((offset) =>
          parseInt(hex.slice(offset, offset + 2), 16),
        );
        expect(face).toContain(`rgb(${rgb.join(", ")})`);
      }
      expect(
        await page
          .locator(".core-upload")
          .evaluate((el) => getComputedStyle(el).backgroundImage),
      ).toBe("none");
    }
    await page.getByText("Visible Spectrum", { exact: true }).click();
    await page.getByRole("button", { name: "Close dialog" }).click();
    const paste = page.getByRole("button", { name: /Prefer text/ });
    await paste.click();
    const textarea = page.getByRole("textbox", { name: "Syllabus text" });
    await textarea.fill("Week 1: Introduction");
    await expect(textarea).toHaveCSS(
      "background-clip",
      "padding-box, border-box",
    );
    await expect(textarea).toHaveCSS("background-image", /rgb\(0, 255, 118\)/);
    await expect(textarea).toHaveCSS("outline-style", "solid");
    if (testInfo.project.name === "backend-ui") {
      await page.locator(".core-journey").screenshot({
        path: testInfo.outputPath(`gradient-${mode.toLowerCase()}.png`),
      });
      if (mode === "Dark") {
        await page.evaluate(() => window.scrollTo(0, 0));
        await page.screenshot({
          path: testInfo.outputPath("gradient-dark-workspace.png"),
          fullPage: true,
        });
      }
    }
    await paste.click();
    await expect(
      page.getByRole("textbox", { name: "Course name", exact: true }),
    ).toHaveAttribute("readonly", "");
    const fieldSize = await page
      .getByRole("textbox", { name: "Course name", exact: true })
      .evaluate((element) => ({
        input: element.getBoundingClientRect().height,
        control: element.parentElement!.getBoundingClientRect().height,
      }));
    expect(fieldSize.input).toBeGreaterThanOrEqual(44);
    expect(fieldSize.control).toBeGreaterThanOrEqual(fieldSize.input);
  }
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute(
    "data-accent",
    "visible-spectrum",
  );
  await expect(page.locator("html")).toHaveAttribute("data-theme", "flame");
  await page.emulateMedia({ forcedColors: "active" });
  const heading = page.getByRole("heading", { name: "Course details" });
  await expect(heading).not.toHaveCSS("color", "rgba(0, 0, 0, 0)");
  await expect(heading).toHaveCSS("background-image", "none");
  await page.getByRole("button", { name: /Prefer text/ }).click();
  const textarea = page.getByRole("textbox", { name: "Syllabus text" });
  await textarea.focus();
  await expect(textarea).toHaveCSS("outline-style", "solid");
  await page.emulateMedia({ forcedColors: "none" });
  await settings.click();
  await page.getByText("Violet", { exact: true }).click();
  await page.getByRole("button", { name: "Close dialog" }).click();
  await expect(heading).toHaveCSS("background-image", "none");
});

test("neon accents glow in all four themes and survive reload", async ({
  page,
}, testInfo) => {
  test.setTimeout(60_000);
  await backend(page);
  await page.goto("/");
  await page
    .getByRole("button", { name: "Add syllabus", exact: true })
    .click();
  const settings = page.getByRole("button", {
    name: "Account settings",
    exact: true,
  });
  const action = page.getByRole("button", {
    name: "Select a file",
    exact: true,
  });
  const app = page.locator(".study-companion");
  const avatarStyle = () =>
    page.locator(".avatar").evaluateAll((elements) =>
      elements.map((element) => {
        const style = getComputedStyle(element);
        return [style.background, style.boxShadow];
      }),
    );
  const background = () =>
    app.evaluate((element) => getComputedStyle(element).background);
  const actionStyle = () =>
    action.evaluate((element) => {
      const button = getComputedStyle(element);
      const face = getComputedStyle(element, "::after");
      return {
        fill: face.backgroundColor,
        image: button.backgroundImage,
        label: button.color,
        shadow: button.boxShadow,
        animation: getComputedStyle(element, "::before").animationName,
      };
    });
  const shades = [
    { name: "Neon Yellow", id: "neon-yellow", rgb: "rgb(245, 255, 0)" },
    { name: "Neon Cyan", id: "neon-cyan", rgb: "rgb(0, 245, 255)" },
  ];

  for (const mode of ["Light", "Dark", "Windy", "Flame"]) {
    await settings.click();
    await page.getByText(mode, { exact: true }).click();
    await page.getByText("Violet", { exact: true }).click();
    await expect(page.locator("html")).toHaveAttribute(
      "data-theme",
      mode.toLowerCase(),
    );
    const neutralAvatars = await avatarStyle();
    const themeBackground = await background();

    for (const shade of shades) {
      await page.getByText(shade.name, { exact: true }).click();
      await page.getByRole("button", { name: "Close dialog" }).click();
      expect(await avatarStyle()).toEqual(neutralAvatars);
      expect(await background()).toBe(themeBackground);
      await expect
        .poll(async () => (await actionStyle()).shadow)
        .toContain(shade.rgb);
      const style = await actionStyle();
      expect(style.fill).toBe(shade.rgb);
      expect(style.label).toBe("rgb(16, 21, 30)");
      expect(style.shadow).toContain(shade.rgb);
      expect(style.shadow).toContain("17px");
      expect(style.animation).toBe("none");

      if (testInfo.project.name === "backend-ui") {
        await page.screenshot({
          fullPage: true,
          path: testInfo.outputPath(`${mode.toLowerCase()}-${shade.id}.png`),
        });
      }
      await settings.click();
    }
    await page.getByRole("button", { name: "Close dialog" }).click();
  }

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute(
    "data-accent",
    "neon-cyan",
  );
  await expect(page.locator("html")).toHaveAttribute("data-theme", "flame");
  await expect(action).toBeVisible();
  await expect
    .poll(async () => (await actionStyle()).shadow)
    .toContain("rgb(0, 245, 255)");

  await settings.click();
  await page.getByText("Neon Aura", { exact: true }).click();
  await page.getByRole("button", { name: "Close dialog" }).click();
  await expect
    .poll(async () => (await actionStyle()).shadow)
    .toContain("rgb(0, 229, 255)");
  const aura = await actionStyle();
  expect(aura.image).toContain("rgb(0, 245, 160)");
  expect(aura.label).toBe("rgb(255, 255, 255)");
  expect(aura.shadow).toContain("rgb(0, 229, 255)");
});

for (const accent of [
  { name: "Glower Yellow", id: "glower-yellow", rim: "rgb(245, 255, 0)" },
  { name: "Glower Cyan", id: "glower-cyan", rim: "rgb(0, 245, 255)" },
]) {
  test(`${accent.name} has a white center and perimeter glow in all themes`, async ({
    page,
  }, testInfo) => {
    test.setTimeout(60_000);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await backend(page);
    await page.goto("/");
    await page
      .getByRole("button", { name: "Add syllabus", exact: true })
      .click();
    const account = page.getByRole("button", {
      name: "Account settings",
      exact: true,
    });
    const primary = page.getByRole("button", {
      name: "Select a file",
      exact: true,
    });
    const inactive = page.getByRole("button", {
      name: "Continue to review →",
      exact: true,
    });
    const step = page.locator(".core-setup-progress span.active");
    const avatar = page.locator(".topbar .avatar");
    const app = page.locator(".study-companion");

    const themeBackgrounds = {
      Light: "rgb(245, 246, 248)",
      Dark: "rgb(16, 21, 30)",
      Windy: "rgb(172, 182, 229)",
      Flame: "rgb(255, 0, 0)",
    };
    for (const [mode, backdrop] of Object.entries(themeBackgrounds)) {
      await account.click();
      await page.getByText(mode, { exact: true }).click();
      await page.getByText("Violet", { exact: true }).click();
      await expect(app).toHaveCSS("background-color", backdrop);
      const originalBackground = await app.evaluate(
        (el) => getComputedStyle(el).background,
      );
      const avatarBackground = await avatar.evaluate(
        (el) => getComputedStyle(el).background,
      );
      await page.getByText(accent.name, { exact: true }).click();
      await page.getByRole("button", { name: "Close dialog" }).click();
      await expect(page.locator("html")).toHaveAttribute(
        "data-theme",
        mode.toLowerCase(),
      );
      await expect(primary).toHaveCSS("background-color", "rgb(255, 255, 255)");
      await expect(primary).toHaveCSS("color", "rgb(16, 21, 30)");
      await expect(primary).toHaveCSS("box-shadow", /inset/);
      expect(
        await primary.evaluate((el) => getComputedStyle(el).boxShadow),
      ).toContain(accent.rim);
      expect(
        await primary.evaluate((el) => getComputedStyle(el, "::after").content),
      ).toBe("none");
      await expect(step).toHaveCSS("background-color", "rgb(255, 255, 255)");
      await expect(step).toHaveCSS("box-shadow", /inset/);
      await expect(inactive).toBeDisabled();
      expect(
        await inactive.evaluate((el) => getComputedStyle(el).boxShadow),
      ).not.toContain(accent.rim);
      expect(await app.evaluate((el) => getComputedStyle(el).background)).toBe(
        originalBackground,
      );
      expect(
        await avatar.evaluate((el) => getComputedStyle(el).background),
      ).toBe(avatarBackground);

      if (mode === "Windy" && testInfo.project.name === "backend-ui") {
        await page.locator(".core-setup-columns").screenshot({
          path: testInfo.outputPath(`${accent.id}-windy.png`),
        });
      }
    }

    await page.reload();
    await expect(page.locator("html")).toHaveAttribute(
      "data-accent",
      accent.id,
    );
    await expect(page.locator("html")).toHaveAttribute("data-theme", "flame");
    await expect(primary).toHaveCSS("background-color", "rgb(255, 255, 255)");
    await account.click();
    await page.getByText("Neon Yellow", { exact: true }).click();
    await page.getByRole("button", { name: "Close dialog" }).click();
    await expect(primary).toHaveCSS("background-color", "rgb(245, 255, 0)");
    await expect(primary).not.toHaveCSS("box-shadow", /inset/);
  });
}
