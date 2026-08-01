# -*- coding: utf-8 -*-
"""Serialize aligned beads into the reader's JSON format + update manifest.
Invariant (same as the hand-built gold data): concatenating every bead's text on
each side reproduces the chapter text verbatim — asserted before writing."""
import os, json

PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(PROJECT, "data")
MANIFEST_NAME = "manifest.json"
EXAMPLE_MANIFEST_NAME = "manifest.example.json"


def ensure_manifest(data_dir=DATA):
    """Create the local manifest from the tracked example when needed."""
    os.makedirs(data_dir, exist_ok=True)
    manifest_path = os.path.join(data_dir, MANIFEST_NAME)
    if os.path.exists(manifest_path):
        return manifest_path
    example_path = os.path.join(data_dir, EXAMPLE_MANIFEST_NAME)
    if os.path.exists(example_path):
        with open(example_path, encoding="utf-8") as f:
            manifest = json.load(f)
    else:
        manifest = {"books": []}
    try:
        with open(manifest_path, "x", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
    except FileExistsError:
        pass
    return manifest_path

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


def demote_links_below(beads, scores, minimum, inclusive=False):
    """Turn unreliable links into explicit, lossless gaps.

    This is useful for an explicitly reviewed abridged edition: retaining both
    texts as unpaired content is safer than presenting a weak semantic match as
    a translation. The two one-sided beads preserve reconstruction order.
    """
    out, out_scores, demoted = [], [], 0
    for (en_indices, zh_indices), score in zip(beads, scores):
        below = score <= minimum if inclusive else score < minimum
        if en_indices and zh_indices and below:
            out.append((list(en_indices), []))
            out.append(([], list(zh_indices)))
            out_scores.extend((0.0, 0.0))
            demoted += 1
        else:
            out.append((list(en_indices), list(zh_indices)))
            out_scores.append(score)
    return out, out_scores, demoted

def bead_text(sents, idxs):
    return "".join(sents[k]["sep"] + sents[k]["text"] for k in idxs)


def bead_locators(sents, idxs):
    return [sents[k]["locator"] for k in idxs if sents[k].get("locator")]

def to_reader_json(pair, chapter, title, en_sents, zh_sents, beads, scores, loose_below):
    recs = []
    for i, ((e_idx, z_idx), sc) in enumerate(zip(beads, scores)):
        kind = "gap" if (not e_idx or not z_idx) else "link"
        record = {
            "id": "a%d" % i,
            "conf": "gold" if (kind == "link" and sc >= loose_below) else "loose",
            "score": round(sc, 3),
            "en": bead_text(en_sents, e_idx),
            "zh": bead_text(zh_sents, z_idx),
        }
        locators = {"en": bead_locators(en_sents, e_idx),
                    "zh": bead_locators(zh_sents, z_idx)}
        if locators["en"] or locators["zh"]:
            record["locators"] = locators
        recs.append(record)
    # verbatim reconstruction check, per side
    for side, sents in (("en", en_sents), ("zh", zh_sents)):
        got = "".join(r[side] for r in recs)
        want = "".join(s["sep"] + s["text"] for s in sents)
        assert got == want, "%s side does not reconstruct chapter text" % side
    return {"meta": {"book": pair, "chapter": chapter, "title": title,
                     "aligner": "bertalign-labse", "loose_below": loose_below},
            "beads": recs}

def write_auto(pair, chapter, doc, data_dir=DATA):
    rel = "%s/%s.auto.json" % (pair, chapter)
    path = os.path.join(data_dir, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return rel

def update_manifest(pair, chapter, title, rel_file, data_dir=DATA):
    mpath = ensure_manifest(data_dir)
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


def write_chapter(book_id, chapter_id, doc, data_dir=DATA):
    """Write a production chapter without the legacy `.auto` suffix."""
    rel = "%s/%s.json" % (book_id, chapter_id)
    path = os.path.join(data_dir, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return rel


def upsert_book_manifest(book_id, title, left, right, chapters, data_dir=DATA):
    """Add or replace one generated book while preserving other reader entries."""
    mpath = ensure_manifest(data_dir)
    with open(mpath, encoding="utf-8") as f:
        manifest = json.load(f)
    existing = next((book for book in manifest["books"] if book["id"] == book_id), None)
    merged_chapters = list(existing.get("chapters", [])) if existing else []
    by_id = {chapter["id"]: i for i, chapter in enumerate(merged_chapters)}
    for chapter in chapters:
        if chapter["id"] in by_id:
            merged_chapters[by_id[chapter["id"]]] = chapter
        else:
            by_id[chapter["id"]] = len(merged_chapters)
            merged_chapters.append(chapter)
    entry = {"id": book_id, "title": title,
             "left": {"lang": "en", "label": left},
             "right": {"lang": "zh", "label": right},
             "note": "Calibre OEB · LaBSE/Bertalign · optional Ollama refine",
             "chapters": merged_chapters}
    for i, book in enumerate(manifest["books"]):
        if book["id"] == book_id:
            manifest["books"][i] = entry
            break
    else:
        manifest["books"].append(entry)
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
