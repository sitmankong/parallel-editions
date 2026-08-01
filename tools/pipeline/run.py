# -*- coding: utf-8 -*-
"""Book-agnostic bilingual EPUB alignment pipeline.

Example:
    .venv/bin/python tools/pipeline/run.py \
    --en english.epub --zh chinese.epub --book-id my-book \
    --chapter part1-ch01 --refine --llm-model qwen3.5:9b
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)

import emit
import evalgold
import ingest
import anchor_alignment
import pairing
import quality
import refine as refine_mod
import segment


def slug(value):
    out = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return out[:80] or "book"


def llm_client(args):
    if args.llm_provider == "ollama":
        return refine_mod.OllamaClient(
            args.llm_base_url, args.llm_model,
            temperature=args.llm_temperature,
            num_predict=args.llm_num_predict, num_ctx=args.llm_num_ctx,
            timeout=args.llm_timeout,
            presence_penalty=args.llm_presence_penalty,
            repeat_penalty=args.llm_repeat_penalty)
    if args.llm_provider == "anthropic":
        key = os.environ.get(args.llm_api_key_env or "ANTHROPIC_API_KEY")
        if not key:
            raise SystemExit("no API key in env for anthropic provider")
        return refine_mod.AnthropicClient(args.llm_model, key, args.llm_temperature)
    key = os.environ.get(args.llm_api_key_env) if args.llm_api_key_env else None
    return refine_mod.OpenAICompatClient(
        args.llm_base_url, args.llm_model, key, args.llm_temperature)


def section_lookup(structure):
    return {s["id"]: s for s in structure["sections"]}


def blocks_for(ids, lookup):
    """Flatten selected section body blocks into segment.py's lossless block form."""
    result = []
    for section_id in ids:
        for block in lookup[section_id]["blocks"]:
            item = {"text": block["text"],
                    "sep": "" if not result else "\n\n",
                    "is_verse": False,
                    "section_id": section_id}
            if block.get("locator"):
                item["locator"] = dict(block["locator"])
            result.append(item)
    return result


def refine_alignment(args, client, aligner, beads, scores, en_flat, zh_flat):
    windows = refine_mod.build_windows(beads, scores, args.loose_below)
    print("   %d window(s) to refine" % len(windows))
    accepted = 0
    audit = []
    embed_fn = lambda texts: aligner.model.encode(
        texts, normalize_embeddings=True, show_progress_bar=False)
    for a, b in reversed(windows):
        window = beads[a:b + 1]
        initial_scores = [float(score) for score in scores[a:b + 1]]
        trigger_scores = [score for score in initial_scores
                          if score < args.loose_below]
        en_idx = [i for bead in window for i in bead[0]]
        zh_idx = [i for bead in window for i in bead[1]]
        local = [([en_idx.index(i) + 1 for i in bead[0]],
                  [zh_idx.index(i) + 1 for i in bead[1]]) for bead in window]
        window_audit = {
            "bead_range": [a, b],
            "en_indices": [int(i) for i in en_idx],
            "zh_indices": [int(i) for i in zh_idx],
            "baseline": [{"en": en, "zh": zh} for en, zh in local],
            "initial_bead_scores": initial_scores,
            "trigger_scores": trigger_scores,
            "trigger_min_score": min(trigger_scores) if trigger_scores else None,
            "loose_below": args.loose_below,
        }
        ok, groups, log = refine_mod.refine_window(
            client, embed_fn,
            [en_flat[i] for i in en_idx], [zh_flat[i] for i in zh_idx], local,
            audit=window_audit)
        window_audit["accepted"] = ok
        audit.append(window_audit)
        for line in log:
            print("   [%d-%d] %s" % (a, b, line))
        if ok:
            beads[a:b + 1] = [
                ([en_idx[i - 1] for i in group["en"]],
                 [zh_idx[i - 1] for i in group["zh"]]) for group in groups]
            accepted += 1
    print("   accepted %d/%d windows" % (accepted, len(windows)))
    return beads, aligner.score_beads(beads, en_flat, zh_flat), audit


