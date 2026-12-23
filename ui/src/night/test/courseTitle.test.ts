import { expect, it } from "vitest";
import { courseTitle } from "../data/courseTitle";
import { courseHub } from "../graph/data";

it.each([
  ["CS252", "CS252 · Software Engineering", "Software Engineering"],
  ["CS252", "Design · Implementation", "Design · Implementation"],
  ["CS252", "CS252 · Design · Testing", "Design · Testing"],
  ["CS252", "CS101 · Introduction", "CS101 · Introduction"],
  ["CS252", "CS2520 · Introduction", "CS2520 · Introduction"],
  ["CS252", "CS252", "CS252"],
  [null, "Design · Testing", "Design · Testing"],
] as const)("formats %s / %s without losing title text (#638)", (code, title, expected) => {
  const course = { id: "course", code, title };
  expect(courseTitle(course)).toBe(expected);
  const hub = courseHub(course);
  expect(code ? hub.sub : hub.label).toBe(expected);
});
