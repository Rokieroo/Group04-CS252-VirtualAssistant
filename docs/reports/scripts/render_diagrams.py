"""Render publication-grade English SVG/HTML diagrams, charts, and screenshot composites.

Uses headless Google Chrome (--force-device-scale-factor=2) for crisp typography and Pillow
for framed screenshot composites. All numeric values are traced verbatim to the Pathly
repository at HEAD 2a5e093 (2026-12-23).
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[3]
ASSETS_DIR = REPO_ROOT / "docs" / "reports" / "assets"
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]


def _find_browser() -> str:
    for path in CHROME_CANDIDATES:
        if os.path.exists(path):
            return path
    raise FileNotFoundError("Chrome or Edge executable not found for headless rendering.")


BROWSER = _find_browser()

BASE_CSS = """
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    background: #ffffff;
    font-family: 'Segoe UI', Arial, sans-serif;
    color: #0f172a;
    -webkit-font-smoothing: antialiased;
  }
  .canvas {
    padding: 20px 24px 18px 24px;
    background: #ffffff;
  }
  .title {
    font-size: 17px;
    font-weight: 700;
    color: #0f172a;
    letter-spacing: -0.01em;
    margin-bottom: 3px;
  }
  .subtitle {
    font-size: 11.5px;
    color: #475569;
    margin-bottom: 14px;
  }
  .source-note {
    margin-top: 10px;
    font-size: 10px;
    color: #64748b;
    border-top: 1px solid #e2e8f0;
    padding-top: 6px;
  }
  code, .mono { font-family: 'Consolas', monospace; }
