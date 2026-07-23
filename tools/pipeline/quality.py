# -*- coding: utf-8 -*-
"""Pre-publication quality summaries for sentence alignment output."""
from __future__ import annotations


def alignment_diagnostics(chapters, min_average_score=0.75, max_gap_rate=0.02):
    total_beads = sum(chapter["beads"] for chapter in chapters)
    total_gaps = sum(chapter["gaps"] for chapter in chapters)
    score_count = sum(chapter["score_stats"]["count"] for chapter in chapters)
    score_sum = sum(chapter["score_stats"]["sum"] for chapter in chapters)
    linked_zero = sum(chapter["score_stats"]["linked_zero"] for chapter in chapters)
    average = score_sum / score_count if score_count else 0.0
    gap_rate = total_gaps / total_beads if total_beads else 1.0
    blockers = []
    if linked_zero:
        blockers.append({"code": "zero-confidence", "message":
                         "linked sentence groups have confidence 0", "count": linked_zero})
    if gap_rate > max_gap_rate:
        blockers.append({"code": "excessive-gaps", "message":
                         "alignment gap rate exceeds the publication threshold",
                         "actual": round(gap_rate, 4), "maximum": max_gap_rate})
    if average < min_average_score:
        blockers.append({"code": "low-average-score", "message":
                         "mean alignment score is below the publication threshold",
                         "actual": round(average, 4), "minimum": min_average_score})
    return {
        "publishable": not blockers,
        "chapters": len(chapters),
        "beads": total_beads,
        "gaps": total_gaps,
        "gap_rate": round(gap_rate, 4),
        "average_score": round(average, 4),
        "thresholds": {"max_gap_rate": max_gap_rate,
                       "min_average_score": min_average_score},
        "blockers": blockers,
    }
