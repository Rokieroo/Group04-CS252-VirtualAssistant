import AxeBuilder from "@axe-core/playwright";
import { test, expect, type Page } from "@playwright/test";
const nodes = [
  {
    id: "a",
    title: "Z Foundations",
    type: "topic",
    kind: "topic",
    week: 1,
    est_minutes: 60,
    duration_minutes: 60,
    covers: [],
    roadmap_id: "rm",
  },
  {
    id: "b",
    title: "A Retrieval",
    type: "topic",
    kind: "topic",
    week: 2,
    est_minutes: 90,
    duration_minutes: 90,
    covers: [],
    roadmap_id: "rm",
  },
  {
    id: "c",
    title: "Other topic",
    type: "topic",
    kind: "topic",
    week: 3,
    est_minutes: 40,
    duration_minutes: 40,
    covers: [],
    roadmap_id: "rm",
  },
  {
    id: "exam",
    title: "Midterm",
    type: "milestone",
    kind: "milestone",
    week: 4,
    est_minutes: 30,
    duration_minutes: 30,
    covers: ["b"],
    roadmap_id: "rm",
  },
];
/** Fixture nodes may pin the graph status and sources state the mock reports. */
type CourseNode = (typeof nodes)[number] & {
  status?: string;
  sources_status?: string;
};
async function backend(page: Page, courseNodes: CourseNode[] = nodes) {
  page.on("pageerror", (e) => console.log("GRAPH PAGE ERROR", e.stack));
  let positions: { node_id: string; x: number; y: number; pinned: boolean }[] =
    [];
  const requested: string[] = [];
  let savedSyllabus = {
    id: "saved-syllabus",
    syllabus_id: "saved-syllabus",
    course_id: "c1",
    created_at: "2026-11-11T00:00:00Z",
    raw_text: JSON.stringify({
      file_name: "Review syllabus.txt",
      original_text: "Original syllabus source",
      course: { title: { value: "Graph course" } },
      source_pages: { 1: "Syllabus page one" },
      weeks: nodes.map((n) => ({
        week: n.week,
        topics: [n.title],
        source_page: 1,
      })),
      outcomes: [
        {
          code: "CLO1",
          text: "Understand the foundations",
          description: "Understand the foundations",
          source_page: 1,
        },
      ],
      assessments: [
        {
          name: "Midterm",
          title: "Midterm",
          weight: 100,
          due_week: 4,
          source_page: 1,
        },
      ],
      textbooks: [],
    }),
    learning_outcomes: [
      {
        id: "outcome",
        syllabus_id: "saved-syllabus",
        code: "CLO1",
        description: "Understand the foundations",
        bloom_level: "understand",
      },
    ],
    assessments: [
      {
        id: "exam",
        syllabus_id: "saved-syllabus",
        name: "Midterm",
        weight: 100,
        due_week: 4,
      },
    ],
  };
  const pages = [
    {
      id: "s1",
      file_name: "Lecture notes.txt",
      page: 1,
      text: "Private lecture page one",
      kind: "material",
    },
    {
      id: "s2",
      file_name: "Lecture notes.txt",
      page: 2,
      text: "Private lecture page two",
      kind: "material",
    },
    {
      id: "s3",
      file_name: "Extra notes.txt",
      page: 1,
      text: "Extra private notes",
      kind: "material",
    },
  ];

  const courseEdges =
    courseNodes === nodes
      ? [
          {
            parent_id: "a",
            child_id: "b",
            kind: "strict",
            origin: "user",
            confidence: 1,
          },
        ]
      : courseNodes.slice(1).map((n, i) => ({
          parent_id: courseNodes[i].id,
          child_id: n.id,
          kind: "strict",
          origin: "user",
          confidence: 1,
        }));
  await page.addInitScript(() =>
    sessionStorage.setItem("pathly.session", "test-token"),
  );
  await page.route("**/api/v1/**", async (route) => {
    const req = route.request(),
      url = new URL(req.url()),
      path = url.pathname;
    requested.push(path + url.search);
    if (path.endsWith("/graph/edges") && req.method() === "POST") {
      const edge = { ...req.postDataJSON(), origin: "user", confidence: 1 };
      courseEdges.push(edge);
      return route.fulfill({ status: 201, json: edge });
    }
    if (path.includes("/graph/edges/") && req.method() === "DELETE") {
      const [parent, child] = path.split("/graph/edges/")[1].split("/");
      const index = courseEdges.findIndex(
        (e) => e.parent_id === parent && e.child_id === child,
      );
      if (index >= 0) courseEdges.splice(index, 1);
      return route.fulfill({ status: 204 });
    }

    if (/\/courses\/c1\/syllabus(?:\/saved-syllabus)?$/.test(path)) {
      if (req.method() === "PUT") {
        const body = req.postDataJSON();
        savedSyllabus = {
          ...savedSyllabus,
          raw_text: JSON.stringify(body.parsed),
          learning_outcomes: body.learning_outcomes,
          assessments: body.assessments,
        };
      }
      return route.fulfill({ json: savedSyllabus });
    }
    if (path.endsWith("/materials"))
      return route.fulfill({
        json: {
          files: path.includes("/b/")
            ? [
                {
                  file_name: "Lecture notes.txt",
                  status: "attached",
                  pages: [
                    {
                      source_id: "s2",
                      page: 2,
                      confidence: 1,
                      method: "manual",
                    },
                  ],
                },
              ]
            : [],
        },
      });
    if (path.endsWith("/resources"))
      return route.fulfill({
        json: {
          status: "insufficient",
          gaps: [],
          resources: [
            {
              id: "r1",
              rank: 1,
              title: "One verified reading",
              url: "https://ocw.mit.edu/reading",
              domain: "ocw.mit.edu",
              format: "article",
              language: "en",
              duration_min: 10,
              is_free: true,
              score: 0.8,
              breakdown: {},
              reason: "Matches this topic",
              evidence_quote: "Relevant source excerpt",
              pinned: false,
            },
          ],
        },
      });
    if (path.endsWith("/courses"))
      return route.fulfill({
        json: [{ id: "c1", title: "CS252 - Computational Thinking" }],
      });
    if (path.endsWith("syllabus:parse"))
      return route.fulfill({
        json: {
          parsed: {
            course: {
              code: { value: "CSC10014", source_page: 1 },
              title: { value: "Graph course", source_page: 1 },
            },
            outcomes: [
              {
                code: "CLO1",
                text: "Understand the foundations",
                bloom_level: "understand",
                source_page: 1,
              },
            ],
            weeks: [
              { week: 1, topics: ["Z Foundations"], source_page: 1 },
              { week: 2, topics: ["A Retrieval"], source_page: 1 },
              { week: 3, topics: ["Other topic"], source_page: 1 },
            ],
            assessments: [
              {
                title: "Midterm",
                weight: 100,
                due: "week 3",
                kind: "midterm",
                source_page: 1,
              },
            ],
            textbooks: [],
          },
          pages: 1,
          source_pages: { 1: "Syllabus page one: Foundations and Retrieval" },
          status: "draft",
          warnings: [],
        },
      });
    if (path.endsWith("/roadmap:generate"))
      return route.fulfill({
        status: 201,
        json: {
          id: "rm",
          roadmap_id: "rm",
          course_id: "c1",
          user_id: "u1",
          title: "Graph course",
          created_at: "2026-11-11T00:00:00Z",
          nodes: courseNodes,
        },
      });
    if (path.includes("/concepts/") && path.endsWith("/sources")) {
      const personal = path.includes("/b/");
      return route.fulfill({
        json: {
          node_id: personal ? "b" : "a",
          status: "ready",
          user_material_count: personal ? 2 : 0,
          source_count: 2,
          sources: personal
            ? [
                {
                  kind: "user_material",
                  id: "private-1",
                  source_id: "s1",
                  title: "Lecture notes.txt",
                  url: null,
                  pages: [1, 2],
                  provider: "User upload",
                  format: "pdf",
                  reason: "Your course material",
                  verification_status: "user_material",
                  license: "private",
                },
                {
                  kind: "user_material",
                  id: "private-2",
                  source_id: "s3",
                  title: "Extra notes.txt",
                  url: null,
                  pages: [1],
                  provider: "User upload",
                  format: "pdf",
                  reason: "Your course material",
                  verification_status: "user_material",
                  license: "private",
                },
              ]
            : [
                {
                  kind: "catalog",
                  id: "catalog-1",
                  title: "Verified reading",
                  url: "https://ocw.mit.edu/reading",
                  pages: [],
                  provider: "MIT OCW",
                  institution: "Massachusetts Institute of Technology",
                  license: "CC-BY-4.0",
                  format: "article",
                  duration_min: 20,
                  score: 0.9,
                  reason: "Matches the foundations",
                  verification_status: "verified",
                },
              ],
        },
      });
    }
    if (path.endsWith("/sources")) return route.fulfill({ json: pages });
    if (path.endsWith("/roadmaps/rm"))
      return route.fulfill({
        json: {
          id: "rm",
          course_id: "c1",
          nodes: courseNodes,
          edges: courseEdges,
        },
      });
    if (path.endsWith("/roadmaps/rm/edges"))
      return route.fulfill({
        json: courseEdges,
      });
    if (path.endsWith("/graph/layout")) {
      if (req.method() === "PUT") positions = req.postDataJSON().positions;
      return route.fulfill({ json: { positions, saved: positions.length } });
    }
    if (path.endsWith("/graph")) {
      const graphNodes = courseNodes.map(({ covers, ...n }, i) => ({
        ...n,
        status: n.status ?? (i === 0 ? "completed" : "pending"),
        outcome_ids: [i < 2 ? "CLO1" : "CLO2"],
        source_pages: [1],
        source_count: i < 2 ? 2 : 0,
        user_material_count: i === 1 ? 2 : 0,
        sources_status: n.sources_status ?? (i < 2 ? "ready" : "insufficient"),
        layer: i + 1,
      }));
      return route.fulfill({
        json: {
          nodes: graphNodes,
          edges: [
            ...courseEdges.map((e) => ({
              ...e,
              parent: e.parent_id,
              child: e.child_id,
            })),
            ...(courseNodes === nodes
              ? [
                  {
                    parent: "b",
                    child: "exam",
                    kind: "covers",
                    origin: "milestone_covers",
                    confidence: 1,
                  },
                ]
              : []),
          ],
        },
      });
    }
    if (path.endsWith("/exercises"))
      return route.fulfill({ json: { exercises: [], count: 0 } });
    if (path.endsWith("/exercises:review"))
      return route.fulfill({ json: { node_id: "b", exercises: [] } });
    if (path.endsWith("/exercise-pointers"))
      return route.fulfill({ json: { node_id: "b", pointers: [] } });
    return route.fulfill({
      json: { status: "ready", sources: [], resources: [], gaps: [] },
    });
  });
  return {
    requested,
    get positions() {
      return positions;
    },
  };
}
test("CLO/source filters and URL selection restore after reload, with local graph", async ({
  page,
}) => {
  const api = await backend(page);
  await page.goto("/?kg_roadmap=rm#roadmap");
  await expect(page.getByRole("button", { name: /^Filters/ })).toBeVisible();
  await page.getByRole("button", { name: "List" }).click();
  await page.getByRole("button", { name: /^Filters/ }).click();
  await page.getByRole("combobox", { name: "CLO:" }).selectOption("CLO1");
  await page.getByLabel(/Verified sources/).check();
  await expect(
    page.getByRole("button", { name: "Select stage Z Foundations" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Select stage A Retrieval" }),
  ).toHaveCount(0);
  await page.reload();
  await expect(
    page.getByRole("status").filter({ hasText: "CLO1" }),
  ).toBeVisible();
  await page.getByRole("button", { name: /^Filters/ }).click();
  await expect(page.getByLabel(/Verified sources/)).toBeChecked();
  await expect(page.getByRole("combobox", { name: "CLO:" })).toHaveValue(
    "CLO1",
  );
  await expect(
    page.getByRole("button", { name: "Select stage Z Foundations" }),
  ).toBeVisible();
  expect(new URL(page.url()).hash).toBe("#roadmap");
  await page.getByLabel(/Verified sources/).uncheck();
  await page.getByLabel(/Local graph/).check();
  await page.getByRole("button", { name: "Select stage A Retrieval" }).click();
  await expect(page.getByRole("dialog")).toContainText("A Retrieval");
  // Views are derived from the one full-graph fetch, not a second request.
  expect(api.requested.some((p) => p.includes("/roadmap-nodes/b/graph"))).toBe(
    false,
  );
});
test("drag saves layout and survives reload without opening a panel mid-drag", async ({
  page,
}, info) => {
  test.skip(
    info.project.name.includes("mobile"),
    "Pointer and pinch are tested separately on the canvas harness.",
  );
  const api = await backend(page);
  await page.goto("/?kg_roadmap=rm#roadmap");
  const canvas = page.locator("canvas.graph-canvas");
  await expect(page.getByRole("button", { name: /^Filters/ })).toBeVisible();
  await canvas.scrollIntoViewIfNeeded();
  // The graph opens framed to fit; reset to 100% so positions map 1:1 to pixels.
  await page.getByRole("button", { name: "Reset view" }).click();
  let rect = (await canvas.boundingBox())!;
  await page.mouse.move(rect.x + 140, rect.y + 140);
  await page.mouse.down();
  await page.mouse.move(rect.x + 200, rect.y + 190, { steps: 5 });
  await page.mouse.up();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect
    .poll(() => api.positions.find((p) => p.node_id === "a")?.pinned)
    .toBe(true);
  const saved = api.positions.find((p) => p.node_id === "a")!;
  await page.reload();
  await expect(page.getByRole("button", { name: /^Filters/ })).toBeVisible();
  await canvas.scrollIntoViewIfNeeded();
  await page.getByRole("button", { name: "Reset view" }).click();
  rect = (await canvas.boundingBox())!;
  await page.mouse.click(rect.x + 60 + saved.x, rect.y + 60 + saved.y);
  await expect(page.getByRole("dialog")).toContainText("Z Foundations");
});

test("search opens the matching panel and milestone scope includes covered prerequisites", async ({
  page,
}) => {
  await backend(page);
  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  const search = page.getByRole("combobox", { name: /Search stages/ });
  await expect(search).toBeVisible();
  await search.fill("Retrieval");
  await search.press("Enter");
  await expect(page.getByRole("dialog")).toContainText("A Retrieval");
  await page.getByRole("button", { name: "View local graph" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.getByRole("button", { name: /^Filters/ }).click();
  await expect(page.getByLabel(/Local graph/)).toBeChecked();
  await page.getByLabel(/Local graph/).uncheck();
  await search.fill("");
  await page.getByLabel("Up to milestone:").selectOption("exam");
  await expect(
    page.getByRole("button", { name: "Select stage Z Foundations" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Select stage A Retrieval" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Select stage Midterm" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Select stage Other topic" }),
  ).toHaveCount(0);
});
test("saved source survives navigation, note editing and reload", async ({
  page,
}) => {
  await backend(page);
  const item = {
    node_id: "b",
    node_title: "A Retrieval",
    course_id: "c1",
    course_title: "Graph course",
    roadmap_id: "rm",
    source_key: "private-1",
    title: "Lecture notes.txt",
    state: "none",
    note: "",
  };
  await page.route("**/concepts/b/library", async (route) => {
    const body = route.request().postDataJSON();
    expect(body.source_key).toBe(item.source_key);
    Object.assign(item, body);
    await route.fulfill({ status: 204 });
  });
  await page.route("**/me/library", (route) =>
    route.fulfill({ json: item.state === "none" && !item.note ? [] : [item] }),
  );
  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  await page.getByRole("button", { name: "Select stage A Retrieval" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: /Pin/ })
    .first()
    .click();
  await expect.poll(() => item.state).toBe("pinned");
  await page.goto("/#sources");
  await page.getByLabel("Search by course").fill("Graph");
  await page.getByLabel("Notes for this source in this stage").fill("Review week two");
  await page.getByRole("button", { name: "Save note" }).click();
  await expect.poll(() => item.note).toBe("Review week two");
  await page.reload();
  await expect(page.getByLabel("Notes for this source in this stage")).toHaveValue(
    "Review week two",
  );
  await page.getByRole("button", { name: "Hide source" }).click();
  await expect(page.getByRole("button", { name: "Show again" })).toBeVisible();
  expect(
    (
      await new AxeBuilder({ page })
        .include('section[aria-label="Personal library"]')
        .analyze()
    ).violations,
  ).toEqual([]);
});

test("native touch pinch changes canvas zoom", async ({
  page,
  context,
}, info) => {
  test.skip(
    !info.project.name.includes("mobile"),
    "Touch is exercised at the mobile viewport.",
  );
  await backend(page);
  await page.goto("/?kg_roadmap=rm#roadmap");
  const canvas = page.locator("canvas.graph-canvas");
  await expect(canvas).toBeVisible();
  await canvas.scrollIntoViewIfNeeded();
  await page.getByRole("button", { name: "Reset view" }).click();
  await expect(page.locator(".graph-zoom-level")).toHaveText("100%");
  const r = (await canvas.boundingBox())!;
  const cdp = await context.newCDPSession(page);
  const point = (id: number, x: number) => ({
    id,
    x: r.x + x,
    y: r.y + 260,
    radiusX: 2,
    radiusY: 2,
  });
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchStart",
    touchPoints: [point(1, 90), point(2, 170)],
  });
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchMove",
    touchPoints: [point(1, 60), point(2, 200)],
  });
  await cdp.send("Input.dispatchTouchEvent", {
    type: "touchEnd",
    touchPoints: [],
  });
  await expect(page.locator(".graph-zoom-level")).not.toHaveText("100%");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});
for (const layout of ["week", "force"] as const) {
  test(`300-node ${layout} graph pan performance sample`, async ({
    page,
  }, info) => {
    test.skip(
      info.project.name.includes("mobile") ||
        process.env.GRAPH_PERFORMANCE !== "1",
      "Run separately with GRAPH_PERFORMANCE=1 to avoid competing browser workloads.",
    );
    const many = Array.from({ length: 300 }, (_, i) => ({
      ...nodes[0],
      id: "n" + i,
      title: "Topic " + i,
      week: (i % 15) + 1,
    }));
    await backend(page, many);
    await page.goto(`/?kg_roadmap=rm&kg_layout=${layout}#roadmap`);
    const canvas = page.locator("canvas.graph-canvas");
    await expect(canvas).toBeVisible();
    await expect(page.getByRole("button", { name: /^Filters/ })).toBeVisible();
    await canvas.scrollIntoViewIfNeeded();
    const r = (await canvas.boundingBox())!;
    const sample = page.evaluate(
      () =>
        new Promise<{ fps: number; frames: number }>((resolve) => {
          const start = performance.now();
          let frames = 0;
          function step(now: number) {
            frames++;
            if (now - start < 3000) requestAnimationFrame(step);
            else resolve({ fps: (frames * 1000) / (now - start), frames });
          }
          requestAnimationFrame(step);
        }),
    );
    await page.mouse.move(r.x + 20, r.y + 250);
    await page.mouse.down();
    for (let i = 0; i < 90; i++) {
      await page.mouse.move(r.x + 20 + (i % 30) * 5, r.y + 250 + (i % 20));
      await page.waitForTimeout(20);
    }
    await page.mouse.up();
    const result = await sample;
    console.log("GRAPH_PERFORMANCE", layout, JSON.stringify(result));
    await info.attach("graph-performance.json", {
      body: JSON.stringify({
        ...result,
        nodes: 300,
        layout,
        edges: 299,
        environment: "local headless Chrome; no CPU throttling",
      }),
      contentType: "application/json",
    });
    expect(result.fps).toBeGreaterThanOrEqual(50);
  });
}

test("graph list and filters have no serious or critical axe violations", async ({
  page,
}) => {
  await backend(page);
  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  await expect(
    page.getByRole("button", { name: "Select stage Z Foundations" }),
  ).toBeVisible();
  const result = await new AxeBuilder({ page })
    .include(".kg-filter-bar")
    .include(".kg-list-view-container")
    .analyze();
  expect(
    result.violations.filter(
      (v) => v.impact === "serious" || v.impact === "critical",
    ),
  ).toEqual([]);
});

test("approved roadmap edge form adds and removes through the API across reload", async ({
  page,
}) => {
  const api = await backend(page);
  await page.goto("/?kg_roadmap=rm#roadmap");
  await page
    .getByRole("combobox", { name: "Learn first", exact: true })
    .selectOption("c");
  await page
    .getByRole("combobox", { name: "Learn next", exact: true })
    .selectOption("a");
  await page.getByRole("button", { name: "Add edge", exact: true }).click();
  await expect
    .poll(() => api.requested.some((p) => p.endsWith("/graph/edges")))
    .toBe(true);
  await page.reload();
  const edge = page
    .locator(".core-edge")
    .filter({ hasText: /Other topic.*Z Foundations/ });
  await expect(edge).toBeVisible();
  await edge.getByRole("button", { name: "Remove edge" }).click();
  await expect(edge).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("button", { name: /^Filters/ })).toBeVisible();
  await expect(edge).toHaveCount(0);
});

test("reopened graph restores the syllabus editor and saves to the original course", async ({
  page,
}) => {
  const api = await backend(page);
  await page.goto("/?kg_roadmap=rm#roadmap");
  await expect(page.getByRole("button", { name: /^Filters/ })).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "Edit course syllabus" }).click();
  const description = page.locator('input[value="Understand the foundations"]');
  await expect(description).toBeVisible();
  await description.fill("Updated foundations outcome");
  await page
    .getByRole("button", { name: "Confirm syllabus", exact: true })
    .click();
  await expect
    .poll(() =>
      api.requested.some((p) =>
        p.endsWith("/courses/c1/syllabus/saved-syllabus"),
      ),
    )
    .toBe(true);
  await page.goto("/?kg_roadmap=rm#roadmap");
  await page.getByRole("button", { name: "Edit course syllabus" }).click();
  await expect(
    page.locator('input[value="Updated foundations outcome"]'),
  ).toBeVisible();
});
test("node gateways open real source details, a private page, and course scheduling", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.addInitScript(() => {
    localStorage.setItem(
      "pathly.appearance.v1",
      JSON.stringify({
        theme: "dark",
        accent: "mystic-amethyst",
      }),
    );
  });
  await backend(page);
  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  await page.getByRole("button", { name: "Select stage A Retrieval" }).click();
  await expect(page.getByRole("button", { name: /Ask AI/ })).toBeEnabled();
  await page.getByRole("button", { name: "Page 2 ↗", exact: true }).click();
  await expect(page.getByRole("dialog")).toContainText(
    "Private lecture page two",
  );
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Select stage A Retrieval" }).click();
  await page
    .getByRole("button", { name: "Stage page (S6)", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toContainText("One verified reading");
  const privateBadge = page.locator(".core-own-badge");
  await expect(privateBadge).toHaveCSS("color", "rgb(224, 242, 254)");
  await expect(privateBadge).toHaveCSS("background-color", "rgb(7, 89, 133)");
  await expect(page.getByRole("dialog")).toContainText(
    "No suitable sources found yet",
  );
  await page.getByRole("button", { name: "Open page 2", exact: true }).click();
  await expect(page.getByRole("dialog").last()).toContainText(
    "Private lecture page two",
  );
  await page.keyboard.press("Escape");
  await page
    .getByRole("button", { name: "Schedule roadmap (S7)", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toContainText("entire roadmap");
  await expect(page.getByRole("dialog")).toContainText("A Retrieval");
});
test("source labels distinguish private uploads and node path highlight can be cleared", async ({
  page,
}) => {
  await backend(page);
  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  const privateRow = page.getByRole("row").filter({
    has: page.getByRole("button", { name: "Select stage A Retrieval" }),
  });
  await expect(privateRow).toContainText("0 verified sources");
  await page.getByRole("button", { name: "Select stage A Retrieval" }).click();
  await page.getByRole("button", { name: /Path to here/ }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Clear path highlight" }),
  ).toBeVisible();
  await expect(page.locator("canvas.graph-canvas")).toBeVisible();
  await page.getByRole("button", { name: "Clear path highlight" }).click();
  await expect(
    page.getByRole("button", { name: "Clear path highlight" }),
  ).toHaveCount(0);
});

test("node panel remains accessible with source metadata and inactive gateways", async ({
  page,
}, info) => {
  if (info.project.name.includes("mobile"))
    await page.setViewportSize({ width: 360, height: 844 });
  await backend(page);
  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  await page.getByRole("button", { name: "Select stage Z Foundations" }).click();
  await expect(page.getByRole("dialog")).toContainText(
    "Massachusetts Institute of Technology",
  );
  const waitPanelAnimations = () =>
    page.locator(".node-panel-container").evaluate(async (panel) => {
      await new Promise<void>((resolve) =>
        requestAnimationFrame(() => resolve()),
      );
      const finite = panel
        .getAnimations({ subtree: true })
        .filter((animation) =>
          Number.isFinite(
            animation.effect?.getComputedTiming().endTime ?? Infinity,
          ),
        );
      await Promise.all(
        finite.map((animation) => animation.finished.catch(() => undefined)),
      );
    });
  await waitPanelAnimations();
  const result = await new AxeBuilder({ page })
    .include(".node-panel-container")
    .analyze();
  expect(
    result.violations
      .filter((v) => v.impact === "serious" || v.impact === "critical")
      .map((v) => ({
        id: v.id,
        nodes: v.nodes.map((n) => ({
          target: n.target,
          summary: n.failureSummary,
        })),
      })),
  ).toEqual([]);
  await page.emulateMedia({ colorScheme: "dark" });
  // Audit settled theme colors, not intermediate frames of the color transition.
  await waitPanelAnimations();
  const dark = await new AxeBuilder({ page })
    .include(".node-panel-container")
    .analyze();
  expect(
    dark.violations
      .filter((v) => v.impact === "serious" || v.impact === "critical")
      .map((v) => ({
        id: v.id,
        nodes: v.nodes.map((n) => ({
          target: n.target,
          summary: n.failureSummary,
        })),
      })),
  ).toEqual([]);
  await page
    .getByRole("button", { name: "Stage page (S6)", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toContainText("One verified reading");
  await page.locator("dialog[open]").evaluate(async (dialog) => {
    await new Promise<void>((resolve) =>
      requestAnimationFrame(() => resolve()),
    );
    const finite = dialog
      .getAnimations({ subtree: true })
      .filter((animation) =>
        Number.isFinite(
          animation.effect?.getComputedTiming().endTime ?? Infinity,
        ),
      );
    await Promise.all(
      finite.map((animation) => animation.finished.catch(() => undefined)),
    );
  });
  const sources = await new AxeBuilder({ page }).include("dialog").analyze();
  expect(
    sources.violations
      .filter((v) => v.impact === "serious" || v.impact === "critical")
      .map((v) => ({
        id: v.id,
        nodes: v.nodes.map((n) => ({
          target: n.target,
          summary: n.failureSummary,
        })),
      })),
  ).toEqual([]);
});

test("upload syllabus -> open graph -> click node shows syllabus page; cycle edge is blocked and highlighted in red", async ({
  page,
}, info) => {
  test.skip(
    info.project.name.includes("mobile"),
    "Shift+drag cycle edge creation is a desktop pointer gesture.",
  );
  await backend(page);
  await page.goto("/");

  // 1. Upload syllabus and confirm (the account already has a course, so open its upload)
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
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Confirm syllabus", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Generate roadmap →", exact: true }),
  ).toBeEnabled();
  await page
    .getByRole("button", { name: "Generate roadmap →", exact: true })
    .click();

  // 2. Open Knowledge Graph tab
  await page.getByRole("tab", { name: "Prerequisite graph" }).click();
  const canvas = page.locator("canvas.graph-canvas");
  await expect(canvas).toBeVisible();
  await canvas.scrollIntoViewIfNeeded();
  await page.getByRole("button", { name: "Reset view" }).click();

  // 3. Click node 'a' (Z Foundations at canvas 80,80 -> screen +140,+140) -> see syllabus page
  const rect = (await canvas.boundingBox())!;
  await page.mouse.click(rect.x + 140, rect.y + 140);
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("Z Foundations");
  const syllabusBtn = dialog.getByRole("button", {
    name: /Syllabus page: 1/,
  });
  await expect(syllabusBtn).toBeVisible();
  await syllabusBtn.click();
  await expect(page.getByRole("dialog")).toContainText(
    "Syllabus page one: Foundations and Retrieval",
  );
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("button", { name: "Reset view" }).click();

  // 4. Add edge that creates a cycle (b -> a when a -> b exists) via Shift+drag on canvas
  await page.keyboard.down("Shift");
  await page.mouse.move(rect.x + 320, rect.y + 140);
  await page.mouse.down();
  await page.mouse.move(rect.x + 140, rect.y + 140, { steps: 5 });
  await page.mouse.up();
  await page.keyboard.up("Shift");

  // Cycle alert banner is shown and cycle path is highlighted in red
  const cycleAlert = page.locator(".graph-cycle-alert[role='alert']");
  await expect(cycleAlert).toBeVisible();
  await expect(cycleAlert).toContainText("Prerequisite cycle blocked");
  // Stage titles, never ids (#292).
  await expect(cycleAlert).toContainText("A Retrieval → Z Foundations → A Retrieval");
});

for (const count of [30, 100] as const) {
  test(`${count}-node graph pan and zoom FPS benchmark`, async ({
    page,
  }, info) => {
    test.skip(
      info.project.name.includes("mobile"),
      "Desktop canvas pan/zoom FPS benchmark.",
    );
    const graphNodes = Array.from({ length: count }, (_, i) => ({
      ...nodes[0],
      id: `n${i}`,
      title: `Concept ${i}`,
      week: (i % 10) + 1,
    }));
    await backend(page, graphNodes);
    await page.goto("/?kg_roadmap=rm#roadmap");
    const canvas = page.locator("canvas.graph-canvas");
    await expect(canvas).toBeVisible();
    await expect(page.getByRole("button", { name: /^Filters/ })).toBeVisible();
    await canvas.scrollIntoViewIfNeeded();
    const r = (await canvas.boundingBox())!;

    const sample = page.evaluate(
      () =>
        new Promise<{ fps: number; frames: number }>((resolve) => {
          const start = performance.now();
          let frames = 0;
          function step(now: number) {
            frames++;
            if (now - start < 1000) requestAnimationFrame(step);
            else resolve({ fps: (frames * 1000) / (now - start), frames });
          }
          requestAnimationFrame(step);
        }),
    );

    await page.mouse.move(r.x + 40, r.y + 200);
    await page.mouse.down();
    for (let i = 0; i < 20; i++) {
      await page.mouse.move(r.x + 40 + i * 6, r.y + 200 + (i % 5) * 4);
      await page.waitForTimeout(16);
    }
    await page.mouse.up();
    await page.mouse.wheel(0, -120);
    await page.mouse.wheel(0, 120);

    const result = await sample;
    await info.attach(`graph-fps-${count}-nodes.json`, {
      body: JSON.stringify({ nodes: count, ...result }),
      contentType: "application/json",
    });
    expect(result.fps).toBeGreaterThanOrEqual(24);
  });
}

test("compact filters keep their summary and clear without losing view, layout or node", async ({
  page,
}, info) => {
  await backend(page);
  await page.goto(
    "/?kg_roadmap=rm&kg_viewMode=list&kg_layout=force&kg_clo=CLO1&kg_verifiedOnly=1#roadmap",
  );
  const disclosure = page.getByRole("button", {
    name: "Filters (2)",
    exact: true,
  });
  await expect(disclosure).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByLabel("Up to milestone:")).toBeVisible();
  await expect(page.getByRole("combobox", { name: "CLO:" })).toBeHidden();
  await expect(page.locator(".filter-summary")).toContainText("CLO1");
  const toolbar = await page.locator(".kg-filter-bar").boundingBox();
  if (info.project.name.includes("mobile"))
    expect(toolbar!.height).toBeLessThanOrEqual(240);
  await disclosure.click();
  await expect(page.getByRole("combobox", { name: "CLO:" })).toBeVisible();
  await disclosure.click();
  await expect(page.locator(".filter-summary")).toContainText(
    "Verified sources",
  );
  await page.getByRole("button", { name: "Clear filters", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "List", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  expect(new URL(page.url()).searchParams.get("kg_layout")).toBe("force");
  expect(new URL(page.url()).searchParams.has("kg_clo")).toBe(false);
  await page.getByRole("button", { name: "Select stage Z Foundations" }).click();
  await page.getByRole("button", { name: "Close stage details" }).click();
  const node = new URL(page.url()).searchParams.get("kg_node");
  await page.getByRole("button", { name: /^Filters/ }).click();
  await page.getByLabel(/Verified sources/).check();
  await page.getByRole("button", { name: "Clear filters", exact: true }).click();
  expect(new URL(page.url()).searchParams.get("kg_node")).toBe(node);
});

test("dark graph controls and list remain readable at enlarged text size", async ({
  page,
}) => {
  await backend(page);
  await page.addInitScript(() =>
    localStorage.setItem(
      "pathly.appearance.v1",
      JSON.stringify({ accent: "visible-spectrum", theme: "dark" }),
    ),
  );
  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  await expect(page.getByRole("button", { name: /^Filters/ })).toBeVisible();
  await page.addStyleTag({ content: "html { font-size: 200%; }" });
  await page.getByRole("button", { name: /^Filters/ }).click();
  await expect(page.getByLabel("Status:")).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  const results = await new AxeBuilder({ page })
    .include(".kg-filter-bar")
    .include(".kg-list-view-container")
    .withTags(["wcag2a", "wcag2aa"])
    .analyze();
  expect(
    results.violations.filter(
      (v) => v.impact === "critical" || v.impact === "serious",
    ),
  ).toEqual([]);
  await page.evaluate(() => {
    document.documentElement.dataset.theme = "windy";
    window.dispatchEvent(new Event("study-companion:appearance"));
  });
  for (const theme of ["windy", "flame"] as const) {
    await page.evaluate((t) => {
      document.documentElement.dataset.theme = t;
    }, theme);
    const themedResults = await new AxeBuilder({ page })
      .include(".kg-filter-bar")
      .include(".kg-list-view-container")
      .withTags(["wcag2a", "wcag2aa"])
      .analyze();
    expect(
      themedResults.violations.filter(
        (v) => v.impact === "critical" || v.impact === "serious",
      ),
    ).toEqual([]);
  }
});

test("32-concept graph canvas passes axe accessibility in light and dark themes and honors reduced motion", async ({
  page,
}, info) => {
  test.skip(
    info.project.name.includes("mobile"),
    "Desktop 1280x800 light/dark graph canvas accessibility and reduced-motion check.",
  );
  await page.setViewportSize({ width: 1280, height: 800 });
  const cscTitles = [
    "Framing ladder",
    "Problem statement",
    "Stakeholder mapping",
    "Personas",
    "Jobs-to-be-Done",
    "Four layers of a need",
    "FR vs NFR",
    "Milestone 1",
    "Solution ladder",
    "Four product risks",
    "Use case diagrams",
    "User stories",
    "Acceptance criteria",
    "Prioritising MoSCoW",
    "Decomposition",
    "Midterm checkpoint",
    "Pattern recognition",
    "Abstraction layers",
    "Algorithm design",
    "Flowcharts",
    "Trade-off analysis",
    "Prototyping",
    "Usability testing",
    "Milestone 3",
    "Measuring success",
    "Data-driven decisions",
    "Ethics in design",
    "Team roles",
    "Iteration planning",
    "Risk register",
    "Retrospective",
    "Final exam",
  ];
  const cscNodes = Array.from({ length: 32 }, (_, i) => ({
    id: `csc-${i + 1}`,
    title: cscTitles[i],
    type: i % 8 === 7 ? "milestone" : "topic",
    kind: i % 8 === 7 ? "milestone" : "topic",
    status:
      i % 4 === 0
        ? "mastered"
        : i % 4 === 1
          ? "in_progress"
          : i % 4 === 2
            ? "review_due"
            : "pending",
    sources_status: i % 5 === 0 ? "insufficient" : "ready",
    est_minutes: 45,
    duration_minutes: 45,
    covers: [],
    roadmap_id: "rm",
    week: Math.floor((i * 10) / 32) + 1,
  }));

  await backend(page, cscNodes);
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/?kg_roadmap=rm#roadmap");

  const container = page.locator(".graph-canvas-container");
  await expect(container.locator("canvas.graph-canvas")).toBeVisible();
  await expect(container.locator(".graph-toolbar")).toBeVisible();
  await expect(container.locator(".graph-legend")).toBeVisible();
  await expect(container.locator(".graph-legend")).toContainText("Needs attention");
  await expect(container.locator(".graph-minimap")).toContainText(
    "Overview (32)",
  );

  // #108 asks for no axe errors in either theme, so every impact level counts.
  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    await page.evaluate((name) => {
      document.documentElement.dataset.theme = name;
      return new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      );
    }, theme);
    const results = await new AxeBuilder({ page })
      .include(".graph-canvas-container")
      .withTags(["wcag2a", "wcag2aa"])
      .analyze();
    await info.attach(`axe-graph-canvas-${theme}.json`, {
      body: JSON.stringify(results.violations, null, 2),
      contentType: "application/json",
    });
    await info.attach(`graph-canvas-32-${theme}.png`, {
      body: await container.screenshot(),
      contentType: "image/png",
    });
    expect(results.violations, theme).toEqual([]);
  }

  // Reduced motion turns off every CSS transition and animation in the graph, not
  // just one button's; canvas motion is covered by the GraphCanvas unit test.
  await page.emulateMedia({ reducedMotion: "reduce" });
  const longestMotion = await container.evaluate((root) => {
    const seconds = (value: string) =>
      Math.max(...value.split(",").map((part) => parseFloat(part) || 0));
    return Math.max(
      ...[root, ...root.querySelectorAll("*")].map((el) => {
        const style = getComputedStyle(el);
        return Math.max(
          seconds(style.transitionDuration),
          style.animationName === "none" ? 0 : seconds(style.animationDuration),
        );
      }),
    );
  });
  expect(longestMotion).toBeLessThanOrEqual(0.001);
});

test("wide 15-week graph fits cleanly on desktop and mobile without post-fit zoom snapping", async ({
  page,
}, info) => {
  const wideNodes = Array.from({ length: 15 }, (_, i) => ({
    ...nodes[0],
    id: `w${i + 1}`,
    title: `Week Topic ${i + 1}`,
    type: i === 14 ? ("milestone" as const) : ("topic" as const),
    kind: i === 14 ? "milestone" : "topic",
    week: i + 1,
  }));
  await backend(page, wideNodes);
  await page.goto("/?kg_roadmap=rm#roadmap");

  const canvas = page.locator("canvas.graph-canvas");
  await expect(canvas).toBeVisible();
  const zoomBadge = page.locator(".graph-zoom-level");
  await expect(zoomBadge).not.toHaveText("100%");

  const fitZoomPct = parseInt((await zoomBadge.textContent()) || "0", 10);
  expect(fitZoomPct).toBeGreaterThan(0);
  if (info.project.name.includes("mobile")) {
    expect(fitZoomPct).toBeLessThan(30);
    expect(fitZoomPct).toBeLessThan(20);
  } else {
    expect(fitZoomPct).toBeLessThan(65);
  }

  await page.locator(".graph-canvas-container").focus();
  await page.keyboard.press("-");
  const afterKeyPct = parseInt((await zoomBadge.textContent()) || "0", 10);
  expect(afterKeyPct).toBeLessThanOrEqual(fitZoomPct);
  if (info.project.name.includes("mobile")) {
    expect(afterKeyPct).toBeLessThan(20);
  }

  await page.getByRole("button", { name: "Fit view", exact: true }).click();
  await expect(zoomBadge).toHaveText(`${fitZoomPct}%`);
});

test("filter summary shows visible/total counts, reveals hidden selected node, and keeps list/canvas parity", async ({
  page,
}) => {
  await backend(page);
  await page.goto("/?kg_roadmap=rm&kg_clo=CLO1&kg_node=c#roadmap");

  const summary = page.locator(".filter-summary");
  await expect(summary).toContainText("Showing 2/4 stages");
  await expect(summary).toContainText("CLO1");
  await expect(summary).toContainText("Other topic");

  const canvasCheckpoints = page.locator(".graph-keyboard-nodes button");
  await expect(canvasCheckpoints).toHaveText(["Z Foundations", "A Retrieval"]);

  await page.getByRole("button", { name: "List", exact: true }).click();
  await expect(
    page.locator('.kg-list-view-container button[aria-label^="Select stage "]'),
  ).toHaveCount(2);
  await expect(
    page.getByRole("button", { name: "Select stage Z Foundations" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Select stage A Retrieval" }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Show selected stage" }).click();
  await expect(page.getByRole("dialog")).toContainText("Other topic");
  expect(new URL(page.url()).searchParams.has("kg_clo")).toBe(false);
  await expect(
    page.locator('.kg-list-view-container button[aria-label^="Select stage "]'),
  ).toHaveCount(4);
});

test("switching between two roadmaps with equal node counts frames both cleanly", async ({
  page,
}) => {
  const mkNodes = (prefix: string, weeks: number[]) =>
    weeks.map((week, i) => ({
      id: `${prefix}-${i + 1}`,
      title: `${prefix} Node ${i + 1}`,
      type: "topic",
      kind: "topic",
      week,
      est_minutes: 60,
      duration_minutes: 60,
      covers: [],
      roadmap_id: prefix,
    }));
  const wide4 = mkNodes("rm-wide", [1, 5, 10, 15]);
  const compact4 = mkNodes("rm-compact", [1, 1, 2, 2]);
  const byId = { "rm-wide": wide4, "rm-compact": compact4 } as const;

  await page.addInitScript(() =>
    sessionStorage.setItem("pathly.session", "test-token"),
  );
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/courses")) {
      return route.fulfill({
        json: [
          { id: "c1", title: "Wide Course", level: "university" },
          { id: "c2", title: "Compact Course", level: "university" },
        ],
      });
    }
    if (path.endsWith("/courses/c1/roadmaps")) {
      return route.fulfill({
        json: [{ id: "rm-wide", course_id: "c1", title: "Wide plan", created_at: "2026-11-11T00:00:00Z", nodes: wide4 }],
      });
    }
    if (path.endsWith("/courses/c2/roadmaps")) {
      return route.fulfill({
        json: [{ id: "rm-compact", course_id: "c2", title: "Compact plan", created_at: "2026-11-11T00:00:00Z", nodes: compact4 }],
      });
    }
    const rmMatch = path.match(/\/roadmaps\/(rm-wide|rm-compact)(?:\/(.+))?$/);
    if (rmMatch) {
      const rmId = rmMatch[1] as "rm-wide" | "rm-compact";
      const sub = rmMatch[2];
      const list = byId[rmId];
      if (!sub) return route.fulfill({ json: { id: rmId, course_id: rmId === "rm-wide" ? "c1" : "c2", nodes: list, edges: [] } });
      if (sub === "edges") return route.fulfill({ json: [] });
      if (sub === "graph/layout") return route.fulfill({ json: { positions: [], saved: 0 } });
      if (sub === "graph") return route.fulfill({ json: { nodes: list, edges: [] } });
    }
    return route.fulfill({ json: [] });
  });

  await page.goto("/?course=c1&kg_roadmap=rm-wide#roadmap");
  const zoomBadge = page.locator(".graph-zoom-level");
  await expect(page.locator("canvas.graph-canvas")).toBeVisible();
  await expect(zoomBadge).not.toHaveText("100%");
  const wideZoomPct = parseInt((await zoomBadge.textContent()) || "0", 10);

  const mobileMenu = page.getByRole("button", { name: "Toggle navigation" });
  if (await mobileMenu.isVisible()) await mobileMenu.click();
  await page
    .locator("#workspace-navigation button")
    .filter({ hasText: "Courses" })
    .first()
    .click();
  await page.getByRole("button", { name: "Switch course", exact: true }).click();
  const compactCard = page.locator(".course-library-card").filter({ hasText: "Compact Course" });
  await compactCard.getByRole("button", { name: "Saved roadmaps" }).click();
  await compactCard.getByRole("button", { name: "Open roadmap" }).click();

  await expect(page).toHaveURL(/kg_roadmap=rm-compact/);
  await expect(page.locator(".graph-keyboard-nodes button")).toHaveCount(4);
  const compactZoomPct = parseInt((await zoomBadge.textContent()) || "0", 10);
  expect(compactZoomPct).toBeGreaterThan(wideZoomPct + 10);
});

