import { expect, test, type Page } from "@playwright/test";
import { expectNoAxeViolations, expectNoSideScroll, importCourse, newLearner } from "./night.api.helpers";

const canvas = (page: Page) => page.getByRole("group", { name: /^Knowledge graph/ });
const panel = (page: Page, title: RegExp) => page.getByRole("complementary", { name: title });
const WEEK1 = /^Orientation/;
const WEEK3 = /^Pitfalls/;

async function openGraph(page: Page) {
  await importCourse(page);
  await page.goto("/#graph");
  await expect(canvas(page).getByRole("button").first()).toBeVisible();
}

/** List view opens a node the same way on a phone and on a desktop. */
async function openFromList(page: Page, title: RegExp) {
  const list = page.getByRole("region", { name: "List view" });
  if (!(await list.isVisible())) await page.getByRole("button", { name: "List view" }).click();
  await list.getByRole("button", { name: title }).click();
  await expect(panel(page, title)).toBeVisible();
}

test("search, filter and list view agree, and a node opens its stage", async ({ page }) => {
  await newLearner(page);
  await openGraph(page);
  await expect(canvas(page).getByRole("button")).toHaveCount(13); // 10 weeks + 3 assessments

  await page.getByRole("button", { name: "List view" }).click();
  const rows = page.getByRole("region", { name: "List view" }).getByRole("button");
  await expect(rows).toHaveCount(13);
  await page.getByRole("combobox", { name: "Filter by status" }).selectOption({ label: "Locked" });
  await expect(rows).toHaveCount(8);
  await page.getByRole("combobox", { name: "Filter by status" }).selectOption({ label: "All statuses" });
  const search = page.getByRole("searchbox", { name: "Search concepts" });
  await search.fill("orientation");
  await expect(rows).toHaveCount(1);
  await search.press("Enter");

  const node = panel(page, WEEK1);
  await expect(node).toContainText(/Syllabus p\.\s?1/);
  await expectNoSideScroll(page);
  await node.getByRole("link", { name: "Open stage" }).click();
  await expect(page).toHaveURL(/#stage\//);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(WEEK1);
});

test("a prerequisite is saved across a reload, a loop is refused, and it can be removed", async ({ page }) => {
  const { api } = await newLearner(page);
  await openGraph(page);
  const [course] = await api<{ id: string }[]>("/courses");
  const [roadmap] = await api<{ id: string; nodes: { id: string; title: string }[] }[]>(`/courses/${course.id}/roadmaps`);
  const id = (title: RegExp) => roadmap.nodes.find((n) => title.test(n.title))!.id;
  const linked = async () =>
    (await api<{ parent_id: string; child_id: string }[]>(`/roadmaps/${roadmap.id}/edges`)).some(
      (e) => e.parent_id === id(WEEK1) && e.child_id === id(WEEK3),
    );
  expect(await linked()).toBe(false);

  await openFromList(page, WEEK3);
  const add = async (title: RegExp, parent: RegExp) => {
    const select = panel(page, title).getByRole("combobox", { name: /prerequisite/i });
    await select.selectOption(id(parent));
    await panel(page, title).getByRole("button", { name: "Add", exact: true }).click();
  };
  await add(WEEK3, WEEK1);
  await expect.poll(linked).toBe(true);

  await page.reload();
  await openFromList(page, WEEK1);
  await add(WEEK1, WEEK3);
  await expect(panel(page, WEEK1)).toContainText("Blocked: that would create a loop.");

  await page.keyboard.press("Escape");
  await openFromList(page, WEEK3);
  await panel(page, WEEK3).getByRole("button", { name: /^Remove .*Orientation/ }).click();
  await expect.poll(linked).toBe(false);
});

test("the graph, its list and an open node have no axe violations in either theme", async ({ page }) => {
  await newLearner(page);
  await openGraph(page);
  // Node labels are cut to fit on the canvas, so they can never contain the full accessible name.
  await expectNoAxeViolations(page, [".g-node"]);
  const list = page.getByRole("region", { name: "List view" });
  if (!(await list.isVisible())) await page.getByRole("button", { name: "List view" }).click();
  await expect(list).toBeVisible();
  await expectNoAxeViolations(page, [".g-node"]);
  await openFromList(page, WEEK1);
  await expectNoAxeViolations(page, [".g-node"]);
});
