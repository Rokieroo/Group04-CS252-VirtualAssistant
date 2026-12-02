// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { SyllabusUpload } from "./SyllabusUpload";

afterEach(cleanup);

it("names the opened course and accepts .txt files (#290)", () => {
  render(
    <SyllabusUpload busy={false} mock={false} courseName="General Physics II" onUpload={() => {}} />,
  );
  expect(screen.getByLabelText("Course name")).toHaveProperty("value", "General Physics II");
  expect(screen.getByLabelText("Syllabus file").getAttribute("accept")).toContain(".txt");
});