"""


def render_html(name: str, html_body: str, width: int, height: int) -> Path:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = ASSETS_DIR / name
    doc = f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><style>{BASE_CSS}</style></head>
<body><div class="canvas" style="width:{width}px;height:{height}px;">{html_body}</div></body>
</html>"""
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as tf:
        tf.write(doc)
        tmp_html = tf.name
    try:
        file_url = Path(tmp_html).as_uri()
        cmd = [
            BROWSER,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-sandbox",
            "--force-device-scale-factor=2",
            f"--window-size={width},{height}",
            f"--screenshot={out_path}",
            file_url,
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        if os.path.exists(tmp_html):
            os.unlink(tmp_html)
    print(f"RENDERED {name} ({out_path.stat().st_size // 1024} KB)")
    return out_path


def fig01_architecture() -> None:
    body = """
    <div class="title">Pathly Component &amp; Deployment Architecture (Production Compose &amp; ADR 003)</div>
    <div class="subtitle">Unidirectional two-layer Python architecture (<code>src/app/</code> pure domain vs <code>src/assistant/backend/</code> HTTP/ORM), deployed behind Caddy on an isolated internal network.</div>
    <svg viewBox="0 0 1152 545" width="1152" height="545" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, Arial, sans-serif">
      <defs>
        <marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#475569"/>
        </marker>
        <marker id="arr-ind" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#4f46e5"/>
        </marker>
        <marker id="arr-teal" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#0f766e"/>
        </marker>
      </defs>

      <!-- External Zone: Client -->
      <rect x="8" y="20" width="168" height="210" rx="10" fill="#f8fafc" stroke="#94a3b8" stroke-dasharray="5,4" stroke-width="1.5"/>
      <text x="92" y="42" text-anchor="middle" font-size="11" font-weight="700" fill="#475569">LEARNERS / ADMINS</text>
      <rect x="24" y="60" width="136" height="62" rx="8" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.5"/>
      <text x="92" y="84" text-anchor="middle" font-size="10.2" font-weight="700" fill="#1e1b4b">Browser (Web / Mobile)</text>
      <text x="92" y="102" text-anchor="middle" font-size="10" fill="#4338ca">React 19 · StyleX · Astryx</text>
      <text x="92" y="114" text-anchor="middle" font-size="9.5" fill="#475569">Night UI (default) / Classic</text>

      <rect x="24" y="146" width="136" height="62" rx="8" fill="#fef3c7" stroke="#d97706" stroke-width="1.3"/>
      <text x="92" y="170" text-anchor="middle" font-size="11.2" font-weight="700" fill="#78350f">GitHub Pages / Vercel</text>
      <text x="92" y="187" text-anchor="middle" font-size="9.5" fill="#92400e">Static demo (legacy-demo)</text>
      <text x="92" y="199" text-anchor="middle" font-size="9.5" fill="#92400e">or staging SPA</text>

      <!-- Docker Compose Prod Boundary -->
      <rect x="210" y="12" width="710" height="518" rx="12" fill="#f1f5f9" stroke="#1e293b" stroke-width="1.8"/>
      <text x="228" y="34" font-size="11.5" font-weight="700" fill="#0f172a">DOCKER COMPOSE PRODUCTION (deploy/docker-compose.prod.yml)</text>
      <text x="902" y="34" text-anchor="end" font-size="10" fill="#475569">Public ports: 80 / 443 / 443(udp)</text>

      <!-- Reverse Proxy: Caddy -->
      <rect x="230" y="54" width="165" height="175" rx="9" fill="#0f172a" stroke="#0f172a"/>
      <text x="312" y="78" text-anchor="middle" font-size="12.5" font-weight="700" fill="#f8fafc">web · Caddy Proxy</text>
      <text x="312" y="96" text-anchor="middle" font-size="10" fill="#94a3b8">TLS / ACME Let's Encrypt</text>
      <rect x="244" y="110" width="137" height="104" rx="6" fill="#1e293b"/>
      <text x="253" y="128" font-size="9.5" fill="#e2e8f0">• encode zstd gzip</text>
      <text x="253" y="144" font-size="9.5" fill="#e2e8f0">• HSTS, nosniff, DENY</text>
      <text x="253" y="160" font-size="9.5" fill="#e2e8f0">• Referrer &amp; Permissions</text>
      <text x="253" y="176" font-size="9.5" fill="#a5b4fc">• /assets/* immutable 1y</text>
      <text x="253" y="192" font-size="9.5" fill="#5eead4">• /api/* → api:8000</text>
      <text x="253" y="206" font-size="9.5" fill="#fcd34d">• SPA fallback index.html</text>

      <!-- Internal Network Box -->
      <rect x="422" y="50" width="480" height="464" rx="10" fill="#ffffff" stroke="#64748b" stroke-dasharray="6,4" stroke-width="1.3"/>
      <text x="438" y="70" font-size="10.2" font-weight="700" fill="#475569">INTERNAL NETWORK (internal: true — DB/API not exposed to host)</text>

      <!-- API Server Container -->
      <rect x="440" y="84" width="444" height="196" rx="9" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.6"/>
      <text x="456" y="106" font-size="11.2" font-weight="700" fill="#1e1b4b">api · FastAPI + Uvicorn (4 workers, pool 6+4=10)</text>
      <text x="870" y="106" text-anchor="end" font-size="9.5" font-weight="600" fill="#4338ca">role: pathly_app</text>

      <!-- Layer 1: backend -->
      <rect x="456" y="118" width="412" height="66" rx="6" fill="#ffffff" stroke="#6366f1" stroke-width="1.2"/>
      <text x="468" y="136" font-size="10.5" font-weight="700" fill="#312e81">HTTP / Infrastructure Layer — src/assistant/backend/ (ADR 003)</text>
      <text x="468" y="152" font-size="9.3" fill="#334155">17 OpenAPI tags (117 paths, 139 ops) · Bearer SHA-256 · Argon2id (t=2, 19 MiB, p=1)</text>
      <text x="468" y="166" font-size="9.3" fill="#334155">Rate Limit (429) · Graph ETag · CatalogCache snapshot · SQLAlchemy ORM · services.py</text>

      <!-- Unidirectional arrow -->
      <line x1="662" y1="184" x2="662" y2="202" stroke="#4f46e5" stroke-width="1.8" marker-end="url(#arr-ind)"/>
      <text x="670" y="196" font-size="9" font-weight="600" fill="#4338ca">one-way call (no fastapi/starlette imports)</text>

      <!-- Layer 2: app domain -->
      <rect x="456" y="204" width="412" height="64" rx="6" fill="#ecfdf5" stroke="#0f766e" stroke-width="1.3"/>
      <text x="468" y="222" font-size="10.5" font-weight="700" fill="#115e59">Pure Domain Layer — src/app/ (AST-enforced by test_layers.py)</text>
      <text x="468" y="238" font-size="9.3" fill="#134e4a">ingest · syllabus · concepts · roadmap · planner (FSRS-6) · retrieval (BM25)</text>
      <text x="468" y="252" font-size="9.3" fill="#134e4a">catalog · vetting · curator · formative (ADR 004 B) · qa · companion · safety · llm</text>

      <!-- Worker Container -->
      <rect x="440" y="300" width="232" height="100" rx="9" fill="#f0fdfa" stroke="#0f766e" stroke-width="1.5"/>
      <text x="556" y="322" text-anchor="middle" font-size="11.5" font-weight="700" fill="#115e59">worker · Background Jobs</text>
      <text x="556" y="338" text-anchor="middle" font-size="9.5" fill="#0f766e">role: pathly_app · pool 2+2=4</text>
      <text x="454" y="356" font-size="9.2" fill="#334155">• 11 @handler job kinds (CAS claim)</text>
      <text x="454" y="370" font-size="9.2" fill="#334155">• search_resources, map_materials</text>
      <text x="454" y="384" font-size="9.2" fill="#334155">• check_links, verify_catalog, prune_sessions</text>

      <!-- Migrate & Backup -->
      <rect x="690" y="300" width="194" height="46" rx="8" fill="#fef3c7" stroke="#d97706" stroke-width="1.3"/>
      <text x="787" y="319" text-anchor="middle" font-size="10.5" font-weight="700" fill="#78350f">migrate (one-shot)</text>
      <text x="787" y="334" text-anchor="middle" font-size="9.2" fill="#92400e">alembic head (54) · pathly_owner</text>

      <rect x="690" y="354" width="194" height="46" rx="8" fill="#f8fafc" stroke="#64748b" stroke-width="1.3"/>
      <text x="787" y="373" text-anchor="middle" font-size="10.5" font-weight="700" fill="#1e293b">backup (daily pg_dump)</text>
      <text x="787" y="388" text-anchor="middle" font-size="9.2" fill="#475569">Retain 7 · custom format</text>

      <!-- PostgreSQL -->
      <rect x="440" y="420" width="444" height="78" rx="9" fill="#1e293b" stroke="#0f172a" stroke-width="1.5"/>
      <text x="458" y="444" font-size="11.8" font-weight="700" fill="#f8fafc">db · PostgreSQL 16-alpine (prod) / 17 (CI) · max_connections = 100</text>
      <text x="458" y="463" font-size="9.5" fill="#cbd5e1">73 tables (72 app + alembic_version) · 81 indexes · 39 CHECK · 94 ON DELETE CASCADE</text>
      <text x="458" y="480" font-size="9.3" fill="#5eead4">pg_stat_statements · catalog_state.version trigger · SQLite WAL parity (local/test)</text>

      <!-- External APIs Zone -->
      <rect x="948" y="54" width="196" height="390" rx="10" fill="#f8fafc" stroke="#94a3b8" stroke-dasharray="5,4" stroke-width="1.5"/>
      <text x="1046" y="76" text-anchor="middle" font-size="11" font-weight="700" fill="#475569">EXTERNAL SERVICES</text>

      <rect x="962" y="92" width="168" height="62" rx="7" fill="#fff1f2" stroke="#e11d48" stroke-width="1.2"/>
      <text x="1046" y="114" text-anchor="middle" font-size="10.8" font-weight="700" fill="#881337">Gemini LLM &amp; Embedding</text>
      <text x="1046" y="130" text-anchor="middle" font-size="9.2" fill="#9f1239">gemini-embedding-001</text>
      <text x="1046" y="143" text-anchor="middle" font-size="9" fill="#64748b">Opt-in · offline fallback</text>

      <rect x="962" y="168" width="168" height="58" rx="7" fill="#fdf4ff" stroke="#a21caf" stroke-width="1.2"/>
      <text x="1046" y="190" text-anchor="middle" font-size="10.8" font-weight="700" fill="#701a75">Companion Chat API</text>
      <text x="1046" y="206" text-anchor="middle" font-size="9.2" fill="#86198f">OpenAI-compatible (separate key)</text>
      <text x="1046" y="218" text-anchor="middle" font-size="9" fill="#64748b">COMPANION_LLM_*</text>

      <rect x="962" y="242" width="168" height="84" rx="7" fill="#f0fdf4" stroke="#16a34a" stroke-width="1.2"/>
      <text x="1046" y="264" text-anchor="middle" font-size="10.8" font-weight="700" fill="#14532d">Search &amp; OER Sources</text>
      <text x="1046" y="280" text-anchor="middle" font-size="9.2" fill="#166534">Serper · YouTube Data API v3</text>
      <text x="1046" y="294" text-anchor="middle" font-size="9.2" fill="#166534">MIT OCW · OpenStax</text>
      <text x="1046" y="308" text-anchor="middle" font-size="9.2" fill="#166534">OpenAlex · Wikipedia</text>

      <rect x="962" y="344" width="168" height="80" rx="7" fill="#fef2f2" stroke="#b91c1c" stroke-width="1.2"/>
      <text x="1046" y="366" text-anchor="middle" font-size="10.5" font-weight="700" fill="#7f1d1d">Outbound Safeguards</text>
      <text x="1046" y="382" text-anchor="middle" font-size="9" fill="#991b1b">• strip_pii before search</text>
      <text x="1046" y="396" text-anchor="middle" font-size="9" fill="#991b1b">• safe_fetch (SSRF, IP pin)</text>
      <text x="1046" y="410" text-anchor="middle" font-size="9" fill="#991b1b">• provider_quota &amp; piracy</text>

      <!-- Connections -->
      <line x1="160" y1="91" x2="228" y2="115" stroke="#4f46e5" stroke-width="1.8" marker-end="url(#arr-ind)"/>
      <text x="193" y="92" text-anchor="middle" font-size="9" font-weight="600" fill="#4338ca">HTTPS</text>

      <line x1="395" y1="145" x2="438" y2="145" stroke="#4f46e5" stroke-width="1.8" marker-end="url(#arr-ind)"/>
      <text x="416" y="137" text-anchor="middle" font-size="8.5" fill="#4338ca">HTTP</text>

      <line x1="556" y1="280" x2="556" y2="298" stroke="#0f766e" stroke-width="1.5" marker-end="url(#arr-teal)" stroke-dasharray="3,2"/>
      <text x="564" y="292" font-size="8.5" fill="#0f766e">enqueue jobs</text>

      <line x1="556" y1="400" x2="556" y2="418" stroke="#334155" stroke-width="1.6" marker-end="url(#arr)"/>
      <line x1="678" y1="280" x2="678" y2="418" stroke="#334155" stroke-width="1.6" marker-end="url(#arr)"/>
      <line x1="787" y1="346" x2="787" y2="418" stroke="#d97706" stroke-width="1.3" marker-end="url(#arr)"/>
      <line x1="835" y1="400" x2="835" y2="418" stroke="#64748b" stroke-width="1.3" marker-end="url(#arr)"/>

      <line x1="884" y1="130" x2="960" y2="124" stroke="#e11d48" stroke-width="1.5" marker-end="url(#arr)"/>
      <line x1="884" y1="175" x2="960" y2="195" stroke="#a21caf" stroke-width="1.5" marker-end="url(#arr)"/>
      <path d="M 672 340 L 681 340 L 681 289 L 960 289" fill="none" stroke="#16a34a" stroke-width="1.6" marker-end="url(#arr)"/>
    </svg>
    <div class="source-note">Source: Synthesized from <code>deploy/docker-compose.prod.yml</code>, <code>deploy/Caddyfile</code>, <code>db/postgres/roles.sql</code>, <code>docs/adr/001–004</code>, <code>tests/test_layers.py</code>, and <code>.github/workflows/ci.yml</code> (HEAD <code>2a5e093</code>).</div>
    """
    render_html("fig01_architecture.png", body, 1200, 645)


def fig02_user_flows() -> None:
    body = """
    <div class="title">Dual Entry Paths (Goal-first &amp; Syllabus-first) and Weekly Study Core Loop</div>
    <div class="subtitle">Converging into a unified three-tab workspace (<code>Roadmap</code> · <code>Library</code> · <code>Schedule</code>) plus the floating <code>Mina</code> companion launcher (<code>pathly-v1</code> contract).</div>
    <svg viewBox="0 0 1152 430" width="1152" height="430" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, Arial, sans-serif">
      <defs>
        <marker id="a2" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#475569"/>
        </marker>
        <marker id="a2i" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#4f46e5"/>
        </marker>
        <marker id="a2t" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#0f766e"/>
        </marker>
      </defs>

      <!-- Track 1: Goal-first -->
      <rect x="8" y="10" width="1136" height="106" rx="10" fill="#eef2ff" stroke="#c7d2fe" stroke-width="1.3"/>
      <text x="24" y="31" font-size="11" font-weight="700" fill="#3730a3">ENTRY PATH 1 · GOAL-FIRST (Self-study by learning goal / no syllabus uploaded)</text>

      <rect x="24" y="45" width="150" height="56" rx="7" fill="#ffffff" stroke="#4f46e5" stroke-width="1.4"/>
      <text x="99" y="69" text-anchor="middle" font-size="11" font-weight="700" fill="#1e1b4b">1. Select Goal</text>
      <text x="99" y="85" text-anchor="middle" font-size="9.5" fill="#475569">IT/CS or K-12 VN</text>

      <rect x="208" y="45" width="150" height="56" rx="7" fill="#ffffff" stroke="#4f46e5" stroke-width="1.4"/>
      <text x="283" y="69" text-anchor="middle" font-size="11" font-weight="700" fill="#1e1b4b">2. Self-Level Check</text>
      <text x="283" y="85" text-anchor="middle" font-size="9.5" fill="#475569">basic / inter / adv</text>

      <rect x="392" y="45" width="175" height="56" rx="7" fill="#ffffff" stroke="#4f46e5" stroke-width="1.4"/>
      <text x="479" y="69" text-anchor="middle" font-size="11" font-weight="700" fill="#1e1b4b">3. Diagnostic Test</text>
      <text x="479" y="85" text-anchor="middle" font-size="9.5" fill="#475569">≤8 Qs · ≥3 Qs to skip course</text>

      <rect x="601" y="45" width="185" height="56" rx="7" fill="#ffffff" stroke="#4f46e5" stroke-width="1.4"/>
      <text x="693" y="69" text-anchor="middle" font-size="11" font-weight="700" fill="#1e1b4b">4. Goal Mapper &amp; Pacing</text>
      <text x="693" y="85" text-anchor="middle" font-size="9.5" fill="#475569">BM25 + rules / optional LLM</text>

      <rect x="820" y="45" width="305" height="56" rx="7" fill="#4f46e5"/>
      <text x="972" y="69" text-anchor="middle" font-size="11.5" font-weight="700" fill="#ffffff">Tiered Program Map (Tier 1 → 2 → 3 → 4)</text>
      <text x="972" y="85" text-anchor="middle" font-size="9.5" fill="#e0e7ff">Lock/unlock state &amp; deadline feasibility warnings</text>

      <line x1="174" y1="73" x2="206" y2="73" stroke="#4f46e5" stroke-width="1.6" marker-end="url(#a2i)"/>
      <line x1="358" y1="73" x2="390" y2="73" stroke="#4f46e5" stroke-width="1.6" marker-end="url(#a2i)"/>
      <line x1="567" y1="73" x2="599" y2="73" stroke="#4f46e5" stroke-width="1.6" marker-end="url(#a2i)"/>
      <line x1="786" y1="73" x2="818" y2="73" stroke="#4f46e5" stroke-width="1.6" marker-end="url(#a2i)"/>

      <!-- Track 2: Syllabus-first -->
      <rect x="8" y="130" width="1136" height="106" rx="10" fill="#f0fdfa" stroke="#99f6e4" stroke-width="1.3"/>
      <text x="24" y="151" font-size="11" font-weight="700" fill="#115e59">ENTRY PATH 2 · SYLLABUS-FIRST (Import course syllabus or multi-course curriculum)</text>

      <rect x="24" y="165" width="150" height="56" rx="7" fill="#ffffff" stroke="#0f766e" stroke-width="1.4"/>
      <text x="99" y="189" text-anchor="middle" font-size="11" font-weight="700" fill="#134e4a">1. Upload / Paste</text>
      <text x="99" y="205" text-anchor="middle" font-size="9.5" fill="#475569">PDF · DOCX · PPTX · Img · TXT</text>

      <rect x="208" y="165" width="160" height="56" rx="7" fill="#ffffff" stroke="#0f766e" stroke-width="1.4"/>
      <text x="288" y="189" text-anchor="middle" font-size="11" font-weight="700" fill="#134e4a">2. 3-Type Classifier</text>
      <text x="288" y="205" text-anchor="middle" font-size="9" fill="#475569">weekly | outcomes | curriculum</text>

      <rect x="402" y="165" width="175" height="56" rx="7" fill="#ffffff" stroke="#0f766e" stroke-width="1.4"/>
      <text x="489" y="189" text-anchor="middle" font-size="11" font-weight="700" fill="#134e4a">3. Preview &amp; Confirm</text>
      <text x="489" y="205" text-anchor="middle" font-size="9.5" fill="#475569">Manual edit · Quote grounding</text>

      <rect x="611" y="165" width="175" height="56" rx="7" fill="#ffffff" stroke="#0f766e" stroke-width="1.4"/>
      <text x="698" y="189" text-anchor="middle" font-size="11" font-weight="700" fill="#134e4a">4. Concept &amp; DAG Builder</text>
      <text x="698" y="205" text-anchor="middle" font-size="9.5" fill="#475569">Cycle-free · Safe diff updates</text>

      <rect x="820" y="165" width="305" height="56" rx="7" fill="#0f766e"/>
      <text x="972" y="189" text-anchor="middle" font-size="11.5" font-weight="700" fill="#ffffff">5-Block Course Roadmap + Knowledge Graph</text>
      <text x="972" y="205" text-anchor="middle" font-size="9.5" fill="#ccfbf1">Course Info · CLO · Content · Assessment · Textbook</text>

      <line x1="174" y1="193" x2="206" y2="193" stroke="#0f766e" stroke-width="1.6" marker-end="url(#a2t)"/>
      <line x1="368" y1="193" x2="400" y2="193" stroke="#0f766e" stroke-width="1.6" marker-end="url(#a2t)"/>
      <line x1="577" y1="193" x2="609" y2="193" stroke="#0f766e" stroke-width="1.6" marker-end="url(#a2t)"/>
      <line x1="786" y1="193" x2="818" y2="193" stroke="#0f766e" stroke-width="1.6" marker-end="url(#a2t)"/>

      <!-- Merge connectors into Core Loop -->
      <line x1="972" y1="101" x2="972" y2="128" stroke="#64748b" stroke-width="1.2" stroke-dasharray="3,2"/>
      <line x1="972" y1="221" x2="972" y2="255" stroke="#334155" stroke-width="1.8" marker-end="url(#a2)"/>

      <!-- Track 3: Weekly Core Loop -->
      <rect x="8" y="257" width="1136" height="162" rx="10" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.5"/>
      <text x="24" y="279" font-size="11" font-weight="700" fill="#0f172a">WEEKLY STUDY CORE LOOP (3 PRIMARY TABS + FLOATING MINA)</text>

      <rect x="28" y="298" width="182" height="72" rx="8" fill="#ffffff" stroke="#334155" stroke-width="1.4"/>
      <text x="119" y="320" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a">Schedule · Today</text>
      <text x="119" y="337" text-anchor="middle" font-size="9.5" fill="#475569">Availability &amp; busy blocks</text>
      <text x="119" y="352" text-anchor="middle" font-size="9.5" fill="#475569">EDF auto-plan &amp; weekly nudge</text>

      <rect x="244" y="298" width="188" height="72" rx="8" fill="#ffffff" stroke="#334155" stroke-width="1.4"/>
      <text x="338" y="320" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a">Roadmap · Stage Study</text>
      <text x="338" y="337" text-anchor="middle" font-size="9.5" fill="#475569">Verified sources (≤5 / stage)</text>
      <text x="338" y="352" text-anchor="middle" font-size="9.5" fill="#475569">Cited Q&amp;A (/ask)</text>

      <rect x="466" y="298" width="194" height="72" rx="8" fill="#ffffff" stroke="#334155" stroke-width="1.4"/>
      <text x="563" y="320" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a">Stage Check &amp; Hints</text>
      <text x="563" y="337" text-anchor="middle" font-size="9.5" fill="#475569">Formative (ADR 004 B) ≥ 80%</text>
      <text x="563" y="352" text-anchor="middle" font-size="9.5" fill="#475569">Unlock next stage (strict/soft)</text>

      <rect x="694" y="298" width="192" height="72" rx="8" fill="#ffffff" stroke="#334155" stroke-width="1.4"/>
      <text x="790" y="320" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a">FSRS-6 Review &amp; Library</text>
      <text x="790" y="337" text-anchor="middle" font-size="9.5" fill="#475569">Stability / Retrievability</text>
      <text x="790" y="352" text-anchor="middle" font-size="9.5" fill="#475569">Saved sources &amp; personal files</text>

      <rect x="920" y="298" width="204" height="72" rx="8" fill="#1e293b"/>
      <text x="1022" y="320" text-anchor="middle" font-size="11" font-weight="700" fill="#f8fafc">Insights &amp; Mina Companion</text>
      <text x="1022" y="337" text-anchor="middle" font-size="9.5" fill="#cbd5e1">Adaptive roadmap proposals</text>
      <text x="1022" y="352" text-anchor="middle" font-size="9.5" fill="#a5b4fc">Story scenes &amp; achievements</text>

      <line x1="210" y1="334" x2="242" y2="334" stroke="#334155" stroke-width="1.6" marker-end="url(#a2)"/>
      <line x1="432" y1="334" x2="464" y2="334" stroke="#334155" stroke-width="1.6" marker-end="url(#a2)"/>
      <line x1="660" y1="334" x2="692" y2="334" stroke="#334155" stroke-width="1.6" marker-end="url(#a2)"/>
      <line x1="886" y1="334" x2="918" y2="334" stroke="#334155" stroke-width="1.6" marker-end="url(#a2)"/>

      <!-- Feedback loop arrow -->
      <path d="M 1022 370 L 1022 400 L 119 400 L 119 372" fill="none" stroke="#4f46e5" stroke-width="1.5" stroke-dasharray="5,3" marker-end="url(#a2i)"/>
      <text x="570" y="395" text-anchor="middle" font-size="9.5" font-weight="600" fill="#4338ca">Adaptive feedback loop: score &lt;60% or Δ≥20 pts → personalized roadmap proposal &amp; replanning</text>
    </svg>
    <div class="source-note">Source: <code>docs/contracts/pathly-v1.md</code>, <code>src/app/onboarding/diagnostic.py</code>, <code>src/app/roadmap/gating.py</code>, <code>src/app/roadmap/personalize.py</code>, and <code>src/app/planner/fsrs.py</code>. Current stage pass threshold in source code is <code>PASS_THRESHOLD_PCT = 80</code>.</div>
    """
    render_html("fig02_user_flows.png", body, 1200, 520)


def _erd_box(x: int, y: int, w: int, title: str, color: str, fields: list[str]) -> str:
    h = 28 + len(fields) * 14 + 8
    rows = "".join(
        f'<text x="{x+9}" y="{y+39+i*14}" font-size="9.2" font-family="Consolas, monospace" fill="#1e293b">{f}</text>'
        for i, f in enumerate(fields)
    )
    return (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#ffffff" stroke="{color}" stroke-width="1.4"/>'
        f'<path d="M {x} {y+6} Q {x} {y} {x+6} {y} L {x+w-6} {y} Q {x+w} {y} {x+w} {y+6} L {x+w} {y+24} L {x} {y+24} Z" fill="{color}"/>'
        f'<text x="{x+9}" y="{y+16}" font-size="10.2" font-weight="700" font-family="Consolas, monospace" fill="#ffffff">{title}</text>'
        f"{rows}"
    )


def fig03_erd_1_3() -> None:
    boxes = [
        _erd_box(14, 40, 215, "users", "#334155", ["PK id (TEXT UUID)", "UQ email", "password_hash (Argon2id)", "role · language · birth_year", "account_level · adult_verified", "parental_consent · mode"]),
        _erd_box(14, 178, 215, "auth_sessions", "#334155", ["PK token_hash (SHA-256)", "FK user_id → users", "expires_at · created_at", "IX ix_auth_sessions_user_id"]),
        _erd_box(14, 274, 215, "unknown_login_lockouts", "#334155", ["PK email_hash (SHA-256)", "failed_count · locked_until", "cap ≤ 10,000 rows"]),
        _erd_box(14, 355, 215, "rate_limit_events", "#334155", ["PK id", "user_id · bucket · created_at", "3 composite/global IX (#553)"]),
        _erd_box(14, 438, 215, "teams / memberships", "#334155", ["teams: PK id, owner/name", "memberships: PK(team_id, user_id)", "FK → teams, users"]),

        _erd_box(266, 40, 240, "courses", "#0f766e", ["PK id · FK owner_id → users", "title · code · language", "gating_mode (strict|soft)", "hidden · created_at"]),
        _erd_box(266, 150, 240, "syllabi", "#0f766e", ["PK id · FK course_id → courses", "version · status · input_type", "raw_text · parsed_json"]),
        _erd_box(266, 248, 240, "5 Course Blocks (#321)", "#0f766e", ["course_info (PK/FK course_id)", "course_textbooks (FK course_id)", "course_prereqs (UQ pair, CK loop)", "learning_outcomes (CLO)", "assessments (resolved_week)"]),
        _erd_box(266, 372, 240, "sources / source_subjects", "#0f766e", ["PK id · FK course_id", "UQ(course_id, file_name, page)", "CK(page ≥ 1) · text · visual_notes", "source_subjects → subjects"]),
        _erd_box(266, 466, 240, "concepts / prereqs", "#0f766e", ["concepts: UQ(course_id, slug)", "prereqs: PK(parent_id, child_id)"]),

        _erd_box(548, 40, 272, "roadmaps", "#4f46e5", ["PK id · FK course_id → courses", "UX(user_id, idempotency_key) (#436)", "version · status · active_flag"]),
        _erd_box(548, 136, 272, "roadmap_nodes", "#4f46e5", ["PK id · FK roadmap_id, concept_id", "week · duration_min · tier", "status (6 states) · best_test_score", "material_opened_at · title"]),
        _erd_box(548, 248, 272, "roadmap_edges", "#4f46e5", ["PK(parent_id, child_id) → nodes", "kind · origin · confidence", "5 CHECKs (no self-loop, reason≤300)"]),
        _erd_box(548, 342, 272, "roadmap_proposals / undo", "#4f46e5", ["proposals: PK(user, course, prop_id)", "undo: PK/FK roadmap_id"]),
        _erd_box(548, 420, 272, "graph_layouts / node_status_events", "#4f46e5", ["graph_layouts: PK(user_id, node_id)", "events: result_json (#504), IX user/node"]),

        _erd_box(856, 40, 278, "node_* mapping tables", "#4f46e5", ["node_materials → sources", "node_resources → resources", "node_source_status (progress)", "node_subjects (CK conf 0..1)"]),
        _erd_box(856, 152, 278, "diagnostic_sessions", "#4f46e5", ["PK(user_id, diagnostic_id)", "IX expires_at · answers_json", "goal → program map result"]),
        _erd_box(856, 250, 278, "placements", "#4f46e5", ["PK id · FK roadmap_id, user_id", "DAG binary-search state", "inferred/tested node statuses"]),
    ]
    svg = f"""
    <div class="title">Entity-Relationship Diagram (ERD) Part 1/2: Domains 1–3 (30 / 73 Tables)</div>
    <div class="subtitle">Domain 1: Identity, Auth &amp; Abuse Control (6) · Domain 2: Courses, Syllabi &amp; Concepts (11) · Domain 3: Roadmaps, Knowledge Graph &amp; Progress (13).</div>
    <svg viewBox="0 0 1152 542" width="1152" height="542" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <marker id="fk" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#64748b"/>
        </marker>
      </defs>
      <rect x="6" y="6" width="231" height="528" rx="9" fill="#f8fafc" stroke="#cbd5e1"/>
      <text x="121" y="25" text-anchor="middle" font-size="10.2" font-weight="700" fill="#334155">DOMAIN 1 · AUTH &amp; TEAMS (6)</text>

      <rect x="256" y="6" width="260" height="528" rx="9" fill="#f0fdfa" stroke="#99f6e4"/>
      <text x="386" y="25" text-anchor="middle" font-size="10.2" font-weight="700" fill="#0f766e">DOMAIN 2 · COURSES &amp; SYLLABI (11)</text>

      <rect x="536" y="6" width="608" height="528" rx="9" fill="#eef2ff" stroke="#c7d2fe"/>
      <text x="840" y="25" text-anchor="middle" font-size="10.2" font-weight="700" fill="#3730a3">DOMAIN 3 · ROADMAPS, KNOWLEDGE GRAPH &amp; ONBOARDING (13)</text>

      <line x1="121" y1="158" x2="121" y2="176" stroke="#475569" stroke-width="1.3" marker-end="url(#fk)"/>
      <line x1="229" y1="90" x2="264" y2="90" stroke="#475569" stroke-width="1.4" marker-end="url(#fk)"/>
      <text x="246" y="84" text-anchor="middle" font-size="8.5" fill="#475569">1:N</text>
      <line x1="386" y1="130" x2="386" y2="148" stroke="#0f766e" stroke-width="1.3" marker-end="url(#fk)"/>
      <line x1="386" y1="230" x2="386" y2="246" stroke="#0f766e" stroke-width="1.3" marker-end="url(#fk)"/>
      <line x1="506" y1="88" x2="546" y2="88" stroke="#4f46e5" stroke-width="1.4" marker-end="url(#fk)"/>
      <text x="526" y="82" text-anchor="middle" font-size="8.5" fill="#4f46e5">1:N</text>
      <line x1="684" y1="116" x2="684" y2="134" stroke="#4f46e5" stroke-width="1.3" marker-end="url(#fk)"/>
      <line x1="684" y1="230" x2="684" y2="246" stroke="#4f46e5" stroke-width="1.3" marker-end="url(#fk)"/>
      <line x1="820" y1="168" x2="854" y2="96" stroke="#4f46e5" stroke-width="1.2" marker-end="url(#fk)"/>
      <line x1="820" y1="88" x2="854" y2="280" stroke="#4f46e5" stroke-width="1.1" stroke-dasharray="4,2" marker-end="url(#fk)"/>
      <line x1="506" y1="488" x2="546" y2="195" stroke="#0f766e" stroke-width="1.1" stroke-dasharray="4,2" marker-end="url(#fk)"/>

      <rect x="856" y="342" width="278" height="170" rx="7" fill="#ffffff" stroke="#a5b4fc" stroke-dasharray="4,3"/>
      <text x="870" y="365" font-size="10.2" font-weight="700" fill="#312e81">Dual-DB Parity Notes (ADR 001)</text>
      <text x="870" y="384" font-size="9.2" fill="#334155">• Primary keys: TEXT UUID (SQLite &amp; PG).</text>
      <text x="870" y="401" font-size="9.2" fill="#334155">• Timestamps: ISO-8601 UTC TEXT.</text>
      <text x="870" y="418" font-size="9.2" fill="#334155">• Semi-structured payloads: JSON in TEXT.</text>
      <text x="870" y="435" font-size="9.2" fill="#334155">• FK actions: 94 ON DELETE CASCADE,</text>
      <text x="878" y="449" font-size="9.2" fill="#334155">17 SET NULL, 8 NO ACTION (full schema).</text>
      <text x="870" y="468" font-size="9.2" fill="#334155">• IDOR defense: all user-owned queries</text>
      <text x="878" y="482" font-size="9.2" fill="#334155">filter owner_id / user_id (return 404).</text>
      <text x="870" y="500" font-size="9.2" fill="#4f46e5" font-weight="600">• Alembic head: 0054_formative_difficulty_meta</text>

      {"".join(boxes)}
    </svg>
    <div class="source-note">Source: Extracted directly from <code>db/schema.sql</code> and <code>src/assistant/backend/models.py</code> (73 tables, 81 indexes, 39 CHECK constraints).</div>
    """
    render_html("fig03_erd_identity_course_graph.png", svg, 1200, 642)


def fig04_erd_4_6() -> None:
    boxes = [
        _erd_box(14, 40, 272, "institutions / subjects", "#b45309", ["institutions: UQ ror_id, CK tier 1..3", "subjects: UQ slug (82 YAML labels)"]),
        _erd_box(14, 118, 272, "catalog_courses / units / state", "#b45309", ["courses: UQ(provider, external_id)", "units: UQ(course_id, position ≥ 1)", "catalog_state: version token (#232)"]),
        _erd_box(14, 214, 272, "resources", "#b45309", ["PK id · UX canonical_url", "FK catalog_course_id", "CK verification_status (4 values)", "CK duration_min ≥ 0 · evidence_quote"]),
        _erd_box(14, 314, 272, "resource_* (verify/subj/fb)", "#b45309", ["resource_verifications (append-only)", "resource_subjects → subjects", "resource_feedback (user votes)"]),
        _erd_box(14, 400, 272, "catalog_embeddings", "#b45309", ["model · kind ('resource'...) · vector", "trigger bumps catalog_state"]),
        _erd_box(14, 466, 272, "search / recs / library (7)", "#b45309", ["search_cache · search_runs · ext_results", "resource_searches · recommendations", "rec_events · personal_sources · enroll"]),

        _erd_box(322, 40, 270, "exercises / node_exercises", "#7c2d12", ["PK id · 5 CHECKs (origin: catalog|user)", "ck_exercise_source (page≥1, hash)", "node_exercises: practice | checkpoint"]),
        _erd_box(322, 140, 270, "exercise_pointers (3)", "#7c2d12", ["exercise_pointers (no_ai_ingest)", "exercise_pointer_subjects", "pointer_reviews (UQ num, CK 1..4)"]),
        _erd_box(322, 232, 270, "exercise_attempts", "#7c2d12", ["PK id · FK user_id, exercise_id", "score · submitted_at · answers"]),
        _erd_box(322, 312, 270, "formative_assessments (#332/#632)", "#be123c", ["UX(node_id, user_id, question_index)", "6 CHECKs: kind, level(recall|apply|analyze)", "origin='ai_formative', source_page", "quote <> '' AND source_ref <> ''"]),
        _erd_box(322, 414, 270, "items / cards / reviews / FSRS", "#7c2d12", ["items (FK source_id NOT NULL)", "cards: PK(user,item), IX(user,due)", "reviews (append-only, CK 1..4)", "review_cards · review_logs (UX idemp)"]),

        _erd_box(628, 40, 250, "goals / tasks", "#1e3a8a", ["goals: FK owner_id · target_date", "tasks: CK(duration>0, priority 1..3)", "CK(completed ≤ duration)"]),
        _erd_box(628, 136, 250, "availability / busy_blocks", "#1e3a8a", ["FK user_id · CK(ends_at > starts_at)", "weekly windows & exceptions"]),
        _erd_box(628, 214, 250, "schedule_entries / notifications", "#1e3a8a", ["entries: CK(ends_at > starts_at)", "notifications: UQ entry_id"]),
        _erd_box(628, 294, 250, "chat_messages (Mina)", "#6d28d9", ["PK id · FK user_id · role · mode", "safety_flag=1 (crisis text redacted)", "fallback_reason · provider"]),
        _erd_box(628, 386, 250, "mina_story_choices / achieve.", "#6d28d9", ["choices: UQ(user, route, beat_id)", "achievements: PK(user, ach_id)"]),
        _erd_box(628, 462, 250, "jobs / llm_usage / alembic", "#0f172a", ["jobs: UX dedupe_key, CK 4 statuses", "llm_usage: tokens/cost (no PII/prompt)"]),

        _erd_box(900, 40, 234, "Key Invariants", "#0f172a", ["• reviews: append-only", "• resource_verifications:", "  append-only (ADR 004)", "• catalog_state: trigger", "  6 tables (PG deferred tx)", "• formative: requires", "  source_page + quote", "• llm_usage: stores NO", "  prompt/answer/user_id", "• ux_review_logs:", "  idempotency key (#431)", "• ux_jobs_dedupe_key:", "  prevents duplicate jobs", "• 54 Alembic migrations"]),
    ]
    svg = f"""
    <div class="title">Entity-Relationship Diagram (ERD) Part 2/2: Domains 4–6 (43 / 73 Tables)</div>
    <div class="subtitle">Domain 4: Verified Catalog, Search &amp; Library (18) · Domain 5: Exercises, Formative &amp; FSRS (13) · Domain 6: Planning, Mina &amp; Ops (12).</div>
    <svg viewBox="0 0 1152 544" width="1152" height="544" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <marker id="fk2" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#64748b"/>
        </marker>
      </defs>
      <rect x="6" y="6" width="290" height="530" rx="9" fill="#fffbeb" stroke="#fcd34d"/>
      <text x="151" y="25" text-anchor="middle" font-size="10" font-weight="700" fill="#92400e">DOMAIN 4 · CATALOG, RECS &amp; LIBRARY (18)</text>

      <rect x="310" y="6" width="294" height="530" rx="9" fill="#fff1f2" stroke="#fda4af"/>
      <text x="457" y="25" text-anchor="middle" font-size="10" font-weight="700" fill="#9f1239">DOMAIN 5 · EXERCISES, FORMATIVE &amp; FSRS (13)</text>

      <rect x="616" y="6" width="272" height="530" rx="9" fill="#eff6ff" stroke="#93c5fd"/>
      <text x="752" y="25" text-anchor="middle" font-size="10" font-weight="700" fill="#1e3a8a">DOMAIN 6 · PLANNER, MINA &amp; OPS (12)</text>

      <line x1="150" y1="202" x2="150" y2="212" stroke="#b45309" stroke-width="1.3" marker-end="url(#fk2)"/>
      <line x1="150" y1="306" x2="150" y2="312" stroke="#b45309" stroke-width="1.3" marker-end="url(#fk2)"/>
      <line x1="286" y1="255" x2="320" y2="95" stroke="#7c2d12" stroke-width="1.2" stroke-dasharray="4,2" marker-end="url(#fk2)"/>
      <line x1="457" y1="216" x2="457" y2="230" stroke="#7c2d12" stroke-width="1.2" marker-end="url(#fk2)"/>
      <line x1="752" y1="126" x2="752" y2="134" stroke="#1e3a8a" stroke-width="1.2" marker-end="url(#fk2)"/>
      <line x1="752" y1="198" x2="752" y2="212" stroke="#1e3a8a" stroke-width="1.2" marker-end="url(#fk2)"/>

      <rect x="900" y="274" width="234" height="252" rx="7" fill="#f8fafc" stroke="#cbd5e1"/>
      <text x="914" y="297" font-size="10.2" font-weight="700" fill="#0f172a">System-wide Table Allocation</text>
      <text x="914" y="320" font-size="9.5" fill="#334155">1. Auth, Teams &amp; Abuse:  <tspan font-weight="700">6</tspan> tables</text>
      <text x="914" y="340" font-size="9.5" fill="#0f766e">2. Courses &amp; Syllabi:   <tspan font-weight="700">11</tspan> tables</text>
      <text x="914" y="360" font-size="9.5" fill="#4f46e5">3. Roadmaps &amp; KG:       <tspan font-weight="700">13</tspan> tables</text>
      <text x="914" y="380" font-size="9.5" fill="#b45309">4. Catalog &amp; Library:   <tspan font-weight="700">18</tspan> tables</text>
      <text x="914" y="400" font-size="9.5" fill="#9f1239">5. Exercises &amp; FSRS:    <tspan font-weight="700">13</tspan> tables</text>
      <text x="914" y="420" font-size="9.5" fill="#1e3a8a">6. Plan, Mina &amp; Ops:    <tspan font-weight="700">12</tspan> tables</text>
      <line x1="914" y1="432" x2="1120" y2="432" stroke="#94a3b8"/>
      <text x="914" y="451" font-size="10" font-weight="700" fill="#0f172a">Total: 73 tables (72 + alembic)</text>
      <text x="914" y="472" font-size="9.2" fill="#475569">• Unique: 4 col + 7 table + 5 UX</text>
      <text x="914" y="489" font-size="9.2" fill="#475569">• Indexes: 81 (5 unique, 76 std)</text>
      <text x="914" y="506" font-size="9.2" fill="#475569">• CHECK: 39 intrinsic constraints</text>

      {"".join(boxes)}
    </svg>
    <div class="source-note">Source: Extracted directly from <code>db/schema.sql</code> and automatically verified by <code>tests/test_schema_sync.py</code>. Note: <code>alembic_version</code> is counted in Domain 6.</div>
    """
    render_html("fig04_erd_catalog_learning_ops.png", svg, 1200, 644)


def fig05_ai_pipeline_trust() -> None:
    body = """
    <div class="title">11-Step AI Pipeline (Live LLM vs Offline Fallback) &amp; Trust Boundaries / Security Controls</div>
    <div class="subtitle">All untrusted inputs (uploaded files, external web pages, learner messages) pass deterministic security gates before reaching any LLM or database.</div>
    <svg viewBox="0 0 1152 465" width="1152" height="465" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, Arial, sans-serif">
      <defs>
        <marker id="a5" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#334155"/>
        </marker>
      </defs>

      <!-- Trust Boundary 1: Untrusted Input -->
      <rect x="10" y="14" width="212" height="438" rx="10" fill="#fef2f2" stroke="#dc2626" stroke-dasharray="6,3" stroke-width="1.5"/>
      <text x="116" y="34" text-anchor="middle" font-size="10.2" font-weight="700" fill="#991b1b">UNTRUSTED INPUT ZONE</text>
      <text x="116" y="47" text-anchor="middle" font-size="8.8" fill="#b91c1c">(Trust Boundary 1: Input Gates)</text>

      <rect x="24" y="62" width="184" height="72" rx="7" fill="#ffffff" stroke="#ef4444" stroke-width="1.2"/>
      <text x="116" y="82" text-anchor="middle" font-size="10.2" font-weight="700" fill="#7f1d1d">Syllabus / Slide Uploads</text>
      <text x="116" y="97" text-anchor="middle" font-size="8.8" fill="#334155">≤20MB · magic bytes · zip≤100MB</text>
      <text x="116" y="110" text-anchor="middle" font-size="8.8" fill="#334155">XXE off · DecompressionBomb</text>
      <text x="116" y="123" text-anchor="middle" font-size="8.8" fill="#991b1b">OCR (vie, timeout 20s) · OMML</text>

      <rect x="24" y="156" width="184" height="84" rx="7" fill="#ffffff" stroke="#ef4444" stroke-width="1.2"/>
      <text x="116" y="176" text-anchor="middle" font-size="10.2" font-weight="700" fill="#7f1d1d">External Search &amp; Web</text>
      <text x="116" y="191" text-anchor="middle" font-size="8.8" fill="#334155">strip_pii() → [EMAIL]/[PHONE]/</text>
      <text x="116" y="204" text-anchor="middle" font-size="8.8" fill="#334155">[SECRET]/[ID]/[NAME]</text>
      <text x="116" y="218" text-anchor="middle" font-size="8.8" fill="#991b1b">safe_fetch: IP pin, SSRF,</text>
      <text x="116" y="231" text-anchor="middle" font-size="8.8" fill="#991b1b">robots.txt, ≤5 MiB, piracy</text>

      <rect x="24" y="262" width="184" height="84" rx="7" fill="#ffffff" stroke="#ef4444" stroke-width="1.2"/>
      <text x="116" y="282" text-anchor="middle" font-size="10.2" font-weight="700" fill="#7f1d1d">Learner Messages → Mina</text>
      <text x="116" y="298" text-anchor="middle" font-size="8.8" fill="#334155">K-12 Age-gate (fail-closed)</text>
      <text x="116" y="311" text-anchor="middle" font-size="8.8" fill="#991b1b">Crisis Detector (VI/EN)</text>
      <text x="116" y="324" text-anchor="middle" font-size="8.8" fill="#991b1b">→ 111 / 096 306 1414 / 115</text>
      <text x="116" y="337" text-anchor="middle" font-size="8.8" fill="#334155">Raw text never stored (redacted)</text>

      <rect x="24" y="368" width="184" height="68" rx="7" fill="#fee2e2" stroke="#dc2626" stroke-width="1.2"/>
      <text x="116" y="388" text-anchor="middle" font-size="10" font-weight="700" fill="#7f1d1d">Rate Limits &amp; Quotas</text>
      <text x="116" y="403" text-anchor="middle" font-size="8.8" fill="#334155">rate_limit_events (429)</text>
      <text x="116" y="416" text-anchor="middle" font-size="8.8" fill="#334155">LLM_DAILY_QUOTA &amp;</text>
      <text x="116" y="428" text-anchor="middle" font-size="8.8" fill="#334155">PROVIDER_DAILY_QUOTA</text>

      <!-- Trust Boundary 2: 11-step Pipeline -->
      <rect x="242" y="14" width="676" height="438" rx="10" fill="#f8fafc" stroke="#4f46e5" stroke-width="1.6"/>
      <text x="580" y="34" text-anchor="middle" font-size="10.8" font-weight="700" fill="#1e1b4b">11-STEP AI PIPELINE (IN src/app/ — PURE DOMAIN · TELEMETRY provider / fallback_reason)</text>

      <rect x="330" y="44" width="14" height="10" rx="2" fill="#4f46e5"/>
      <text x="348" y="53" font-size="8.8" fill="#334155">Live LLM (opt-in) + Offline Fallback</text>
      <rect x="530" y="44" width="14" height="10" rx="2" fill="#0f766e"/>
      <text x="548" y="53" font-size="8.8" fill="#334155">Deterministic by Design (0 LLM)</text>
      <rect x="716" y="44" width="14" height="10" rx="2" fill="#a21caf"/>
      <text x="734" y="53" font-size="8.8" fill="#334155">Separate API Key (Mina)</text>

      <rect x="258" y="68" width="152" height="72" rx="7" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.3"/>
      <text x="334" y="87" text-anchor="middle" font-size="9.8" font-weight="700" fill="#1e1b4b">1. Parse (syllabus_v3)</text>
      <text x="334" y="101" text-anchor="middle" font-size="8.5" fill="#334155">LLM extract + grounding 0.85</text>
      <text x="334" y="114" text-anchor="middle" font-size="8.5" fill="#475569">Fallback: line_extract</text>
      <text x="334" y="128" text-anchor="middle" font-size="8.3" fill="#4338ca">resolved_week anti-W1 bug</text>

      <rect x="424" y="68" width="152" height="72" rx="7" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.3"/>
      <text x="500" y="87" text-anchor="middle" font-size="9.8" font-weight="700" fill="#1e1b4b">2. Classify (3-type) &amp; Visual</text>
      <text x="500" y="101" text-anchor="middle" font-size="8.5" fill="#334155">weekly | outcomes | curriculum</text>
      <text x="500" y="114" text-anchor="middle" font-size="8.5" fill="#475569">+ read_visuals (PDF/img)</text>
      <text x="500" y="128" text-anchor="middle" font-size="8.3" fill="#4338ca">GDPT 2018 + University</text>

      <rect x="590" y="68" width="152" height="72" rx="7" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.3"/>
      <text x="666" y="87" text-anchor="middle" font-size="9.8" font-weight="700" fill="#1e1b4b">3. Concepts Extraction</text>
      <text x="666" y="101" text-anchor="middle" font-size="8.5" fill="#334155">Slides: concepts:propose (LLM)</text>
      <text x="666" y="114" text-anchor="middle" font-size="8.5" fill="#475569">Syllabus: syllabus_concepts</text>
      <text x="666" y="128" text-anchor="middle" font-size="8.3" fill="#4338ca">(HEAD wired w/ llm=None)</text>

      <rect x="756" y="68" width="146" height="72" rx="7" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.3"/>
      <text x="829" y="87" text-anchor="middle" font-size="9.8" font-weight="700" fill="#1e1b4b">4–5. Edges &amp; Roadmap</text>
      <text x="829" y="101" text-anchor="middle" font-size="8.5" fill="#334155">prereq_rules (44c/101e)</text>
      <text x="829" y="114" text-anchor="middle" font-size="8.5" fill="#475569">+ builder.py (conf ≥ 0.6)</text>
      <text x="829" y="128" text-anchor="middle" font-size="8.3" fill="#4338ca">Kahn DAG + transitive prune</text>

      <rect x="258" y="168" width="152" height="78" rx="7" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.3"/>
      <text x="334" y="187" text-anchor="middle" font-size="9.8" font-weight="700" fill="#1e1b4b">6. Resources &amp; Vetting</text>
      <text x="334" y="201" text-anchor="middle" font-size="8.5" fill="#334155">strip_commands → judge_v1</text>
      <text x="334" y="214" text-anchor="middle" font-size="8.5" fill="#475569">7 weights · threshold 0.65</text>
      <text x="334" y="227" text-anchor="middle" font-size="8.3" fill="#4338ca">Curator MMR (λ=0.7, ≤5/node)</text>
      <text x="334" y="239" text-anchor="middle" font-size="8.1" fill="#0f766e">+ materials/segmenter</text>

      <rect x="424" y="168" width="152" height="78" rx="7" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.3"/>
      <text x="500" y="187" text-anchor="middle" font-size="9.8" font-weight="700" fill="#1e1b4b">7. Taxonomy Tagging</text>
      <text x="500" y="201" text-anchor="middle" font-size="8.5" fill="#334155">82 labels (depth 1–3)</text>
      <text x="500" y="214" text-anchor="middle" font-size="8.5" fill="#475569">rule → cosine → LLM</text>
      <text x="500" y="227" text-anchor="middle" font-size="8.3" fill="#4338ca">LLM only when conf &lt; 0.6</text>
      <text x="500" y="239" text-anchor="middle" font-size="8.1" fill="#475569">manual tags protected</text>

      <rect x="590" y="168" width="152" height="78" rx="7" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.3"/>
      <text x="666" y="187" text-anchor="middle" font-size="9.8" font-weight="700" fill="#1e1b4b">11. Embeddings</text>
      <text x="666" y="201" text-anchor="middle" font-size="8.5" fill="#334155">gemini-embedding-001</text>
      <text x="666" y="214" text-anchor="middle" font-size="8.5" fill="#475569">batch 100 · LRU 20,000</text>
      <text x="666" y="227" text-anchor="middle" font-size="8.3" fill="#b45309">Fallback: SHA-256 256-dim</text>
      <text x="666" y="239" text-anchor="middle" font-size="8.1" fill="#475569">lexical bigram hash</text>

      <rect x="756" y="168" width="146" height="78" rx="7" fill="#ecfdf5" stroke="#0f766e" stroke-width="1.4"/>
      <text x="829" y="187" text-anchor="middle" font-size="9.8" font-weight="700" fill="#115e59">8. Placement &amp; FSRS-6</text>
      <text x="829" y="201" text-anchor="middle" font-size="8.5" fill="#134e4a">DAG binary search</text>
      <text x="829" y="214" text-anchor="middle" font-size="8.5" fill="#134e4a">≤10 Qs · INFER_DEPTH=2</text>
      <text x="829" y="227" text-anchor="middle" font-size="8.3" fill="#0f766e">fsrs 6.3.2 (21 params)</text>
      <text x="829" y="239" text-anchor="middle" font-size="8.1" fill="#0f766e">R_desired = 0.9</text>

      <rect x="258" y="274" width="206" height="84" rx="7" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.3"/>
      <text x="361" y="294" text-anchor="middle" font-size="9.8" font-weight="700" fill="#1e1b4b">9. Q&amp;A (/ask) &amp; Hints (/hints)</text>
      <text x="361" y="309" text-anchor="middle" font-size="8.5" fill="#334155">BM25 (k1=1.5, b=0.75, MIN_COV=0.4)</text>
      <text x="361" y="322" text-anchor="middle" font-size="8.5" fill="#475569">without_answers() pre-retrieval</text>
      <text x="361" y="335" text-anchor="middle" font-size="8.5" fill="#0f766e">/hints: 100% deterministic anti-leak</text>
      <text x="361" y="348" text-anchor="middle" font-size="8.2" fill="#4338ca">Cite-or-refuse (quote ≥ 5 chars)</text>

      <rect x="478" y="274" width="210" height="84" rx="7" fill="#fff1f2" stroke="#be123c" stroke-width="1.3"/>
      <text x="583" y="294" text-anchor="middle" font-size="9.8" font-weight="700" fill="#881337">Formative Lane (ADR 004 B)</text>
      <text x="583" y="309" text-anchor="middle" font-size="8.5" fill="#334155">3–5 Qs · origin='ai_formative'</text>
      <text x="583" y="322" text-anchor="middle" font-size="8.5" fill="#9f1239">Tier-1 regex/reasoning verify</text>
      <text x="583" y="335" text-anchor="middle" font-size="8.5" fill="#9f1239">Tier-2 LLM judge (fail-closed)</text>
      <text x="583" y="348" text-anchor="middle" font-size="8.2" fill="#475569">Fallback: basic cloze (check_tier)</text>

      <rect x="702" y="274" width="200" height="84" rx="7" fill="#fdf4ff" stroke="#a21caf" stroke-width="1.4"/>
      <text x="802" y="294" text-anchor="middle" font-size="9.8" font-weight="700" fill="#701a75">10. Companion Mina</text>
      <text x="802" y="309" text-anchor="middle" font-size="8.5" fill="#334155">ChatProvider (COMPANION_LLM_*)</text>
      <text x="802" y="322" text-anchor="middle" font-size="8.5" fill="#86198f">Guards: scope / identity / boundary</text>
      <text x="802" y="335" text-anchor="middle" font-size="8.5" fill="#475569">VN pronouns · read-only actions</text>
      <text x="802" y="348" text-anchor="middle" font-size="8.2" fill="#475569">Fallback: templates + context</text>

      <!-- LLM Abstraction bar -->
      <rect x="258" y="376" width="644" height="58" rx="7" fill="#1e293b"/>
      <text x="580" y="397" text-anchor="middle" font-size="10.2" font-weight="700" fill="#f8fafc">LLM Abstraction &amp; Telemetry: CachedLLM (SHA-256) → MeteredLLM → UsageMeter (ContextVar) → Gemini / FakeLLM</text>
      <text x="580" y="416" text-anchor="middle" font-size="9.1" fill="#a5b4fc">llm_usage tracks tokens/cost (no prompt/answer/user_id) · 14 standard fallback_reason codes + 17 HEAD extensions · TIMEOUT 90s / 25s</text>

      <!-- Trust Boundary 3: Output Guards -->
      <rect x="938" y="14" width="204" height="438" rx="10" fill="#ecfdf5" stroke="#0f766e" stroke-dasharray="6,3" stroke-width="1.5"/>
      <text x="1040" y="34" text-anchor="middle" font-size="10.2" font-weight="700" fill="#115e59">VERIFIED OUTPUT GATES</text>
      <text x="1040" y="47" text-anchor="middle" font-size="8.8" fill="#0f766e">(Trust Boundary 2: Storage &amp; UI)</text>

      <rect x="952" y="68" width="176" height="68" rx="7" fill="#ffffff" stroke="#0f766e" stroke-width="1.2"/>
      <text x="1040" y="90" text-anchor="middle" font-size="9.8" font-weight="700" fill="#115e59">Cite-or-Refuse / Grounding</text>
      <text x="1040" y="106" text-anchor="middle" font-size="8.6" fill="#334155">Verbatim quote + page ref</text>
      <text x="1040" y="119" text-anchor="middle" font-size="8.6" fill="#334155">DB CHECK constraints enforced</text>

      <rect x="952" y="156" width="176" height="72" rx="7" fill="#ffffff" stroke="#0f766e" stroke-width="1.2"/>
      <text x="1040" y="178" text-anchor="middle" font-size="9.8" font-weight="700" fill="#115e59">Anti-Cheat &amp; No-Leak Policy</text>
      <text x="1040" y="194" text-anchor="middle" font-size="8.6" fill="#334155">Question fetch APIs omit</text>
      <text x="1040" y="207" text-anchor="middle" font-size="8.6" fill="#334155">correct_index / expected_answer</text>
      <text x="1040" y="220" text-anchor="middle" font-size="8.6" fill="#334155">Hints gated until ≥1 attempt</text>

      <rect x="952" y="248" width="176" height="76" rx="7" fill="#ffffff" stroke="#0f766e" stroke-width="1.2"/>
      <text x="1040" y="270" text-anchor="middle" font-size="9.8" font-weight="700" fill="#115e59">Verified Catalog Only</text>
      <text x="1040" y="286" text-anchor="middle" font-size="8.6" fill="#334155">Only verified &amp; live URLs shown</text>
      <text x="1040" y="299" text-anchor="middle" font-size="8.6" fill="#334155">Admin takedown SLA: 48h</text>
      <text x="1040" y="312" text-anchor="middle" font-size="8.6" fill="#334155">Append-only verifications</text>

      <rect x="952" y="344" width="176" height="90" rx="7" fill="#d1fae5" stroke="#059669" stroke-width="1.3"/>
      <text x="1040" y="366" text-anchor="middle" font-size="9.8" font-weight="700" fill="#064e3b">Mina &amp; K-12 Protection</text>
      <text x="1040" y="382" text-anchor="middle" font-size="8.6" fill="#065f46">• 15 min/day wellbeing cap</text>
      <text x="1040" y="395" text-anchor="middle" font-size="8.6" fill="#065f46">• UI confirm before mutations</text>
      <text x="1040" y="408" text-anchor="middle" font-size="8.6" fill="#065f46">• Adult mode hidden on K-12</text>
      <text x="1040" y="421" text-anchor="middle" font-size="8.6" fill="#065f46">• Strict owner_id isolation</text>

      <line x1="208" y1="98" x2="256" y2="104" stroke="#334155" stroke-width="1.4" marker-end="url(#a5)"/>
      <line x1="208" y1="198" x2="256" y2="205" stroke="#334155" stroke-width="1.4" marker-end="url(#a5)"/>
      <path d="M 208 266 L 234 266 L 234 260 L 802 260 L 802 272" fill="none" stroke="#a21caf" stroke-width="1.3" stroke-dasharray="4,2" marker-end="url(#a5)"/>
      <line x1="410" y1="104" x2="422" y2="104" stroke="#334155" stroke-width="1.4" marker-end="url(#a5)"/>
      <line x1="576" y1="104" x2="588" y2="104" stroke="#334155" stroke-width="1.4" marker-end="url(#a5)"/>
      <line x1="742" y1="104" x2="754" y2="104" stroke="#334155" stroke-width="1.4" marker-end="url(#a5)"/>
      <line x1="902" y1="104" x2="950" y2="102" stroke="#0f766e" stroke-width="1.4" marker-end="url(#a5)"/>
      <line x1="902" y1="205" x2="950" y2="192" stroke="#0f766e" stroke-width="1.4" marker-end="url(#a5)"/>
      <line x1="902" y1="316" x2="950" y2="380" stroke="#0f766e" stroke-width="1.4" marker-end="url(#a5)"/>
    </svg>
    <div class="source-note">Source: <code>docs/notes/ai/llm-vs-offline.md</code> (updated to HEAD <code>2a5e093</code>), <code>src/app/llm/</code>, <code>src/app/vetting/</code>, <code>src/app/search/pii_filter.py</code>, <code>src/app/safety.py</code>, <code>src/app/formative/</code>, and <code>src/app/companion/</code>.</div>
    """
    render_html("fig05_ai_pipeline_trust.png", body, 1200, 565)


def fig06_latency_overview() -> None:
    def chart_panel_a() -> str:
        x0, y0, pw, ph = 62, 34, 520, 290
        max_y = 7200

        def py(v: float) -> float:
            return y0 + ph - (v / max_y) * ph

        groups = [
            ("c=10\n(11-18)", 83.6, 305.3, 388.4),
            ("c=25\n(11-18)", 240.2, 591.6, 847.5),
            ("c=50\n(11-18)", 500.4, 1337.8, 2792.6),
            ("c=100\n(11-18)", 1130.1, 4471.5, 6911.8),
            ("c=25\n(11-23)", 424.2, 1009.1, 1201.0),
            ("c=50\n(11-23)", 909.3, 1880.4, 2515.7),
            ("c=100\n(11-23)", 1813.6, 3731.7, 5675.4),
        ]
        parts = []
        for val in range(0, 7201, 1000):
            yy = py(val)
            parts.append(f'<line x1="{x0}" y1="{yy:.1f}" x2="{x0+pw}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
            parts.append(f'<text x="{x0-8}" y="{yy+3.5:.1f}" text-anchor="end" font-size="9.5" fill="#475569">{val:,}</text>')

        div_x = x0 + 4 * (pw / 7)
        parts.append(f'<line x1="{div_x:.1f}" y1="{y0}" x2="{div_x:.1f}" y2="{y0+ph}" stroke="#94a3b8" stroke-dasharray="4,3"/>')
        parts.append(f'<text x="{x0 + 2*(pw/7):.1f}" y="{y0-10}" text-anchor="middle" font-size="9.8" font-weight="700" fill="#475569">Baseline 2026-11-18 (Machine A)</text>')
        parts.append(f'<text x="{x0 + 5.5*(pw/7):.1f}" y="{y0-10}" text-anchor="middle" font-size="9.8" font-weight="700" fill="#3730a3">Post #210–#217 · 2026-11-23 (Machine B)</text>')

        gw = pw / len(groups)
        bw = 15
        for idx, (lbl, p50, p95, p99) in enumerate(groups):
            cx = x0 + idx * gw + gw / 2
            for j, (val, col) in enumerate([(p50, "#94a3b8"), (p95, "#4f46e5"), (p99, "#0f172a")]):
                bx = cx - 23 + j * (bw + 1)
                bh = max(1.5, (val / max_y) * ph)
                by = y0 + ph - bh
                parts.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw}" height="{bh:.1f}" rx="1.5" fill="{col}"/>')
                if j == 1:
                    if 1750 <= val <= 2150:
                        parts.append(f'<text x="{bx+bw/2:.1f}" y="{by+14:.1f}" text-anchor="middle" font-size="7.2" font-weight="700" fill="#ffffff">{val:,.0f}</text>')
                    elif val > 2150:
                        parts.append(f'<text x="{bx+bw/2:.1f}" y="{max(y0 + 10, by - 4):.1f}" text-anchor="middle" font-size="8" font-weight="700" fill="#dc2626">{val:,.0f}</text>')
                    else:
                        parts.append(f'<text x="{bx+bw/2:.1f}" y="{max(y0 + 10, by - 4):.1f}" text-anchor="middle" font-size="8" font-weight="700" fill="#3730a3">{val:,.0f}</text>')
            l1, l2 = lbl.split("\n")
            parts.append(f'<text x="{cx:.1f}" y="{y0+ph+14}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#0f172a">{l1}</text>')
            parts.append(f'<text x="{cx:.1f}" y="{y0+ph+26}" text-anchor="middle" font-size="8.5" fill="#64748b">{l2}</text>')

        sla_y = py(2000)
        parts.append(f'<line x1="{x0}" y1="{sla_y:.1f}" x2="{x0+pw}" y2="{sla_y:.1f}" stroke="#dc2626" stroke-width="1.6" stroke-dasharray="6,3"/>')
        parts.append(f'<rect x="{x0+6}" y="{sla_y-17:.1f}" width="122" height="14" rx="3" fill="#fef2f2" stroke="#fca5a5"/>')
        parts.append(f'<text x="{x0+67}" y="{sla_y-7:.1f}" text-anchor="middle" font-size="8.8" font-weight="700" fill="#dc2626">SLA Target p95 &lt; 2,000 ms</text>')

        parts.append(f'<rect x="{x0+10}" y="{y0+ph+38}" width="11" height="9" fill="#94a3b8"/><text x="{x0+25}" y="{y0+ph+46}" font-size="9.2" fill="#334155">p50</text>')
        parts.append(f'<rect x="{x0+65}" y="{y0+ph+38}" width="11" height="9" fill="#4f46e5"/><text x="{x0+80}" y="{y0+ph+46}" font-size="9.2" fill="#334155">p95 (labeled in ms)</text>')
        parts.append(f'<rect x="{x0+205}" y="{y0+ph+38}" width="11" height="9" fill="#0f172a"/><text x="{x0+220}" y="{y0+ph+46}" font-size="9.2" fill="#334155">p99</text>')
        parts.append(f'<rect x="{x0+295}" y="{y0+ph+34}" width="225" height="20" rx="4" fill="#fef2f2" stroke="#fca5a5"/>')
        parts.append(f'<text x="{x0+407}" y="{y0+ph+47}" text-anchor="middle" font-size="8.3" font-weight="600" fill="#991b1b">c=1000 (11-18): p95 42,980 ms · 91.4% err</text>')
        parts.append(f'<text x="16" y="{y0+ph/2}" transform="rotate(-90 16 {y0+ph/2})" text-anchor="middle" font-size="10" font-weight="600" fill="#334155">Latency (ms)</text>')
        parts.append(f'<text x="{x0+pw/2}" y="12" text-anchor="middle" font-size="11.2" font-weight="700" fill="#0f172a">(A) Overall Latency Percentiles (p50 / p95 / p99)</text>')
        return "".join(parts)

    def chart_panel_b() -> str:
        x0, y0, pw, ph = 668, 34, 456, 290
        max_y = 110

        def py(v: float) -> float:
            return y0 + ph - (v / max_y) * ph

        xs_labels = ["c=10", "c=25", "c=50", "c=100"]
        b18 = [83.1, 86.2, 80.1, 65.5]
        b23 = [None, 48.8, 48.7, 48.6]
        b232_25 = 101.6

        parts = []
        for val in range(0, 111, 20):
            yy = py(val)
            parts.append(f'<line x1="{x0}" y1="{yy:.1f}" x2="{x0+pw}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
            parts.append(f'<text x="{x0-8}" y="{yy+3.5:.1f}" text-anchor="end" font-size="9.5" fill="#475569">{val}</text>')

        gw = pw / 4
        pts_18, pts_23 = [], []
        for i, lbl in enumerate(xs_labels):
            cx = x0 + i * gw + gw / 2
            parts.append(f'<text x="{cx:.1f}" y="{y0+ph+16}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#0f172a">{lbl}</text>')
            pts_18.append((cx, py(b18[i]), b18[i]))
            if b23[i] is not None:
                pts_23.append((cx, py(b23[i]), b23[i]))

        parts.append(f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y, _ in pts_18)}" fill="none" stroke="#0f766e" stroke-width="2.5"/>')
        parts.append(f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y, _ in pts_23)}" fill="none" stroke="#4f46e5" stroke-width="2.5"/>')

        for x, y, v in pts_18:
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="#0f766e" stroke="#fff" stroke-width="1.5"/>')
            parts.append(f'<text x="{x:.1f}" y="{y-10:.1f}" text-anchor="middle" font-size="9.2" font-weight="700" fill="#0f766e">{v:.1f}</text>')
        for x, y, v in pts_23:
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="#4f46e5" stroke="#fff" stroke-width="1.5"/>')
            parts.append(f'<text x="{x:.1f}" y="{y+16:.1f}" text-anchor="middle" font-size="9.2" font-weight="700" fill="#3730a3">{v:.1f}</text>')

        sx = x0 + 1 * gw + gw / 2
        sy = py(b232_25)
        parts.append(f'<rect x="{sx-6:.1f}" y="{sy-6:.1f}" width="12" height="12" rx="2" fill="#d97706" transform="rotate(45 {sx:.1f} {sy:.1f})"/>')
        parts.append(f'<text x="{sx+12:.1f}" y="{sy+3:.1f}" font-size="9.2" font-weight="700" fill="#b45309">#232: {b232_25:.1f} req/s</text>')

        parts.append(f'<line x1="{x0+4}" y1="{y0+ph+42}" x2="{x0+24}" y2="{y0+ph+42}" stroke="#0f766e" stroke-width="2.5"/><text x="{x0+30}" y="{y0+ph+46}" font-size="9" fill="#334155">2026-11-18 (Machine A)</text>')
        parts.append(f'<line x1="{x0+154}" y1="{y0+ph+42}" x2="{x0+174}" y2="{y0+ph+42}" stroke="#4f46e5" stroke-width="2.5"/><text x="{x0+180}" y="{y0+ph+46}" font-size="9" fill="#334155">2026-11-23 (Machine B)</text>')
        parts.append(f'<rect x="{x0+308}" y="{y0+ph+38}" width="9" height="9" fill="#d97706" transform="rotate(45 {x0+312.5} {y0+ph+42.5})"/><text x="{x0+324}" y="{y0+ph+46}" font-size="9" fill="#334155">#232 (11-30, c=25)</text>')
        parts.append(f'<text x="{x0-42}" y="{y0+ph/2}" transform="rotate(-90 {x0-42} {y0+ph/2})" text-anchor="middle" font-size="10" font-weight="600" fill="#334155">Throughput (req/s)</text>')
        parts.append(f'<text x="{x0+pw/2}" y="12" text-anchor="middle" font-size="11.2" font-weight="700" fill="#0f172a">(B) Throughput (req/s) via Caddy (API_WORKERS=2)</text>')
        return "".join(parts)

    body = f"""
    <div class="title">1,000-Account Load Test Results (Issue #168) — Latency &amp; Throughput via Caddy</div>
    <div class="subtitle">6-request session loop (6,000 req/run), <code>LLM_PROVIDER=fake</code>, PostgreSQL 16. Note: Different laptops were used between 11-18 and 11-23; <code>#233</code> fixes are not yet re-benchmarked.</div>
    <svg viewBox="0 0 1152 385" width="1152" height="385" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, Arial, sans-serif">
      {chart_panel_a()}
      {chart_panel_b()}
    </svg>
    <div class="source-note">Source: <code>docs/notes/qa/reports/week-4-load-test.md</code> (measured 2026-11-18, 2026-11-23, and 2026-11-30). At c=50 (2026-11-23), p95 = 1,880.4 ms (&lt; 2,000 ms, 0 errors).</div>
    """
    render_html("fig06_latency_overview.png", body, 1200, 480)


