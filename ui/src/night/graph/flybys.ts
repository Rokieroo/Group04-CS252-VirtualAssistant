// Each pass is one CSS animation. The next pass starts offscreen after a fresh delay.
export function mountFlybys(host: HTMLElement) {
  // Centers stay within 10–90% of the viewport. Each sprite is at most
  // 18vh tall, so a 22-point separation leaves a gap even after resizing.
  const heights = new Map<string, number>();
  const flights = ["shuttle", "meteor"].map((kind) => {
    const el = document.createElement("span");
    el.className = "cyber-flight";
    el.dataset.craft = kind;

    function launch(first = false) {
      const ship = kind === "shuttle";
      const other = heights.get(ship ? "meteor" : "shuttle");
      const lower = other === undefined ? 90 : Math.max(10, other - 22);
      const upper = other === undefined ? 90 : Math.min(90, other + 22);
      // Sample uniformly from the two safe intervals around the other flight.
      const offset = Math.random() * (lower - 10 + 90 - upper);
      const y = 10 + offset + (offset < lower - 10 ? 0 : upper - lower);
      heights.set(kind, y);
      el.style.top = y + "%";
      const seconds = ship ? 15 + Math.random() * 5 : 5 + Math.random() * 2;
      const delay = first ? -seconds * 0.24 : 2 + Math.random() * 3;
      const right = first ? ship : Math.random() < 0.5;
      el.style.animationDuration = seconds + "s";
      el.style.animationDelay = delay + "s";
      el.style.animationDirection = right ? "normal" : "reverse";
      // The shuttle artwork points right. Both celestial objects point left.
      el.style.setProperty("--heading", right === ship ? "1" : "-1");
      el.classList.toggle("next-pass");
    }

    el.onanimationend = () => {
      if (kind !== "shuttle") el.dataset.craft = el.dataset.craft === "meteor" ? "comet" : "meteor";
      launch();
    };
    launch(true);
    host.append(el);
    return el;
  });
  return () => flights.forEach((el) => el.remove());
}
