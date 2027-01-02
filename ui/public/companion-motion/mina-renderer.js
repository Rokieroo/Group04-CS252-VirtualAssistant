// Precomputed opaque crop boxes (alpha >= 95) for the shipped 1254x1254 WebP sheets
// (verified exact pixel match with the original PNGs), avoiding 4x full-sheet
// getImageData pixel scans on the main thread every visit.
const STATIC_CROPS = {
  "mina-sprites.webp": {
    width: 1254,
    height: 1254,
    boxes: [
      { left: 131, top: 9, width: 384, height: 599 },
      { left: 102, top: 9, width: 384, height: 598 },
      { left: 131, top: 18, width: 390, height: 593 },
      { left: 60, top: 60, width: 469, height: 545 },
    ],
  },
  "mina-idle-sprites.webp": {
    width: 1254,
    height: 1254,
    boxes: [
      { left: 151, top: 7, width: 371, height: 608 },
      { left: 111, top: 58, width: 372, height: 558 },
      { left: 146, top: 40, width: 386, height: 570 },
      { left: 108, top: 41, width: 383, height: 569 },
    ],
  },
  "mina-lift-sprites.webp": {
    width: 1254,
    height: 1254,
    boxes: [
      { left: 160, top: 14, width: 337, height: 585 },
      { left: 136, top: 16, width: 342, height: 570 },
      { left: 163, top: 21, width: 343, height: 586 },
      { left: 140, top: 21, width: 340, height: 587 },
    ],
  },
};

function findSprite(artwork, column, row, knownBox) {
  const width = Math.floor(artwork.naturalWidth / 2);
  const height = Math.floor(artwork.naturalHeight / 2);
  const tile = document.createElement("canvas");
  tile.width = width;
  tile.height = height;
  const tilePen = tile.getContext("2d", knownBox ? undefined : { willReadFrequently: true });
  tilePen.drawImage(artwork, column * width, row * height, width, height, 0, 0, width, height);
  if (knownBox) {
    return { image: tile, ...knownBox };
  }
  const { data } = tilePen.getImageData(0, 0, width, height);
  let left = width;
  let right = 0;
  let top = height;
  let bottom = 0;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      if (data[(y * width + x) * 4 + 3] < 95) continue;
      left = Math.min(left, x);
      top = Math.min(top, y);
      right = Math.max(right, x);
      bottom = Math.max(bottom, y);
    }
  }
  if (left > right || top > bottom) throw new Error("Empty animation frame");
  return {
    image: tile,
    left,
    top,
    width: right - left + 1,
    height: bottom - top + 1,
  };
}

const mix = (a, b, progress) => a + (b - a) * progress;
const gait = [0, 1, 2, 1];
export const frameDuration = 190;
export const walkPeriod = 14_400;
const sheetCache = new Map();
function loadSheet(filename) {
  let pending = sheetCache.get(filename);
  if (!pending) {
    const img = new Image();
    img.src = new URL(`./${filename}`, import.meta.url).href;
    pending = img.decode().then(() => {
      const spec = STATIC_CROPS[filename];
      const boxes = spec && img.naturalWidth === spec.width && img.naturalHeight === spec.height
        ? spec.boxes
        : null;
      return [[0, 0], [1, 0], [0, 1], [1, 1]]
        .map(([column, row], i) => findSprite(img, column, row, boxes ? boxes[i] : null));
    }).catch((err) => {
      sheetCache.delete(filename);
      throw err;
    });
    sheetCache.set(filename, pending);
  }
  return pending;
}

const spritesReady = loadSheet("mina-sprites.webp");

function drawSprite(pen, sprite, scale, bottom, direction) {
  pen.save();
  const width = sprite.width * scale;
  const height = sprite.height * scale;
  pen.translate(125, bottom);
  pen.scale(direction, 1);
  pen.drawImage(sprite.image, sprite.left, sprite.top, sprite.width, sprite.height,
    -width / 2, -height, width, height);
  pen.restore();
}

// The chin-rest drawing ends in a purple desk; the portrait stops just above it so
// Mina's arms rest on whatever sits under the canvas (the chat card's top edge).
const DESK_TOP = 498;
const blinkArtwork = new Image();
blinkArtwork.src = new URL("./mina-portrait-blink.webp", import.meta.url).href;
// Same trimmed box as the open-eyed portrait above the desk; only the eyes differ.
const blinkReady = blinkArtwork.decode().then(() => blinkArtwork, () => null);
const BLINK_EVERY = 4300;
const BLINK_LENGTH = 130;
// With reduced motion she neither blinks nor breathes, even if a caller keeps the clock running.
const stillMotion = () =>
  typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

