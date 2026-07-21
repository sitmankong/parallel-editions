# -*- coding: utf-8 -*-
"""Score auto alignment against the hand-aligned gold file for the overlapping
region. A link = (en sentence, zh sentence) sharing a bead; report link P/R/F1."""
import os, json, re

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data")

def _strip(s):
    return re.sub(r"\s+", "", s)

def _sent_stripped_spans(sents):
    """[(start,end) in whitespace-stripped chapter space] per sentence."""
    spans, pos = [], 0
    for s in sents:
        t = _strip(s["sep"] + s["text"])
        spans.append((pos, pos + len(t)))
        pos += len(t)
    return spans

def _bead_sets(bead_texts, sent_spans):
    """Map each gold bead's stripped text to the auto sentence indices it overlaps."""
    sets, cursor = [], 0
    for txt in bead_texts:
        t = _strip(txt)
        span = (cursor, cursor + len(t))
        cursor += len(t)
        members = {i for i, (a, b) in enumerate(sent_spans) if a < span[1] and b > span[0]}
        sets.append(members)
    return sets

def links(bead_sets_pairs):
    out = set()
    for en_set, zh_set in bead_sets_pairs:
        for e in en_set:
            for z in zh_set:
                out.add((e, z))
    return out

def evaluate(pair, chapter, en_sents, zh_sents, auto_beads):
    gold_path = os.path.join(DATA, pair, chapter + ".json")
    if not os.path.exists(gold_path):
        return None
    with open(gold_path, encoding="utf-8") as f:
        gold = json.load(f)["beads"]
    en_spans, zh_spans = _sent_stripped_spans(en_sents), _sent_stripped_spans(zh_sents)
    gold_en_sets = _bead_sets([b["en"] for b in gold], en_spans)
    gold_zh_sets = _bead_sets([b["zh"] for b in gold], zh_spans)
    gold_links = links(zip(gold_en_sets, gold_zh_sets))
    cov_en = set().union(*gold_en_sets) if gold_en_sets else set()
    cov_zh = set().union(*gold_zh_sets) if gold_zh_sets else set()
    auto_links = links((set(e), set(z)) for e, z in auto_beads)
    auto_links = {(e, z) for e, z in auto_links if e in cov_en and z in cov_zh}
    tp = len(gold_links & auto_links)
    p = tp / len(auto_links) if auto_links else 0.0
    r = tp / len(gold_links) if gold_links else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return {"gold_beads": len(gold), "gold_links": len(gold_links),
            "auto_links_in_region": len(auto_links),
            "precision": round(p, 3), "recall": round(r, 3), "f1": round(f1, 3)}