def fig07_latency_breakdown_opt() -> None:
    def panel_a() -> str:
        x0, y0, pw, ph = 118, 34, 420, 265
        max_x = 2400
        steps = [
            ("login", 408.1, 844.4, 2148.7),
            ("graph", 428.4, 668.8, 848.4),
            ("sources", 234.8, 435.7, 562.8),
            ("recommendations", 194.7, 372.5, 496.1),
            ("roadmap", 175.1, 331.8, 447.9),
            ("reviews", 153.9, 325.0, 447.8),
        ]
        parts = []
        for v in range(0, 2401, 400):
            xx = x0 + (v / max_x) * pw
            parts.append(f'<line x1="{xx:.1f}" y1="{y0}" x2="{xx:.1f}" y2="{y0+ph}" stroke="#e2e8f0"/>')
            parts.append(f'<text x="{xx:.1f}" y="{y0+ph+14}" text-anchor="middle" font-size="9" fill="#475569">{v:,}</text>')
        row_h = ph / len(steps)
        for i, (name, p50, p95, p99) in enumerate(steps):
            cy = y0 + i * row_h + row_h / 2
            parts.append(f'<text x="{x0-8}" y="{cy+3.5:.1f}" text-anchor="end" font-size="9.8" font-weight="600" font-family="Consolas, monospace" fill="#0f172a">{name}</text>')
            xp50 = x0 + (p50 / max_x) * pw
            xp95 = x0 + (p95 / max_x) * pw
            xp99 = x0 + (p99 / max_x) * pw
            parts.append(f'<rect x="{x0}" y="{cy-9:.1f}" width="{xp99-x0:.1f}" height="18" rx="3" fill="#e2e8f0"/>')
            parts.append(f'<rect x="{x0}" y="{cy-9:.1f}" width="{xp95-x0:.1f}" height="18" rx="3" fill="#4f46e5"/>')
            parts.append(f'<rect x="{x0}" y="{cy-9:.1f}" width="{xp50-x0:.1f}" height="18" rx="3" fill="#0f172a"/>')
            parts.append(f'<text x="{xp99+5:.1f}" y="{cy+3.5:.1f}" font-size="8.6" font-weight="600" fill="#334155">p95 {p95:.0f} | p99 {p99:.0f}</text>')
        parts.append(f'<text x="{x0+pw/2}" y="{y0+ph+32}" text-anchor="middle" font-size="9.5" fill="#475569">Latency (ms)</text>')
        parts.append(f'<text x="{x0+pw/2}" y="14" text-anchor="middle" font-size="11.2" font-weight="700" fill="#0f172a">(A) 6-Endpoint Breakdown at c=25 (2026-11-18, 0 err)</text>')
        parts.append(f'<rect x="{x0}" y="{y0+ph+43}" width="11" height="8" fill="#0f172a"/><text x="{x0+15}" y="{y0+ph+50}" font-size="9" fill="#334155">p50</text>')
        parts.append(f'<rect x="{x0+55}" y="{y0+ph+43}" width="11" height="8" fill="#4f46e5"/><text x="{x0+70}" y="{y0+ph+50}" font-size="9" fill="#334155">p95</text>')
        parts.append(f'<rect x="{x0+110}" y="{y0+ph+43}" width="11" height="8" fill="#e2e8f0" stroke="#94a3b8"/><text x="{x0+125}" y="{y0+ph+50}" font-size="9" fill="#334155">p99</text>')
        return "".join(parts)

    def panel_b() -> str:
        x0, y0, pw, ph = 640, 34, 490, 265
        max_y = 820
        items = [
            ("graph\n(Caddy p95)", 712.2, 443.2),
            ("sources\n(Caddy p95)", 363.6, 268.0),
            ("recs\n(Caddy p95)", 568.5, 410.4),
            ("graph\n(1,500 src p50)", 158.8, 21.3),
            ("conc./src\n(1,500 src p50)", 148.3, 10.5),
            ("recs\n(1,500 src p50)", 155.0, 19.2),
        ]
        parts = []
        for v in range(0, 801, 200):
            yy = y0 + ph - (v / max_y) * ph
            parts.append(f'<line x1="{x0}" y1="{yy:.1f}" x2="{x0+pw}" y2="{yy:.1f}" stroke="#e2e8f0"/>')
            parts.append(f'<text x="{x0-8}" y="{yy+3.5:.1f}" text-anchor="end" font-size="9" fill="#475569">{v}</text>')
        div_x = x0 + pw / 2
        parts.append(f'<line x1="{div_x:.1f}" y1="{y0}" x2="{div_x:.1f}" y2="{y0+ph}" stroke="#94a3b8" stroke-dasharray="4,3"/>')
        parts.append(f'<text x="{x0+pw/4:.1f}" y="{y0-8}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#475569">Via Caddy (c=25, p95 ms)</text>')
        parts.append(f'<text x="{x0+3*pw/4:.1f}" y="{y0-8}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f766e">In-process 1,500 Sources (p50 ms)</text>')

        gw = pw / len(items)
        for i, (lbl, bef, aft) in enumerate(items):
            cx = x0 + i * gw + gw / 2
            hb = max(2, (bef / max_y) * ph)
            ha = max(2, (aft / max_y) * ph)
            parts.append(f'<rect x="{cx-21:.1f}" y="{y0+ph-hb:.1f}" width="19" height="{hb:.1f}" rx="2" fill="#94a3b8"/>')
            parts.append(f'<rect x="{cx+2:.1f}" y="{y0+ph-ha:.1f}" width="19" height="{ha:.1f}" rx="2" fill="#0f766e"/>')
            parts.append(f'<text x="{cx-11.5:.1f}" y="{y0+ph-hb-4:.1f}" text-anchor="middle" font-size="8.1" font-weight="600" fill="#475569">{bef:.1f}</text>')
            parts.append(f'<text x="{cx+11.5:.1f}" y="{y0+ph-ha-4:.1f}" text-anchor="middle" font-size="8.1" font-weight="700" fill="#0f766e">{aft:.1f}</text>')
            l1, l2 = lbl.split("\n")
            parts.append(f'<text x="{cx:.1f}" y="{y0+ph+14}" text-anchor="middle" font-size="8.8" font-weight="600" fill="#0f172a">{l1}</text>')
            parts.append(f'<text x="{cx:.1f}" y="{y0+ph+25}" text-anchor="middle" font-size="7.8" fill="#64748b">{l2}</text>')

        parts.append(f'<rect x="{x0+85}" y="{y0+ph+43}" width="11" height="8" fill="#94a3b8"/><text x="{x0+100}" y="{y0+ph+50}" font-size="9" fill="#334155">Before #232 (d0893e0)</text>')
        parts.append(f'<rect x="{x0+240}" y="{y0+ph+43}" width="11" height="8" fill="#0f766e"/><text x="{x0+255}" y="{y0+ph+50}" font-size="9" fill="#334155">After #232 (Snapshot + ETag)</text>')
        parts.append(f'<text x="{x0+pw/2}" y="14" text-anchor="middle" font-size="11.2" font-weight="700" fill="#0f172a">(B) Catalog Snapshot &amp; ETag Impact (#232, 2026-11-30)</text>')
        return "".join(parts)

    body = f"""
    <div class="title">Per-Endpoint Latency Breakdown &amp; Catalog Snapshot / HTTP ETag Optimization Impact</div>
    <div class="subtitle">Primary bottlenecks were login-path connection holding (pre-#233 Argon2) and repeated catalog scans across read endpoints.</div>
    <svg viewBox="0 0 1152 365" width="1152" height="365" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, Arial, sans-serif">
      {panel_a()}
      {panel_b()}
    </svg>
    <div class="source-note">Source: <code>docs/notes/qa/reports/week-4-load-test.md</code> §§2 &amp; 7. Scaling the catalog 5× adds only 0.1% Python work on <code>sources:summary</code> (previously +127%).</div>
    """
    render_html("fig07_latency_breakdown_opt.png", body, 1200, 460)


