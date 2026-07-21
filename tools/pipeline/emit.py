# -*- coding: utf-8 -*-
"""Serialize aligned beads into the reader's JSON format + update manifest.
Invariant (same as the hand-built gold data): concatenating every bead's text on
each side reproduces the chapter text verbatim — asserted before writing."""
import os, json

PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(PROJECT, "data")

def fill_gaps(beads, src_num, tgt_num):
    """Ensure every sentence index appears exactly once; insert 1:0 / 0:1 gap beads."""
    out, nx_s, nx_t = [], 0, 0
    for s_idx, t_idx in beads:
        while s_idx and nx_s < s_idx[0]:
            out.append(([nx_s], [])); nx_s += 1
        while t_idx and nx_t < t_idx[0]:
            out.append(([], [nx_t])); nx_t += 1
        out.append((list(s_idx), list(t_idx)))
        if s_idx: nx_s = s_idx[-1] + 1
        if t_idx: nx_t = t_idx[-1] + 1
    while nx_s < src_num: out.append(([nx_s], [])); nx_s += 1
    while nx_t < tgt_num: out.append(([], [nx_t])); nx_t += 1
    return out

def bead_text(sents, idxs):
    return "".join(sents[k]["sep"] + sents[k]["text"] for k in idxs)

def to_reader_json(pair, chapter, title, en_sents, zh_sents, beads, scores, loose_below):
    recs = []
    for i, ((e_idx, z_idx), sc) in enumerate(zip(beads, scores)):
        kind = "gap" if (not e_idx or not z_idx) else "link"
        recs.append({
            "id": "a%d" % i,
            "conf": "gold" if (kind == "link" and sc >= loose_below) else "loose",
            "score": round(sc, 3),
            "en": bead_text(en_sents, e_idx),
            "zh": bead_text(zh_sents, z_idx),
        })
    # verbatim reconstruction check, per side
    for side, sents in (("en", en_sents), ("zh", zh_sents)):
        got = "".join(r[side] for r in recs)
        want = "".join(s["sep"] + s["text"] for s in sents)
        assert got == want, "%s side does not reconstruct chapter text" % side
    return {"meta": {"book": pair, "chapter": chapter, "title": title,
                     "aligner": "bertalign-labse", "loose_below": loose_below},
            "beads": recs}

def write_auto(pair, chapter, doc):
    rel = "%s/%s.auto.json" % (pair, chapter)
    path = os.path.join(DATA, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return rel

def update_manifest(pair, chapter, title, rel_file):
    mpath = os.path.join(DATA, "manifest.json")
    with open(mpath, encoding="utf-8") as f:
        manifest = json.load(f)
    for book in manifest["books"]:
        if book["id"] != pair:
            continue
        ch_id = chapter + "-auto"
        entry = {"id": ch_id, "title": title + " · 自動 (Bertalign)", "file": rel_file}
        chapters = book["chapters"]
        for i, c in enumerate(chapters):
            if c["id"] == ch_id:
                chapters[i] = entry; break
        else:
            chapters.append(entry)
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
