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

function readStoredLauncher(): { pose: "walking" | "seated"; x: number } {
  const fallback = { pose: "walking" as const, x: 50 - Math.cos(.4) * 45 };
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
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
  try {
    const savedPose = pose === "seated" || pose === "standing" ? "seated" : "walking";
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ pose: savedPose, x }));
  } catch {
    // Ignore storage quota or private browsing errors.
  }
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
  try { return localStorage.getItem(STORAGE_KEY) ? lastLauncher : null; } catch { return lastLauncher; }
}

export function Mina({
  onOpen, panelLauncher, k12 = false, hasSuggestion = false,
  typing = false,
  mood = "neutral",
}: {
  panelLauncher?: RefObject<HTMLButtonElement | null>;
  k12?: boolean;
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
      if (reduced.matches && !localStorage.getItem(STORAGE_KEY)) placement.current.x = 92;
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
  const options = k12 ? "Tùy chọn Mina" : "Mina’s options";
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
        title={k12 ? "Nhấn để xem tùy chọn hoặc kéo Mina" : "Click for options or drag Mina"}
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
          aria-label={k12 ? "Có gợi ý học tập" : "Study suggestion available"} />}
      </button>
      {menu && <div className="mina-menu" id={optionsId} role="group" aria-label={options}>
        {canSit && <button type="button" onClick={() => choose("seated")}>{k12 ? "Ngồi xuống" : "Sit down"}</button>}
        <button ref={firstOption} type="button" onClick={onOpen}>{k12 ? "Mở trò chuyện" : "Open chat"}</button>
        <button type="button" onClick={() => choose(continuing ? "walking" : "seated")}>
          {continuing ? (k12 ? "Đi tiếp" : "Resume walking") : (k12 ? "Dừng lại" : "Stop walking")}
        </button>
      </div>}
    </div>
  );
}
