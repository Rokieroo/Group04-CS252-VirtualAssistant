import { frameDuration, loadMinaIdleRenderer, loadMinaLiftRenderer, loadMinaRenderer, scruffAnchor, walkPeriod } from "./mina-renderer.js";

const canvas = document.querySelector("#mina");
const stage = document.querySelector("#stage");
const actor = document.querySelector("#actor");
const walkButton = document.querySelector("#walk");
const sitOption = document.querySelector("#sit-option");
const restButton = document.querySelector("#rest");
const pauseButton = document.querySelector("#pause");
const optionsButton = document.querySelector("#options");
const options = document.querySelector("#mina-options");
const openChatButton = document.querySelector("#open-chat");
const stopButton = document.querySelector("#stop-walk");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

const ease = (p) => p * p * (3 - 2 * p);
const mix = (a, b, progress) => a + (b - a) * progress;
const leftEdge = .25;
const rightEdge = .75;
const restDuration = 620;
let walkLeft = leftEdge;
let walkRight = rightEdge;
let drawMina;
let drawIdle;
let drawLift;
let menuOrigin;
let press;
let ignoreClick = false;
let drop = { x: .27, lift: 0 };
let droppedAt = 0;
let swing = 0;

let pose = "walk";
let position = .27;
let facing = 1;
let gaitTime = frameDuration;
// Start slightly away from the left turnaround.
let routeTime = Math.acos(.92) * walkPeriod / (2 * Math.PI);
let stride = 0;
let blend = 0;
let motionTime = 0;
let paused = reducedMotion.matches;
let previousTime;
let seatedAt = 0;
let seatedPosition = .27;

function displayPosition() {
  if (pose === "dragging" || pose === "standing") return drop.x;
  return pose === "seated" ? seatedPosition : mix(position, rightEdge, ease(blend));
}

function setPose(next) {
  if (next === "seated" && pose !== "seated") {
    seatedAt = motionTime;
    seatedPosition = displayPosition();
  }
  if (next === "walk" && (pose === "seated" || pose === "standing")) {
    position = displayPosition();
    walkLeft = Math.min(leftEdge, position);
    walkRight = Math.max(rightEdge, position);
    routeTime = Math.acos(1 - 2 * (position - walkLeft) / (walkRight - walkLeft)) * walkPeriod / (2 * Math.PI);
    blend = 0;
    if (facing < 0) routeTime = walkPeriod - routeTime;
  }
  if (next === "rest") drop.lift = 0;
  pose = next;
  const resting = next === "rest";
  stage.dataset.pose = next;
  walkButton.setAttribute("aria-pressed", String(next === "walk"));
  restButton.setAttribute("aria-pressed", String(resting));

  document.querySelector("#pose-title").textContent = {
    walk: "Walk loop", rest: "Chin rest", seated: "Seated idle",
    dragging: "Being carried", standing: "Standing at the drop point",
  }[next];
  document.querySelector("#pose-tip").textContent = {
    walk: "Drag Mina to lift her. Click for options.",
    rest: "Click Mina for options, or choose Walk loop.",
    seated: "Mina stays here while she rests.",
    dragging: "Held at the scruff. Release to set her down here.",
    standing: "Click Mina for options, or drag her again.",
  }[next];
  document.querySelector("#rest-layout").hidden = !resting;
}

function openOptions(event, origin = event.currentTarget) {
  event.preventDefault();
  if (!drawIdle || !options.hidden) return;
  menuOrigin = origin;
  const x = displayPosition();
  stage.dataset.menuSide = x > .5 ? "left" : "right";
  options.hidden = false;
  stopButton.textContent = pose === "seated" || pose === "standing" ? "Resume walking" : "Stop walking";
  sitOption.hidden = pose !== "standing";
  actor.setAttribute("aria-expanded", "true");
  optionsButton.setAttribute("aria-expanded", "true");
  openChatButton.focus();
}

function closeOptions(restoreFocus = true) {
  options.hidden = true;
  delete stage.dataset.menuSide;
  actor.setAttribute("aria-expanded", "false");
  optionsButton.setAttribute("aria-expanded", "false");
  if (restoreFocus) menuOrigin?.focus();
}

function tick(now) {
  const elapsed = Math.min(now - (previousTime ?? now), 100);
  previousTime = now;
  const target = pose === "rest" ? 1 : 0;
  const menuOpen = !options.hidden;
  if (!paused && !menuOpen && !press) {
    motionTime += elapsed;
    blend += Math.sign(target - blend) * Math.min(Math.abs(target - blend), elapsed / restDuration);
    if (pose === "walk" && blend === 0) {
      routeTime = (routeTime + elapsed) % walkPeriod;
      const angle = routeTime / walkPeriod * 2 * Math.PI;
      const velocity = Math.sin(angle);
      position = mix(walkLeft, walkRight, (1 - Math.cos(angle)) / 2);
      facing = velocity < 0 ? -1 : 1;
      stride = Math.abs(velocity);
    }
    if (pose === "walk") gaitTime += elapsed * stride;
  } else if (reducedMotion.matches) {
    blend = target;
  }
  const settled = ease(blend);
  stage.style.setProperty("--x", `${displayPosition() * 100}%`);
  stage.style.setProperty("--lift", `${drop.lift}px`);
  if (pose === "dragging") {
    swing *= Math.exp(-elapsed / 180);
    drawLift("dragging", now, swing, paused);
  } else if (menuOpen) {
    drawIdle("curious", 0, true);
  } else if (pose === "seated") {
    const seatedTime = motionTime - seatedAt;
    drawIdle(seatedTime < 160 && !paused ? "sitting-down" : "seated", seatedTime, paused);
  } else if (pose === "standing") {
    drawLift(!paused && motionTime - droppedAt < 140 ? "landing" : "standing", now, 0, paused);
  } else {
    drawMina(motionTime, gaitTime, settled, facing, stride * (1 - settled));
  }
  requestAnimationFrame(tick);
}

