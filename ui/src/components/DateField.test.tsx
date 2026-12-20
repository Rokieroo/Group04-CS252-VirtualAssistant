// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DateField, normalizeDateInput } from "./DateField";

afterEach(cleanup);

function ControlledDateField({
  initial = "",
  label,
  id,
  ariaLabel,
  pickerLabel,
}: {
  initial?: string;
  label?: string;
  id?: string;
  ariaLabel?: string;
  pickerLabel?: string;
}) {
  const [value, setValue] = useState(initial);
  return (
    <div>
      {label && <label htmlFor={id}>{label}</label>}
      <DateField
        id={id}
        value={value}
        onChange={setValue}
        ariaLabel={ariaLabel}
        pickerLabel={pickerLabel}
      />
    </div>
  );
}

describe("normalizeDateInput", () => {
  it("normalizes valid ISO and DD/MM/YYYY dates", () => {
    expect(normalizeDateInput("2026-09-01")).toBe("2026-09-01");
    expect(normalizeDateInput("  2026-09-01  ")).toBe("2026-09-01");
    expect(normalizeDateInput("21/12/2026")).toBe("2026-12-21");
    expect(normalizeDateInput("7/9/2026")).toBe("2026-09-07");
    expect(normalizeDateInput("07.09.2026")).toBe("2026-09-07");
    expect(normalizeDateInput("29/02/2024")).toBe("2024-02-29");
    expect(normalizeDateInput("   ")).toBe("");
  });

  it("preserves raw text instead of producing impossible ISO strings", () => {
    expect(normalizeDateInput("31/02/2026")).toBe("31/02/2026");
    expect(normalizeDateInput("29/02/2025")).toBe("29/02/2025");
    expect(normalizeDateInput("99/99/2026")).toBe("99/99/2026");
    expect(normalizeDateInput("2026-13-45")).toBe("2026-13-45");
    expect(normalizeDateInput("abc")).toBe("abc");
  });
});

describe("DateField", () => {
  it("allows manual YYYY-MM-DD entry without resetting partial keystrokes", async () => {
    const user = userEvent.setup();
    const { container } = render(
      <ControlledDateField id="start-date" label="Start date" />,
    );
    const input = screen.getByLabelText("Start date") as HTMLInputElement;
    await user.type(input, "2026-09-07");
    expect(input.value).toBe("2026-09-07");
    const picker = container.querySelector('input[type="date"]') as HTMLInputElement;
    expect(picker.value).toBe("2026-09-07");
  });

  it("normalizes DD/MM/YYYY to ISO YYYY-MM-DD on blur", async () => {
    const user = userEvent.setup();
    const { container } = render(
      <ControlledDateField id="due-date" label="Due date" />,
    );
    const input = screen.getByLabelText("Due date") as HTMLInputElement;
    await user.type(input, "21/12/2026");
    expect(input.value).toBe("21/12/2026");
    // Picker already receives canonical ISO while typing a valid DD/MM/YYYY date.
    const picker = container.querySelector('input[type="date"]') as HTMLInputElement;
    expect(picker.value).toBe("2026-12-21");

    await user.tab();
    expect(input.value).toBe("2026-12-21");
  });

  it.each(["31/02/2026", "99/99/2026", "2026-13-45", "abc"])(
    "keeps invalid input %s editable and never passes it into the date picker",
    async (raw) => {
      const user = userEvent.setup();
      const { container } = render(
        <ControlledDateField id="bad-date" label="Term start" />,
      );
      const input = screen.getByLabelText("Term start") as HTMLInputElement;
      const picker = container.querySelector('input[type="date"]') as HTMLInputElement;

      await user.type(input, raw);
      fireEvent.blur(input);

      expect(input.value).toBe(raw);
      expect(picker.value).toBe("");
    },
  );

  it("updates value when a date is chosen from the calendar picker", async () => {
    const user = userEvent.setup();
    const { container } = render(
      <ControlledDateField
        id="exam-date"
        label="Exam date"
        pickerLabel="Pick date for Exam date"
      />,
    );
    const input = screen.getByLabelText("Exam date") as HTMLInputElement;
    const picker = container.querySelector('input[type="date"]') as HTMLInputElement;
    const showPicker = vi.fn();
    (picker as HTMLInputElement & { showPicker?: () => void }).showPicker =
      showPicker;

    const btn = screen.getByRole("button", { name: "Pick date for Exam date" });
    await user.click(btn);
    expect(showPicker).toHaveBeenCalledOnce();

    fireEvent.change(picker, { target: { value: "2026-11-15" } });
    expect(input.value).toBe("2026-11-15");
    expect(picker.value).toBe("2026-11-15");
  });

  it("exposes accessible markup without aria-hidden on the button or nested label controls", () => {
    const { container } = render(
      <ControlledDateField
        id="course-start"
        label="Course start date"
        pickerLabel="Chọn ngày cho Ngày bắt đầu môn học"
      />,
    );
    const label = container.querySelector("label")!;
    const input = screen.getByLabelText("Course start date") as HTMLInputElement;
    const btn = screen.getByRole("button", {
      name: "Chọn ngày cho Ngày bắt đầu môn học",
    });

    expect(label.getAttribute("for")).toBe("course-start");
    expect(input.id).toBe("course-start");
    expect(label.contains(input)).toBe(false);
    expect(label.contains(btn)).toBe(false);

    expect(btn.getAttribute("aria-hidden")).toBeNull();
    expect(btn.getAttribute("tabindex")).toBeNull();
    const svg = btn.querySelector("svg");
    expect(svg).toBeTruthy();
    expect(svg?.getAttribute("aria-hidden")).toBe("true");
  });
});