def fig08_pool_pg_stats() -> None:
    def panel_a() -> str:
        x0, y0, pw, ph = 212, 34, 340, 260
        max_x = 700
        rows = [
            ("DELETE auth_sessions", 627.4, "1,000 × 0.63 ms"),
            ("SELECT catalog_embeddings #1", 624.9, "1,000 × 0.62 ms"),
            ("INSERT auth_sessions", 568.2, "1,000 × 0.57 ms"),
            ("SELECT auth_sessions (check)", 471.6, "5,000 × 0.09 ms"),
            ("SELECT users", 389.8, "5,000 × 0.08 ms"),
            ("SELECT catalog_embeddings #2", 360.7, "1,000 × 0.36 ms"),
            ("SELECT roadmaps", 346.4, "4,000 × 0.09 ms"),
            ("SELECT courses", 329.5, "4,000 × 0.08 ms"),
            ("SELECT roadmap_nodes #1", 238.0, "2,000 × 0.12 ms"),
            ("SELECT roadmap_nodes #2", 198.8, "2,000 × 0.10 ms"),
        ]
        parts = []
        for v in range(0, 701, 100):
            xx = x0 + (v / max_x) * pw
            parts.append(f'<line x1="{xx:.1f}" y1="{y0}" x2="{xx:.1f}" y2="{y0+ph}" stroke="#e2e8f0"/>')
            parts.append(f'<text x="{xx:.1f}" y="{y0+ph+14}" text-anchor="middle" font-size="8.8" fill="#475569">{v}</text>')
        rh = ph / len(rows)
        for i, (lbl, tot, meta) in enumerate(rows):
            cy = y0 + i * rh + rh / 2
            bw = (tot / max_x) * pw
            col = "#d97706" if i < 2 else "#0f766e"
            parts.append(f'<text x="{x0-7}" y="{cy+3.2:.1f}" text-anchor="end" font-size="8.9" font-family="Consolas, monospace" fill="#0f172a">{lbl}</text>')
            parts.append(f'<rect x="{x0}" y="{cy-8:.1f}" width="{bw:.1f}" height="16" rx="2.5" fill="{col}"/>')
            parts.append(f'<text x="{x0+bw+4:.1f}" y="{cy+3.2:.1f}" font-size="8.1" fill="#334155">{tot:.1f} ms ({meta})</text>')
        parts.append(f'<text x="{x0+pw/2}" y="{y0+ph+32}" text-anchor="middle" font-size="9.5" fill="#475569">Total DB execution time (ms) during ~70 s run</text>')
        parts.append(f'<text x="{x0+pw/2-30}" y="14" text-anchor="middle" font-size="11.2" font-weight="700" fill="#0f172a">(A) Top 10 pg_stat_statements Queries (total ≈ 4.2 s)</text>')
        return "".join(parts)

    def panel_b() -> str:
        x0, y0, pw, ph = 668, 34, 456, 260
        max_x = 135
        configs = [
            ("API_WORKERS=8\n(legacy default 5+10)", 120, 0, "#dc2626", "EXCEEDS LIMIT (+20) · 170 errors (3.1%)"),
            ("API_WORKERS=2\n(11-23 benchmark)", 30, 0, "#64748b", "30 / 100 connections"),
            ("Prod Compose #233\n(4×(6+4) + 1×(2+2))", 40, 4, "#0f766e", "44 / 100 (56 headroom)"),
        ]
        parts = []
        for v in range(0, 121, 20):
            xx = x0 + (v / max_x) * pw
            parts.append(f'<line x1="{xx:.1f}" y1="{y0}" x2="{xx:.1f}" y2="{y0+ph}" stroke="#e2e8f0"/>')
            parts.append(f'<text x="{xx:.1f}" y="{y0+ph+14}" text-anchor="middle" font-size="9" fill="#475569">{v}</text>')
        lim_x = x0 + (100 / max_x) * pw
        parts.append(f'<line x1="{lim_x:.1f}" y1="{y0}" x2="{lim_x:.1f}" y2="{y0+ph}" stroke="#dc2626" stroke-width="2" stroke-dasharray="6,3"/>')
        parts.append(f'<text x="{lim_x-4:.1f}" y="{y0+13}" text-anchor="end" font-size="8.8" font-weight="700" fill="#dc2626">PG max_connections = 100</text>')

        rh = ph / 3
        for i, (lbl, api_c, wrk_c, col, note) in enumerate(configs):
            cy = y0 + i * rh + rh / 2 + 6
            wa = (api_c / max_x) * pw
            ww = (wrk_c / max_x) * pw
            l1, l2 = lbl.split("\n")
            parts.append(f'<text x="{x0}" y="{cy-22:.1f}" font-size="9.6" font-weight="700" fill="#0f172a">{l1} <tspan font-weight="400" fill="#64748b">{l2}</tspan></text>')
            parts.append(f'<rect x="{x0}" y="{cy-14:.1f}" width="{wa:.1f}" height="28" rx="3" fill="{col}"/>')
            if wrk_c:
                parts.append(f'<rect x="{x0+wa:.1f}" y="{cy-14:.1f}" width="{ww:.1f}" height="28" rx="2" fill="#4f46e5"/>')
            parts.append(f'<text x="{x0+8:.1f}" y="{cy+4:.1f}" font-size="9.1" font-weight="700" fill="#ffffff">{api_c + wrk_c} conn</text>')
            note_x = min(x0 + pw - 2, x0 + wa + ww + 8)
            if i == 0:
                parts.append(f'<rect x="{x0+6}" y="{cy+16:.1f}" width="232" height="16" rx="3" fill="#fef2f2" stroke="#fca5a5"/>')
                parts.append(f'<text x="{x0+122}" y="{cy+27:.1f}" text-anchor="middle" font-size="8.2" font-weight="700" fill="#dc2626">{note}</text>')
            else:
                parts.append(f'<text x="{note_x:.1f}" y="{cy+4:.1f}" text-anchor="start" font-size="8.8" font-weight="600" fill="{col}">{note}</text>')

        parts.append(f'<text x="{x0+pw/2}" y="{y0+ph+32}" text-anchor="middle" font-size="9.5" fill="#475569">Max connections: workers × (pool_size + max_overflow) + worker</text>')
        parts.append(f'<text x="{x0+pw/2}" y="14" text-anchor="middle" font-size="11.2" font-weight="700" fill="#0f172a">(B) PostgreSQL Connection Pool Budget</text>')
        return "".join(parts)

    body = f"""
    <div class="title">PostgreSQL Query Profile &amp; Connection Pool Exhaustion Under Worker Scaling</div>
    <div class="subtitle">Database execution totaled only ~4.2 s of a ~70 s run (6%), yet raising <code>API_WORKERS=8</code> without pool caps triggered <code>remaining connection slots</code> errors.</div>
    <svg viewBox="0 0 1152 365" width="1152" height="365" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, Arial, sans-serif">
      {panel_a()}
      {panel_b()}
    </svg>
    <div class="source-note">Source: <code>docs/notes/qa/reports/week-4-load-test.md</code> §§3 &amp; 4 and <code>deploy/docker-compose.prod.yml</code> (HEAD <code>2a5e093</code>). Amber bars highlight the two queries targeted for optimization/background offloading (<code>prune_sessions</code>).</div>
    """
    render_html("fig08_pool_pg_stats.png", body, 1200, 460)


