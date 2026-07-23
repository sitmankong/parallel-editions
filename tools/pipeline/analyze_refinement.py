# -*- coding: utf-8 -*-
"""Summarize LLM-refinement outcomes by their original LaBSE score."""
from __future__ import annotations

import argparse
import json
import math


def load_windows(report):
    rows = []
    for chapter in report.get("chapters", []):
        refinement = chapter.get("refinement") or {}
        for window in refinement.get("windows", []):
            attempts = window.get("attempts") or []
            score = window.get("trigger_min_score")
            metric = "trigger_min_score"
            if score is None:
                score = window.get("baseline_score")
                metric = "window_baseline_mean"
            if score is None:
                scored = [a.get("baseline_score") for a in attempts
                          if a.get("baseline_score") is not None]
                score = scored[0] if scored else None
                metric = "window_baseline_mean"

            baseline = window.get("baseline")
            unchanged = any(
                attempt.get("unchanged") is True or
                (baseline is not None and attempt.get("groups") == baseline)
                for attempt in attempts)
            rows.append({
                "chapter": chapter.get("id"),
                "score": score,
                "metric": metric,
                "calls": len(attempts),
                "accepted": bool(window.get("accepted")),
                "unchanged": unchanged,
                "invalid_calls": sum(1 for a in attempts if a.get("error")),
            })
    return rows


def pct(numerator, denominator):
    return 100.0 * numerator / denominator if denominator else 0.0


def print_summary(rows, bucket_width=0.05):
    scored = [row for row in rows if row["score"] is not None]
    print("windows=%d scored=%d calls=%d accepted=%d unchanged=%d invalid_calls=%d" % (
        len(rows), len(scored), sum(r["calls"] for r in rows),
        sum(r["accepted"] for r in rows), sum(r["unchanged"] for r in rows),
        sum(r["invalid_calls"] for r in rows)))
    if not scored:
        return

    metrics = sorted({row["metric"] for row in scored})
    print("score_metric=%s" % ",".join(metrics))
    print("\nscore bucket  windows  accepted  accept%  unchanged  unchanged%")
    buckets = {}
    for row in scored:
        lower = math.floor(float(row["score"]) / bucket_width) * bucket_width
        buckets.setdefault(round(lower, 10), []).append(row)
    for lower, group in sorted(buckets.items()):
        accepted = sum(row["accepted"] for row in group)
        unchanged = sum(row["unchanged"] for row in group)
        print("[%0.2f,%0.2f) %8d %9d %7.1f%% %10d %9.1f%%" % (
            lower, lower + bucket_width, len(group), accepted,
            pct(accepted, len(group)), unchanged, pct(unchanged, len(group))))

    accepted_total = sum(row["accepted"] for row in scored)
    print("\nif score is below  windows kept  accepted kept  accept%  accepted recall")
    for threshold in [x / 100.0 for x in range(25, 86, 5)]:
        kept = [row for row in scored if row["score"] < threshold]
        accepted = sum(row["accepted"] for row in kept)
        print("< %0.2f %15d %14d %7.1f%% %14.1f%%" % (
            threshold, len(kept), accepted, pct(accepted, len(kept)),
            pct(accepted, accepted_total)))


def main():
    parser = argparse.ArgumentParser(
        description="Analyze refinement acceptance and unchanged rates by original score")
    parser.add_argument("report", help="pipeline report.json")
    parser.add_argument("--bucket-width", type=float, default=0.05)
    args = parser.parse_args()
    with open(args.report, encoding="utf-8") as handle:
        report = json.load(handle)
    print_summary(load_windows(report), args.bucket_width)


if __name__ == "__main__":
    main()
