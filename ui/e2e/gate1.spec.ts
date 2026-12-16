import { test, expect } from "@playwright/test";
import { k12MinorBirthYear, trackPageErrors } from "./helpers";

test("Gate 1 (IT/CS): goal -> self-level -> cited entry test -> tiered program map (#318)", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.goto("/?fresh=1");
  await expect(page).toHaveURL(/#start$/);

  await page.getByRole("button", { name: /Start from a goal/ }).click();
  await page.getByLabel("Your goal").fill("Build strong CS fundamentals for backend and algorithms");
  await page.getByRole("button", { name: "Continue" }).click();

  await page.getByRole("radio", { name: /Some experience/ }).click();
  await page.getByRole("button", { name: "Start the test" }).click();

  await expect(page.getByText(/Source: .+ · p\.\d+/)).toBeVisible();
  await page.locator(".en-choice").first().click();
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Not sure" }).click();
  await page.getByRole("button", { name: "Review my answers" }).click();
  await expect(page.getByRole("heading", { name: "Your answers" })).toBeVisible();
  await page.getByRole("button", { name: "See my roadmap" }).click();

  await page.getByRole("button", { name: "Skip animation" }).click();
  await expect(page).toHaveURL(/#program$/, { timeout: 15000 });
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Your roadmap");
  await expect(page.getByRole("heading", { name: /Tier 1 · Foundation/ })).toBeVisible();
  await expect(page.locator("article[data-course]")).toHaveCount(4);
  expect(errors).toEqual([]);
});

test("Gate 1 (K-12 THPT): Vietnamese UI -> goal -> entry test -> program map (#318)", async ({ page }) => {
  const errors = trackPageErrors(page);
  // First trigger ?fresh=1 so its startup reset runs, then apply the K-12 preview profile and reload #start.
  await page.goto("/?fresh=1");
  await expect(page).toHaveURL(/#start$/);
  await page.evaluate((birthYear) => {
    const raw = sessionStorage.getItem("pathly.night.preview");
    const state = raw ? JSON.parse(raw) : {};
    state.fresh = true;
    state.me = { account_level: "k12", birth_year: birthYear, girlfriend_access: "hidden" };
    sessionStorage.setItem("pathly.night.preview", JSON.stringify(state));
  }, k12MinorBirthYear());
  await page.goto("/#start");
  await expect(page).toHaveURL(/#start$/);

  await page.getByRole("button", { name: /Bắt đầu từ một mục tiêu/ }).click();
  await page.getByLabel(/Mục tiêu của bạn/).fill("Ôn tập Lượng giác và Dãy số Toán 11");
  await page.getByRole("button", { name: /Tiếp tục/ }).click();

  await page.getByRole("radio").first().click();
  await page.getByRole("button", { name: /Làm bài kiểm tra/ }).click();

  await expect(page.locator(".en-choice").first()).toBeVisible();
  await page.locator(".en-choice").first().click();
  await page.getByRole("button", { name: /Tiếp tục/ }).click();
  await page.getByRole("button", { name: /Chưa chắc/ }).click();
  await page.getByRole("button", { name: /Xem lại bài làm/ }).click();
  await expect(page.getByRole("heading", { name: "Bài làm của bạn" })).toBeVisible();
  await page.getByRole("button", { name: /Xem lộ trình của mình/ }).click();

  await page.getByRole("button", { name: /Bỏ qua/ }).click();
  await expect(page).toHaveURL(/#program$/, { timeout: 15000 });
  await expect(page.locator("article[data-course]")).toHaveCount(4);
  expect(errors).toEqual([]);
});
