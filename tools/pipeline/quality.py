# -*- coding: utf-8 -*-
"""Pre-publication quality summaries for sentence alignment output."""
from __future__ import annotations


def alignment_diagnostics(chapters, min_average_score=0.75, max_gap_rate=0.02,
                          coverage_mode="complete"):
    if coverage_mode not in {"complete", "abridged"}:
        raise ValueError("coverage_mode must be 'complete' or 'abridged'")
    total_beads = sum(chapter["beads"] for chapter in chapters)
    total_gaps = sum(chapter["gaps"] for chapter in chapters)
    has_sentence_coverage = all(
        "sentences" in chapter and "gap_sentences" in chapter
        for chapter in chapters)
    if has_sentence_coverage:
        sentence_totals = {
            side: sum(chapter["sentences"][side] for chapter in chapters)
            for side in ("en", "zh")
        }
        sentence_gaps = {
            side: sum(chapter["gap_sentences"][side] for chapter in chapters)
            for side in ("en", "zh")
        }
        total_sentence_units = sum(sentence_totals.values())
        total_sentence_gaps = sum(sentence_gaps.values())
        gap_rate = (total_sentence_gaps / total_sentence_units
                    if total_sentence_units else 1.0)
        side_gap_rates = {
            side: (sentence_gaps[side] / sentence_totals[side]
                   if sentence_totals[side] else 1.0)
            for side in ("en", "zh")
        }
    else:
        # Backward compatibility for callers constructing legacy chapter
        # summaries without sentence-unit coverage.
        sentence_totals = sentence_gaps = side_gap_rates = None
        total_sentence_gaps = None
        gap_rate = total_gaps / total_beads if total_beads else 1.0
    all_score_count = sum(chapter["score_stats"]["count"] for chapter in chapters)
    all_score_sum = sum(chapter["score_stats"]["sum"] for chapter in chapters)
    linked_score_count = sum(
        chapter["score_stats"].get(
            "linked_count", chapter["score_stats"]["count"] - chapter["gaps"])
        for chapter in chapters)
    linked_score_sum = sum(
        chapter["score_stats"].get("linked_sum", chapter["score_stats"]["sum"])
        for chapter in chapters)
    linked_zero = sum(chapter["score_stats"]["linked_zero"] for chapter in chapters)
    linked_average = linked_score_sum / linked_score_count if linked_score_count else 0.0
    all_bead_average = all_score_sum / all_score_count if all_score_count else 0.0
    gap_bead_rate = total_gaps / total_beads if total_beads else 1.0
    blockers, warnings = [], []
    if linked_zero:
        blockers.append({"code": "zero-confidence", "message":
                         "linked sentence groups have confidence 0", "count": linked_zero})
    if gap_rate > max_gap_rate:
        issue = {"code": "excessive-gaps", "message":
                 ("abridged edition has substantial explicitly unpaired content"
                  if coverage_mode == "abridged" else
                 "alignment sentence gap rate exceeds the publication threshold"),
                 "actual": round(gap_rate, 4), "maximum": max_gap_rate}
        (warnings if coverage_mode == "abridged" else blockers).append(issue)
    if linked_average < min_average_score:
        blockers.append({"code": "low-average-score", "message":
                         "mean linked alignment score is below the publication threshold",
                         "actual": round(linked_average, 4), "minimum": min_average_score})
    return {
        "publishable": not blockers,
        "chapters": len(chapters),
        "beads": total_beads,
        "gaps": total_gaps,
        "gap_rate": round(gap_rate, 4),
        "gap_rate_basis": ("unpaired-sentence-units" if has_sentence_coverage
                           else "legacy-gap-beads"),
        "gap_bead_rate": round(gap_bead_rate, 4),
        "sentence_gaps": None if not has_sentence_coverage else {
            "en": sentence_gaps["en"], "zh": sentence_gaps["zh"],
            "total": total_sentence_gaps,
        },
        "sentence_gap_rates": None if not has_sentence_coverage else {
            "en": round(side_gap_rates["en"], 4),
            "zh": round(side_gap_rates["zh"], 4),
        },
        "average_score": round(linked_average, 4),
        "linked_average_score": round(linked_average, 4),
        "all_bead_average_score": round(all_bead_average, 4),
        "score_basis": "linked-beads-only",
        "coverage_mode": coverage_mode,
        "thresholds": {"max_gap_rate": max_gap_rate,
                       "min_average_score": min_average_score},
        "blockers": blockers,
        "warnings": warnings,
    }