test("milestone edges work in form across reload and reject cycles through milestone covers in form and canvas", async ({
  page,
}, info) => {
  const api = await backend(page);
  await page.goto("/?kg_roadmap=rm#roadmap");

  const parentSelect = page.getByRole("combobox", { name: "Learn first", exact: true });
  const childSelect = page.getByRole("combobox", { name: "Learn next", exact: true });
  await expect(parentSelect).toContainText("Midterm · Milestone");

  // Cycle via implicit b -> exam covers link must be rejected in form without POSTing.
  const postsBefore = api.requested.filter((p) => p.endsWith("/graph/edges")).length;
  await parentSelect.selectOption("exam");
  await childSelect.selectOption("b");
  await page.getByRole("button", { name: "Add edge", exact: true }).click();
  await expect(page.locator(".core-panel p.core-error[role='alert']")).toContainText("cycle");
  expect(api.requested.filter((p) => p.endsWith("/graph/edges")).length).toBe(postsBefore);

  // Allowed milestone -> uncovered topic edge persists across reload.
  await parentSelect.selectOption("exam");
  await childSelect.selectOption("c");
  await page.getByRole("button", { name: "Add edge", exact: true }).click();
  await expect
    .poll(() => api.requested.filter((p) => p.endsWith("/graph/edges")).length)
    .toBe(postsBefore + 1);
  await page.reload();
  await expect(
    page.locator(".core-edge").filter({ hasText: /Midterm.*Other topic/ }),
  ).toBeVisible();

  if (!info.project.name.includes("mobile")) {
    const canvas = page.locator("canvas.graph-canvas");
    await canvas.scrollIntoViewIfNeeded();
    await page.getByRole("button", { name: "Reset view" }).click();
    const rect = (await canvas.boundingBox())!;
    // exam is week 4 => world (620, 80) + pan (60, 60) = (680, 140); b is week 2 => (260+60=320, 140).
    await page.keyboard.down("Shift");
    await page.mouse.move(rect.x + 680, rect.y + 140);
    await page.mouse.down();
    await page.mouse.move(rect.x + 320, rect.y + 140, { steps: 5 });
    await page.mouse.up();
    await page.keyboard.up("Shift");
    const cycleAlert = page.locator(".graph-cycle-alert[role='alert']");
    await expect(cycleAlert).toBeVisible();
    await expect(cycleAlert).toContainText("Midterm → A Retrieval");
  }
});