def fig09_eval_metrics() -> None:
    def panel_a() -> str:
        x0, y0, pw, ph = 225, 34, 345, 290
        metrics = [
            ("Syllabus 10 TXT (P2, Live)", 1.000, "#4f46e5"),
            ("Syllabus 13 mixed (Weeks, Off.)", 0.960, "#0f766e"),
            ("Syllabus 13 mixed (Weights, Off.)", 0.947, "#0f766e"),
            ("KG Concept F1 (5 CS, Live #279)", 0.573, "#4f46e5"),
            ("KG Strict Edge F1 (5 CS, Live #279)", 0.052, "#dc2626"),
            ("KG Concept F1 (10 syl, Off. #334)", 0.982, "#0f766e"),
            ("Resources P@5 (lim=10, Live #279)", 0.688, "#4f46e5"),
            ("Resources nDCG@5 (lim=10, Live)", 0.463, "#4f46e5"),
            ("Rec #160 db_only P@5 (Synth.)", 0.398, "#d97706"),
            ("Rec #160 db+ext P@5 (Synth.)", 0.840, "#d97706"),
            ("Rec #160 db+ext nDCG@5 (Synth.)", 0.873, "#d97706"),
            ("Q&A UC-12 Citations (Live #279)", 0.933, "#4f46e5"),
        ]
        parts = []
        for v in [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]:
            xx = x0 + v * pw
            parts.append(f'<line x1="{xx:.1f}" y1="{y0}" x2="{xx:.1f}" y2="{y0+ph}" stroke="#e2e8f0"/>')
            parts.append(f'<text x="{xx:.1f}" y="{y0+ph+14}" text-anchor="middle" font-size="8.8" fill="#475569">{v:.1f}</text>')
        rh = ph / len(metrics)
        for i, (lbl, val, col) in enumerate(metrics):
            cy = y0 + i * rh + rh / 2
            bw = val * pw
            parts.append(f'<text x="{x0-7}" y="{cy+3.2:.1f}" text-anchor="end" font-size="8.8" fill="#0f172a">{lbl}</text>')
            parts.append(f'<rect x="{x0}" y="{cy-8:.1f}" width="{max(2, bw):.1f}" height="15.5" rx="2.5" fill="{col}"/>')
            parts.append(f'<text x="{x0+bw+4:.1f}" y="{cy+3.2:.1f}" font-size="8.4" font-weight="700" fill="{col}">{val:.3f}</text>')
        parts.append(f'<text x="{x0+pw/2-20}" y="14" text-anchor="middle" font-size="11.2" font-weight="700" fill="#0f172a">(A) AI Evaluation Metrics by Evidence Source</text>')
        parts.append(f'<rect x="18" y="{y0+ph+30}" width="10" height="9" fill="#4f46e5"/><text x="32" y="{y0+ph+38}" font-size="8.7" fill="#334155">Live LLM (Gemini)</text>')
        parts.append(f'<rect x="140" y="{y0+ph+30}" width="10" height="9" fill="#0f766e"/><text x="154" y="{y0+ph+38}" font-size="8.7" fill="#334155">Offline Deterministic</text>')
        parts.append(f'<rect x="282" y="{y0+ph+30}" width="10" height="9" fill="#d97706"/><text x="296" y="{y0+ph+38}" font-size="8.7" fill="#334155">Synthetic (#160 oracle)</text>')
        parts.append(f'<rect x="424" y="{y0+ph+30}" width="10" height="9" fill="#dc2626"/><text x="438" y="{y0+ph+38}" font-size="8.7" fill="#334155">Key Weakness to Fix</text>')
        return "".join(parts)

    def panel_b() -> str:
        x0, y0, pw, ph = 668, 34, 456, 290
        max_y = 1300
        milestones = [
            ("Week 2\n10-31", 429, "SQLite"),
            ("v0.1\n11-01", 168, "SQLite"),
            ("v0.3\n11-08", 719, "SQLite"),
            ("v0.4\n11-12", 769, "SQLite"),
            ("Week 4\n11-18", 921, "SQLite"),
            ("Week 4\nPG16", 1166, "PG16*"),
            ("v0.5\n11-30", 1082, "collect"),
        ]
        parts = []
        for v in range(0, 1201, 200):
            yy = y0 + ph - (v / max_y) * ph
            parts.append(f'<line x1="{x0}" y1="{yy:.1f}" x2="{x0+pw}" y2="{yy:.1f}" stroke="#e2e8f0"/>')
            parts.append(f'<text x="{x0-8}" y="{yy+3.5:.1f}" text-anchor="end" font-size="8.8" fill="#475569">{v:,}</text>')
        gw = pw / len(milestones)
        for i, (lbl, cnt, kind) in enumerate(milestones):
            cx = x0 + i * gw + gw / 2
            bh = (cnt / max_y) * ph
            col = "#0f766e" if kind == "PG16*" else ("#64748b" if kind == "collect" else "#4f46e5")
            parts.append(f'<rect x="{cx-21:.1f}" y="{y0+ph-bh:.1f}" width="42" height="{bh:.1f}" rx="3" fill="{col}"/>')
            parts.append(f'<text x="{cx:.1f}" y="{y0+ph-bh-5:.1f}" text-anchor="middle" font-size="9" font-weight="700" fill="{col}">{cnt:,}</text>')
            l1, l2 = lbl.split("\n")
            parts.append(f'<text x="{cx:.1f}" y="{y0+ph+13}" text-anchor="middle" font-size="8.7" font-weight="600" fill="#0f172a">{l1}</text>')
            parts.append(f'<text x="{cx:.1f}" y="{y0+ph+24}" text-anchor="middle" font-size="8" fill="#64748b">{l2}</text>')

        parts.append(f'<rect x="{x0+8}" y="{y0+6}" width="260" height="44" rx="5" fill="#f1f5f9" stroke="#cbd5e1"/>')
        parts.append(f'<text x="{x0+18}" y="{y0+23}" font-size="9" font-weight="700" fill="#0f172a">Test files at HEAD 2a5e093 (2026-12-23):</text>')
        parts.append(f'<text x="{x0+18}" y="{y0+39}" font-size="8.8" fill="#334155">162 pytest · 113 UI Vitest · 18 Playwright E2E specs</text>')
        parts.append(f'<text x="{x0+pw/2}" y="14" text-anchor="middle" font-size="11.2" font-weight="700" fill="#0f172a">(B) Backend Test Case Growth Across Milestones</text>')
        parts.append(f'<text x="{x0}" y="{y0+ph+38}" font-size="8.2" fill="#64748b">*PG16 Week 4: 1,166 passed, 1 timing fail (546.8 vs 300 ms under load), 2 xfailed (#160).</text>')
        return "".join(parts)

    body = f"""
    <div class="title">Summary of AI Evaluation Metrics &amp; Automated Test Suite Growth</div>
    <div class="subtitle">Strictly separates live Gemini evaluations, deterministic offline parsers/graphs, and synthetic external fixtures (#160).</div>
    <svg viewBox="0 0 1152 382" width="1152" height="382" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, Arial, sans-serif">
      {panel_a()}
      {panel_b()}
    </svg>
    <div class="source-note">Source: <code>docs/notes/ai/live-eval-279.md</code>, <code>kg-quality-334.md</code>, <code>docs/progress/phase2/syllabus-*.json</code>, <code>docs/notes/qa/reports/week-1..4.md</code>, and <code>docs/releases/v0.1–v0.5.md</code>.</div>
    """
    render_html("fig09_eval_metrics.png", body, 1200, 476)


