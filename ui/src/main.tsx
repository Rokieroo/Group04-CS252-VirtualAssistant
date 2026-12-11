// Two UIs share this entry. The Night UI (src/night) is the default; the previous UI stays
// available with VITE_UI=classic, and the legacy demo always uses it. Each UI loads only its
// own global CSS, so the two never style each other.
const classic =
  import.meta.env.VITE_UI === "classic" ||
  import.meta.env.VITE_BACKEND_MODE === "legacy-demo";

if (classic) void import("./classicMain");
else void import("./night/main");
