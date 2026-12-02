// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { AuthScreen } from "./AuthScreen";

afterEach(cleanup);

function register(birthYear: string) {
  const authenticate = vi.fn(async () => ({ token: "tok" }));
  render(<AuthScreen onAuth={() => {}} authenticate={authenticate} />);
  fireEvent.click(screen.getByRole("button", { name: "No account yet? Register" }));
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "an@school.test" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pass-1234" } });
  fireEvent.change(screen.getByLabelText("Birth year"), { target: { value: birthYear } });
  return authenticate;
}

const consent = () => screen.queryByRole("checkbox", { name: /parent or guardian agrees/ });

it("asks a learner under 18 for parental consent and registers once it is given (#289)", async () => {
  const thisYear = new Date().getUTCFullYear();
  const authenticate = register(String(thisYear - 15));
  fireEvent.click(screen.getByRole("button", { name: "Register" }));
  expect(await screen.findByText(/a parent or guardian must agree/)).toBeTruthy();
  expect(authenticate).not.toHaveBeenCalled();

  fireEvent.click(consent()!);
  fireEvent.click(screen.getByRole("button", { name: "Register" }));
  await vi.waitFor(() => expect(authenticate).toHaveBeenCalledOnce());
  expect(authenticate.mock.calls[0]).toEqual([
    expect.objectContaining({ parentalConsent: true }),
    "register",
  ]);
});

it("does not ask an adult for parental consent", () => {
  register(String(new Date().getUTCFullYear() - 20));
  expect(consent()).toBeNull();
});

it.each(["email", "birth year", "sign-in mode"])(
  "requires fresh consent after changing %s", async (field) => {
    const year = new Date().getUTCFullYear();
    const authenticate = register(String(year - 15));
    fireEvent.click(consent()!);
    if (field === "email") {
      fireEvent.change(screen.getByLabelText("Email"), { target: { value: "other@school.test" } });
    } else if (field === "birth year") {
      const input = screen.getByLabelText("Birth year");
      fireEvent.change(input, { target: { value: String(year - 20) } });
      expect(consent()).toBeNull();
      fireEvent.change(input, { target: { value: String(year - 16) } });
    } else {
      fireEvent.click(screen.getByRole("button", { name: "Already have an account? Sign in" }));
      fireEvent.click(screen.getByRole("button", { name: "No account yet? Register" }));
    }
    expect((consent() as HTMLInputElement).checked).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Register" }));
    expect(authenticate).not.toHaveBeenCalled();

    fireEvent.click(consent()!);
    fireEvent.click(screen.getByRole("button", { name: "Register" }));
    await vi.waitFor(() => expect(authenticate).toHaveBeenCalledOnce());
    expect(authenticate.mock.calls[0]).toEqual([
      expect.objectContaining({ parentalConsent: true }),
      "register",
    ]);
  },
);

it("retains parental consent on an unchanged retry", async () => {
  const year = new Date().getUTCFullYear();
  const authenticate = register(String(year - 15));
  authenticate.mockRejectedValueOnce(new Error("Temporary network error"));
  fireEvent.click(consent()!);
  fireEvent.click(screen.getByRole("button", { name: "Register" }));
  expect(await screen.findByText("Temporary network error")).toBeTruthy();
  expect((consent() as HTMLInputElement).checked).toBe(true);

  fireEvent.click(screen.getByRole("button", { name: "Register" }));
  await vi.waitFor(() => expect(authenticate).toHaveBeenCalledTimes(2));
  expect(authenticate.mock.calls[1]).toEqual([
    expect.objectContaining({ parentalConsent: true }),
    "register",
  ]);
});