def fig10_test_pyramid_cicd() -> None:
    body = """
    <div class="title">Multi-Layer Test Pyramid &amp; Automated CI/CD Pipelines (GitHub Actions)</div>
    <div class="subtitle">Combines deterministic offline tests, architecture/safety invariants, 7 Playwright projects, and 3 CI/Pages/Release workflows.</div>
    <svg viewBox="0 0 1152 375" width="1152" height="375" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, Arial, sans-serif">
      <text x="270" y="24" text-anchor="middle" font-size="11.5" font-weight="700" fill="#0f172a">(A) Pathly Test Pyramid (Multi-Layer)</text>
      <polygon points="270,44 210,104 330,104" fill="#be123c"/>
      <text x="270" y="88" text-anchor="middle" font-size="9.2" font-weight="700" fill="#fff">Alpha &amp; Demo</text>
      <text x="342" y="84" font-size="9.1" fill="#334155">Lecturer Review (12-20), 9m30s Demo, Alpha (blank template)</text>

      <polygon points="205,109 162,162 378,162 335,109" fill="#d97706"/>
      <text x="270" y="139" text-anchor="middle" font-size="9.5" font-weight="700" fill="#fff">Lifecycle &amp; E2E (7 projects)</text>
      <text x="390" y="132" font-size="9.1" fill="#334155">18 Playwright specs + @axe-core/playwright</text>
      <text x="390" y="146" font-size="8.6" fill="#64748b">desktop/mobile-demo, api-contract, night, night-api, backend-ui*</text>

      <polygon points="157,167 110,224 430,224 383,167" fill="#0f766e"/>
      <text x="270" y="199" text-anchor="middle" font-size="9.8" font-weight="700" fill="#fff">AI Eval, Benchmarks &amp; Red-Team</text>
      <text x="442" y="191" font-size="9.1" fill="#334155">43 syllabus gold, 5 KG gold, 16 runners</text>
      <text x="442" y="205" font-size="8.6" fill="#64748b">30 leak, 24 companion, 20 piracy, 15 inj, 10 PII</text>

      <polygon points="105,229 58,286 482,286 435,229" fill="#4f46e5"/>
      <text x="270" y="261" text-anchor="middle" font-size="10" font-weight="700" fill="#fff">Integration &amp; Invariant Gates (SQLite + PG17)</text>
      <text x="494" y="253" font-size="9" fill="#334155">test_layers · schema_sync · openapi</text>
      <text x="494" y="267" font-size="8.6" fill="#64748b">k12_safety · safeguards · safe_fetch · smoke</text>

      <polygon points="53,291 12,348 528,348 487,291" fill="#1e293b"/>
      <text x="270" y="324" text-anchor="middle" font-size="10.2" font-weight="700" fill="#fff">Unit &amp; Component Tests — Offline Deterministic (LLM_PROVIDER=fake)</text>
      <text x="538" y="317" font-size="9" fill="#334155">162 pytest files + 113 UI Vitest files</text>
      <text x="538" y="331" font-size="8.6" fill="#64748b">in-memory SQLite, clock fixture</text>

      <line x1="726" y1="18" x2="726" y2="352" stroke="#cbd5e1" stroke-dasharray="4,3"/>

      <text x="940" y="24" text-anchor="middle" font-size="11.5" font-weight="700" fill="#0f172a">(B) 3 GitHub Actions Workflows</text>

      <rect x="744" y="42" width="396" height="162" rx="9" fill="#eef2ff" stroke="#4f46e5" stroke-width="1.4"/>
      <text x="758" y="62" font-size="10.2" font-weight="700" fill="#1e1b4b">1. ci.yml — Basic CI (push / PR → main, dev)</text>

      <rect x="758" y="74" width="118" height="114" rx="6" fill="#fff" stroke="#6366f1"/>
      <text x="817" y="92" text-anchor="middle" font-size="9.5" font-weight="700" fill="#312e81">frontend</text>
      <text x="765" y="109" font-size="8.2" fill="#334155">• Node 24.22.1 + pnpm</text>
      <text x="765" y="123" font-size="8.2" fill="#334155">• pnpm test (Vitest)</text>
      <text x="765" y="137" font-size="8.2" fill="#334155">• pnpm run build</text>
      <text x="765" y="151" font-size="8.2" fill="#334155">• Playwright Chromium</text>
      <text x="765" y="165" font-size="8.2" fill="#4f46e5">• 7-day artifact retention</text>

      <rect x="884" y="74" width="122" height="114" rx="6" fill="#fff" stroke="#6366f1"/>
      <text x="945" y="92" text-anchor="middle" font-size="9.5" font-weight="700" fill="#312e81">lint-and-sanity</text>
      <text x="891" y="109" font-size="8.2" fill="#334155">• ruff check .</text>
      <text x="891" y="123" font-size="8.2" fill="#334155">• pytest tests/ (OCR)</text>
      <text x="891" y="137" font-size="8.2" fill="#334155">• db scan-secrets</text>
      <text x="891" y="151" font-size="8.2" fill="#334155">• ai benchmark valid.</text>
      <text x="891" y="165" font-size="8.2" fill="#334155">• exercise recall (#226)</text>
      <text x="891" y="179" font-size="8.2" fill="#4f46e5">• branch check (PR)</text>

      <rect x="1014" y="74" width="114" height="114" rx="6" fill="#fff" stroke="#0f766e"/>
      <text x="1071" y="92" text-anchor="middle" font-size="9.5" font-weight="700" fill="#115e59">postgres-int.</text>
      <text x="1021" y="109" font-size="8.2" fill="#334155">• postgres:17 service</text>
      <text x="1021" y="123" font-size="8.2" fill="#334155">• pytest tests/ -q</text>
      <text x="1021" y="137" font-size="8.2" fill="#334155">• roles.sql least-priv</text>
      <text x="1021" y="151" font-size="8.2" fill="#334155">• migrate as owner</text>
      <text x="1021" y="165" font-size="8.2" fill="#334155">• API as pathly_app</text>
      <text x="1021" y="179" font-size="8.2" fill="#0f766e">• assert deny CREATE</text>

      <rect x="744" y="218" width="396" height="60" rx="8" fill="#f0fdfa" stroke="#0f766e" stroke-width="1.3"/>
      <text x="758" y="238" font-size="10" font-weight="700" fill="#115e59">2. pages.yml — Static UI Demo on GitHub Pages</text>
      <text x="758" y="256" font-size="8.6" fill="#334155">export_demo_course --check → build:pages → playwright.pages.config.ts → Deploy</text>

      <rect x="744" y="290" width="396" height="60" rx="8" fill="#fef3c7" stroke="#d97706" stroke-width="1.3"/>
      <text x="758" y="310" font-size="10" font-weight="700" fill="#78350f">3. release.yml — Tagged Release Pipeline (v*)</text>
      <text x="758" y="328" font-size="8.6" fill="#334155">Reuses ci.yml → verifies tag == ui/package.json → pathly-ui-$TAG.zip → Release notes</text>
    </svg>
    <div class="source-note">Source: <code>.github/workflows/{ci,pages,release}.yml</code>, <code>ui/playwright.config.ts</code>, and <code>docs/notes/qa/TEST_PLAN.md</code> (HEAD <code>2a5e093</code>).</div>
    """
    render_html("fig10_test_pyramid_cicd.png", body, 1200, 465)


