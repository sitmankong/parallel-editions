# -*- coding: utf-8 -*-
"""Anchor-constrained, monotonic chapter pairing with a reviewed JSON boundary."""
from __future__ import annotations

import json
import os
import re
import statistics

import anchor_alignment


PROFILE_SCHEMA_VERSION = 2
REVIEW_STATUSES = {"draft", "reviewed"}
ANCHOR_ROLES = {"first", "anchor", "last", "first-last"}
ALIGNMENT_COVERAGE_MODES = {"complete", "abridged"}


def opening_preview(section, max_chars=420, max_sentences=3):
    """Return a bounded, sentence-aware opening excerpt for structure review."""
    text = " ".join(
        " ".join(str(block.get("text", "")).split())
        for block in section.get("blocks", [])
        if str(block.get("text", "")).strip()
    ).strip()
    if not text:
        return ""
    sentence_ends = [match.end() for match in re.finditer(
        r'[.!?。！？]+["\'”’」』）\]]*', text)]
    natural_end = sentence_ends[min(max_sentences, len(sentence_ends)) - 1] \
        if sentence_ends else len(text)
    if natural_end <= max_chars:
        end = natural_end
    else:
        bounded = [position for position in sentence_ends if position <= max_chars]
        end = bounded[-1] if bounded else max_chars
    excerpt = text[:end].strip()
    if end < len(text):
        excerpt = excerpt.rstrip(" ,;:，；：") + "…"
    return excerpt


def _chapters(structure):
    chapters = [s for s in structure["sections"]
                if s["unit_type"] == "chapter" and s["char_count"] > 0]
    if chapters:
        return chapters
    # An unnumbered TOC is still reviewable. Tiny entries are generally title
    # pages or ornaments, and remain visible in the review UI as exclusions.
    return [s for s in structure["sections"]
            if s["unit_type"] == "section" and s["char_count"] >= 200]


def _key(section):
    return section.get("part_number"), section.get("number")


def _pair_id(en_section, used):
    part, chapter = en_section.get("part_number"), en_section.get("number")
    if chapter is not None:
        base = ("part%d-ch%02d" % (part, chapter)) if part is not None else ("ch%02d" % chapter)
    else:
        base = re.sub(r"[^a-z0-9]+", "-", en_section["title"].casefold()).strip("-")
        base = base[:64].rstrip("-") or "chapter"
    candidate, suffix = base, 2
    while candidate in used:
        candidate = "%s-%d" % (base, suffix)
        suffix += 1
    used.add(candidate)
    return candidate


def _side_map(default=None):
    value = default or {}
    return {"en": list(value.get("en", [])), "zh": list(value.get("zh", []))}


def normalize_review(review=None):
    review = review or {}
    status = review.get("status", "draft")
    if status not in REVIEW_STATUSES:
        raise ValueError("review.status must be 'draft' or 'reviewed'")
    policy = review.get("alignment_policy") or {}
    coverage = policy.get("coverage", "complete")
    if coverage not in ALIGNMENT_COVERAGE_MODES:
        raise ValueError("review.alignment_policy.coverage must be 'complete' or 'abridged'")
    normalized = {
        "status": status,
        "anchors": [],
        "alignment_anchors": anchor_alignment.normalize_anchors(
            review.get("alignment_anchors")),
        "alignment_policy": {"coverage": coverage},
        "included": _side_map(review.get("included")),
        "excluded": _side_map(review.get("excluded")),
        "no_counterpart": _side_map(review.get("no_counterpart")),
    }
    if review.get("reviewed_at"):
        normalized["reviewed_at"] = review["reviewed_at"]
    if review.get("notes"):
        normalized["notes"] = str(review["notes"])
    for raw in review.get("anchors", []):
        en = raw.get("en", [])
        zh = raw.get("zh", [])
        en = [en] if isinstance(en, str) else list(en)
        zh = [zh] if isinstance(zh, str) else list(zh)
        normalized["anchors"].append({
            "en": en,
            "zh": zh,
            "role": raw.get("role", "anchor"),
        })
    for field in ("included", "excluded", "no_counterpart"):
        for side in ("en", "zh"):
            normalized[field][side] = list(dict.fromkeys(normalized[field][side]))
    return normalized


