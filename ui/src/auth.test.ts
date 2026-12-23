import { describe, expect, it } from "vitest";
import { isMinor, validateAuth, type AuthForm } from "./auth";

const ok: AuthForm = {
  email: "lan@student.hcmus.edu.vn",
  password: "12345678",
  birthYear: "2006",
  level: "university",
};
const now = new Date("2026-10-27");

describe("validateAuth", () => {
  it("accepts a valid registration", () => {
    expect(validateAuth(ok, "register", now)).toEqual({});
  });
  it("rejects an invalid email", () => {
    expect(validateAuth({ ...ok, email: "lan@" }, "register", now).email).toBeTruthy();
  });
  it("rejects a password under 8 characters", () => {
    expect(validateAuth({ ...ok, password: "1234567" }, "login", now).password).toBeTruthy();
  });
  it("rejects birth years outside 1900..current year", () => {
    for (const birthYear of ["1899", "2027", "abc", ""])
      expect(validateAuth({ ...ok, birthYear }, "register", now).birthYear).toBeTruthy();
    expect(validateAuth({ ...ok, birthYear: "1900" }, "register", now)).toEqual({});
    expect(validateAuth({ ...ok, birthYear: "2026" }, "register", now).birthYear).toBeUndefined();
  });
  it("requires parental consent for learners 18 or under by calendar year, as the backend does", () => {
    expect(validateAuth({ ...ok, birthYear: "2008" }, "register", now).parentalConsent).toBeTruthy();
    expect(validateAuth({ ...ok, birthYear: "2008", parentalConsent: true }, "register", now)).toEqual({});
    expect(validateAuth({ ...ok, birthYear: "2007" }, "register", now)).toEqual({});
  });
  it("does not require a birth year to log in", () => {
    expect(validateAuth({ ...ok, birthYear: "" }, "login", now)).toEqual({});
  });
});

it("uses the UTC year at New Year and hides consent for invalid years", () => {
  const beforeUtcMidnight = new Date("2027-01-01T00:15:00+07:00");
  expect(isMinor("2008", beforeUtcMidnight)).toBe(true);
  expect(isMinor("2008", new Date("2027-01-01T00:00:00Z"))).toBe(false);
  expect(isMinor("2009", new Date("2027-01-01T00:00:00Z"))).toBe(true);
  for (const year of ["2027", "2009.5", "1899", ""])
    expect(isMinor(year, beforeUtcMidnight)).toBe(false);
});
