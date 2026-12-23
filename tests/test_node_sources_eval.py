"""Issue #102 done-when: CSC10014 coverage, blind Precision@5 and ``sources:summary`` p95;
issue #228: the 20+ syllabus benchmark, its two-rater labels and the regression guard."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

EVAL_DIR = Path(__file__).resolve().parents[1] / "eval"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from run_node_sources import (
    COVERAGE_TARGET,
    NODE_SOURCE_LABELS,
    P95_BUDGET_MS,
    PRECISION_TARGET,
    benchmark_syllabi,
    build_summary_load,
    cohen_kappa,
    evaluate_coverage,
    evaluate_precision,
    evaluate_syllabi,
    label_index,
    labelled_nodes,
    main,
    measure_latency,
    percentile,
    read_jsonl,
    select_sources,
)

ALL_SYLLABI_STRICT_BASELINE = 0.647  # pooled P@5 strict once one-word aliases stopped colliding (#272)
MAX_PRECISION_DROP = 0.05


def test_csc10014_roadmap_is_covered_and_the_rest_says_insufficient():
    """Epic #92: >= 90% of the real roadmap's topics covered, the others honest."""
    coverage = evaluate_coverage()
    assert coverage.nodes == 10  # one topic per week of the CSC10014 schedule
    assert coverage.covered_rate >= COVERAGE_TARGET
    assert coverage.misleading == 0  # never "ready" under the three-source bar
    assert coverage.unverified_shown == 0
    assert coverage.passed


def test_selection_never_reads_the_labels():
    """Flipping every label leaves the chosen sources unchanged, so scoring is blind."""
    cases = labelled_nodes()
    flipped = [
        {**case, "resources": [
            {**row, "label": "bad" if row["label"] == "good" else "good", "reason": ""}
            for row in case["resources"]
        ]}
        for case in cases
    ]
    assert select_sources(flipped) == select_sources(cases)


def test_precision_at_5_on_the_labelled_benchmark_nodes():
    """Every labelled source a node shows is a good one (judged precision).

    Strict precision also counts a source no label of the node covers as wrong; those
    are other weeks' labelled pages, so strict stays under the target until #106 labels
    what the matcher shows. The floor stops a regression without hiding the gap; it was
    0.6 until the sample gained CSC10014's week 4-9 sources (#94), which #106 never
    labelled (11 unjudged shown, strict 0.594, judged still 1.0). Scoring subject
    overlap from the narrower side lifted strict to 0.676 (14 unjudged shown).
    """
    precision = evaluate_precision()
    assert precision.nodes == 25  # 5 benchmark syllabi x 5 labelled weeks
    assert precision.judged >= PRECISION_TARGET
    assert precision.strict >= 0.65


def test_percentile_is_nearest_rank():
    assert percentile([5.0, 1.0, 3.0, 2.0, 4.0], 0.5) == 3.0
    assert percentile([float(i) for i in range(1, 21)], 0.95) == 19.0


def test_summary_p95_for_40_nodes_and_300_sources(app, client, headers, clock):
    """Every source shares the roadmap's subject and topic: the costliest pool per node.

    Runs on PostgreSQL in CI (``PATHLY_TEST_DATABASE_URL``) as well as SQLite.
    """
    roadmap = build_summary_load(client, headers, app.state.database.sessions, clock[0])
    path = f"/api/v1/roadmaps/{roadmap}/sources:summary"
    nodes = client.get(path, headers=headers).json()["nodes"]
    assert len(nodes) == 40 and all(n["source_count"] == 5 for n in nodes)
    # The API's CPU, not wall-clock time, which failed only on a loaded machine (#232).
    latency = measure_latency(lambda: client.get(path, headers=headers).status_code, "test",
                              clock=time.process_time)
    assert latency.p95_ms < P95_BUDGET_MS, latency


@pytest.mark.parametrize("runs", [1, 20])
def test_measure_latency_reports_every_run(runs):
    calls = []
    latency = measure_latency(lambda: calls.append(1) or 200, "stub", runs=runs, warmup=2)
    assert len(calls) == runs + 2 and latency.runs == runs


def test_all_syllabi_benchmark_and_regression_guard():
    """Issue #228: >= 20 syllabi, every shown source labelled, P@5 strict drop <= 0.05."""
    benchmark = evaluate_syllabi()
    # The regression set is exactly the labelled records; new gold files must not join it silently.
    assert [p.name[:2] for p in benchmark_syllabi()] == [f"{i:02d}" for i in range(1, 27)]
    assert len(benchmark.syllabi) >= 20
    assert benchmark.precision.unjudged_shown == 0 and not benchmark.unlabelled
    assert benchmark.precision.shown_nodes > 0
    assert benchmark.precision.strict >= ALL_SYLLABI_STRICT_BASELINE - MAX_PRECISION_DROP


def test_two_rater_labels_meet_kappa_threshold():
    """Issue #228: every row has both raters and an agreed label; kappa >= 0.6."""
    resources = [res for row in read_jsonl(NODE_SOURCE_LABELS) for res in row["resources"]]
    twice = [res for res in resources if res["rater_b"]]
    assert len(twice) >= 752
    for res in twice:
        assert {res["label"], res["rater_a"], res["rater_b"]} <= {"good", "bad"}, res["url"]
    assert cohen_kappa([r["rater_a"] for r in twice], [r["rater_b"] for r in twice]) >= 0.6
    # The 91 pairs of PR #662 were accepted with one rater; later pairs need two again.
    once = [res for res in resources if not res["rater_b"]]
    assert len(once) <= 91
    for res in once:
        assert res["label"] == res["rater_a"] and res["label"] in {"good", "bad"}, res["url"]


def test_cohen_kappa_matches_a_hand_count():
    # agree 3/4; chance (2/4)(1/4) + (2/4)(3/4) = 1/2; (3/4 - 1/2) / (1 - 1/2)
    assert cohen_kappa(["good", "good", "bad", "bad"], ["good", "bad", "bad", "bad"]) == 0.5
    assert cohen_kappa(["bad", "bad"], ["bad", "bad"]) == 1.0
    with pytest.raises(ValueError):
        cohen_kappa(["good"], [])


def test_label_index_separates_syllabi_sharing_course_code():
    """Syllabi sharing a course_code (CS201 of 03 and 21) stay apart by syllabus stem."""
    stems = {p.name.removesuffix(".gold.json") for p in benchmark_syllabi()}
    keys = [(row["node"]["syllabus"], int(row["node"]["week"]))
            for row in read_jsonl(NODE_SOURCE_LABELS)]
    assert {stem for stem, _ in keys} <= stems
    assert len(keys) == len(set(keys))

    index = label_index()
    data_structures = index[("03_cs201_data_structures", 9)]
    systems = index[("21_apcs_cs201_computer_systems_programming", 9)]
    assert "https://cp-algorithms.com/graph/breadth-first-search.html" in data_structures
    assert not any("Cache" in url or "Virtual_Memory" in url for url in data_structures)
    assert any("Cache" in url for url in systems)


@pytest.mark.parametrize("argv", [["--syllabi", "11_"], ["--all-syllabi", "--syllabi", "99_"]])
def test_benchmark_options_are_checked(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["run_node_sources.py", *argv])
    with pytest.raises(SystemExit) as exit_:
        main()
    assert exit_.value.code == 2
