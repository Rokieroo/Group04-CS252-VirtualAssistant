// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StageDetails } from "./StageDetails";
import type { RoadmapNode } from "../../api/types";
import { json, stubFetch } from "../../test/fetchStub";

const node: RoadmapNode & { outcome_ids?: string[] } = {
  id: "node-1",
  roadmap_id: "rm-1",
  title: "Derivatives",
  type: "topic",
  kind: "topic",
  week: 3,
  duration_minutes: 60,
  est_minutes: 75,
  due_at: null,
  covers: [],
  outcome_ids: ["CLO1", "CLO2"],
};

beforeEach(() => {
  sessionStorage.setItem("pathly.session", "tok");
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true;
  });
  HTMLDialogElement.prototype.close = vi.fn();
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("StageDetails (#295)", () => {
  it("renders metadata, preview notice when offline, and invokes optional schedule callback", () => {
    const onSchedule = vi.fn();
    render(
      <StageDetails
        node={node}
        live={false}
        onClose={vi.fn()}
        onSchedule={onSchedule}
      />,
    );

    expect(screen.getByRole("heading", { name: "Stage page · Derivatives" })).toBeTruthy();
    expect(screen.getByText("Week 3 · 75 min")).toBeTruthy();
    expect(screen.getByText("Learning outcomes: CLO1, CLO2")).toBeTruthy();
    expect(screen.getByText(/Preview mode does not include verified sources/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Schedule roadmap (S7)" }));
    expect(onSchedule).toHaveBeenCalledOnce();
  });

  it("mounts NodeMaterials when live is true and omits schedule button when unset", async () => {
    stubFetch((path) => {
      if (path.endsWith("/materials")) return json({ node_id: "node-1", files: [] });
      if (path.endsWith("/resources")) return json({ status: "ready", gaps: [], resources: [] });
      if (path.endsWith("/exercise-pointers")) return json({ pointers: [] });
    });

    render(<StageDetails node={node} live={true} onClose={vi.fn()} />);

    expect(screen.queryByRole("button", { name: "Schedule roadmap (S7)" })).toBeNull();
    expect(await screen.findByText("No sources for this stage yet.")).toBeTruthy();
  });
});
