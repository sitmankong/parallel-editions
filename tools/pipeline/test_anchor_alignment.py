# -*- coding: utf-8 -*-
import unittest

import anchor_alignment
import pairing


def sentence(href, position, start=0, end=10):
    return {"text": "text", "sep": "", "locator": {
        "href": href, "position": position, "start": start, "end": end}}


class AnchorAlignmentTest(unittest.TestCase):
    def test_review_normalizes_and_preserves_paragraph_anchors(self):
        review = pairing.normalize_review({
            "alignment_policy": {"coverage": "abridged"},
            "alignment_anchors": [{
            "pair_id": "ch01", "label": "Chapter two",
            "en": {"href": "en.xhtml", "position": 8},
            "zh": {"href": "zh.xhtml", "position": 4, "start": 3},
        }]})
        self.assertEqual(review["alignment_policy"], {"coverage": "abridged"})
        self.assertEqual(review["alignment_anchors"], [{
            "pair_id": "ch01", "label": "Chapter two",
            "en": {"href": "en.xhtml", "position": 8},
            "zh": {"href": "zh.xhtml", "position": 4, "start": 3},
        }])

    def test_paragraph_anchors_create_half_open_alignment_intervals(self):
        en = [sentence("en.xhtml", 1), sentence("en.xhtml", 2, 0, 5),
              sentence("en.xhtml", 2, 5, 10), sentence("en.xhtml", 3)]
        zh = [sentence("zh.xhtml", 1), sentence("zh.xhtml", 2),
              sentence("zh.xhtml", 3)]
        anchors = anchor_alignment.normalize_anchors([{
            "pair_id": "ch01", "label": "middle",
            "en": {"href": "en.xhtml", "position": 2, "start": 6},
            "zh": {"href": "zh.xhtml", "position": 2},
        }])

        windows, resolved = anchor_alignment.intervals(en, zh, anchors)

        self.assertEqual(windows, [
            {"en": [0, 2], "zh": [0, 1]},
            {"en": [2, 4], "zh": [1, 3]},
        ])
        self.assertEqual((resolved[0]["en"], resolved[0]["zh"]), (2, 1))

    def test_non_monotonic_anchors_are_rejected(self):
        en = [sentence("en.xhtml", i) for i in range(1, 5)]
        zh = [sentence("zh.xhtml", i) for i in range(1, 5)]
        anchors = anchor_alignment.normalize_anchors([
            {"pair_id": "ch01", "en": {"href": "en.xhtml", "position": 3},
             "zh": {"href": "zh.xhtml", "position": 3}},
            {"pair_id": "ch01", "en": {"href": "en.xhtml", "position": 2},
             "zh": {"href": "zh.xhtml", "position": 4}},
        ])
        with self.assertRaisesRegex(ValueError, "strictly monotonic"):
            anchor_alignment.intervals(en, zh, anchors)

    def test_one_sided_material_before_an_anchor_becomes_a_gap_interval(self):
        en = [sentence("en.xhtml", 1), sentence("en.xhtml", 2)]
        zh = [sentence("zh.xhtml", 1)]
        anchors = anchor_alignment.normalize_anchors([{
            "pair_id": "ch01",
            "en": {"href": "en.xhtml", "position": 2},
            "zh": {"href": "zh.xhtml", "position": 1},
        }])
        windows, _ = anchor_alignment.intervals(en, zh, anchors)
        self.assertEqual(windows[0], {"en": [0, 1], "zh": [0, 0]})

    def test_missing_locator_is_rejected(self):
        anchors = anchor_alignment.normalize_anchors([{
            "pair_id": "ch01",
            "en": {"href": "missing.xhtml", "position": 1},
            "zh": {"href": "zh.xhtml", "position": 1},
        }])
        with self.assertRaisesRegex(ValueError, "was not found"):
            anchor_alignment.intervals(
                [sentence("en.xhtml", 1)], [sentence("zh.xhtml", 1)], anchors)


if __name__ == "__main__":
    unittest.main()
