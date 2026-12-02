// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import snapshot from "../demo-data/course.json";
import { sampleRequest } from "./sampleRequest";

type Citation = {
  source_id?: string | null;
  title?: string | null;
  file_name?: string | null;
  page?: number | null;
};

type SourcePage = {
  id: string;
  file_name: string;
  page: number;
  text: string;
};

const responses = snapshot.responses as Record<string, unknown>;

const recordedSources = Object.entries(responses)
  .filter(([key]) => /^GET \/courses\/[^/]+\/sources$/.test(key))
  .flatMap(([, value]) => (Array.isArray(value) ? (value as SourcePage[]) : []));

function expectUsableCitation(citation: Citation, context: string) {
  const name = citation.title || citation.file_name;
  expect(citation.source_id, `${context}: missing source_id`).toBeTruthy();
  expect(name, `${context}: missing file_name/title`).toBeTruthy();
  expect(
    Number.isInteger(citation.page) && (citation.page ?? 0) >= 1,
    `${context}: expected positive integer page`,
  ).toBe(true);
  const matching = recordedSources.find(
    (s) => s.id === citation.source_id && s.page === citation.page,
  );
  expect(matching, `${context}: missing recorded source page`).toBeDefined();
  expect(matching?.text.trim().length).toBeGreaterThan(0);
}

describe("offline sample snapshot citations and server-only actions (#235)", () => {
  it("gives every recorded exercise, hint, answer, and due review a usable citation", () => {
    let checked = 0;

    for (const [key, payload] of Object.entries(responses)) {
      if (key.endsWith("/exercises")) {
        const { exercises = [] } = payload as {
          exercises?: { id: string; citation?: Citation }[];
        };
        for (const exercise of exercises) {
          expect(exercise.citation).toBeDefined();
          expectUsableCitation(exercise.citation!, `${key} (${exercise.id})`);
          checked++;
        }
      } else if (key.includes("/exercises/") && key.endsWith("/hints")) {
        const hint = payload as { citation?: Citation };
        expect(hint.citation).toBeDefined();
        expectUsableCitation(hint.citation!, key);
        checked++;
      } else if (key.endsWith("/ask")) {
        const ask = payload as { answer?: string; citations?: Citation[] };
        expect(ask.answer).toBeTruthy();
        expect(ask.answer?.startsWith("Exercise 1:")).toBe(false);
        expect(ask.citations?.length).toBeGreaterThan(0);
        ask.citations!.forEach((c, i) => expectUsableCitation(c, `${key}[${i}]`));
        checked++;
      } else if (key === "GET /reviews/due") {
        const cards = payload as { item_id: string; source_id?: string }[];
        expect(cards.length).toBeGreaterThan(0);
        for (const card of cards) {
          expect(card.source_id).toBeTruthy();
          expect(
            recordedSources.some((s) => s.id === card.source_id && s.text.trim().length > 0),
          ).toBe(true);
          checked++;
        }
      }
    }

    expect(checked).toBeGreaterThan(0);
  });

  it("explains sample-mode limits cleanly for unrecorded server-only actions", async () => {
    for (const [url, body] of [
      ["/api/v1/roadmaps/rm-1/placement", {}],
      ["/api/v1/exercises/ex-1/attempts", { answer: "My free-response answer" }],
    ] as const) {
      const res = await sampleRequest(url, {
        method: "POST",
        body: JSON.stringify(body),
      });
      expect(res.status).toBe(422);
      expect(await res.json()).toEqual({
        detail: "This action requires the connected app. You are viewing sample data.",
      });
    }

    const askKey = Object.keys(responses).find((k) => k.endsWith("/ask"))!;
    const askPath = askKey.split(" ")[1];
    const customAsk = await sampleRequest(`/api/v1${askPath}`, {
      method: "POST",
      body: JSON.stringify({ question: "Custom free-response question" }),
    });
    expect(customAsk.status).toBe(422);
    expect(await customAsk.json()).toEqual({
      detail: "Sample question: Identify the stakeholders in a problem statement.",
    });
  });

  it("persists personal library pin/note edits within the browser session", async () => {
    sessionStorage.clear();
    const askKey = Object.keys(responses).find((k) => k.endsWith("/ask"))!;
    const nodeId = askKey.split("/")[2];
    const nodeSources = responses[`GET /concepts/${nodeId}/sources`] as {
      sources: { id: string }[];
    };
    const sourceKey = nodeSources.sources[0].id;

    const pinRes = await sampleRequest(`/api/v1/concepts/${nodeId}/library`, {
      method: "PATCH",
      body: JSON.stringify({
        source_key: sourceKey,
        state: "pinned",
        note: "Key stakeholders page",
      }),
    });
    expect(pinRes.status).toBe(200);

    const libRes = await sampleRequest("/api/v1/me/library");
    const items = (await libRes.json()) as {
      node_id: string;
      source_key: string;
      state: string;
      note: string;
    }[];
    expect(items).toEqual([
      expect.objectContaining({
        node_id: nodeId,
        source_key: sourceKey,
        state: "pinned",
        note: "Key stakeholders page",
      }),
    ]);
  });

  it("preserves parent/child on /graph and parent_id/child_id on /edges across edge edits", async () => {
    sessionStorage.clear();
    const roadKey = Object.keys(responses).find((k) =>
      /^GET \/roadmaps\/[^/]+$/.test(k),
    )!;
    const root = roadKey.split(" ")[1];
    const seededStrict = (
      responses[`GET ${root}/edges`] as {
        parent_id: string;
        child_id: string;
        kind: string;
      }[]
    ).find((e) => e.kind === "strict")!;

    const delRes = await sampleRequest(
      `/api/v1${root}/graph/edges/${seededStrict.parent_id}/${seededStrict.child_id}`,
      { method: "DELETE" },
    );
    expect(delRes.status).toBe(200);

    const edgesAfterDel = (await (
      await sampleRequest(`/api/v1${root}/edges`)
    ).json()) as { parent_id: string; child_id: string }[];
    const graphAfterDel = (await (
      await sampleRequest(`/api/v1${root}/graph`)
    ).json()) as { edges: { parent: string; child: string }[] };
    expect(
      edgesAfterDel.some(
        (e) =>
          e.parent_id === seededStrict.parent_id &&
          e.child_id === seededStrict.child_id,
      ),
    ).toBe(false);
    expect(
      graphAfterDel.edges.some(
        (e) =>
          e.parent === seededStrict.parent_id &&
          e.child === seededStrict.child_id,
      ),
    ).toBe(false);

    const addRes = await sampleRequest(`/api/v1${root}/graph/edges`, {
      method: "POST",
      body: JSON.stringify({
        parent_id: seededStrict.parent_id,
        child_id: seededStrict.child_id,
        kind: "strict",
      }),
    });
    expect(addRes.status).toBe(200);

    const graphAfterAdd = (await (
      await sampleRequest(`/api/v1${root}/graph`)
    ).json()) as {
      edges: {
        parent?: string;
        child?: string;
        parent_id?: string;
        kind: string;
        origin: string;
      }[];
    };
    const added = graphAfterAdd.edges.find(
      (e) =>
        e.parent === seededStrict.parent_id &&
        e.child === seededStrict.child_id,
    );
    expect(added).toEqual(
      expect.objectContaining({
        parent: seededStrict.parent_id,
        child: seededStrict.child_id,
        kind: "strict",
        origin: "user",
      }),
    );
    expect(added?.parent_id).toBeUndefined();
  });
});