def make_composite(name: str, items: list[tuple[str, str]], cols: int, target_w: int = 1800, pad: int = 24, label_h: int = 44) -> None:
    """Create a crisp framed side-by-side composite of real existing screenshots."""
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    font = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 22)
    rows = (len(items) + cols - 1) // cols
    cell_w = (target_w - pad * (cols + 1)) // cols

    imgs = []
    for rel_path, caption in items:
        full = REPO_ROOT / rel_path
        im = Image.open(full).convert("RGB")
        scale = cell_w / im.width
        new_h = int(im.height * scale)
        if new_h > int(cell_w * 1.35):
            new_h = int(cell_w * 1.35)
            im = im.resize((cell_w, int(im.height * scale)), Image.Resampling.LANCZOS).crop((0, 0, cell_w, new_h))
        else:
            im = im.resize((cell_w, new_h), Image.Resampling.LANCZOS)
        imgs.append((im, caption))

    row_heights = []
    for r in range(rows):
        chunk = imgs[r * cols : (r + 1) * cols]
        row_heights.append(max(im.height for im, _ in chunk) + label_h)

    total_h = pad * (rows + 1) + sum(row_heights)
    canvas = Image.new("RGB", (target_w, total_h), (248, 250, 252))
    draw = ImageDraw.Draw(canvas)

    y = pad
    for r in range(rows):
        chunk = imgs[r * cols : (r + 1) * cols]
        for c, (im, caption) in enumerate(chunk):
            x = pad + c * (cell_w + pad)
            draw.rounded_rectangle([x - 2, y - 2, x + cell_w + 2, y + im.height + label_h - 6], radius=8, fill=(255, 255, 255), outline=(203, 213, 225), width=2)
            canvas.paste(im, (x, y))
            draw.text((x + 12, y + im.height + 7), caption, fill=(15, 23, 42), font=font)
        y += row_heights[r] + pad

    out = ASSETS_DIR / name
    canvas.save(out, "PNG", optimize=True)
    print(f"COMPOSITE {name} ({canvas.size[0]}x{canvas.size[1]}, {out.stat().st_size // 1024} KB)")