def _body_candidates(structure, side, review):
    """Return detected chapters plus non-chapters explicitly promoted to Body."""
    detected = {section["id"] for section in _chapters(structure)}
    promoted = set(review["included"][side]) | set(review["no_counterpart"][side])
    return [section for section in structure["sections"]
            if section["id"] in detected | promoted and section["char_count"] > 0]


def _validate_review(review, en_structure, zh_structure):
    all_ids = {
        "en": {s["id"] for s in en_structure["sections"]},
        "zh": {s["id"] for s in zh_structure["sections"]},
    }
    structures = {"en": en_structure, "zh": zh_structure}
    # A hard anchor is itself an explicit Body decision. Preserve that intent
    # when an older/stale review client omits the newer `included` field.
    for side in ("en", "zh"):
        detected = {s["id"] for s in _chapters(structures[side])}
        requires_explicit_review = {
            s["id"] for s in structures[side]["sections"]
            if s.get("requires_review")
        }
        anchored = [section_id for anchor in review["anchors"]
                    for section_id in anchor[side]]
        review["included"][side].extend(
            section_id for section_id in anchored
            if section_id in all_ids[side]
            and (section_id not in detected or section_id in requires_explicit_review)
            and section_id not in review["included"][side])
    candidate_ids = {
        side: {s["id"] for s in _body_candidates(structures[side], side, review)}
        for side in ("en", "zh")
    }
    for field in ("included", "excluded", "no_counterpart"):
        for side in ("en", "zh"):
            unknown = set(review[field][side]) - all_ids[side]
            if unknown:
                raise ValueError("%s.%s contains unknown section ids: %s" %
                                 (field, side, ", ".join(sorted(unknown))))
    for side in ("en", "zh"):
        included = set(review["included"][side])
        empty = included - candidate_ids[side]
        if empty:
            raise ValueError("included.%s contains empty body sections: %s" %
                             (side, ", ".join(sorted(empty))))
        disposition_overlap = included & (set(review["excluded"][side]) |
                                          set(review["no_counterpart"][side]))
        if disposition_overlap:
            raise ValueError("%s sections cannot be included and excluded/no-counterpart: %s" %
                             (side, ", ".join(sorted(disposition_overlap))))
        overlap = set(review["excluded"][side]) & set(review["no_counterpart"][side])
        if overlap:
            raise ValueError("%s sections cannot be both excluded and no-counterpart: %s" %
                             (side, ", ".join(sorted(overlap))))

    orders = {
        side: {s["id"]: i for i, s in enumerate(
            _body_candidates(structures[side], side, review))}
        for side in ("en", "zh")
    }
    seen = {"en": [], "zh": []}
    roles = []
    for anchor in review["anchors"]:
        role = anchor["role"]
        if role not in ANCHOR_ROLES:
            raise ValueError("unknown anchor role: %s" % role)
        roles.append(role)
        for side in ("en", "zh"):
            ids = anchor[side]
            if not ids:
                raise ValueError("every anchor needs at least one section on each side")
            unknown = set(ids) - candidate_ids[side]
            if unknown:
                raise ValueError("anchor %s ids are not body candidates: %s" %
                                 (side, ", ".join(sorted(unknown))))
            forbidden = set(ids) & (set(review["excluded"][side]) |
                                    set(review["no_counterpart"][side]))
            if forbidden:
                raise ValueError("anchor sections cannot be excluded/no-counterpart: %s" %
                                 ", ".join(sorted(forbidden)))
            positions = [orders[side][x] for x in ids]
            if positions != list(range(positions[0], positions[0] + len(positions))):
                raise ValueError("anchor sections must be contiguous and monotonic")
            seen[side].extend(ids)
    for side in ("en", "zh"):
        positions = [orders[side][x] for x in seen[side]]
        if len(positions) != len(set(positions)) or positions != sorted(positions):
            raise ValueError("human anchors must be unique and monotonic on %s" % side)

    if review["status"] == "reviewed":
        boundary_ok = ((roles.count("first") == 1 and roles.count("last") == 1 and
                        roles.count("first-last") == 0) or
                       (roles.count("first") == 0 and roles.count("last") == 0 and
                        roles.count("first-last") == 1))
        if not boundary_ok:
            raise ValueError("a reviewed profile needs exactly one first and last body anchor")
        if roles.count("first") > 1 or roles.count("last") > 1 or roles.count("first-last") > 1:
            raise ValueError("first/last body anchors must be unique")
    return orders


