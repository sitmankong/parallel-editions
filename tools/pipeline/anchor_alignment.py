# -*- coding: utf-8 -*-
"""Resolve human-selected OEB paragraph anchors into alignment intervals.

Structure anchors decide which publication sections correspond. Alignment
anchors are deliberately narrower: each one marks the beginning of equivalent
content inside an already-reviewed section pair. Bertalign can then run inside
the bounded intervals without allowing an omission to shift the rest of a book.
"""
from __future__ import annotations


SIDES = ("en", "zh")


def _normalize_locator(value, side):
    if not isinstance(value, dict):
        raise ValueError("alignment anchor %s locator must be an object" % side)
    href = str(value.get("href", "")).strip()
    position = value.get("position")
    if not href or not isinstance(position, int) or isinstance(position, bool) or position < 0:
        raise ValueError(
            "alignment anchor %s locator requires href and a non-negative integer position"
            % side)
    locator = {"href": href, "position": position}
    if "start" in value:
        start = value["start"]
        if not isinstance(start, int) or isinstance(start, bool) or start < 0:
            raise ValueError("alignment anchor %s start must be a non-negative integer" % side)
        locator["start"] = start
    if value.get("quote"):
        locator["quote"] = str(value["quote"])
    return locator


def normalize_anchors(values=None):
    """Return the stable, JSON-safe representation stored in a profile review."""
    normalized = []
    for raw in values or []:
        if not isinstance(raw, dict):
            raise ValueError("alignment anchors must be objects")
        pair_id = str(raw.get("pair_id", "")).strip()
        if not pair_id:
            raise ValueError("alignment anchor requires pair_id")
        item = {"pair_id": pair_id}
        for side in SIDES:
            item[side] = _normalize_locator(raw.get(side), side)
        if raw.get("label"):
            item["label"] = str(raw["label"])
        normalized.append(item)
    return normalized


def for_pair(profile, pair_id):
    anchors = profile.get("review", {}).get("alignment_anchors", [])
    return [anchor for anchor in anchors if anchor.get("pair_id") == pair_id]


def _sentence_index(sentences, selector, side):
    matches = []
    for index, sentence in enumerate(sentences):
        locator = sentence.get("locator", {})
        if (locator.get("href"), locator.get("position")) == \
                (selector["href"], selector["position"]):
            matches.append((index, sentence))
    if not matches:
        raise ValueError(
            "%s anchor locator was not found: %s#%s" %
            (side, selector["href"], selector["position"]))

    selected_start = selector.get("start")
    if selected_start is None:
        return matches[0][0]
    for index, sentence in matches:
        locator = sentence["locator"]
        if locator.get("start", 0) <= selected_start < locator.get("end", 0):
            return index
    raise ValueError(
        "%s anchor character offset was not found: %s#%s:%s" %
        (side, selector["href"], selector["position"], selected_start))


def intervals(en_sentences, zh_sentences, anchors):
    """Resolve monotonic anchors and return half-open sentence intervals."""
    resolved = []
    for ordinal, anchor in enumerate(anchors, 1):
        resolved.append({
            "ordinal": ordinal,
            "label": anchor.get("label"),
            "en": _sentence_index(en_sentences, anchor["en"], "en"),
            "zh": _sentence_index(zh_sentences, anchor["zh"], "zh"),
            "locators": {side: dict(anchor[side]) for side in SIDES},
        })

    previous = (-1, -1)
    for anchor in resolved:
        current = (anchor["en"], anchor["zh"])
        if current[0] <= previous[0] or current[1] <= previous[1]:
            raise ValueError(
                "alignment anchors must be strictly monotonic on both sides; "
                "anchor %d resolved to EN %d / ZH %d" %
                (anchor["ordinal"], current[0], current[1]))
        previous = current

    boundaries = [(0, 0)]
    for anchor in resolved:
        boundary = (anchor["en"], anchor["zh"])
        if boundary != boundaries[-1]:
            boundaries.append(boundary)
    end = (len(en_sentences), len(zh_sentences))
    if boundaries[-1] != end:
        boundaries.append(end)

    windows = []
    for (en_start, zh_start), (en_end, zh_end) in zip(boundaries, boundaries[1:]):
        if en_end < en_start or zh_end < zh_start or \
                (en_end == en_start and zh_end == zh_start):
            raise ValueError(
                "alignment anchor creates an empty or reversed interval: "
                "EN %d:%d / ZH %d:%d" %
                (en_start, en_end, zh_start, zh_end))
        windows.append({"en": [en_start, en_end], "zh": [zh_start, zh_end]})
    return windows, resolved


def align(aligner, en_flat, zh_flat, en_sentences, zh_sentences, anchors):
    """Run an aligner per anchor-bounded interval and restore global indices."""
    windows, resolved = intervals(en_sentences, zh_sentences, anchors)
    beads = []
    for window in windows:
        en_start, en_end = window["en"]
        zh_start, zh_end = window["zh"]
        if en_start == en_end:
            local = [([], [index]) for index in range(zh_end - zh_start)]
        elif zh_start == zh_end:
            local = [([index], []) for index in range(en_end - en_start)]
        else:
            local = aligner.align(en_flat[en_start:en_end], zh_flat[zh_start:zh_end])
        beads.extend((
            [en_start + index for index in en_indices],
            [zh_start + index for index in zh_indices],
        ) for en_indices, zh_indices in local)
    return beads, {"count": len(resolved), "anchors": resolved, "intervals": windows}
