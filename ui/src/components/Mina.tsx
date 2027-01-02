import { useEffect, useEffectEvent, useId, useRef, useState, type RefObject, type PointerEvent as ReactPointerEvent } from "react";
import "./mina.css";

type Pose = "walking" | "dragging" | "standing" | "seated";
type Point = { x: number; y: number };
type Press = {
  id: number; start: Point; origin: { x: number; lift: number }; lastX: number;
  pose: Pose; dragging: boolean;
};
type DrawMina = (time: number, gaitTime: number, rest: number, direction: number, stride: number) => void;
type DrawIdle = (state: "curious" | "sitting-down" | "seated", elapsed: number, still: boolean) => void;
type DrawLift = (state: "dragging" | "landing" | "standing", time: number, tilt: number, still: boolean) => void;
type MinaRenderer = {
  frameDuration: number;
  walkPeriod: number;
  scruffAnchor: Point;
  loadMinaRenderer: (canvas: HTMLCanvasElement) => Promise<DrawMina>;
  loadMinaIdleRenderer: (canvas: HTMLCanvasElement) => Promise<DrawIdle>;
  loadMinaLiftRenderer: (canvas: HTMLCanvasElement) => Promise<DrawLift>;
};

// Walking pace; the gait frames advance with the same step, so feet never slide.
const launcherSpeed = 0.5;
const STORAGE_KEY = "pathly.mina.launcher";
const moduleUrl = new URL(
  `${import.meta.env.BASE_URL}companion-motion/mina-renderer.js`, document.baseURI,
).href;
const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value));
const MENU_HALF_WIDTH = 92;
// Room the options menu needs above Mina.
const MENU_HEIGHT = 158;
const OVERLAP_INTERVAL_MS = 250;
const MODAL_SELECTOR = '.modal:not([hidden]), [role="dialog"][aria-modal="true"]:not([hidden]), dialog[open]';
const INTERACTIVE_SELECTOR =
  'button, a[href], input, select, textarea, label, summary, [role="button"], [role="tab"], [role="radio"], [role="switch"]';

export type HRange = { left: number; right: number };
export type Box = HRange & { top: number; bottom: number };

function findClearWithPad(
  current: number,
  width: number,
  minCenter: number,
  maxCenter: number,
  blockers: readonly HRange[],
  pad: number,
): number | null {
  const half = width / 2 + pad;
  const forbidden = blockers
    .map((b) => ({ start: b.left - half, end: b.right + half }))
    .filter((f) => f.end > minCenter && f.start < maxCenter)
    .sort((a, b) => a.start - b.start);

  const merged: { start: number; end: number }[] = [];
  for (const f of forbidden) {
    const prev = merged[merged.length - 1];
    if (prev && f.start <= prev.end) prev.end = Math.max(prev.end, f.end);
    else merged.push({ ...f });
  }

  const clear: { start: number; end: number }[] = [];
  let cursor = minCenter;
  for (const f of merged) {
    if (f.start >= cursor) clear.push({ start: cursor, end: Math.min(f.start, maxCenter) });
    cursor = Math.max(cursor, f.end);
  }
  if (cursor <= maxCenter) clear.push({ start: cursor, end: maxCenter });

  let best: number | null = null;
  let bestDist = Infinity;
  for (const gap of clear) {
    if (gap.start > gap.end) continue;
    const candidate = clamp(current, gap.start, gap.end);
    const dist = Math.abs(candidate - current);
    if (dist < bestDist) {
      bestDist = dist;
      best = candidate;
    }
  }
  return best;
}

/**
 * Find the nearest horizontal center inside [minCenter, maxCenter] where a box of `width`
 * covers none of `blockers`. Returns `current` if already clear, or `null` if no spot fits.
 */
export function findNearestClearX(
  current: number,
  width: number,
  minCenter: number,
  maxCenter: number,
  blockers: readonly HRange[],
): number | null {
  if (minCenter > maxCenter) return null;
  const clamped = clamp(current, minCenter, maxCenter);
  const half = width / 2;
  if (!blockers.some((b) => clamped + half > b.left && clamped - half < b.right)) return clamped;
  return (
    findClearWithPad(clamped, width, minCenter, maxCenter, blockers, 2) ??
    findClearWithPad(clamped, width, minCenter, maxCenter, blockers, 0)
  );
}

