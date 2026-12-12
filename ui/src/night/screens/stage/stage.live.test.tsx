// @vitest-environment jsdom
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { renderNight } from "../../test/renderNight";
import Stage from "./Stage";

// Live mode: uploads really go to the server (preview keeps names only).
vi.mock("../../../api/backend", async (orig) => ({ ...(await orig<typeof import("../../../api/backend")>()), backendEnabled: true }));

afterEach(cleanup);

const NODE = { id: "n1", roadmap_id: "r1", type: "topic", kind: "topic", title: "Merge sort", week: 4, resolved_week: 4, status: "available", gate_locked: false, covers: [] };
const ROADMAP = { id: "r1", course_id: "c1", user_id: "u1", title: "CS163", created_at: "2026-11-01T00:00:00Z", nodes: [NODE] };

it("attaches an upload to the stage under the file name the server stored", async () => {
  let uploaded = false;
  const calls: { method: string; path: string; body: unknown }[] = [];
  renderNight(<Stage arg="n1" />, {
    route: "stage",
    api: (method, path, body) => {
      calls.push({ method, path, body });
      if (path === "/me") return { name: "Minh Anh", account_level: "university" };
      if (path === "/courses") return [{ id: "c1", title: "Algorithms", code: "CS163" }];
      if (path === "/courses/c1/roadmaps") return [ROADMAP];
      if (path === "/roadmap-nodes/n1/materials" && method === "GET") return { node_id: "n1", files: [] };
      if (method === "POST" && path === "/courses/c1/sources") {
        uploaded = true;
        // The server sanitises "My notes.pdf" and stores its pages under this name.
        return { file_name: "My_notes.pdf", pages: 1, status: "processed", kind: "material" };
      }
      if (method === "GET" && path === "/courses/c1/sources") return uploaded ? [{ id: "pg1", file_name: "My_notes.pdf", kind: "material", page: 1, text: "x" }] : [];
      if (method === "POST" && path === "/roadmap-nodes/n1/materials") return { ok: true };
      return undefined;
    },
  });
  fireEvent.click(await screen.findByRole("tab", { name: /My files/ }));
  const input = (await screen.findByLabelText("Choose files", { selector: "input" })) as HTMLInputElement;
  await waitFor(() => expect(screen.getByRole("button", { name: "Choose files" }).hasAttribute("disabled")).toBe(false));
  fireEvent.change(input, { target: { files: [new File(["%PDF"], "My notes.pdf", { type: "application/pdf" })] } });
  await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.path === "/roadmap-nodes/n1/materials")?.body).toEqual({ source_id: "pg1" }));
});
