// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AdminExercisePointers } from "./AdminExercisePointers";
import * as catalogApi from "../api/catalog";
import type { AdminExercisePointer } from "../api/catalog";

const saved: AdminExercisePointer = {
  id: "p1",
  provider: "openstax",
  title: "Introduction to Computer Science",
  url: "https://openstax.org/books/introduction-computer-science/pages/9-review-questions",
  section: "chapter 9",
  exercises: "the Review Questions",
  license: "CC-BY-NC-SA-4.0",
  license_name: "Creative Commons Attribution-NonCommercial-ShareAlike 4.0",
  license_url: null,
  no_ai_ingest: true,
  subjects: ["ct.use-cases"],
  http_status: 404,
  last_checked_at: "2030-01-07T00:00:00Z",
  alive: false,
};

describe("AdminExercisePointers (#227)", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("lists each pointer with its link check and removes one", async () => {
    vi.spyOn(catalogApi, "fetchExercisePointers").mockResolvedValue([saved]);
    const remove = vi.spyOn(catalogApi, "removeExercisePointer").mockResolvedValue();
    render(<AdminExercisePointers />);

    expect(await screen.findByText(/dead link \(404\), hidden/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    await vi.waitFor(() => expect(screen.queryByText(/dead link/)).toBeNull());
    expect(remove).toHaveBeenCalledWith("p1");
  });

  it("keeps the form closed until the list has loaded", async () => {
    let finish: (list: AdminExercisePointer[]) => void = () => {};
    vi.spyOn(catalogApi, "fetchExercisePointers").mockReturnValue(
      new Promise((resolve) => (finish = resolve)),
    );
    render(<AdminExercisePointers />);
    const submit = screen.getByRole("button", { name: "Add pointer" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    finish([]);
    await vi.waitFor(() => expect(submit.disabled).toBe(false));
  });

  it("sends a link and a location only, with the subjects split", async () => {
    vi.spyOn(catalogApi, "fetchExercisePointers").mockResolvedValue([]);
    const add = vi
      .spyOn(catalogApi, "addExercisePointer")
      .mockResolvedValue({ ...saved, alive: true, http_status: null });
    render(<AdminExercisePointers />);

    const type = (label: string, value: string) =>
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    type("Book or course", saved.title);
    type("Exercise page URL", saved.url);
    type("Section", "chapter 9");
    type("Which exercises", "exercises 3-7");
    type("Subjects (comma-separated)", "ct.use-cases, ct.requirements");
    const submit = screen.getByRole("button", { name: "Add pointer" }) as HTMLButtonElement;
    await vi.waitFor(() => expect(submit.disabled).toBe(false));
    fireEvent.click(submit);

    await vi.waitFor(() => expect(add).toHaveBeenCalledTimes(1));
    expect(add.mock.calls[0][0]).toEqual({
      provider: "openstax",
      title: saved.title,
      url: saved.url,
      section: "chapter 9",
      exercises: "exercises 3-7",
      license: "CC-BY-NC-SA-4.0",
      no_ai_ingest: true,
      subjects: ["ct.use-cases", "ct.requirements"],
    });
    expect(await screen.findByText(/link not checked yet/)).toBeTruthy();
  });
});