def validate_pairs(pairs, en_structure, zh_structure, review=None):
    review = normalize_review(review)
    structures = {"en": en_structure, "zh": zh_structure}
    candidates = {side: _body_candidates(structures[side], side, review)
                  for side in ("en", "zh")}
    valid_ids = {side: {s["id"] for s in sections} for side, sections in candidates.items()}
    order = {side: {s["id"]: i for i, s in enumerate(sections)}
             for side, sections in candidates.items()}
    seen = {"en": [], "zh": []}
    for pair in pairs:
        for side in ("en", "zh"):
            ids = pair.get(side, [])
            if not ids:
                raise ValueError("chapter pair must contain at least one section on each side")
            if any(x not in valid_ids[side] for x in ids):
                raise ValueError("chapter pair references an unknown %s section id" % side)
            positions = [order[side][x] for x in ids]
            if positions != list(range(positions[0], positions[0] + len(positions))):
                raise ValueError("chapter pair sections must be contiguous and monotonic on %s" % side)
            seen[side].extend(ids)
        confidence = pair.get("confidence")
        if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
            raise ValueError("pair confidence must be a number from 0 to 1")
    for side in ("en", "zh"):
        if len(seen[side]) != len(set(seen[side])):
            raise ValueError("a %s chapter section appears in more than one pair" % side)
        positions = [order[side][x] for x in seen[side]]
        if positions != sorted(positions):
            raise ValueError("%s chapter pairs are not monotonic" %
                             ("English" if side == "en" else "Chinese"))
    return True