def parse_args():
    ap = argparse.ArgumentParser(description="Align an English EPUB with its Chinese translation")
    ap.add_argument("--en", required=True, help="English EPUB")
    ap.add_argument("--zh", required=True, help="Chinese EPUB")
    ap.add_argument("--book-id", help="stable output id (default: English filename)")
    ap.add_argument("--display-title", help="library title shown in the reader")
    ap.add_argument("--work-dir", default=os.path.join(PROJECT, "work"))
    ap.add_argument("--data-dir", default=os.path.join(PROJECT, "data"))
    ap.add_argument("--calibre", help="path to ebook-convert")
    ap.add_argument("--force-ingest", action="store_true")
    ap.add_argument("--force-profile", action="store_true")
    ap.add_argument("--prepare-only", action="store_true",
                    help="stop after structure extraction and chapter pairing")
    ap.add_argument("--review-structure", action="store_true",
                    help="open the local Structure Review UI before alignment")
    ap.add_argument("--no-open-browser", action="store_true",
                    help="print the Structure Review URL without opening a browser")
    ap.add_argument("--chapter", action="append",
                    help="pair id to align, repeatable (for example part1-ch01)")
    ap.add_argument("--limit", type=int, help="align at most this many selected chapters")
    ap.add_argument("--loose-below", type=float, default=0.55)
    ap.add_argument("--max-gap-rate", type=float, default=0.02)
    ap.add_argument("--min-average-score", type=float, default=0.75)
    ap.add_argument("--eval", action="store_true",
                    help="evaluate against matching legacy gold data when available")
    ap.add_argument("--refine", action="store_true", help="Ollama/LLM low-confidence pass")
    ap.add_argument("--structure-llm", action="store_true",
                    help="ask the configured LLM to pair chapters not matched by numbering")
    ap.add_argument("--llm-provider", choices=["ollama", "openai", "anthropic"],
                    default="ollama")
    ap.add_argument("--llm-base-url", default="http://localhost:11434")
    ap.add_argument("--llm-model", default="qwen3.5:9b")
    ap.add_argument("--llm-temperature", type=float, default=0.0)
    ap.add_argument("--llm-presence-penalty", type=float, default=0.0)
    ap.add_argument("--llm-repeat-penalty", type=float, default=1.0)
    ap.add_argument("--llm-num-predict", type=int, default=512)
    ap.add_argument("--llm-num-ctx", type=int, default=2048)
    ap.add_argument("--llm-timeout", type=int, default=600)
    ap.add_argument("--llm-api-key-env")
    ap.add_argument("--device", choices=["cuda", "mps", "cpu"], help="embedding device")
    return ap.parse_args()