const CENTRE_HALF = 22;
// Room kept around a control while Mina walks, so it is already free when she reaches it:
// she moves between two overlap checks.
const WALKING_LEAD = 28;

/**
 * The part of a control Mina must not cover. A narrow control is protected whole. One at least
 * three times her width (a week row, a full-width answer) keeps plenty of room beside her, so
 * only its middle, where people aim, is protected: otherwise she could never be clicked on a
 * page made of full-width rows.
 */
export function protectedZone<T extends HRange>(control: T, minaWidth: number): T {
  if (control.right - control.left < minaWidth * 3) return control;
  const centre = (control.left + control.right) / 2;
  return { ...control, left: centre - CENTRE_HALF, right: centre + CENTRE_HALF };
}

/**
 * Clip path for Mina's clickable layer: her whole box except the zones of the controls under
 * her. A click on a control reaches it, and the rest of Mina still opens her menu, also when
 * there is no clear spot for her to move to (a phone).
 */
export function hitPath(mina: Box, zones: readonly Box[]): string {
  const box = (l: number, t: number, r: number, b: number) => `M${l} ${t}H${r}V${b}H${l}Z`;
  const width = Math.round(mina.right - mina.left);
  const height = Math.round(mina.bottom - mina.top);
  // Even-odd holes would fill again where two zones overlap, so each one is a separate row cut.
  const ys = [...new Set([0, height, ...zones.flatMap((z) => [z.top - mina.top, z.bottom - mina.top])]
    .map((y) => Math.round(clamp(y, 0, height))))].sort((a, b) => a - b);
  let d = "";
  for (let i = 0; i + 1 < ys.length; i++) {
    const [top, bottom] = [ys[i], ys[i + 1]];
    const holes = zones
      .filter((z) => z.top - mina.top < bottom && z.bottom - mina.top > top)
      .map((z) => [Math.round(z.left - mina.left), Math.round(z.right - mina.left)])
      .sort((a, b) => a[0] - b[0]);
    let x = 0;
    for (const [l, r] of holes) {
      if (l > x) d += box(x, top, Math.min(l, width), bottom);
      x = Math.max(x, r);
    }
    if (x < width) d += box(x, top, width, bottom);
  }
  return `path("${d || "M0 0Z"}")`;
}

function collectBlockers(
  rail: HTMLElement,
  buttonRect: DOMRect,
  viewport: { width: number; height: number },
): { blockers: Box[]; viewBounds: HRange | null } {
  const view = document.getElementById("view");
  if (!view) return { blockers: [], viewBounds: null };
  const vr = view.getBoundingClientRect();
  const clipLeft = Math.max(0, vr.left);
  const clipRight = Math.min(viewport.width, vr.right);
  const clipTop = Math.max(0, vr.top);
  const clipBottom = Math.min(viewport.height, vr.bottom);
  const viewBounds = clipRight > clipLeft ? { left: clipLeft, right: clipRight } : null;
  if (clipRight <= clipLeft || clipBottom <= clipTop) return { blockers: [], viewBounds };

  const blockers: Box[] = [];
  for (const el of view.querySelectorAll<HTMLElement>(INTERACTIVE_SELECTOR)) {
    if (rail.contains(el)) continue;
    if (el instanceof HTMLInputElement && el.type === "hidden") continue;
    if (el.closest("[hidden], [aria-hidden='true']")) continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0 || (r.width <= 1 && r.height <= 1)) continue;
    const left = Math.max(r.left, clipLeft);
    const right = Math.min(r.right, clipRight);
    const top = Math.max(r.top, clipTop);
    const bottom = Math.min(r.bottom, clipBottom);
    if (right <= left || bottom <= top) continue;
    if (bottom <= buttonRect.top || top >= buttonRect.bottom) continue;
    // Fields inside a collapsed <details> keep a layout box but are not on screen.
    if (typeof el.checkVisibility === "function" && !el.checkVisibility()) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.display === "none" || cs.pointerEvents === "none" || Number(cs.opacity) === 0) continue;
    blockers.push({ left, right, top, bottom });
  }
  return { blockers, viewBounds };
}

/**
 * The window's inner size without its scrollbars: window.innerWidth counts a vertical
 * scrollbar, and with no margin left at the edge Mina would slide under it.
 */
