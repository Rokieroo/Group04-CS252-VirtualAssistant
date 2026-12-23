import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { User } from "../../api";
import { minaAccess } from "./access";

function makeUser(overrides: Partial<User> = {}): User {
  return {
    id: "u1",
    name: "Linh",
    email: "linh@example.com",
    timezone: "Asia/Ho_Chi_Minh",
    personality: "warm",
    role: "student",
    account_level: "university",
    birth_year: 2013,
    girlfriend_access: "confirm",
    companion_mode: "buddy",
    ...overrides,
  };
}

describe("minaAccess", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    // 2031-01-01 01:00 in Asia/Ho_Chi_Minh, still 2030-12-31 18:00 in UTC.
    vi.setSystemTime(new Date("2030-12-31T18:00:00Z"));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("uses the learner's profile timezone year (Asia/Ho_Chi_Minh vs UTC)", () => {
    expect(minaAccess(makeUser({ timezone: "Asia/Ho_Chi_Minh", birth_year: 2013 }))).toBe(
      "confirm",
    );
    expect(minaAccess(makeUser({ timezone: "UTC", birth_year: 2013 }))).toBe("hidden");
  });

  it("falls back to the UTC year when the timezone is invalid or missing", () => {
    expect(minaAccess(makeUser({ timezone: "Not/A_Real_Zone", birth_year: 2013 }))).toBe(
      "hidden",
    );
    expect(
      minaAccess(
        makeUser({
          timezone: "Not/A_Real_Zone",
          birth_year: 2012,
          girlfriend_access: "available",
        }),
      ),
    ).toBe("available");
    expect(minaAccess(makeUser({ timezone: "", birth_year: 2013 }))).toBe("hidden");
    expect(
      minaAccess(makeUser({ timezone: "", birth_year: 2012, girlfriend_access: "available" })),
    ).toBe("available");
  });

  it("keeps existing account-level and server authority guards", () => {
    expect(minaAccess(undefined)).toBe("hidden");
    expect(minaAccess(makeUser({ account_level: "k12", birth_year: 2000 }))).toBe("hidden");
    expect(minaAccess(makeUser({ birth_year: null }))).toBe("hidden");
    expect(
      minaAccess(makeUser({ birth_year: 2000, girlfriend_mode_allowed: false })),
    ).toBe("hidden");
    expect(
      minaAccess(makeUser({ birth_year: 2000, girlfriend_access: undefined })),
    ).toBe("hidden");
  });
});