def main() -> None:
    fig01_architecture()
    fig02_user_flows()
    fig03_erd_1_3()
    fig04_erd_4_6()
    fig05_ai_pipeline_trust()
    fig06_latency_overview()
    fig07_latency_breakdown_opt()
    fig08_pool_pg_stats()
    fig09_eval_metrics()
    fig10_test_pyramid_cicd()

    make_composite(
        "shot_tabs_trio.png",
        [
            ("docs/screenshots/341/roadmap.png", "Tab 1: Roadmap (1366×768)"),
            ("docs/screenshots/341/library.png", "Tab 2: Library (1366×768)"),
            ("docs/screenshots/341/schedule.png", "Tab 3: Schedule (1366×768)"),
        ],
        cols=3,
        target_w=1920,
    )
    make_composite(
        "shot_graph_themes.png",
        [
            ("docs/screenshots/graph-v0.4/graph-light.png", "Knowledge Graph — Light Mode (v0.4)"),
            ("docs/screenshots/graph-v0.4/graph-dark.png", "Knowledge Graph — Dark Mode (v0.4)"),
        ],
        cols=2,
        target_w=1800,
    )
    make_composite(
        "shot_mina_ux.png",
        [
            ("docs/notes/uiux/mina-613/01-confirm-card.png", "MinaActionCard — Action confirmation"),
            ("docs/notes/uiux/mina-613/02-story-expression.png", "MinaStory — Expression & dialogue"),
            ("docs/notes/uiux/mina-613/04-achievements.png", "MinaAchievements — Learning badges"),
        ],
        cols=3,
        target_w=1920,
    )
    make_composite(
        "shot_mobile_consent.png",
        [
            ("docs/notes/uiux/graph-108-110/08-mobile-node-panel.png", "NodePanel — Mobile 390×844"),
            ("docs/screenshots/289/registration-consent.png", "K-12 Registration & Parental Consent"),
        ],
        cols=2,
        target_w=1100,
    )
    make_composite(
        "shot_ux_controls.png",
        [
            ("docs/notes/uiux/graph-108-110/02-cycle-blocked.png", "(a) Cycle-creating edge blocked (HTTP 409)"),
            ("docs/screenshots/230/update-proposal.png", "(b) Safe syllabus update proposal w/ Undo (#230)"),
        ],
        cols=2,
        target_w=1700,
    )
    make_composite(
        "shot_lecturer_before_after.png",
        [
            ("docs/qa/reports/lecturer-review-2026-12-20/anh/03_cau_hoi_vo_nghia_va_mina_che_nut.png", "Before: Stage question & Mina button overlap (1440×900)"),
            ("docs/qa/reports/lecturer-review-2026-12-20/anh/sau-khi-sua/02_cau_hoi_kiem_tra_chang.png", "After: Stage test & dynamic hitPath (#578–#584)"),
            ("docs/qa/reports/lecturer-review-2026-12-20/anh/05_lich_khong_xep_duoc.png", "Before: Availability editor missing from UI"),
            ("docs/qa/reports/lecturer-review-2026-12-20/anh/sau-khi-sua/01_dat_gio_ranh.png", "After: Interactive free-time scheduler active"),
        ],
        cols=2,
        target_w=1800,
    )


if __name__ == "__main__":
    main()