function setPaused(value) {
  paused = value;
  pauseButton.setAttribute("aria-pressed", String(value));
  pauseButton.textContent = value ? "Resume motion" : "Pause motion";
}
walkButton.onclick = () => { closeOptions(false); setPose("walk"); if (paused) blend = 0; };
function resumeWalking() {
  walkButton.click();
  if (!reducedMotion.matches) setPaused(false);
}
restButton.onclick = () => { closeOptions(false); setPose("rest"); if (paused) blend = 1; };
actor.addEventListener("pointerdown", event => {
  if (!drawLift || !event.isPrimary || event.button !== 0) return;
  ignoreClick = false;
  // Read the displayed position rather than advancing the walk before taking hold.
  press = {
    id: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    originX: displayPosition(),
    originalLift: drop.lift,
    originalPose: pose,
    lastX: event.clientX,
    dragging: false,
  };
});
actor.addEventListener("pointermove", event => {
  if (press?.id !== event.pointerId) return;
  const dx = event.clientX - press.startX;
  const dy = event.clientY - press.startY;
  if (!press.dragging && Math.hypot(dx, dy) < 7) return;
  if (!press.dragging) {
    press.dragging = true;
    swing = 0;
    ignoreClick = true;
    closeOptions(false);
    actor.setPointerCapture(event.pointerId);
    setPose("dragging");
  }
  const stageBounds = stage.getBoundingClientRect();
  const spriteScale = actor.offsetWidth / 250;
  const edge = actor.offsetWidth / 2 / stage.clientWidth;
  const highPoint = Math.max(0, stage.clientHeight - actor.offsetHeight - 26);
  const actorCenter = event.clientX - stageBounds.left - stage.clientLeft - (scruffAnchor.x - 125) * spriteScale;
  const lift = stageBounds.top + stage.clientTop + highPoint + scruffAnchor.y * spriteScale - event.clientY;
  drop = {
    x: Math.max(edge, Math.min(1 - edge, actorCenter / stage.clientWidth)),
    lift: Math.max(0, Math.min(highPoint, lift)),
  };
  // Positive rotation around the scruff makes the lower body trail a pull to the right.
  swing = Math.max(-.065, Math.min(.065, swing + (event.clientX - press.lastX) * .004));
  press.lastX = event.clientX;
});
function releasePress(event, cancelled = false) {
  if (!press || (event && press.id !== event.pointerId)) return;
  const active = press;
  press = undefined;
  if (!active.dragging) {
    if (!cancelled && event?.pointerType === "touch" && actor.contains(event.target)) {
      ignoreClick = true;
      if (options.hidden) openOptions(event, actor);
      else closeOptions();
    }
    return;
  }
  if (cancelled) {
    drop = { x: active.originX, lift: active.originalLift };
    setPose(active.originalPose);
  } else {
    droppedAt = motionTime;
    setPose("standing");
  }
}
window.addEventListener("pointerup", event => releasePress(event));
window.addEventListener("pointercancel", event => releasePress(event, true));
window.addEventListener("blur", () => releasePress(null, true));
actor.onclick = event => {
  if (ignoreClick && event.detail !== 0) {
    ignoreClick = false;
    return;
  }
  if (options.hidden) openOptions(event);
  else closeOptions();
};
actor.addEventListener("keydown", event => {
  if (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) openOptions(event);
});
optionsButton.onclick = event => {
  if (options.hidden) openOptions(event);
  else closeOptions();
};
openChatButton.onclick = () => { closeOptions(); restButton.click(); };
function sitDown() {
  closeOptions(false);
  setPose("seated");
  actor.focus();
}
sitOption.onclick = sitDown;
stopButton.onclick = () => {
  closeOptions();
  if (pose === "seated" || pose === "standing") resumeWalking();
  else setPose("seated");
};
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !options.hidden) closeOptions();
});
document.addEventListener("pointerdown", event => {
  if (!options.hidden && !options.contains(event.target) && !actor.contains(event.target) && !optionsButton.contains(event.target)) {
    closeOptions(false);
  }
});
pauseButton.onclick = () => setPaused(!paused);
reducedMotion.addEventListener("change", event => setPaused(event.matches));
setPaused(paused);
try {
  [drawMina, drawIdle, drawLift] = await Promise.all([
    loadMinaRenderer(canvas), loadMinaIdleRenderer(canvas), loadMinaLiftRenderer(canvas),
  ]);
  requestAnimationFrame(tick);
} catch {
  document.querySelector("#pose-tip").textContent = "Mina’s artwork could not load. Refresh to try again.";
}
