import { expect, it } from "vitest";
import sample from "../../demo-data/course.json?raw";
import entry from "../screens/entry/preview.ts?raw";
import stage from "../screens/stage/preview.ts?raw";

it("uses only ids of the recorded sample in preview mode (re-export changes them)", () => {
  const ids = [...(entry + stage).matchAll(/00000000-0000-0000-0000-[0-9a-f]{12}/g)].map((m) => m[0]);
  expect(ids.length).toBeGreaterThan(0);
  expect(ids.filter((id) => !sample.includes(id))).toEqual([]);
});