function viewportSize() {
  const root = document.documentElement;
  return { width: root.clientWidth || window.innerWidth, height: window.innerHeight };
}

/**
 * Where Mina may stand: anywhere inside the browser window. x is a percentage of the walking
 * rail (below 0 or above 100 leaves the rail), lift is how far her feet are above the rail.
 */
export function viewportBounds(
  rail: Pick<DOMRect, "left" | "top" | "width">,
  button: { offsetWidth: number; offsetHeight: number },
  viewport: { width: number; height: number } = viewportSize(),
) {
  const halfWidth = button.offsetWidth / 2;
  const toPercent = (px: number) => rail.width ? (px - rail.left) / rail.width * 100 : 50;
  const minX = toPercent(halfWidth);
  const maxX = Math.max(minX, toPercent(viewport.width - halfWidth));
  const minLift = rail.top - viewport.height;
  const maxLift = Math.max(minLift, rail.top - button.offsetHeight);
  return { minX, maxX, minLift, maxLift };
}

/** Open the menu below Mina only when there is too little room above and more room below. */
export function menuOpensBelow(spaceAbove: number, spaceBelow: number) {
  return spaceAbove < MENU_HEIGHT && spaceBelow > spaceAbove;
}

function safeStorageGet(key: string): string | null {
  try {
    return typeof localStorage !== "undefined" ? localStorage.getItem(key) : null;
  } catch {
    return null;
  }
}

function safeStorageSet(key: string, value: string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(key, value);
  } catch {
    // Ignore storage quota or private browsing errors.
  }
}

