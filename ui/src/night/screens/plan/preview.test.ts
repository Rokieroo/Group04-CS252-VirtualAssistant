// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it } from "vitest";
import { installSampleTransport } from "../../../api/backend";
import { fileInventory } from "../../../api/courseFiles";
import { installPreview } from "../../data/preview";
import "../program/preview";
import "./preview";
import { uploadMaterial } from "./api";

beforeEach(() => {
  sessionStorage.clear();
  installPreview();
});
afterEach(() => {
  installSampleTransport();
  sessionStorage.clear();
});

it.each([
  ["00000000-0000-0000-0000-000100000000", [["Practice.txt", 1, 1]]],
  ["crs_cs161", []],
])("lists %s's files with those added in preview (#635)", async (course, recorded) => {
  const list = async () => (await fileInventory("/courses/" + course)).files.map((f) => [f.file_name, f.exercise_count, f.stages.length]);
  expect(await list()).toEqual(recorded);
  await uploadMaterial(course, new File(["x"], "notes.pdf"));
  expect(await list()).toEqual([...recorded, ["notes.pdf", 0, 0]]);
});
