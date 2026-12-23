import { stationDefs } from "./stations";

// Shared SVG artwork for the two illustrated themes.
export type Island = "kingdom" | "open" | "stack" | "lock";

export const islandDefs = `${stationDefs}
<linearGradient id="cliff" x2=".3" y2="1">
  <stop stop-color="#996545"/><stop offset=".56" stop-color="#674560"/><stop offset="1" stop-color="#423774"/>
</linearGradient>
<linearGradient id="grass" x2="0" y2="1">
  <stop stop-color="#efff91"/><stop offset=".52" stop-color="#99dd42"/><stop offset="1" stop-color="#38aa62"/>
</linearGradient>
<linearGradient id="gilt" x2=".4" y2="1">
  <stop stop-color="#fff6a3"/><stop offset=".5" stop-color="#ffc72f"/><stop offset="1" stop-color="#f58024"/>
</linearGradient>
<g id="sky-land">
  <path fill="url(#cliff)" d="M-27 0L-21 9 -14 11 -11 16 -6 15 0 23 5 15 11 17 16 9 21 9 27 0Z"/>
  <path fill="#ffcf89" opacity=".56" d="M-22 3l8 3 3 9-5-6-4-1M-7 6l6 1 1 15M9 6l6-2-5 11"/>
  <path fill="#206d57" d="M-28 0Q-29 5-21 5Q-17 10-10 6Q0 12 9 7Q20 11 21 5Q29 5 28 0Z"/>
  <ellipse rx="28" ry="7" fill="url(#grass)"/>
  <ellipse rx="17" ry="3" fill="#326145" opacity=".45"/>
  <path stroke="#499946" fill="none" d="M-19 2q-2 6 2 10M14 3q5 6 1 10"/>
  <path fill="#bde94f" d="M-28 0q-2-5 3-4 2-6 6 0 5-2 5 4M16 1q1-6 5-4 4-6 6 2"/>
  <path stroke="#fff9ae" stroke-width="2" stroke-linecap="round" d="M-23-1h.1M-18 2h.1M21 1h.1M9 4h.1"/>
</g>
<g id="sky-open">
  <use href="#sky-land"/>
  <path fill="#433280" stroke="#352969" stroke-linejoin="round" d="M-19-3l4-14 15 3 15-3 4 14L0 2Z"/>
  <path fill="#ffce70" d="M-17-5l3-13 14 3 14-3 3 13L0 0Z"/>
  <path fill="#fff9dd" d="M-16-7l3-13Q-4-20 0-15Q6-21 14-20L16-7Q6-8 0-2Q-6-8-16-7"/>
  <path stroke="#dca765" fill="none" d="M0-15V-3M-11-16q5 0 8 3m-9 1q5 0 8 3M11-16q-5 0-8 3m9 1q-5 0-8 3"/>
  <path fill="#ed5364" d="M5-8v9l2-2 2 1v-10"/>
</g>
<g id="sky-stack">
  <use href="#sky-land"/>
  <g transform="rotate(6)">
    <rect x="-16" y="-10" width="32" height="10" rx="3" fill="#244788"/>
    <path fill="#ffe0a0" d="M15-8H-8q-4 3 0 6h23Z"/>
    <path stroke="#ffb839" stroke-width="2" d="M-12-9v8"/>
  </g>
  <g transform="rotate(-8 0 -14)">
    <rect x="-14" y="-21" width="29" height="11" rx="3" fill="#7235ad"/>
    <path fill="#fff5cf" d="M-13-19H7q4 3 0 6h-20Z"/>
    <path stroke="#ffd664" stroke-width="2" d="M11-20v9"/>
    <path fill="#ef5654" d="M-8-16v10l2-2 2 1v-9"/>
  </g>
</g>
<g id="sky-lock">
  <use href="#sky-land"/>
  <path d="M-7-13v-5a7 7 0 0 1 14 0v5" fill="none" stroke="#925227" stroke-width="6"/>
  <path d="M-7-13v-5a7 7 0 0 1 14 0v5" fill="none" stroke="#ffe885" stroke-width="3"/>
  <rect x="-12" y="-16" width="24" height="17" rx="4" fill="url(#gilt)" stroke="#984d22"/>
  <path fill="#433252" d="M-1-7a3 3 0 1 1 2 0l1 5h-4Z"/>
</g>
<g id="sky-tower">
  <path fill="#ffefbd" stroke="#ac6443" stroke-width=".7" d="M-4 0v-14h8V0Z"/>
  <path fill="#d18c61" d="M2 0v-14h2V0Z"/>
  <path fill="#583394" d="M-2-6v-3a2 2 0 0 1 4 0v3Z"/>
  <path fill="#6837b6" d="M-6-14L0-26 6-14Z"/>
  <path fill="#bb85ff" d="M-6-14L0-26 -2-14Z"/>
  <path stroke="#ffb940" d="M-6-14H6M0-25v-3"/>
</g>
<g id="sky-kingdom">
  <use href="#sky-land" transform="scale(1.64 1.3)"/>
  <path fill="#279760" d="M-37 0l6-18 6 18M26 0l7-21 6 21"/>
  <path fill="#93cf39" d="M-34 0l8-23 4 23M22 0l6-16 5 16"/>
  <path fill="#ffb923" d="M0-42v-14c7-4 11 4 19 0-6 12-12 3-19 8"/>
  <use href="#sky-tower" transform="translate(0 -6) scale(1.4)"/>
  <use href="#sky-tower" x="-17"/><use href="#sky-tower" x="17"/>
  <path fill="#ffdf9d" stroke="#a05b37" d="M-13 1v-13L0-24l13 12V1Z"/>
  <path fill="none" stroke="#6c39af" stroke-width="4" d="M-15-11L0-25 15-11"/>
  <path fill="#583258" stroke="#ffba39" stroke-width="2" d="M-6 2v-9a6 6 0 0 1 12 0v9Z"/>
  <circle cy="-17" r="2" fill="#ffb12a"/>
</g>`;

export function setIsland(group: SVGGElement, island?: Island) {
  if (group.dataset.island === island) return;
  group.querySelectorAll(".sky-island, .cyber-station").forEach((el) => el.remove());
  if (!island) {
    delete group.dataset.island;
    return;
  }
  group.dataset.island = island;
  for (const prefix of ["sky", "cyber"]) {
    const art = document.createElementNS("http://www.w3.org/2000/svg", "use");
    art.setAttribute("class", prefix === "sky" ? "sky-island" : "cyber-station");
    art.setAttribute("href", "#" + prefix + "-" + island);
    group.prepend(art);
  }
}
