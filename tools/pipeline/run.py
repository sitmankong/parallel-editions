# -*- coding: utf-8 -*-
"""Automated alignment pipeline: EPUB -> segment -> Bertalign DP -> (optional LLM
refine) -> reader bead JSON.

  .venv/bin/python tools/pipeline/run.py --pair odyssey --chapter book-01 --eval
  .venv/bin/python tools/pipeline/run.py --pair gulag --chapter part1-ch01 \
      --refine --llm-provider openai --llm-base-url http://localhost:11434/v1 --llm-model qwen3:8b
"""
import os, sys, argparse, collections

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import extract, segment, emit, evalgold
import refine as refine_mod

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pair", required=True, choices=list(extract.PAIRS))
    ap.add_argument("--chapter", required=True)
    ap.add_argument("--loose-below", type=float, default=0.55)
    ap.add_argument("--eval", action="store_true", help="score against hand-aligned gold if present")
    ap.add_argument("--refine", action="store_true", help="LLM pass over low-confidence windows")
    ap.add_argument("--llm-provider", choices=["openai", "anthropic"], default="openai")
    ap.add_argument("--llm-base-url", default="http://localhost:11434/v1")
    ap.add_argument("--llm-model", default="qwen3:8b")
    ap.add_argument("--llm-api-key-env", default=None,
                    help="env var holding the API key (default: ANTHROPIC_API_KEY for anthropic)")
    args = ap.parse_args()

    print("── extract + segment")
    ch = extract.extract_chapter(args.pair, args.chapter)
    import pysbd
    seg_en = pysbd.Segmenter(language="en", clean=False)
    en_sents = segment.segment(ch["en_blocks"], "en", seg_en)
    zh_sents = segment.segment(ch["zh_blocks"], "zh")
    segment.verify_roundtrip(ch["en_blocks"], en_sents)
    segment.verify_roundtrip(ch["zh_blocks"], zh_sents)
    en_flat = [segment.flat_for_embed(s["text"]) for s in en_sents]
    zh_flat = [segment.flat_for_embed(s["text"]) for s in zh_sents]
    print("   EN %d sentences · ZH %d sentences" % (len(en_flat), len(zh_flat)))

    print("── LaBSE + two-step DP alignment")
    from bertaligner import Aligner
    al = Aligner()
    beads = al.align(en_flat, zh_flat)
    beads = emit.fill_gaps(beads, len(en_flat), len(zh_flat))
    scores = al.score_beads(beads, en_flat, zh_flat)

    if args.refine:
        print("── LLM refine (low-confidence windows)")
        if args.llm_provider == "anthropic":
            key = os.environ.get(args.llm_api_key_env or "ANTHROPIC_API_KEY")
            if not key:
                sys.exit("no API key in env for anthropic provider")
            client = refine_mod.AnthropicClient(args.llm_model, key)
        else:
            key = os.environ.get(args.llm_api_key_env) if args.llm_api_key_env else None
            client = refine_mod.OpenAICompatClient(args.llm_base_url, args.llm_model, key)
        embed_fn = lambda texts: al.model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        windows = refine_mod.build_windows(beads, scores, args.loose_below)
        print("   %d window(s) to refine" % len(windows))
        accepted = 0
        for a, b in reversed(windows):            # reversed: splices don't shift earlier indices
            w_beads = beads[a:b + 1]
            en_idx = [i for bd in w_beads for i in bd[0]]
            zh_idx = [i for bd in w_beads for i in bd[1]]
            local_beads = [([en_idx.index(i) + 1 for i in bd[0]],
                            [zh_idx.index(i) + 1 for i in bd[1]]) for bd in w_beads]
            ok, groups, log = refine_mod.refine_window(
                client, embed_fn,
                [en_flat[i] for i in en_idx], [zh_flat[i] for i in zh_idx], local_beads)
            for line in log:
                print("   [%d-%d] %s" % (a, b, line))
            if ok:
                new = [([en_idx[i - 1] for i in g["en"]], [zh_idx[i - 1] for i in g["zh"]])
                       for g in groups]
                beads[a:b + 1] = new
                accepted += 1
        print("   accepted %d/%d windows" % (accepted, len(windows)))
        scores = al.score_beads(beads, en_flat, zh_flat)

    kinds = collections.Counter(
        ("gap" if not e or not z else "%d:%d" % (len(e), len(z))) for e, z in beads)
    loose = sum(1 for (e, z), s in zip(beads, scores) if e and z and s < args.loose_below)
    print("── %d beads  %s" % (len(beads), dict(kinds)))
    print("   loose(<%.2f): %d · gaps: %d" % (args.loose_below, loose, kinds.get("gap", 0)))

    doc = emit.to_reader_json(args.pair, args.chapter, extract.PAIRS[args.pair]["chapters"][args.chapter]["title"],
                              en_sents, zh_sents, beads, scores, args.loose_below)
    rel = emit.write_auto(args.pair, args.chapter, doc)
    emit.update_manifest(args.pair, args.chapter, doc["meta"]["title"], rel)
    print("── wrote data/%s + manifest" % rel)

    if args.eval:
        res = evalgold.evaluate(args.pair, args.chapter, en_sents, zh_sents, beads)
        print("── eval vs gold:", res if res else "no gold file")

if __name__ == "__main__":
    main()
