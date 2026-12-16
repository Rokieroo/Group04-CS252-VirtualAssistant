import { test, expect, type Page } from "@playwright/test";

function trackErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  return errors;
}

test("Companion & K-12 safety: <18 hides girlfriend mode and Mina replies in Vietnamese (#318)", async ({ page }) => {
  const errors = trackErrors(page);
  await page.addInitScript(() => {
    sessionStorage.setItem(
      "pathly.night.preview",
      JSON.stringify({
        me: {
          account_level: "k12",
          birth_year: 2009,
          girlfriend_access: "hidden",
          companion_mode: "buddy",
        },
      }),
    );
  });

  await page.goto("/#settings");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/Cài đặt|Settings/);
  await expect(page.getByText(/Bạn gái|Girlfriend/i)).toHaveCount(0);

  // Open Mina floating launcher menu on #courses (wait for sprite ready), open chat, and ask in Vietnamese.
  await page.goto("/#courses");
  const launcher = page.locator('button.mina-launcher[data-ready="true"]');
  await expect(launcher).toBeVisible({ timeout: 15000 });
  await launcher.click({ force: true });
  await page.getByRole("button", { name: /Mở trò chuyện|Open chat/ }).click();

  const input = page.getByRole("textbox", { name: /Nhắn cho Mina|Message Mina/ });
  await expect(input).toBeVisible();
  await input.fill("Tôi đã học đến đâu rồi?");
  await page.getByRole("button", { name: /^(Gửi|Send)$/ }).click();

  await expect(page.getByText(/Mình đây! Đây là bản xem trước/)).toBeVisible();
  expect(errors).toEqual([]);
});
