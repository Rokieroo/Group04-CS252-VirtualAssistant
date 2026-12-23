// Reuse the programme's node variants and positions across light and Cyber.
export const stationDefs = `
<linearGradient id="orbital-metal" x2="0" y2="1">
  <stop stop-color="#e1f5ff"/><stop offset=".46" stop-color="#7598da"/><stop offset="1" stop-color="#243761"/>
</linearGradient>
<linearGradient id="orbital-core" x2=".3" y2="1">
  <stop stop-color="#fff"/><stop offset=".5" stop-color="currentColor"/><stop offset="1" stop-color="#175cb7"/>
</linearGradient>
<g id="orbital-deck" stroke="#040c23" stroke-linejoin="round">
  <path fill="#162648" d="M-30-1l9-8h42l9 8v7l-12 7h-36l-12-7Z"/>
  <path fill="url(#orbital-metal)" d="M-30-1l12-10h36l12 10-12 8h-36Z"/>
  <path fill="#172743" d="M-23-1l9-7h28l9 7-9 5h-28Z"/>
  <path fill="#526ea4" d="M-30 0l12 7v5l-12-7ZM30 0L18 7v5l12-7Z"/>
  <path stroke="currentColor" stroke-width="2" d="M-8 10H8"/>
  <path stroke="#ff52ba" d="M-28 3l7 4M28 3l-7 4"/>
  <ellipse cy="-2" rx="12" ry="4" stroke="currentColor" fill="currentColor" fill-opacity=".32"/>
  <ellipse cy="-2" rx="8" ry="2" stroke="#fff" stroke-width=".6" fill="currentColor"/>
</g>
<g id="orbital-spire">
  <path fill="url(#orbital-metal)" stroke="#091434" d="M0 0v-24l5-5v25L3 1Z"/>
  <path stroke="currentColor" d="M1-4v-17"/>
</g>
<g id="cyber-kingdom">
  <use href="#orbital-deck" transform="scale(1.7)"/>
  <use href="#orbital-spire" x="-23" y="-6"/>
  <use href="#orbital-spire" transform="translate(23 -6) scale(-1 1)"/>
  <use href="#orbital-spire" transform="translate(-34 0) scale(1 .66)"/>
  <use href="#orbital-spire" transform="translate(34 0) scale(-1 .66)"/>
  <path fill="url(#orbital-core)" d="M-8 23H8L0 36ZM-34 17h10l-4 9ZM34 17H24l4 9Z"/>
  <g class="orbital-float" stroke="#dcffff" stroke-width=".85">
    <path fill="url(#orbital-core)" d="M0-53l12 22L0-10l-12-21Z"/>
    <path fill="#fff" fill-opacity=".35" d="M0-53v43l-12-21Z"/>
    <path fill="none" d="M-12-31L0-27l12-4"/>
  </g>
  <ellipse cy="-26" rx="36" ry="6" stroke="currentColor" stroke-width="1.6" fill="none"/>
</g>
<g id="cyber-open">
  <use href="#orbital-deck"/>
  <g class="orbital-float" stroke="currentColor" stroke-width="2">
    <rect x="-16" y="-29" width="32" height="21" rx="3" fill="#072439"/>
    <path fill="none" d="M-6-23l-6 5 6 5M6-23l6 5-6 5M2-25l-4 14"/>
  </g>
</g>
<g id="orbital-cube" stroke="currentColor" fill="currentColor" fill-opacity=".2">
  <path d="M0-9l8 4V5L0 9l-8-4V-5Z"/>
  <path fill="none" d="M-8-5L0-1l8-4M0-1V9"/>
</g>
<g id="cyber-stack">
  <use href="#orbital-deck"/>
  <g class="orbital-float">
    <use href="#orbital-cube" x="1" y="-24"/>
    <use href="#orbital-cube" transform="translate(-13 -15) scale(.7)"/>
    <use href="#orbital-cube" transform="translate(14 -11) scale(.55)"/>
  </g>
</g>
<g id="cyber-lock">
  <use href="#orbital-deck"/>
  <g stroke="currentColor" stroke-width="2">
    <path fill="none" d="M-6-19v-5a6 6 0 1 1 12 0v5"/>
    <rect fill="#855114" x="-11" y="-20" width="22" height="16" rx="3"/>
    <path d="M0-14v6"/><circle cy="-14" r="2" fill="#fff"/>
  </g>
</g>`;