test("renders authoritative graph when saved positions fail to load and recovers via retry", async ({
  page,
}) => {
  await backend(page);
  let layoutAttempts = 0;
  await page.route("**/api/v1/roadmaps/rm/graph/layout", async (route) => {
    if (route.request().method() === "GET") {
      layoutAttempts += 1;
      if (layoutAttempts === 1) {
        return route.fulfill({ status: 500, json: { detail: "layout error" } });
      }
      return route.fulfill({
        json: { positions: [{ node_id: "a", x: 300, y: 200, pinned: true }], saved: 1 },
      });
    }
    return route.continue();
  });

  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  await expect(
    page.getByRole("button", { name: "Select stage Z Foundations" }),
  ).toBeVisible();
  const retryLayout = page.getByRole("button", { name: "Retry loading layout" });
  await expect(retryLayout).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Retry graph loading" }),
  ).toHaveCount(0);

  await retryLayout.click();
  await expect(retryLayout).toHaveCount(0);
});

test("placement check marks known concepts on the graph and passes accessibility (#166)", async ({
  page,
}) => {
  await backend(page);
  let placementFinished = false;
  await page.route("**/api/v1/roadmaps/rm/placement", async (route) => {
    if (route.request().method() === "POST") {
      return route.fulfill({
        status: 200,
        json: {
          id: "pl-1",
          roadmap_id: "rm",
          status: "active",
          asked: 0,
          max_questions: 2,
          question: {
            node_id: "a",
            title: "Z Foundations",
            exercise: {
              id: "ex-pl-1",
              type: "mcq",
              prompt: "Which statement defines the base case?",
              choices: ["Stops recursion", "Loops forever"],
              location: "Lecture 1, p. 2",
              citation: {
                origin: "user_material",
                file_name: "Lecture notes.txt",
                page: 1,
                quote: "Base case stops recursion",
              },
            },
          },
          known: [],
          unknown: [],
          skipped: [],
          total_minutes: 190,
          known_minutes: 0,
        },
      });
    }
    return route.continue();
  });
  await page.route("**/api/v1/placements/pl-1/answers", async (route) => {
    if (route.request().method() === "POST") {
      placementFinished = true;
      return route.fulfill({
        status: 200,
        json: {
          id: "pl-1",
          roadmap_id: "rm",
          status: "finished",
          asked: 1,
          max_questions: 2,
          question: null,
          known: ["a"],
          unknown: [],
          skipped: [],
          total_minutes: 190,
          known_minutes: 60,
          last_attempt: {
            correct: true,
            source_answer: "Stops recursion",
            location: "Lecture 1, p. 2",
            citation: {
              origin: "user_material",
              file_name: "Lecture notes.txt",
              page: 1,
              quote: "Base case stops recursion",
            },
          },
        },
      });
    }
    return route.continue();
  });
  await page.route("**/api/v1/roadmaps/rm/graph", async (route) => {
    if (route.request().method() === "GET" && placementFinished) {
      return route.fulfill({
        status: 200,
        json: {
          roadmap_id: "rm",
          nodes: nodes.map((n) =>
            n.id === "a" ? { ...n, known: "tested", status: "completed" } : n,
          ),
          edges: [
            {
              parent_id: "a",
              child_id: "b",
              kind: "strict",
              origin: "user",
              confidence: 1,
            },
          ],
          groups: [],
          summary: { total: 4, completed: 1, known: 1 },
        },
      });
    }
    return route.fallback();
  });

  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  await page.getByRole("button", { name: "Placement check", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Placement check" });
  await expect(dialog).toContainText("Which statement defines the base case?");

  const a11y = await new AxeBuilder({ page }).analyze();
  expect(a11y.violations).toEqual([]);

  await dialog.getByLabel("Stops recursion").check();
  await dialog.getByRole("button", { name: /Submit|Check|Answer/i }).click();
  await expect(dialog).toContainText("Correct.");
  await expect(dialog).toContainText("Stops recursion");
  await dialog.getByRole("button", { name: /Close/i }).first().click();

  await page.getByRole("button", { name: "Select stage Z Foundations" }).click();
  await expect(page.getByRole("dialog")).toContainText("via placement test");
});
test("node Q&A shows evidence, opens its page and recovers from missing evidence and errors (#163)", async ({
  page,
}) => {
  await backend(page);
  const question = "Which page explains retrieval?";
  let attempts = 0;
  let releaseSlow: (() => void) | null = null;
  await page.route("**/roadmap-nodes/b/ask", async (route) => {
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual({ question });
    attempts++;
    if (attempts === 1)
      return route.fulfill({
        status: 503,
        json: { detail: "Temporarily unavailable" },
      });
    if (attempts === 2)
      return route.fulfill({
        json: {
          found: false,
          answer: "No evidence found.",
          citations: [],
          sources: [
            {
              id: "ref",
              title: "Further reading",
              url: "https://example.org/reading",
            },
          ],
        },
      });
    if (attempts === 3)
      return route.fulfill({
        json: {
          found: true,
          answer: "Read page two.",
          sources: [],
          citations: [
            {
              source_id: "s2",
              file_name: "Lecture notes.txt",
              page: 2,
              quote: "Private lecture page two",
            },
          ],
        },
      });
    await new Promise<void>((resolve) => {
      releaseSlow = resolve;
    });
    return route.fulfill({
      json: {
        found: true,
        answer: "Stale retrieval answer",
        sources: [],
        citations: [],
      },
    });
  });
  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  await page.getByRole("button", { name: "Select stage A Retrieval" }).click();
  await page.getByRole("button", { name: /Ask AI/ }).press("Enter");
  const dialog = page.getByRole("dialog", { name: "Ask about A Retrieval" });
  const submit = dialog.getByRole("button", { name: "Ask question" });
  await expect(submit).toBeDisabled();
  await dialog.getByLabel("Your question").fill(question);
  await submit.click();
  await expect(dialog.getByRole("alert")).toBeVisible();
  await submit.click();
  await expect(
    dialog.getByRole("link", { name: "Further reading" }),
  ).toBeVisible();
  await submit.click();
  await expect(dialog.locator("blockquote")).toContainText(
    "Private lecture page two",
  );
  expect(
    (await new AxeBuilder({ page }).include("dialog[open]").analyze())
      .violations,
  ).toEqual([]);
  await dialog
    .getByRole("button", { name: "Lecture notes.txt · p. 2" })
    .click();
  await expect(page.getByRole("dialog").last()).toContainText(
    "Private lecture page two",
  );
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /Ask AI/ }).click();
  await expect(dialog.getByLabel("Your question")).toHaveValue("");
  await expect(dialog.locator("blockquote")).toHaveCount(0);

  // Switching to another node while node B's /ask is in flight drops stale responses.
  await dialog.getByLabel("Your question").fill(question);
  await submit.click();
  await expect.poll(() => releaseSlow !== null).toBe(true);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Close stage details panel (Esc)" }).click();
  await page.getByRole("button", { name: "Select stage Z Foundations" }).click();
  await page.getByRole("button", { name: /Ask AI/ }).click();
  const zDialog = page.getByRole("dialog", { name: "Ask about Z Foundations" });
  await expect(zDialog).toBeVisible();
  releaseSlow!();
  await expect(page.getByText("Stale retrieval answer")).toHaveCount(0);
  await expect(zDialog.locator("blockquote")).toHaveCount(0);
});