def main():
    args = parse_args()
    book_id = args.book_id or slug(Path(args.en).stem)
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", book_id) or ".." in book_id:
        raise SystemExit("--book-id must contain only lowercase letters, digits, '.', '_' or '-'")
    job_dir = os.path.join(os.path.abspath(args.work_dir), book_id)
    os.makedirs(job_dir, exist_ok=True)

    print("── calibre normalize + OEB structure")
    en_structure = ingest.ingest_epub(
        args.en, os.path.join(job_dir, "en"), "en", args.calibre, args.force_ingest)
    zh_structure = ingest.ingest_epub(
        args.zh, os.path.join(job_dir, "zh"), "zh", args.calibre, args.force_ingest)
    print("   EN %d sections · ZH %d sections" %
          (len(en_structure["sections"]), len(zh_structure["sections"])))

    structure_client = llm_client(args) if args.structure_llm else None
    profile_path = os.path.join(job_dir, "structure-profile.json")
    profile = pairing.load_or_build_profile(
        profile_path, en_structure, zh_structure, structure_client, args.force_profile)
    if args.review_structure:
        import structure_review
        profile = structure_review.review_profile(
            profile_path, en_structure, zh_structure,
            open_browser=not args.no_open_browser, client=structure_client)
    print("── %d chapter pair(s) · profile %s" % (len(profile["pairs"]), profile_path))
    if profile.get("unpaired"):
        print("   unpaired EN %d · ZH %d" %
              (len(profile["unpaired"].get("en", [])), len(profile["unpaired"].get("zh", []))))
    if args.prepare_only:
        return
    try:
        pairing.require_publishable(profile)
    except ValueError as exc:
        raise SystemExit("%s\nRun again with --review-structure (or use --prepare-only first)." % exc)

    selected = profile["pairs"]
    if args.chapter:
        wanted = set(args.chapter)
        selected = [pair for pair in selected if pair["id"] in wanted]
        missing = wanted - {pair["id"] for pair in selected}
        if missing:
            raise SystemExit("unknown chapter pair id(s): %s" % ", ".join(sorted(missing)))
    if args.limit is not None:
        selected = selected[:args.limit]
    if not selected:
        raise SystemExit("no chapter pairs selected")

    print("── load LaBSE + Bertalign")
    from bertaligner import Aligner
    aligner = Aligner(device=args.device)
    print("   embedding device: %s" % aligner.device)
    refine_client = llm_client(args) if args.refine else None
    import pysbd
    en_segmenter = pysbd.Segmenter(language="en", clean=False)
    en_lookup, zh_lookup = section_lookup(en_structure), section_lookup(zh_structure)
    pending_chapters, report_chapters = [], []

    for ordinal, pair in enumerate(selected, 1):
        en_sections = [en_lookup[x] for x in pair["en"]]
        zh_sections = [zh_lookup[x] for x in pair["zh"]]
        display_title = "%s · %s" % (
            " / ".join(s["title"] for s in en_sections),
            " / ".join(s["title"] for s in zh_sections))
        print("\n── [%d/%d] %s" % (ordinal, len(selected), display_title))
        en_blocks = blocks_for(pair["en"], en_lookup)
        zh_blocks = blocks_for(pair["zh"], zh_lookup)
        en_sents = segment.segment(en_blocks, "en", en_segmenter)
        zh_sents = segment.segment(zh_blocks, "zh")
        segment.verify_roundtrip(en_blocks, en_sents)
        segment.verify_roundtrip(zh_blocks, zh_sents)
        en_flat = [segment.flat_for_embed(s["text"]) for s in en_sents]
        zh_flat = [segment.flat_for_embed(s["text"]) for s in zh_sents]
        print("   EN %d sentences · ZH %d sentences" % (len(en_flat), len(zh_flat)))

        pair_anchors = anchor_alignment.for_pair(profile, pair["id"])
        try:
            if pair_anchors:
                beads, anchor_audit = anchor_alignment.align(
                    aligner, en_flat, zh_flat, en_sents, zh_sents, pair_anchors)
                print("   %d paragraph anchor(s) · %d alignment interval(s)" %
                      (anchor_audit["count"], len(anchor_audit["intervals"])))
            else:
                beads = aligner.align(en_flat, zh_flat)
                anchor_audit = {"count": 0, "anchors": [], "intervals": [
                    {"en": [0, len(en_sents)], "zh": [0, len(zh_sents)]}]}
        except ValueError as exc:
            raise SystemExit("invalid paragraph alignment anchor in %s: %s" %
                             (pair["id"], exc))
        beads = emit.fill_gaps(beads, len(en_flat), len(zh_flat))
        scores = aligner.score_beads(beads, en_flat, zh_flat)
        refine_audit = []
        if refine_client:
            beads, scores, refine_audit = refine_alignment(
                args, refine_client, aligner, beads, scores, en_flat, zh_flat)

        beads, scores, demoted_zero_confidence = emit.demote_links_below(
            beads, scores, 0.0, inclusive=True)
        coverage_mode = profile["review"].get(
            "alignment_policy", {}).get("coverage", "complete")
        demoted_links = 0
        if coverage_mode == "abridged":
            beads, scores, demoted_links = emit.demote_links_below(
                beads, scores, args.loose_below)
            print("   abridged coverage · %d weak link(s) retained as gaps" % demoted_links)

        kinds = collections.Counter(
            "gap" if not e or not z else "%d:%d" % (len(e), len(z)) for e, z in beads)
        gap_sentences = {
            "en": sum(len(en_ids) for en_ids, zh_ids in beads if not zh_ids),
            "zh": sum(len(zh_ids) for en_ids, zh_ids in beads if not en_ids),
        }
        loose = sum(1 for (e, z), score in zip(beads, scores)
                    if e and z and score < args.loose_below)
        print("   %d beads · loose %d · gaps %d" %
              (len(beads), loose, kinds.get("gap", 0)))
        doc = emit.to_reader_json(
            book_id, pair["id"], display_title,
            en_sents, zh_sents, beads, scores, args.loose_below)
        doc["meta"]["source_sections"] = {"en": pair["en"], "zh": pair["zh"]}
        pending_chapters.append((pair["id"], display_title, doc))
        linked_zero = sum(1 for (en_ids, zh_ids), score in zip(beads, scores)
                          if en_ids and zh_ids and score <= 0)
        linked_scores = [score for (en_ids, zh_ids), score in zip(beads, scores)
                         if en_ids and zh_ids]
        chapter_report = {
            "id": pair["id"], "title": display_title,
            "sentences": {"en": len(en_sents), "zh": len(zh_sents)},
            "beads": len(beads), "loose": loose, "gaps": kinds.get("gap", 0),
            "gap_sentences": gap_sentences,
            "alignment_types": dict(kinds),
            "score_stats": {"count": len(scores), "sum": float(sum(scores)),
                            "mean": float(sum(scores) / len(scores)) if scores else 0.0,
                            "linked_count": len(linked_scores),
                            "linked_sum": float(sum(linked_scores)),
                            "linked_mean": (float(sum(linked_scores) / len(linked_scores))
                                            if linked_scores else 0.0),
                            "linked_zero": linked_zero},
            "alignment_anchors": anchor_audit,
            "coverage": {"mode": coverage_mode,
                         "demoted_zero_confidence": demoted_zero_confidence,
                         "demoted_weak_links": demoted_links,
                         "minimum_link_score": args.loose_below},
        }
        if refine_client:
            chapter_report["refinement"] = {
                "provider": args.llm_provider, "model": args.llm_model,
                "temperature": args.llm_temperature,
                "presence_penalty": args.llm_presence_penalty,
                "repeat_penalty": args.llm_repeat_penalty,
                "loose_below": args.loose_below, "windows": refine_audit,
            }
        report_chapters.append(chapter_report)
        if args.eval:
            result = evalgold.evaluate(book_id, pair["id"], en_sents, zh_sents, beads)
            print("   eval:", result if result else "no matching gold data")

    en_meta, zh_meta = en_structure["metadata"], zh_structure["metadata"]
    title = args.display_title or "%s · %s" % (
        en_meta.get("title") or book_id, zh_meta.get("title") or book_id)
    alignment_quality = quality.alignment_diagnostics(
        report_chapters, args.min_average_score, args.max_gap_rate,
        profile["review"].get("alignment_policy", {}).get("coverage", "complete"))
    report = {
        "book_id": book_id, "profile": profile_path,
        "inputs": {"en": en_structure["source"], "zh": zh_structure["source"]},
        "quality": {"structure": profile["diagnostics"],
                    "alignment": alignment_quality},
        "chapters": report_chapters,
    }
    report_path = os.path.join(job_dir, "report.json")
    temp_report_path = report_path + ".tmp"
    with open(temp_report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    os.replace(temp_report_path, report_path)
    if not alignment_quality["publishable"]:
        messages = "; ".join(item["message"] for item in alignment_quality["blockers"])
        raise SystemExit("alignment quality gate blocked publishing: %s\nReport: %s" %
                         (messages, report_path))

    chapter_entries = []
    for chapter_id, display_title, doc in pending_chapters:
        rel = emit.write_chapter(book_id, chapter_id, doc, args.data_dir)
        chapter_entries.append({"id": chapter_id, "title": display_title, "file": rel})
    emit.upsert_book_manifest(
        book_id, title,
        "English · " + (en_meta.get("creator") or en_meta.get("title") or "source"),
        "中文 · " + (zh_meta.get("creator") or zh_meta.get("title") or "譯本"),
        chapter_entries, args.data_dir)
    print("\n── wrote %d chapter(s), manifest and %s" %
          (len(chapter_entries), report_path))


if __name__ == "__main__":
    main()