def _llm_pairs(client, en_left, zh_left):
    def summaries(sections):
        return [{"id": s["id"], "title": s["title"], "part": s.get("part_number"),
                 "chapter": s.get("number"), "characters": s["char_count"],
                 "opening": " ".join(b["text"] for b in s["blocks"][:2])[:500]}
                for s in sections]
    system = ("Pair English and Chinese chapters of the same modern book. Return JSON only. "
              "Keep source order and use every section at most once.")
    base_prompt = json.dumps({"english": summaries(en_left), "chinese": summaries(zh_left)},
                             ensure_ascii=False, indent=2) + """

Return an array of objects: [{"en":["en-id"],"zh":["zh-id"],"confidence":0.0}].
One-to-many, many-to-one, and many-to-many groups are allowed. Every group on
each side must be contiguous. Omit sections with no counterpart."""
    prompt = base_prompt
    en_ids, zh_ids = [s["id"] for s in en_left], [s["id"] for s in zh_left]

    def validate_proposal(result):
        if not isinstance(result, list):
            raise ValueError("structure model did not return a JSON array")
        seen_en, seen_zh = [], []
        for pair in result:
            if not isinstance(pair, dict):
                raise ValueError("every proposed pair must be a JSON object")
            eids, zids = pair.get("en"), pair.get("zh")
            if not isinstance(eids, list) or not eids or not all(isinstance(x, str) for x in eids):
                raise ValueError("every proposed pair needs a non-empty en id array")
            if not isinstance(zids, list) or not zids or not all(isinstance(x, str) for x in zids):
                raise ValueError("every proposed pair needs a non-empty zh id array")
            unknown_en = [x for x in eids if x not in en_ids]
            unknown_zh = [x for x in zids if x not in zh_ids]
            if unknown_en or unknown_zh:
                raise ValueError("unknown section ids: en=%s zh=%s" % (unknown_en, unknown_zh))
            for side, ids, available in (("en", eids, en_ids), ("zh", zids, zh_ids)):
                positions = [available.index(x) for x in ids]
                if positions != list(range(positions[0], positions[0] + len(positions))):
                    raise ValueError("%s ids in a proposed pair must be contiguous and monotonic" % side)
            confidence = pair.get("confidence")
            if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
                raise ValueError("confidence must be a number from 0 to 1")
            seen_en.extend(eids)
            seen_zh.extend(zids)
        if len(seen_en) != len(set(seen_en)) or len(seen_zh) != len(set(seen_zh)):
            raise ValueError("a section id appears in more than one proposed pair")
        en_order, zh_order = {x: i for i, x in enumerate(en_ids)}, {x: i for i, x in enumerate(zh_ids)}
        if [en_order[x] for x in seen_en] != sorted(en_order[x] for x in seen_en):
            raise ValueError("proposed English pairs are not monotonic")
        if [zh_order[x] for x in seen_zh] != sorted(zh_order[x] for x in seen_zh):
            raise ValueError("proposed Chinese pairs are not monotonic")
        return result

    from refine import extract_json
    item_schema = {
        "type": "object",
        "properties": {
            "en": {"type": "array", "items": {"type": "string", "enum": en_ids},
                   "minItems": 1, "uniqueItems": True},
            "zh": {"type": "array", "items": {"type": "string", "enum": zh_ids},
                   "minItems": 1, "uniqueItems": True},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": ["en", "zh", "confidence"],
        "additionalProperties": False,
    }
    last_error = None
    for attempt in range(1, 4):
        response = ""
        try:
            if hasattr(client, "complete_json_array"):
                response = client.complete_json_array(system, prompt, item_schema, "pairs")
            else:
                response = client.complete(system, prompt)
            return validate_proposal(extract_json(response))
        except (KeyError, ValueError) as exc:
            last_error = exc
            prompt = base_prompt + (
                "\n\nAttempt %d was invalid. Its exact output was:\n%s"
                "\nValidation error: %s"
                "\nRepair it using only the section ids supplied above and output corrected JSON only."
                % (attempt, response[:4000], exc))
    raise ValueError("structure model failed validation after 3 attempts: %s" % last_error)


def _body_context(review, en_structure, zh_structure, orders):
    structures = {"en": en_structure, "zh": zh_structure}
    candidates = {side: _body_candidates(structures[side], side, review)
                  for side in ("en", "zh")}
    anchors = review["anchors"]
    first = next((a for a in anchors if a["role"] in ("first", "first-last")), None)
    last = next((a for a in anchors if a["role"] in ("last", "first-last")), None)
    context = {}
    for side in ("en", "zh"):
        start = orders[side][first[side][0]] if first else 0
        stop = orders[side][last[side][-1]] if last else len(candidates[side]) - 1
        if stop < start:
            raise ValueError("last body anchor precedes first body anchor on %s" % side)
        outside = [s["id"] for i, s in enumerate(candidates[side]) if i < start or i > stop]
        forbidden = set(review["excluded"][side]) | set(review["no_counterpart"][side])
        active = [s for i, s in enumerate(candidates[side])
                  if start <= i <= stop and s["id"] not in forbidden]
        context[side] = {"sections": active, "outside": outside}
    return context


def _consecutive_number_sequence(sections):
    """Return whether sections form one strictly consecutive numbered run."""
    numbers = [section.get("number") for section in sections]
    return bool(numbers) and all(isinstance(number, int) for number in numbers) and \
        numbers == list(range(numbers[0], numbers[0] + len(numbers)))


def _automatic_pairs(en_sections, zh_sections, client=None,
                     allow_anchor_relative=False):
    # A reviewed pair of anchors establishes that the material between them is
    # the same monotonic interval. Editions often disagree about part metadata
    # or restart chapter numbering at a part boundary. When both bounded
    # intervals are equally-sized consecutive runs, their relative positions
    # are stronger evidence than the incompatible absolute (part, chapter)
    # keys. Do not use this fallback for unequal runs: those need an explicit
    # 1:N mapping, a no-counterpart decision, or structure-LLM review.
    if allow_anchor_relative and len(en_sections) == len(zh_sections) == 1:
        return [{"en": [en_sections[0]["id"]], "zh": [zh_sections[0]["id"]],
                 "confidence": 0.95, "method": "anchor-relative-singleton"}]

    if allow_anchor_relative and len(en_sections) == len(zh_sections) and \
            _consecutive_number_sequence(en_sections) and \
            _consecutive_number_sequence(zh_sections) and \
            any(_key(en) != _key(zh)
                for en, zh in zip(en_sections, zh_sections)):
        return [{"en": [en["id"]], "zh": [zh["id"]],
                 "confidence": 0.95, "method": "anchor-relative-number-sequence"}
                for en, zh in zip(en_sections, zh_sections)]

    en_by_key, zh_by_key = {}, {}
    for section in en_sections:
        if section.get("number") is not None:
            en_by_key.setdefault(_key(section), []).append(section)
    for section in zh_sections:
        if section.get("number") is not None:
            zh_by_key.setdefault(_key(section), []).append(section)
    raw, used_en, used_zh = [], set(), set()
    for key, en_group in en_by_key.items():
        zh_group = zh_by_key.get(key, [])
        if len(en_group) == len(zh_group) == 1:
            raw.append({"en": [en_group[0]["id"]], "zh": [zh_group[0]["id"]],
                        "confidence": 1.0, "method": "part-and-chapter-number"})
            used_en.add(en_group[0]["id"])
            used_zh.add(zh_group[0]["id"])
    en_left = [s for s in en_sections if s["id"] not in used_en]
    zh_left = [s for s in zh_sections if s["id"] not in used_zh]
    if client is not None and en_left and zh_left:
        proposed = _llm_pairs(client, en_left, zh_left)
        for pair in proposed:
            pair.setdefault("method", "llm-structure")
        raw.extend(proposed)
    en_order = {s["id"]: i for i, s in enumerate(en_sections)}
    raw.sort(key=lambda p: en_order[p["en"][0]])
    return raw


def _derive_pairs(review, context, orders, client=None):
    active = {side: context[side]["sections"] for side in ("en", "zh")}
    lookup = {side: {s["id"]: s for s in active[side]} for side in ("en", "zh")}
    anchors = list(review["anchors"])
    anchors.sort(key=lambda a: orders["en"][a["en"][0]])
    if not anchors:
        # Draft-only suggestions. A publishable profile always has body anchors.
        return _automatic_pairs(active["en"], active["zh"], client)

    raw = []
    en_pos = {s["id"]: i for i, s in enumerate(active["en"])}
    zh_pos = {s["id"]: i for i, s in enumerate(active["zh"])}
    for index, anchor in enumerate(anchors):
        if index:
            previous = anchors[index - 1]
            en_between = active["en"][en_pos[previous["en"][-1]] + 1:en_pos[anchor["en"][0]]]
            zh_between = active["zh"][zh_pos[previous["zh"][-1]] + 1:zh_pos[anchor["zh"][0]]]
            raw.extend(_automatic_pairs(
                en_between, zh_between, client, allow_anchor_relative=True))
        raw.append({"en": anchor["en"], "zh": anchor["zh"], "confidence": 1.0,
                    "method": "human-anchor", "anchor_role": anchor["role"]})
    return raw


def structure_diagnostics(profile, en_structure, zh_structure, context=None):
    review = normalize_review(profile.get("review"))
    if context is None:
        orders = _validate_review(review, en_structure, zh_structure)
        context = _body_context(review, en_structure, zh_structure, orders)
    pairs = profile.get("pairs", [])
    paired = {side: {section_id for pair in pairs for section_id in pair[side]}
              for side in ("en", "zh")}
    active_ids = {side: {s["id"] for s in context[side]["sections"]}
                  for side in ("en", "zh")}
    unpaired = {side: sorted(active_ids[side] - paired[side]) for side in ("en", "zh")}
    blockers, warnings = [], []
    if review["status"] != "reviewed":
        blockers.append({"code": "not-reviewed", "message": "structure profile has not been reviewed"})
    if unpaired["en"] or unpaired["zh"]:
        blockers.append({"code": "incomplete-coverage",
                         "message": "body sections remain neither paired nor marked no-counterpart",
                         "sections": unpaired})
    unresolved_spine = {}
    for side, structure in (("en", en_structure), ("zh", zh_structure)):
        disposed = (set(review["included"][side]) |
                    set(review["excluded"][side]) |
                    set(review["no_counterpart"][side]))
        unresolved_spine[side] = [
            section["id"] for section in structure["sections"]
            if section.get("requires_review") and section.get("char_count", 0) > 0
            and section["id"] not in disposed
        ]
    if unresolved_spine["en"] or unresolved_spine["zh"]:
        blockers.append({
            "code": "unreviewed-spine-content",
            "message": "text-bearing spine sections omitted by the EPUB TOC require an explicit body, exclusion, or no-counterpart decision",
            "sections": unresolved_spine,
        })
    zero = [p.get("id") for p in pairs if p.get("confidence") == 0]
    if zero:
        blockers.append({"code": "zero-confidence", "message": "chapter pairs have zero confidence",
                         "pairs": zero})

    en_lookup = {s["id"]: s for s in _body_candidates(en_structure, "en", review)}
    zh_lookup = {s["id"]: s for s in _body_candidates(zh_structure, "zh", review)}
    offsets = []
    for pair in pairs:
        if len(pair["en"]) != 1 or len(pair["zh"]) != 1:
            continue
        # The surrounding human anchors intentionally authorize a different
        # numbering origin for these inferred pairs. Counting that known
        # offset as a suspicious global numbering shift would reject the exact
        # edition pattern this method is designed to support.
        if pair.get("method") == "anchor-relative-number-sequence":
            continue
        en_num, zh_num = en_lookup[pair["en"][0]].get("number"), zh_lookup[pair["zh"][0]].get("number")
        if en_num is not None and zh_num is not None:
            offsets.append(zh_num - en_num)
    nonzero = [offset for offset in offsets if offset]
    if len(nonzero) >= 3 and len(nonzero) == len(offsets) and len(set(nonzero)) == 1:
        blockers.append({"code": "fixed-number-offset",
                         "message": "paired chapter numbers have a fixed non-zero offset",
                         "offset": nonzero[0], "sample_size": len(nonzero)})

    ratios = []
    for pair in pairs:
        en_chars = sum(en_lookup[x]["char_count"] for x in pair["en"])
        zh_chars = sum(zh_lookup[x]["char_count"] for x in pair["zh"])
        if en_chars and zh_chars:
            ratios.append((pair.get("id"), zh_chars / en_chars, en_chars, zh_chars))
    median_ratio = statistics.median(item[1] for item in ratios) if ratios else None
    abnormal = []
    if median_ratio and len(ratios) >= 3:
        for pair_id, ratio, en_chars, zh_chars in ratios:
            relative = ratio / median_ratio
            if relative < 0.25 or relative > 4.0:
                abnormal.append({"pair": pair_id, "ratio": round(ratio, 3),
                                 "relative_to_median": round(relative, 2),
                                 "characters": {"en": en_chars, "zh": zh_chars}})
    if abnormal:
        warnings.append({"code": "abnormal-length-ratio",
                         "message": "chapter length ratios suggest abridgment or a wrong counterpart",
                         "pairs": abnormal})

    ignored = {
        side: {
            "excluded": review["excluded"][side],
            "no_counterpart": review["no_counterpart"][side],
            "outside_body_range": context[side]["outside"],
        } for side in ("en", "zh")
    }
    if review["no_counterpart"]["en"] or review["no_counterpart"]["zh"]:
        warnings.append({"code": "edition-mismatch",
                         "message": "review records body sections with no counterpart",
                         "sections": review["no_counterpart"]})
    return {
        "publishable": not blockers,
        "coverage": {
            side: {"expected": len(active_ids[side]), "paired": len(paired[side]),
                   "complete": not unpaired[side]}
            for side in ("en", "zh")
        },
        "unpaired": unpaired,
        "ignored": ignored,
        "median_length_ratio_zh_per_en": None if median_ratio is None else round(median_ratio, 3),
        "blockers": blockers,
        "warnings": warnings,
    }


def build_profile(en_structure, zh_structure, client=None, review=None):
    review = normalize_review(review)
    orders = _validate_review(review, en_structure, zh_structure)
    context = _body_context(review, en_structure, zh_structure, orders)
    raw = _derive_pairs(review, context, orders, client)
    candidates = {
        "en": _body_candidates(en_structure, "en", review),
        "zh": _body_candidates(zh_structure, "zh", review),
    }
    en_order = {s["id"]: i for i, s in enumerate(candidates["en"])}
    raw.sort(key=lambda p: en_order[p["en"][0]])
    used, en_lookup = set(), {s["id"]: s for s in candidates["en"]}
    for pair in raw:
        pair["id"] = _pair_id(en_lookup[pair["en"][0]], used)
    unknown_alignment_pairs = sorted(
        {anchor["pair_id"] for anchor in review["alignment_anchors"]} - used)
    if unknown_alignment_pairs:
        raise ValueError("alignment anchors refer to unknown pair id(s): %s" %
                         ", ".join(unknown_alignment_pairs))
    validate_pairs(raw, en_structure, zh_structure, review)
    profile = {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "sources": {"en": en_structure.get("source", {}).get("sha256"),
                    "zh": zh_structure.get("source", {}).get("sha256")},
        "review": review,
        "pairs": raw,
    }
    profile["diagnostics"] = structure_diagnostics(profile, en_structure, zh_structure, context)
    profile["unpaired"] = profile["diagnostics"]["unpaired"]
    return profile


def write_profile(path, profile):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(profile, f, ensure_ascii=False, indent=2)
    os.replace(temporary, path)


def _legacy_review(stored, en_structure, zh_structure):
    """Preserve v1 manual pairs as draft anchors instead of discarding them."""
    anchors = []
    valid = {"en": {s["id"] for s in _chapters(en_structure)},
             "zh": {s["id"] for s in _chapters(zh_structure)}}
    pairs = [pair for pair in stored.get("pairs", [])
             if str(pair.get("method", "")).startswith("manual")
             and set(pair.get("en", [])) <= valid["en"]
             and set(pair.get("zh", [])) <= valid["zh"]]
    for index, pair in enumerate(pairs):
        if len(pairs) == 1:
            role = "first-last"
        elif index == 0:
            role = "first"
        elif index == len(pairs) - 1:
            role = "last"
        else:
            role = "anchor"
        anchors.append({"en": pair.get("en", []), "zh": pair.get("zh", []), "role": role})
    return {
        "status": "draft",
        "anchors": anchors,
        "included": {"en": [], "zh": []},
        "excluded": _side_map(stored.get("unpaired")),
        "no_counterpart": {"en": [], "zh": []},
        "notes": "Migrated from schema v1; confirm dispositions before publishing.",
    }


def load_or_build_profile(path, en_structure, zh_structure, client=None, force=False):
    if os.path.exists(path) and not force:
        with open(path, encoding="utf-8") as f:
            stored = json.load(f)
        expected = {"en": en_structure.get("source", {}).get("sha256"),
                    "zh": zh_structure.get("source", {}).get("sha256")}
        if any(expected.values()) and stored.get("sources") != expected:
            raise ValueError("structure profile belongs to different EPUB inputs; use --force-profile")
        if stored.get("schema_version") == PROFILE_SCHEMA_VERSION:
            # Pairs and diagnostics are derived data. Rebuild them from the human
            # review controls so hand anchors can never be silently overridden.
            profile = build_profile(en_structure, zh_structure, client, stored.get("review"))
        else:
            profile = build_profile(
                en_structure, zh_structure, client,
                _legacy_review(stored, en_structure, zh_structure))
        write_profile(path, profile)
        return profile
    profile = build_profile(en_structure, zh_structure, client)
    write_profile(path, profile)
    return profile


def require_publishable(profile):
    diagnostics = profile.get("diagnostics", {})
    if diagnostics.get("publishable"):
        return
    messages = [item.get("message", item.get("code", "unknown blocker"))
                for item in diagnostics.get("blockers", [])]
    raise ValueError("structure quality gate blocked publishing: %s" % "; ".join(messages))
