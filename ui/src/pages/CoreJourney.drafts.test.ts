// @vitest-environment jsdom
import { expect, it } from "vitest";
import { forgetSyllabusDrafts } from "./CoreJourney";

it("sign-out forgets every kept syllabus draft and nothing else (#290)", () => {
  sessionStorage.setItem("pathly.syllabusDraft.course-a", "{}");
  sessionStorage.setItem("pathly.syllabusDraft.course-b", "{}");
  sessionStorage.setItem("pathly.session", "token");
  forgetSyllabusDrafts();
  expect(Object.keys(sessionStorage)).toEqual(["pathly.session"]);
});
