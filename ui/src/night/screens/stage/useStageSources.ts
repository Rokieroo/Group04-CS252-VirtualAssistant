import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { errorMessage } from "../../../api/backend";
import { nodeSources, type NodeSources, type RankedSource } from "../../../api/materials";
import { fetchNodeResources, searchNodeResources } from "../../../api/resources";
import type { NodeResources, Resource } from "../../../api/types";
import { domainOf, formatGroup } from "./api";

/** One row of the Sources tab, from GET /concepts/{id}/sources or GET …/resources. */
export interface SourceItem {
  key: string;
  /** Resource id for feedback (POST /resources/{id}/feedback). */
  id: string;
  /** source_key for the personal library (pin). */
  sourceKey: string;
  group: "own" | "verified" | "other";
  title: string;
  url: string | null;
  domain: string;
  format: string;
  fmt: "Video" | "Article" | "Interactive";
  minutes: number | null;
  lang: string | null;
  score: number;
  reason: string;
  quote: string;
  institution: string | null;
  license: string | null;
  pages: number[];
  sourceId: string | null;
  pinned: boolean;
}

const TAKEN_DOWN = /removed|taken_down|dead|broken|unavailable|gone/i;
const pct = (s?: number) => Math.round(Math.max(0, Math.min(1, s ?? 0)) * 100);

function fromRanked(s: RankedSource): SourceItem {
  const group = s.kind === "user_material" ? "own" : s.kind === "catalog" && s.verification_status === "verified" ? "verified" : "other";
  return {
    key: "s:" + s.id,
    id: s.id,
    sourceKey: s.id,
    group,
    title: s.title,
    url: s.url,
    domain: group === "own" ? "" : domainOf(s.url) || s.institution || s.provider,
    format: s.format,
    fmt: formatGroup(s.format),
    minutes: s.duration_min ?? null,
    lang: null,
    score: pct(s.score),
    reason: s.reason,
    quote: "",
    institution: s.institution ?? null,
    license: s.license ?? null,
    pages: s.pages ?? [],
    sourceId: s.source_id ?? (s.kind === "user_material" ? s.id : null),
    pinned: s.personal_state === "pinned",
  };
}

export function fromResource(r: Resource): SourceItem {
  return {
    key: "r:" + r.id,
    id: r.id,
    sourceKey: r.id,
    // GET …/resources only returns sources that passed vetting (spec 8.6).
    group: "verified",
    title: r.title,
    url: r.url,
    domain: r.domain || domainOf(r.url),
    format: r.format,
    fmt: formatGroup(r.format),
    minutes: r.duration_min,
    lang: r.language ? r.language.toUpperCase() : null,
    score: pct(r.score),
    reason: r.reason,
    quote: r.evidence_quote,
    institution: null,
    license: null,
    pages: [],
    sourceId: null,
    pinned: r.pinned,
  };
}

export interface StageSources {
  loading: boolean;
  error: string | null;
  items: SourceItem[];
  ownCount: number;
  /** A search job is running and nothing better is known yet. */
  searching: boolean;
  /** The search job kept returning "searching" past the polling cap. */
  timedOut: boolean;
  /** No source passed the quality bar. */
  insufficient: boolean;
  /** A source disappeared from its site since the last search. */
  takenDown: boolean;
  reload: () => void;
  searchAgain: () => Promise<void>;
  /** Swap in a feedback replacement (or drop a hidden source). */
  replace: (key: string, next: Resource | null) => void;
  setPinned: (key: string, pinned: boolean) => void;
}

const POLL_MS = 3000;

