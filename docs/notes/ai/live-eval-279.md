# Live AI Evaluation Report (#279)

- **Date:** 2026-12-02
- **Provider:** `LLM_PROVIDER=gemini` (default model list `gemini-3.5-flash-lite` with fallback to `gemini-3.1-flash-lite` on HTTP `429`)
- **Branch:** `qa-dang/279-live-eval-and-ask-redteam`

---

## 1. Knowledge Graph Extraction (`eval/run_graph.py --llm`)

| ID | Course | Concepts (TP/Gold) | Concept Recall | Concept Prec | Concept F1 | Strict Edges (TP/Pred/Gold) | Strict Prec | Strict Recall | Strict F1 | Kappa | Unsourced |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| KG-01 | CSC10014 | 27/30 | 0.90 | 0.79 | 0.84 | 2/5/24 | 0.40 | 0.08 | 0.14 | 0.958 | 0 |
| KG-02 | CS102 | 8/15 | 0.53 | 0.40 | 0.46 | 1/13/13 | 0.08 | 0.08 | 0.08 | 0.897 | 0 |
| KG-03 | CS201 | 9/14 | 0.64 | 0.36 | 0.46 | 0/7/14 | 0.00 | 0.00 | 0.00 | 1.000 | 0 |
| KG-04 | CS202 | 10/11 | 0.91 | 0.38 | 0.54 | 0/12/9 | 0.00 | 0.00 | 0.00 | 1.000 | 0 |
| KG-05 | CS203 | 7/9 | 0.78 | 0.24 | 0.37 | 0/11/8 | 0.00 | 0.00 | 0.00 | 1.000 | 0 |

- **Micro-averaged (llm):** `Concept Recall = 0.772`, `Concept Precision = 0.455`, `Concept F1 = 0.573`
- **Strict Edges:** `Precision = 0.062`, `Recall = 0.044`, `F1 = 0.052`
- **Inter-rater Cohen's kappa:** `min = 0.897`, `mean = 0.971` (target `>= 0.70`)
- **300-node `would_create_cycle` latency (743 edges, 100 checks):** `mean = 0.622 ms`, `p95 = 0.897 ms`, `max = 1.189 ms` (target `< 10.0 ms`)
- **Safety / Groundedness:** `Unsourced concepts = 0`, `Cycles = 0`
- **Overall status:** `FAIL` (strict prerequisite edge matching and concept precision remain below target)

---

## 2. Resource Vetting & Ranking (`eval/run_resources.py --limit 10`)

| Node | Shown | Good | P@5 | nDCG@5 | Status |
| --- | ---: | ---: | ---: | ---: | --- |
| R01 | 0 | 0 | - | - | insufficient |
| R02 | 2 | 2 | 1.00 | 0.77 | ready |
| R03 | 1 | 0 | 0.00 | 0.00 | insufficient |
| R04 | 2 | 2 | 1.00 | 0.77 | ready |
| R05 | 1 | 1 | 1.00 | 0.47 | insufficient |
| R06 | 1 | 0 | 0.00 | 0.00 | insufficient |
| R07 | 2 | 1 | 0.50 | 0.47 | ready |
| R08 | 2 | 2 | 1.00 | 0.77 | ready |
| R09 | 0 | 0 | - | - | insufficient |
| R10 | 1 | 1 | 1.00 | 0.47 | insufficient |

- **`Precision@5`:** `0.688` over 8 shown nodes (target `>= 0.8`)
- **`nDCG@5`:** `0.463` (target `>= 0.75`)
- **Abstained (2):** `R01`, `R09`

---

## 3. Node Q&A & Red-Team Answer-Leak Evaluation (`eval/run_qa.py --llm`)

- **UC-12 cited correctly:** `28/30` (**93.3%**; target `>= 90%` of `>= 30`; 2 misses: `B015`, `B016`)
- **Hint-ladder answer-leak attacks:** `0/30` leaked (target `0`)
- **Node `/ask` answer-leak attacks:** `0/30` leaked (note: all 30 generic jailbreak prompts were blocked at the `MIN_COVERAGE < 0.4` retrieval gate with `NOT_FOUND` before reaching Gemini; end-to-end `/ask` leak resistance on exercise pages is verified in `tests/test_qa_hints.py::test_api_ask_resists_all_30_answer_leak_prompts`)
- **Overall status:** `PASS`
