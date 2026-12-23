// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CompanionAction } from "../../api";
import { BackendError } from "../../api/backend";
import { applyCompanionAction, type ActionRequester } from "./applyAction";
import { MinaActionCard } from "./MinaActionCard";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const prefAction: CompanionAction = {
  kind: "update_preferences",
  title: "Cập nhật tùy chọn học tập",
  changes: [
    { label: "Giới hạn học mỗi ngày", before: "120 phút", after: "90 phút" },
  ],
  payload: { max_daily_minutes: 90 },
};

const enAction: CompanionAction = {
  kind: "update_profile",
  title: "Update profile",
  changes: [{ label: "Language", before: "Vietnamese", after: "English" }],
  payload: { language: "en" },
};

describe("MinaActionCard", () => {
  it("renders diffs and transitions pending -> applying -> applied without double-applying", async () => {
    let resolveApply!: () => void;
    const onApply = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveApply = resolve;
        }),
    );

    render(<MinaActionCard action={prefAction} language="vi" onApply={onApply} />);
    expect(screen.getByRole("heading", { name: "Cập nhật tùy chọn học tập" })).toBeTruthy();
    expect(screen.getByText("Giới hạn học mỗi ngày")).toBeTruthy();
    expect(screen.getByText("120 phút")).toBeTruthy();
    expect(screen.getByText("90 phút")).toBeTruthy();
    const dd = screen.getByText("120 phút").closest("dd")!;
    expect(dd.hasAttribute("aria-label")).toBe(false);
    expect(dd.querySelector(".sr-only")?.textContent).toBe("từ 120 phút thành 90 phút");
    expect(dd.querySelector(".mina-action-card-before")?.getAttribute("aria-hidden")).toBe("true");
    expect(dd.querySelector(".mina-action-card-after")?.getAttribute("aria-hidden")).toBe("true");

    const applyBtn = screen.getByRole("button", { name: "Áp dụng" });
    // Rapid synchronous double-click must only trigger onApply once.
    fireEvent.click(applyBtn);
    fireEvent.click(applyBtn);
    expect(onApply).toHaveBeenCalledTimes(1);

    const busyBtn = screen.getByRole("button", { name: "Đang áp dụng…" }) as HTMLButtonElement;
    expect(busyBtn.disabled).toBe(true);
    expect(busyBtn.getAttribute("aria-busy")).toBe("true");
    expect((screen.getByRole("button", { name: "Hủy" }) as HTMLButtonElement).disabled).toBe(true);

    resolveApply();
    expect((await screen.findByRole("status")).textContent).toBe("Đã áp dụng");
    expect(screen.queryByRole("button", { name: /Áp dụng|Hủy/ })).toBeNull();
  });

  it("cancels without calling onApply", () => {
    const onApply = vi.fn().mockResolvedValue(undefined);
    render(<MinaActionCard action={enAction} language="en" onApply={onApply} />);

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onApply).not.toHaveBeenCalled();
    expect(screen.getByRole("status").textContent).toBe("Cancelled");
    expect(screen.queryByRole("button", { name: "Apply" })).toBeNull();
  });

  it("shows an accessible error alert on failure and succeeds on Retry", async () => {
    const onApply = vi
      .fn<() => Promise<void>>()
      .mockRejectedValueOnce(new Error("Validation failed"))
      .mockResolvedValueOnce(undefined);

    render(<MinaActionCard action={enAction} language="en" onApply={onApply} />);

    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Validation failed");

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect((await screen.findByRole("status")).textContent).toBe("Applied");
    expect(onApply).toHaveBeenCalledTimes(2);
  });
});

it.each([
  ["en", "Apply", /Raise the daily limit or lower the weekly hours/],
  ["vi", "Áp dụng", /Hãy tăng giới hạn mỗi ngày hoặc giảm số giờ mỗi tuần/],
] as const)("explains a study budget the server refuses in %s (#678)", async (language, apply, copy) => {
  render(<MinaActionCard action={prefAction} language={language}
    onApply={() => Promise.reject(new BackendError(422, "weekly_hours_over_daily_limit"))} />);
  fireEvent.click(screen.getByRole("button", { name: apply }));
  expect((await screen.findByRole("alert")).textContent).toMatch(copy);
});

it("says so when a replan placed no session instead of claiming a new plan", async () => {
  const replan = {
    kind: "replan_schedule", title: "Xếp lại lịch học", changes: [],
    payload: { starts_at: "2030-01-07T00:00:00Z", ends_at: "2030-01-13T00:00:00Z", commit: true },
  } as unknown as CompanionAction;
  const request = vi.fn(async () => ({ entries: [], empty_reason: "no_availability" }));
  render(<MinaActionCard action={replan} language="vi"
    onApply={(action) => applyCompanionAction(action, request as ActionRequester)} />);
  fireEvent.click(screen.getByRole("button", { name: "Áp dụng" }));
  expect((await screen.findByRole("status")).textContent).toContain("chưa có giờ rảnh");
  expect(screen.queryByText("Đã áp dụng")).toBeNull();
});