test("stage exercises request cited hints in order and respect a refused solution (#163)", async ({
  page,
}) => {
  await backend(page);
  const citation = {
    title: "Lecture notes.txt",
    page: 2,
    source_id: "s2",
    resource_id: null,
    url: null,
    institution: null,
    license: "private",
  };
  await page.route("**/roadmap-nodes/b/exercises:review", (route) =>
    route.fulfill({
      json: {
        node_id: "b",
        exercises: [
          {
            id: "practice",
            location: "Exercise 1",
            type: "short",
            prompt: "Explain retrieval.",
            choices: [],
            answer: null,
            removed: false,
            citation,
          },
        ],
      },
    }),
  );
  const requested: number[] = [];
  const answers: string[] = [];
  await page.route("**/roadmap-nodes/b/exercises/practice/attempts", (route) => {
    answers.push(route.request().postDataJSON().response);
    return route.fulfill({
      status: 201,
      json: { correct: null, source_answer: null },
    });
  });
  await page.route("**/roadmap-nodes/b/exercises/practice/hints", (route) => {
    const { level } = route.request().postDataJSON();
    requested.push(level);
    // Like the API: no source solution before the learner has tried.
    const refused = level === 3 && !answers.length;
    return route.fulfill({
      json: {
        exercise_id: "practice",
        level,
        refused,
        reason: refused ? "attempt_first" : null,
        citation,
        content: refused
          ? "Try the exercise first."
          : ["Related concept", "Read the source page", "Recorded solution"][
              level - 1
            ],
      },
    });
  });
  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  await page.getByRole("button", { name: "Select stage A Retrieval" }).click();
  await page.getByRole("button", { name: /Stage page/ }).click();
  const exercise = page.getByRole("region", {
    name: "Exercises from your material",
  });
  await exercise
    .getByRole("button", { name: "Show hint", exact: true })
    .click();
  await expect(
    exercise.getByRole("status", { name: "Exercise help" }),
  ).toContainText("Related concept · Lecture notes.txt, p. 2");
  await exercise.getByRole("button", { name: "Show hint level 2" }).click();
  await expect(
    exercise.getByRole("status", { name: "Exercise help" }),
  ).toContainText("Read the source page");
  const last = exercise.getByRole("button", { name: "Show hint level 3" });
  await last.click();
  await expect(
    exercise.getByRole("status", { name: "Exercise help" }),
  ).toHaveText("Try the exercise first.");
  await expect(exercise).not.toContainText("Recorded solution");
  await exercise.getByLabel("Your answer").fill("Ranked lookup");
  await exercise.getByRole("button", { name: "Submit answer" }).click();
  await expect(
    exercise.getByRole("status", { name: "Exercise help" }),
  ).toHaveText("Answer saved. This exercise has no automatic key.");
  expect(answers).toEqual(["Ranked lookup"]);
  await last.click();
  await expect(
    exercise.getByRole("status", { name: "Exercise help" }),
  ).toContainText("Recorded solution");
  await expect(last).toBeDisabled();
  expect(requested).toEqual([1, 2, 3, 3]);
});
test("milestone exercise stops at a refused source solution (#163)", async ({
  page,
}) => {
  await backend(page);
  const citation = {
    title: "Checkpoint notes",
    page: 1,
    source_id: "s1",
    resource_id: null,
    url: null,
    institution: null,
    license: "private",
  };
  await page.route("**/roadmap-nodes/exam/exercises?*", (route) =>
    route.fulfill({
      json: {
        count: 1,
        exercises: [
          {
            id: "graded",
            type: "short",
            prompt: "Checkpoint exercise",
            choices: [],
            citation,
          },
        ],
      },
    }),
  );
  await page.route("**/roadmap-nodes/exam/exercises/graded/hints", (route) => {
    const { level } = route.request().postDataJSON();
    return route.fulfill({
      json: {
        exercise_id: "graded",
        level,
        citation,
        refused: level === 3,
        reason: level === 3 ? "graded" : null,
        content:
          level === 3
            ? "Solutions are withheld for checkpoints."
            : "Use the cited notes.",
      },
    });
  });
  await page.goto("/?kg_roadmap=rm&kg_viewMode=list#roadmap");
  await page.getByRole("button", { name: "Select stage Midterm" }).click();
  const panel = page.getByRole("region", { name: "Cited practice exercises" });
  await panel.getByRole("button", { name: "Show hint", exact: true }).click();
  await panel.getByRole("button", { name: "Show hint level 2" }).click();
  await panel.getByRole("button", { name: "Show hint level 3" }).click();
  await expect(panel.getByRole("status", { name: "Exercise help" })).toHaveText(
    "Solutions are withheld for checkpoints.",
  );
  await expect(
    panel.getByRole("button", { name: "Show hint level 3" }),
  ).toBeDisabled();
});
