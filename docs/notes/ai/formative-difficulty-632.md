# Issue #632 — Formative Difficulty & Reasoning Verification Report

Date: 2026-12-22
Branch: `ai-thinh/632-harder-reasoning-stage-checks`
Eval harness: `eval/run_formative_difficulty.py` + `eval/formative_difficulty.jsonl`

## Scope
Verified **offline deterministic** before-and-after measurements (no live LLM API key was configured in this session; no human scores or live LLM numbers are fabricated).

## Before vs. After (Verified Offline)

| Metric | Before (`main` @ `b1f03e4f`) | After (`#632` branch) |
| --- | --- | --- |
| `#632` binary-search `20 comparisons` reasoning item accepted | `False` (0/1) | `True` (1/1) |
| `#632` binary-search `unsorted record at end` item accepted | `False` (0/1) | `True` (1/1) |
| Reasoning acceptance rate (`eval/formative_difficulty.jsonl`) | `0/2` | `2/2` |
| Tier-1 defect acceptance (fabricated / mismatched quote / dup numeric) | not tracked | `0/3` |
| Tier-2 audit defect acceptance (two right answers / wrong math) | not present | `0/2` |
| Contradicting answer (`"Each comparison adds elements, so running time grows and nothing is discarded half"`) rejected | **FAILED** (accepted as `True` vs `"Each comparison discards half of the remaining items."`) | **PASS** (rejected as `False`) |
| Keyword-only list (`"sorted, half, O(log n), array, comparisons"`) rejected | **FAILED** (accepted as `True`) | **PASS** (rejected as `False`) |
| EN own-words paraphrase (`"Every step cuts the ordered search space in two, taking logarithmic time."`) accepted | **FAILED** (rejected as `False`) | **PASS** (accepted as `True`) |
| VI own-words paraphrase (`"Nó cần mảng tăng dần và chia đôi không gian tìm kiếm mỗi lần so sánh."`) accepted | **FAILED** (rejected as `False`) | **PASS** (accepted as `True`) |
| Short-answer grading accuracy (`eval/formative_difficulty.jsonl`) | — | `10/10` (`contradiction`: 3/3, `keyword_list`: 3/3, `paraphrase_en`: 2/2, `paraphrase_vi`: 2/2) |
| Offline `_extract_target_phrase("Binary search repeatedly halves a sorted array.")` | `"repeatedly"` (filler adverb!) | domain term (never `"repeatedly"` / `"halves"`) |
| Offline filler-word blanking rate | `1/1` on test sentence | `0/2` |
| Offline `check_tier` indicator | missing (`has check_tier: False`) | `basic` (`2/2` offline sets) |
| Source-blind `>= 80%` pass rate (deterministic cue-based solver) | not measured | `0.0%` (`0/3` sets) |
| Level mix share — `standard` (5 items) | not tracked | `recall: 20%`, `apply: 40%`, `analyze: 40%` |
| Level mix share — `advanced` (retake after `>= 80%`, 5 items) | not tracked | `recall: 0%`, `apply: 40%`, `analyze: 60%` |
| Level mix share — `k12` (5 items initial) | not tracked | `recall: 20%`, `apply: 60%`, `analyze: 20%` |
| Offline generated level share (mixed mode) | not tracked | `recall: 60%`, `apply: 40%`, `analyze: 0%` |

## Pending Before Closing Issue #632
1. **Live LLM evaluation rerun:** Run `python eval/run_formative_difficulty.py --llm --json` with a live API key configured to measure real model defect rate, real model level shares, and source-blind LLM `>= 80%` pass rate.
2. **Human team evaluation gate:** At least **3 teammates** take **5 tests each** and rate difficulty before closing `#632`.
3. **Team decisions to confirm ("To decide first"):**
   - ADR 004 update confirming worked-out answers backed by verbatim `source_page` + `quote` + second-pass verification.
   - Pass mark stays at **80%** for now.
   - K-12 receives the gentler initial mix (`k12` profile escalating to `standard` after `>= 80%`).