export async function loadMinaRenderer(canvas) {
  const pen = canvas.getContext("2d");
  if (!pen) throw new Error("Mina needs a canvas context");
  const sprites = await spritesReady;
  const blinkImage = await blinkReady;
  const chinRest = { ...sprites[3], height: Math.min(sprites[3].height, DESK_TOP) };
  const blinking = blinkImage && blinkImage.naturalWidth === chinRest.width &&
    blinkImage.naturalHeight === chinRest.height
    ? { image: blinkImage, left: 0, top: 0, width: chinRest.width, height: chinRest.height }
    : null;
  const walking = sprites.slice(0, 3);
  const walkScale = Math.min(
    203 / Math.max(...walking.map(sprite => sprite.width)),
    245 / Math.max(...walking.map(sprite => sprite.height)),
  );

  function drawMina(time, gaitTime, rest, facing, stride) {
    pen.setTransform(2, 0, 0, 2, 0, 0);
    pen.clearRect(0, 0, 250, 320);
    if (!sprites) return;

    const frame = gaitTime / frameDuration;
    const phase = Math.floor(frame) % gait.length;
    const footfall = (1 - Math.cos(frame * Math.PI)) / 2;
    if (rest < .5) {
      const baseline = 287 - 2.8 * footfall * stride;
      drawSprite(pen, sprites[gait[phase]], walkScale, baseline, facing < 0 ? -1 : 1);
    } else {
      const scale = Math.min(236 / chinRest.width, 300 / chinRest.height);
      const still = stillMotion();
      const breathing = still ? 0 : Math.sin(time / 650) * .004 * rest;
      // A quick blink every few seconds, with an occasional double blink.
      const cycle = time % (BLINK_EVERY * 3);
      const blink = blinking && !still && time > 0 && [BLINK_EVERY, BLINK_EVERY * 2, BLINK_EVERY * 3 - 260]
        .some(at => cycle > at - BLINK_LENGTH && cycle <= at);
      // Scale from the bottom edge so breathing never lifts the arms off the card.
      drawSprite(pen, blink ? blinking : chinRest, scale * (.98 + rest * .02 + breathing), 320, -1);
    }
  }

  return drawMina;
}

function makeSeatedBlink(seated, eyesClosed) {
  const image = document.createElement("canvas");
  image.width = seated.image.width;
  image.height = seated.image.height;
  const context = image.getContext("2d");
  context.drawImage(seated.image, 0, 0);

  // Both drawings share this eye strip once their head outlines are aligned.
  // Composite the eyelids onto the seated drawing so the boots never swap frames.
  const eyeStrip = document.createElement("canvas");
  const left = 231;
  const top = 822 - image.height;
  eyeStrip.width = 233;
  eyeStrip.height = 114;
  const eyes = eyeStrip.getContext("2d");
  const dx = eyesClosed.left - seated.left;
  const dy = eyesClosed.top - seated.top;
  eyes.drawImage(eyesClosed.image, left + dx, top + dy, eyeStrip.width, eyeStrip.height,
    0, 0, eyeStrip.width, eyeStrip.height);

  eyes.globalCompositeOperation = "destination-in";
  for (const horizontal of [true, false]) {
    const edge = eyes.createLinearGradient(0, 0, horizontal ? eyeStrip.width : 0, horizontal ? 0 : eyeStrip.height);
    edge.addColorStop(0, "transparent");
    edge.addColorStop(.08, "#000");
    edge.addColorStop(.92, "#000");
    edge.addColorStop(1, "transparent");
    eyes.fillStyle = edge;
    eyes.fillRect(0, 0, eyeStrip.width, eyeStrip.height);
  }
  context.drawImage(eyeStrip, left, top);
  return { ...seated, image };
}

let idleAssetsReady;
function loadIdleAssets() {
  if (!idleAssetsReady) {
    idleAssetsReady = loadSheet("mina-idle-sprites.webp").then((frames) => ({
      frames,
      seatedBlink: makeSeatedBlink(frames[2], frames[3]),
    })).catch((err) => {
      idleAssetsReady = undefined;
      throw err;
    });
  }
  return idleAssetsReady;
}

export async function loadMinaIdleRenderer(canvas) {
  const { frames, seatedBlink } = await loadIdleAssets();
  const pen = canvas.getContext("2d");
  if (!pen) throw new Error("Mina needs a canvas context");
  const standing = frames[0];
  const scale = Math.min(194 / standing.width, 245 / standing.height);

  return (state, elapsed, still) => {
    const blink = !still && elapsed % 3700 > 3585;
    const frame = state === "curious" ? 0 : state === "sitting-down" ? 1 : 2;
    const resting = frame === 2;
    const sprite = resting && blink ? seatedBlink : frames[frame];
    pen.setTransform(2, 0, 0, 2, 0, 0);
    pen.clearRect(0, 0, 250, 320);
    drawSprite(pen, sprite, scale, 287, 1);
  };
}

export const scruffAnchor = { x: 166, y: 158 };

export async function loadMinaLiftRenderer(canvas) {
  const frames = await loadSheet("mina-lift-sprites.webp");
  const carry = frames[0];
  // Position of the pinched collar inside the trimmed first frame.
  const grip = { x: .75, y: .473 };
  const pen = canvas.getContext("2d");
  if (!pen) throw new Error("Mina needs a canvas context");
  const scale = Math.min(
    203 / Math.max(...frames.map(sprite => sprite.width)),
    245 / Math.max(...frames.map(sprite => sprite.height)),
  );

  return (state, time, tilt, still) => {
    pen.setTransform(2, 0, 0, 2, 0, 0);
    pen.clearRect(0, 0, 250, 320);
    if (state !== "dragging") {
      drawSprite(pen, frames[state === "landing" ? 2 : 3], scale, 287, 1);
      return;
    }

    pen.save();
    pen.translate(scruffAnchor.x, scruffAnchor.y);
    if (!still) pen.rotate(tilt + Math.sin(time / 300) * .016);
    const width = carry.width * scale;
    const height = carry.height * scale;
    pen.drawImage(carry.image, carry.left, carry.top, carry.width, carry.height,
      -grip.x * width, -grip.y * height, width, height);
    pen.restore();
  };
}
