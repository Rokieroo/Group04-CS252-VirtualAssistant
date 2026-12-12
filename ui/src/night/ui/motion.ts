/**
 * Motion helpers for code that moves things outside CSS (scrollIntoView, element.animate).
 * CSS motion is switched off by the reduced-motion rule in theme/night.css; these cover the rest.
 */
export const prefersReducedMotion = () =>
  typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** "smooth", or "auto" (a jump) when the learner asked for reduced motion. */
export const scrollBehavior = (): ScrollBehavior => (prefersReducedMotion() ? "auto" : "smooth");