function readStoredLauncher(): { pose: "walking" | "seated"; x: number } {
  const fallback = { pose: "walking" as const, x: 50 - Math.cos(.4) * 45 };
  try {
    const raw = safeStorageGet(STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as { pose?: unknown; x?: unknown };
    const pose = parsed.pose === "seated" ? "seated" : "walking";
    const x = typeof parsed.x === "number" && Number.isFinite(parsed.x)
      // The rail is narrower than the window, so a spot near an edge sits outside 0-100.
      ? clamp(parsed.x, -100, 200)
      : fallback.x;
    return { pose, x };
  } catch {
    return fallback;
  }
}

function writeStoredLauncher(pose: Pose, x: number) {
  const savedPose = pose === "seated" || pose === "standing" ? "seated" : "walking";
  safeStorageSet(STORAGE_KEY, JSON.stringify({ pose: savedPose, x }));
}

// Where the launcher was when it last unmounted (opening the chat hides it), so
// closing the chat puts Mina back exactly there, height included, for this visit.
let lastLauncher: { pose: "walking" | "seated" | "standing"; x: number; lift: number } | null = null;

/** Tests: forget the in-memory launcher spot so one test's Mina never moves the next one's. */
export function resetLauncherMemory() {
  lastLauncher = null;
}

function rememberedLauncher() {
  // Cleared storage (a fresh visit, a test) also forgets the in-memory spot.
  return safeStorageGet(STORAGE_KEY) ? lastLauncher : null;
}

export function hasStoredLauncher(): boolean {
  return Boolean(safeStorageGet(STORAGE_KEY));
}

export function Mina({
  onOpen, panelLauncher, vi = false, hasSuggestion = false,
  typing = false,
  mood = "neutral",
}: {
  panelLauncher?: RefObject<HTMLButtonElement | null>;
  vi?: boolean;
  hasSuggestion?: boolean;
  onOpen?: () => void;
  typing?: boolean;
  mood?: string;
}) {
  const initialLauncher = useRef<{ pose: Pose; x: number; lift?: number }>(onOpen
    ? rememberedLauncher() ?? readStoredLauncher()
    : { pose: "walking" as const, x: 50 - Math.cos(.4) * 45 });
  const canvas = useRef<HTMLCanvasElement>(null);
  const localLauncher = useRef<HTMLButtonElement>(null);
  const launcher = panelLauncher ?? localLauncher;
  const path = useRef<HTMLDivElement>(null);
  const hit = useRef<HTMLElement>(null);
  const firstOption = useRef<HTMLButtonElement>(null);
  const redraw = useRef<() => void>(null);
  const anchor = useRef<Point>(null);
  const press = useRef<Press>(null);
  const ignoreClick = useRef(false);
  const placement = useRef({ x: initialLauncher.current.x, lift: initialLauncher.current.lift ?? 0 });
  const swing = useRef(0);
  const optionsId = useId();
  const [menu, setMenu] = useState(false);
  const [pose, setPose] = useState<Pose>(initialLauncher.current.pose);
  const readPose = useEffectEvent(() => ({ menu, pose }));
  const [ready, setReady] = useState(false);
  const launcherMode = Boolean(onOpen);
  const currentPose = useRef(pose);
  useEffect(() => { currentPose.current = pose; }, [pose]);
  useEffect(() => {
    if (!launcherMode) return;
    // A cancelled drag replaces placement.current, so read it at unmount time.
    const where = placement;
    return () => {
      const spot = where.current;
      const pose = currentPose.current === "dragging" ? "standing" : currentPose.current;
      lastLauncher = { pose, x: spot.x, lift: spot.lift };
      writeStoredLauncher(pose, spot.x);
    };
  }, [launcherMode]);
  useEffect(() => {
    const surface = canvas.current;
    if (!surface || typeof matchMedia !== "function") return;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const controller = new AbortController();
    let disposed = false;
    let frame = 0;
    let previous: number | undefined;
    let time = 0;
    let gaitTime = 0;
    let poseTime = 0;
    let lastPose: Pose = "walking";
    let direction = 1;
    let angle = Math.acos(clamp(1 - 2 * (placement.current.x - 5) / 90, -1, 1));
    let left = 5;
    let right = 95;

    async function start(surface: HTMLCanvasElement) {
      const renderer: MinaRenderer = await import(/* @vite-ignore */ moduleUrl);
      const [draw, drawIdle, drawLift] = await Promise.all([
        renderer.loadMinaRenderer(surface),
        launcherMode ? renderer.loadMinaIdleRenderer(surface) : undefined,
        launcherMode ? renderer.loadMinaLiftRenderer(surface) : undefined,
      ]);
      if (disposed) return;
      anchor.current = renderer.scruffAnchor;
      if (reduced.matches && !hasStoredLauncher()) placement.current.x = 92;
      gaitTime = renderer.frameDuration;
      setReady(true);

      function paint(now: number) {
        const elapsed = Math.min(now - (previous ?? now), 60);
        previous = now;
        const { menu, pose } = readPose();
        if (pose !== lastPose) {
          poseTime = 0;
          if (pose === "walking") {
            const x = placement.current.x;
            left = Math.min(5, x);
            right = Math.max(95, x);
            angle = Math.acos(clamp(1 - 2 * (x - left) / (right - left), -1, 1));
            if (direction < 0) angle = 2 * Math.PI - angle;
          }
          lastPose = pose;
        }
        const stationary = reduced.matches || Boolean(menu) || Boolean(press.current);
        if (!reduced.matches) {
          time += elapsed;
          if (!menu) poseTime += elapsed;
        }
        if (launcherMode && pose === "walking" && !stationary) {
          const step = elapsed * launcherSpeed;
          angle = (angle + step / renderer.walkPeriod * 2 * Math.PI) % (2 * Math.PI);
          const velocity = Math.sin(angle);
          direction = velocity < 0 ? -1 : 1;
          gaitTime += step * Math.abs(velocity);
          placement.current.x = left + (right - left) * (1 - Math.cos(angle)) / 2;
        }
        const rail = path.current;
        const button = launcher.current;
        if (rail && button) {
          // Keep her inside the window, also after it is resized.
          const box = rail.getBoundingClientRect();
          const viewport = viewportSize();
          const { minX, maxX, minLift, maxLift } = viewportBounds(box, button, viewport);
          if (box.width) placement.current.x = clamp(placement.current.x, minX, maxX);
          placement.current.lift = clamp(placement.current.lift, minLift, maxLift);
          const center = box.left + placement.current.x / 100 * box.width;
          const menuCenter = clamp(center, MENU_HALF_WIDTH + 8, viewport.width - MENU_HALF_WIDTH - 8);
          rail.style.setProperty("--mina-position", `${placement.current.x}%`);
          rail.style.setProperty("--mina-lift", `${placement.current.lift}px`);
          rail.style.setProperty("--mina-menu-left", `${menuCenter - box.left}px`);
          const feet = box.top - placement.current.lift;
          rail.dataset.menuBelow = String(menuOpensBelow(feet - button.offsetHeight, viewport.height - feet));
        }
        if (drawLift && pose === "dragging") {
          swing.current *= Math.exp(-elapsed / 180);
          drawLift("dragging", time, swing.current, reduced.matches);
        } else if (drawIdle && menu) {
          drawIdle("curious", 0, true);
        } else if (drawIdle && pose === "seated") {
          drawIdle(!reduced.matches && poseTime < 160 ? "sitting-down" : "seated", poseTime, reduced.matches);
        } else if (drawLift && pose === "standing") {
          drawLift(!reduced.matches && poseTime < 140 ? "landing" : "standing", time, 0, reduced.matches);
        } else {
          draw(time, gaitTime, launcherMode ? 0 : 1, direction, stationary ? 0 : Math.abs(Math.sin(angle)));
        }
        if (!reduced.matches) frame = requestAnimationFrame(paint);
      }

      const updateMotion = () => {
        cancelAnimationFrame(frame);
        previous = undefined;
        frame = requestAnimationFrame(paint);
      };
      redraw.current = updateMotion;
      reduced.addEventListener("change", updateMotion, { signal: controller.signal });
      window.addEventListener("resize", updateMotion, { signal: controller.signal });
      updateMotion();
    }

    function endPress(event: PointerEvent | undefined, cancelled: boolean) {
      const active = press.current;
      if (!active || (event && active.id !== event.pointerId)) return;
      press.current = null;
      if (!active.dragging) {
        // A touch drag can suppress the browser's next synthesized click.
        if (!cancelled && event?.pointerType === "touch" &&
            event.target instanceof Node && launcher.current?.contains(event.target)) {
          ignoreClick.current = true;
          setMenu(open => !open);
        }
        return;
      }
      if (cancelled) {
        placement.current = active.origin;
        setPose(active.pose);
      } else {
        setPose("standing");
        writeStoredLauncher("standing", placement.current.x);
      }
    }
    if (launcherMode) {
      const listeners = { signal: controller.signal };
      window.addEventListener("pointerup", event => endPress(event, false), listeners);
      window.addEventListener("pointercancel", event => endPress(event, true), listeners);
      window.addEventListener("blur", () => endPress(undefined, true), listeners);
    }
    void start(surface).catch(() => { if (!disposed) setReady(false); });
    return () => {
      disposed = true;
      redraw.current = null;
      controller.abort();
      cancelAnimationFrame(frame);
    };
  }, [launcherMode, launcher]);

  useEffect(() => { redraw.current?.(); }, [menu, pose, typing, mood]);

  // Re-check on scroll, resize and #view DOM changes; while walking also every 250ms, since she
  // moves herself. Skipped while dragged or menu open.
  useEffect(() => {
    if (!launcherMode) return;
    const rail = path.current;
    if (!rail) return;
    if (menu || pose === "dragging") {
      rail.dataset.avoiding = "false";
      return;
    }
    const reduced = typeof matchMedia === "function" ? matchMedia("(prefers-reduced-motion: reduce)") : null;
    let lastClip = "";
    const check = () => {
      if (document.hidden || document.visibilityState === "hidden") return;
      const currentRail = path.current;
      const button = launcher.current;
      if (!currentRail || !button) return;
      const modalOpen = Boolean(document.querySelector(MODAL_SELECTOR));
      currentRail.dataset.behindModal = String(modalOpen);
      if (modalOpen || press.current?.dragging) {
        currentRail.dataset.avoiding = "false";
        return;
      }
      const btnRect = button.getBoundingClientRect();
      if (btnRect.width <= 0 || btnRect.height <= 0) {
        currentRail.dataset.avoiding = "false";
        return;
      }
      const viewport = viewportSize();
      const { blockers, viewBounds } = collectBlockers(currentRail, btnRect, viewport);
      const centerPx = (btnRect.left + btnRect.right) / 2;
      const half = btnRect.width / 2;
      const covers = (b: HRange) => centerPx + half > b.left && centerPx - half < b.right;
      const still = pose !== "walking" || Boolean(reduced?.matches);
      const lead = still ? 0 : WALKING_LEAD;
      const zones = blockers.map((b) => {
        const zone = protectedZone(b, btnRect.width);
        return { ...zone, left: zone.left - lead, right: zone.right + lead };
      });
      // Walking, she only yields while over a protected part. Standing still, she also moves off
      // wide rows when there is a fully clear spot.
      if (!(still ? blockers : zones).some(covers)) {
        currentRail.dataset.avoiding = "false";
        return;
      }
      if (still) {
        const railBox = currentRail.getBoundingClientRect();
        if (railBox.width > 0) {
          const minCenter = viewBounds && viewBounds.right - viewBounds.left >= btnRect.width
            ? Math.max(half, viewBounds.left + half)
            : half;
          const maxCenter = viewBounds && viewBounds.right - viewBounds.left >= btnRect.width
            ? Math.min(viewport.width - half, viewBounds.right - half)
            : Math.max(minCenter, viewport.width - half);
          const target = findNearestClearX(centerPx, btnRect.width, minCenter, maxCenter, blockers)
            ?? findNearestClearX(centerPx, btnRect.width, minCenter, maxCenter, zones);
          if (target !== null) {
            const { minX, maxX } = viewportBounds(railBox, { offsetWidth: btnRect.width, offsetHeight: btnRect.height }, viewport);
            placement.current.x = clamp((target - railBox.left) / railBox.width * 100, minX, maxX);
            currentRail.style.setProperty("--mina-position", `${placement.current.x}%`);
            const menuCenter = clamp(target, MENU_HALF_WIDTH + 8, viewport.width - MENU_HALF_WIDTH - 8);
            currentRail.style.setProperty("--mina-menu-left", `${menuCenter - railBox.left}px`);
            currentRail.dataset.avoiding = "false";
            redraw.current?.();
            return;
          }
        }
      }
      const hitEl = hit.current;
      if (hitEl) {
        const nextClip = hitPath(btnRect, zones);
        if (nextClip !== lastClip) {
          hitEl.style.setProperty("clip-path", nextClip);
          lastClip = nextClip;
        }
      }
      currentRail.dataset.avoiding = "true";
    };

    let raf = 0;
    const scheduleCheck = () => {
      if (raf) return;
      raf = window.requestAnimationFrame(() => {
        raf = 0;
        check();
      });
    };
    let timer = 0;
    const stopTimer = () => {
      if (timer) {
        window.clearInterval(timer);
        timer = 0;
      }
    };
    const startTimer = () => {
      if (pose === "walking" && !reduced?.matches && !document.hidden && !timer) {
        timer = window.setInterval(check, OVERLAP_INTERVAL_MS);
      }
    };
    const onVisibility = () => {
      if (document.hidden || document.visibilityState === "hidden") {
        stopTimer();
      } else {
        scheduleCheck();
        startTimer();
      }
    };
    // Once her drawing has loaded, wait for the frame that gives her its size and saved spot.
    if (ready) scheduleCheck();
    else check();
    startTimer();
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("scroll", scheduleCheck, { passive: true, capture: true });
    window.addEventListener("resize", scheduleCheck, { passive: true });
    let observer: MutationObserver | null = null;
    if (document.body && typeof MutationObserver === "function") {
      observer = new MutationObserver((records) => {
        const currentRail = path.current;
        if (currentRail && records.every((r) => currentRail.contains(r.target))) return;
        scheduleCheck();
      });
      const view = document.getElementById("view");
      if (view) {
        observer.observe(view, {
          childList: true,
          subtree: true,
          attributes: true,
          attributeFilter: ["hidden", "open", "aria-hidden"],
        });
        // Watch direct children of body so portaled modals outside #view still toggle data-behind-modal.
        observer.observe(document.body, { childList: true });
      } else {
        observer.observe(document.body, {
          childList: true,
          subtree: true,
          attributes: true,
          attributeFilter: ["hidden", "open", "aria-hidden"],
        });
      }
    }
    return () => {
      stopTimer();
      document.removeEventListener("visibilitychange", onVisibility);
      if (raf) window.cancelAnimationFrame(raf);
      if (observer) observer.disconnect();
      window.removeEventListener("scroll", scheduleCheck, true);
      window.removeEventListener("resize", scheduleCheck);
    };
  }, [launcherMode, launcher, menu, pose, ready]);

  useEffect(() => {
    if (!menu) return;
    firstOption.current?.focus({ preventScroll: true });
    const dismiss = (event: PointerEvent) => {
      if (event.target instanceof Node && !path.current?.contains(event.target)) setMenu(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setMenu(false);
      launcher.current?.focus({ preventScroll: true });
    };
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", escape);
    };
  }, [menu]);

  function startPress(event: ReactPointerEvent<HTMLButtonElement>) {
    if (!event.isPrimary || event.button !== 0 || !anchor.current) return;
    ignoreClick.current = false;
    press.current = {
      id: event.pointerId, start: { x: event.clientX, y: event.clientY },
      origin: { ...placement.current }, lastX: event.clientX, pose, dragging: false,
    };
  }

  function movePress(event: ReactPointerEvent<HTMLButtonElement>) {
    const active = press.current;
    const rail = path.current?.getBoundingClientRect();
    const grip = anchor.current;
    const button = event.currentTarget;
    if (!active || active.id !== event.pointerId || !rail?.width || !grip) return;
    if (!active.dragging) {
      if (Math.hypot(event.clientX - active.start.x, event.clientY - active.start.y) < 7) return;
      active.dragging = true;
      ignoreClick.current = true;
      swing.current = 0;
      button.setPointerCapture(event.pointerId);
      setMenu(false);
      setPose("dragging");
    }
    const scale = (canvas.current?.offsetWidth || button.offsetWidth) / 250;
    const center = event.clientX - (grip.x - 125) * scale;
    const { minX, maxX, minLift, maxLift } = viewportBounds(rail, button);
    placement.current = {
      x: clamp((center - rail.left) / rail.width * 100, minX, maxX),
      lift: clamp(rail.top - button.offsetHeight + grip.y * scale - event.clientY, minLift, maxLift),
    };
    swing.current = clamp(swing.current + (event.clientX - active.lastX) * .004, -.065, .065);
    active.lastX = event.clientX;
    redraw.current?.();
  }

  function choose(next: "walking" | "seated") {
    setMenu(false);
    setPose(next);
    writeStoredLauncher(next, placement.current.x);
    launcher.current?.focus({ preventScroll: true });
  }

  const picture = <canvas ref={canvas} width={500} height={640} aria-hidden="true" />;
  if (!onOpen) {
    return (
      <div
        className="mina-portrait"
        hidden={!ready}
        aria-hidden="true"
        data-mood={mood}
        data-typing={String(typing)}
      >
        {picture}
      </div>
    );
  }
  const options = vi ? "Tùy chọn Mina" : "Mina’s options";
  const canSit = pose === "standing";
  const continuing = pose !== "walking";
  return (
    <div className="mina-path" ref={path} data-pose={pose} data-seated={pose === "seated"}>
      <button ref={launcher} type="button" className="mina-launcher" data-ready={ready}
        aria-label={options}
        aria-describedby={hasSuggestion ? "mina-notice" : undefined}
        aria-expanded={Boolean(menu)} aria-controls={menu ? optionsId : undefined}
        onContextMenu={event => { event.preventDefault(); setMenu(true); }}
        onKeyDown={event => {
          if (event.key === "ArrowDown" || (event.shiftKey && event.key === "F10")) {
            event.preventDefault();
            setMenu(true);
          }
        }}
        title={vi ? "Nhấn để xem tùy chọn hoặc kéo Mina" : "Click for options or drag Mina"}
        onPointerDown={startPress} onPointerMove={movePress}
        onClick={event => {
          if (ignoreClick.current && event.detail !== 0) {
            ignoreClick.current = false;
            return;
          }
          setMenu(open => !open);
        }}>
        {picture}
        {!ready && <span>{panelLauncher ? "Mina" : options}</span>}
        {hasSuggestion && <i id="mina-notice" className="mina-notice" role="img"
          aria-label={vi ? "Có gợi ý học tập" : "Study suggestion available"} />}
        <i ref={hit} className="mina-hit" aria-hidden="true" />
      </button>
      {menu && <div className="mina-menu" id={optionsId} role="group" aria-label={options}>
        {canSit && <button type="button" onClick={() => choose("seated")}>{vi ? "Ngồi xuống" : "Sit down"}</button>}
        <button ref={firstOption} type="button" onClick={onOpen}>{vi ? "Mở trò chuyện" : "Open chat"}</button>
        <button type="button" onClick={() => choose(continuing ? "walking" : "seated")}>
          {continuing ? (vi ? "Đi tiếp" : "Resume walking") : (vi ? "Dừng lại" : "Stop walking")}
        </button>
      </div>}
    </div>
  );
}