/** Sources of one stage: the learner's files, verified catalog sources and other suggestions. */
export function useStageSources(nodeId: string | null, preview: boolean): StageSources {
  const [ranked, setRanked] = useState<NodeSources | null>(null);
  const [found, setFound] = useState<NodeResources | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(Boolean(nodeId));
  const [extra, setExtra] = useState<Resource[]>([]);
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [pins, setPins] = useState<Record<string, boolean>>({});
  const [polls, setPolls] = useState(0);
  const version = useRef(0);
  // Stop polling after ~1 minute to match the "Usually under a minute" notice when a worker stalls.
  const maxPolls = preview ? 1 : 20;

  const load = useCallback(
    async (quiet = false) => {
      if (!nodeId) return;
      const v = ++version.current;
      if (!quiet) setLoading(true);
      const [a, b] = await Promise.allSettled([nodeSources(nodeId), fetchNodeResources(nodeId)]);
      if (v !== version.current) return;
      // A quiet poll that fails keeps what is on screen, like `found` below.
      setRanked((prev) => (a.status === "fulfilled" ? a.value : quiet ? prev : null));
      // A failed status read keeps an accepted search job pending, so the poll limit governs
      // retries; the next successful read replaces it (and ends it when terminal).
      setFound((prev) => (b.status === "fulfilled" ? b.value : prev?.status === "searching" ? prev : null));
      setError((prev) =>
        a.status === "rejected" && b.status === "rejected"
          ? quiet
            ? prev
            : errorMessage(a.reason, "Could not load sources for this stage.")
          : null,
      );
      setLoading(false);
    },
    [nodeId],
  );

  const pollsRef = useRef<Record<string, number>>({});
  const setPollsForNode = useCallback(
    (next: number | ((n: number) => number)) => {
      setPolls((prev) => {
        const value = typeof next === "function" ? next(prev) : next;
        if (nodeId) pollsRef.current[nodeId] = value;
        return value;
      });
    },
    [nodeId],
  );

  useEffect(() => {
    setRanked(null);
    setFound(null);
    setExtra([]);
    setHidden(new Set());
    setPins({});
    setPolls(nodeId ? (pollsRef.current[nodeId] ?? 0) : 0);
    void load();
    return () => {
      ++version.current;
    };
  }, [load, nodeId]);

  const jobRunning = found?.status === "searching" && polls < maxPolls;
  // Preview polls once against demo data that always says "searching": no stall notice there.
  const timedOut = !preview && found?.status === "searching" && !jobRunning;
  useEffect(() => {
    if (!jobRunning) return;
    const t = setTimeout(() => {
      setPollsForNode((n) => n + 1);
      void load(true);
    }, POLL_MS);
    return () => clearTimeout(t);
  }, [jobRunning, polls, load, setPollsForNode]);

  const searchAgain = useCallback(async () => {
    if (!nodeId) return;
    const v = version.current;
    await searchNodeResources(nodeId);
    if (v !== version.current) return;
    setPollsForNode(0);
    setFound((f) => ({ status: "searching", resources: f?.resources ?? [], gaps: f?.gaps ?? [] }));
    await load(true);
  }, [nodeId, load, setPollsForNode]);

  const replace = useCallback((key: string, next: Resource | null) => {
    setHidden((h) => new Set(h).add(key));
    if (next) setExtra((e) => [...e, next]);
  }, []);
  const setPinned = useCallback((key: string, pinned: boolean) => setPins((p) => ({ ...p, [key]: pinned })), []);

  const { items, takenDown } = useMemo(() => {
    const out: SourceItem[] = [];
    const urls = new Set<string>();
    let gone = false;
    for (const s of ranked?.sources ?? []) {
      if (s.personal_state === "hidden") continue;
      if (TAKEN_DOWN.test(s.verification_status ?? "")) {
        gone = true;
        continue;
      }
      out.push(fromRanked(s));
      if (s.url) urls.add(s.url);
    }
    for (const r of [...(found?.resources ?? []), ...extra]) {
      if (r.url && urls.has(r.url)) continue;
      urls.add(r.url);
      out.push(fromResource(r));
    }
    const list = out
      .filter((i) => !hidden.has(i.key))
      .map((i) => (i.key in pins ? { ...i, pinned: pins[i.key] } : i))
      .sort((a, b) => Number(b.pinned) - Number(a.pinned) || b.score - a.score);
    return { items: list, takenDown: gone };
  }, [ranked, found, extra, hidden, pins]);

  const insufficient = !items.some((i) => i.group !== "own") && (ranked?.status === "insufficient" || found?.status === "insufficient");
  return {
    loading,
    error,
    items,
    ownCount: items.filter((i) => i.group === "own").length,
    searching: jobRunning,
    timedOut,
    insufficient: insufficient && !items.length && !timedOut,
    takenDown,
    reload: () => void load(),
    searchAgain,
    replace,
    setPinned,
  };
}
