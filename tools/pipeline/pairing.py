# -*- coding: utf-8 -*-
"""Monotonic, book-agnostic chapter pairing with a JSON profile boundary."""
from __future__ import annotations

import json
import os
import re


def _chapters(structure):
    chapters = [s for s in structure["sections"]
                if s["unit_type"] == "chapter" and s["char_count"] > 0]
    if chapters:
        return chapters
    # A TOC without explicit chapter numbering is still useful. Exclude empty
    # containers and retain reading order; ambiguous pairs can go to the LLM.
    return [s for s in structure["sections"]
            if s["unit_type"] == "section" and s["char_count"] >= 200]


def _key(section):
    return section.get("part_number"), section.get("number")


def _pair_id(en_section, used):
    part, chapter = en_section.get("part_number"), en_section.get("number")
    if chapter is not None:
        base = ("part%d-ch%02d" % (part, chapter)) if part is not None else ("ch%02d" % chapter)
    else:
        base = re.sub(r"[^a-z0-9]+", "-", en_section["title"].casefold()).strip("-") or "chapter"
    candidate, suffix = base, 2
    while candidate in used:
        candidate = "%s-%d" % (base, suffix); suffix += 1
    used.add(candidate)
    return candidate


def validate_pairs(pairs, en_structure, zh_structure):
    en_ids = {s["id"] for s in _chapters(en_structure)}
    zh_ids = {s["id"] for s in _chapters(zh_structure)}
    seen_en, seen_zh = [], []
    en_order = {s["id"]: i for i, s in enumerate(_chapters(en_structure))}
    zh_order = {s["id"]: i for i, s in enumerate(_chapters(zh_structure))}
    for pair in pairs:
        eids, zids = pair.get("en", []), pair.get("zh", [])
        if not eids or not zids:
            raise ValueError("chapter pair must contain at least one section on each side")
        if any(x not in en_ids for x in eids) or any(x not in zh_ids for x in zids):
            raise ValueError("chapter pair references an unknown section id")
        seen_en.extend(eids); seen_zh.extend(zids)
    if len(seen_en) != len(set(seen_en)) or len(seen_zh) != len(set(seen_zh)):
        raise ValueError("a chapter section appears in more than one pair")
    if [en_order[x] for x in seen_en] != sorted(en_order[x] for x in seen_en):
        raise ValueError("English chapter pairs are not monotonic")
    if [zh_order[x] for x in seen_zh] != sorted(zh_order[x] for x in seen_zh):
        raise ValueError("Chinese chapter pairs are not monotonic")
    return True


def _llm_pairs(client, en_left, zh_left):
    def summaries(sections):
        return [{"id": s["id"], "title": s["title"], "part": s.get("part_number"),
                 "chapter": s.get("number"), "characters": s["char_count"],
                 "opening": " ".join(b["text"] for b in s["blocks"][:2])[:500]}
                for s in sections]
    system = ("Pair English and Chinese chapters of the same modern book. Return JSON only. "
              "Keep source order and use every section at most once.")
    prompt = json.dumps({"english": summaries(en_left), "chinese": summaries(zh_left)},
                        ensure_ascii=False, indent=2) + """

Return an array of objects: [{"en":["en-id"],"zh":["zh-id"],"confidence":0.0}].
One-to-many and many-to-one are allowed. Omit front/back matter with no counterpart."""
    # Local import avoids coupling deterministic pairing to an LLM provider.
    from refine import extract_json
    if hasattr(client, "complete_json_array"):
        item_schema = {
            "type": "object",
            "properties": {
                "en": {"type": "array", "items": {"type": "string"}},
                "zh": {"type": "array", "items": {"type": "string"}},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            },
            "required": ["en", "zh", "confidence"],
            "additionalProperties": False,
        }
        response = client.complete_json_array(system, prompt, item_schema, "pairs")
    else:
        response = client.complete(system, prompt)
    result = extract_json(response)
    if not isinstance(result, list):
        raise ValueError("structure model did not return a JSON array")
    return result


def build_profile(en_structure, zh_structure, client=None):
    en_chapters, zh_chapters = _chapters(en_structure), _chapters(zh_structure)
    en_by_key, zh_by_key = {}, {}
    for section in en_chapters:
        if section.get("number") is not None:
            en_by_key.setdefault(_key(section), []).append(section)
    for section in zh_chapters:
        if section.get("number") is not None:
            zh_by_key.setdefault(_key(section), []).append(section)

    raw = []
    paired_en, paired_zh = set(), set()
    for key, en_group in en_by_key.items():
        zh_group = zh_by_key.get(key, [])
        if len(en_group) == len(zh_group) == 1:
            raw.append({"en": [en_group[0]["id"]], "zh": [zh_group[0]["id"]],
                        "confidence": 1.0, "method": "part-and-chapter-number"})
            paired_en.add(en_group[0]["id"]); paired_zh.add(zh_group[0]["id"])

    en_left = [s for s in en_chapters if s["id"] not in paired_en]
    zh_left = [s for s in zh_chapters if s["id"] not in paired_zh]
    if en_left and zh_left:
        if client is not None:
            proposed = _llm_pairs(client, en_left, zh_left)
            for pair in proposed:
                pair.setdefault("method", "llm-structure")
            raw.extend(proposed)
        elif len(en_left) == len(zh_left):
            raw.extend({"en": [e["id"]], "zh": [z["id"]], "confidence": 0.6,
                        "method": "remaining-order"} for e, z in zip(en_left, zh_left))

    # Sort pairs by English reading order before assigning stable output IDs.
    en_order = {s["id"]: i for i, s in enumerate(en_chapters)}
    raw.sort(key=lambda p: en_order[p["en"][0]])
    used = set()
    en_lookup = {s["id"]: s for s in en_chapters}
    for pair in raw:
        pair["id"] = _pair_id(en_lookup[pair["en"][0]], used)
    validate_pairs(raw, en_structure, zh_structure)
    used_en = {section_id for pair in raw for section_id in pair["en"]}
    used_zh = {section_id for pair in raw for section_id in pair["zh"]}
    return {"schema_version": 1,
            "sources": {"en": en_structure.get("source", {}).get("sha256"),
                        "zh": zh_structure.get("source", {}).get("sha256")},
            "pairs": raw,
            "unpaired": {"en": [s["id"] for s in en_chapters if s["id"] not in used_en],
                         "zh": [s["id"] for s in zh_chapters if s["id"] not in used_zh]}}


def load_or_build_profile(path, en_structure, zh_structure, client=None, force=False):
    if os.path.exists(path) and not force:
        with open(path, encoding="utf-8") as f:
            profile = json.load(f)
        expected = {"en": en_structure.get("source", {}).get("sha256"),
                    "zh": zh_structure.get("source", {}).get("sha256")}
        if any(expected.values()) and profile.get("sources") != expected:
            raise ValueError("structure profile belongs to different EPUB inputs; use --force-profile")
        validate_pairs(profile["pairs"], en_structure, zh_structure)
        return profile
    profile = build_profile(en_structure, zh_structure, client)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(profile, f, ensure_ascii=False, indent=2)
    return profile
