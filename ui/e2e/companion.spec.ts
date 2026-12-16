import { test, expect } from "@playwright/test";
import { k12MinorBirthYear, trackPageErrors } from "./helpers";

test("Companion & K-12 safety: <18 hides girlfriend mode and Mina replies in Vietnamese (#318)", async ({ page }) => {
  const errors = trackPageErrors(page);
  await page.addInitScript((birthYear) => {
    sessionStorage.setItem(
      "pathly.night.preview",
      JSON.stringify({
        me: {
          account_level: "k12",
          birth_year: birthYear,
          girlfriend_access: "hidden",
          companion_mode: "buddy",
        },
      }),
    );
  }, k12MinorBirthYear());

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
