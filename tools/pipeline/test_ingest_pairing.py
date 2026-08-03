# -*- coding: utf-8 -*-
"""Offline tests for generic OEB extraction and chapter pairing."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ingest
import pairing
import emit
import quality
import segment


OPF = """<?xml version='1.0' encoding='utf-8'?>
<package xmlns='http://www.idpf.org/2007/opf' version='2.0'>
 <metadata xmlns:dc='http://purl.org/dc/elements/1.1/'>
  <dc:title>{title}</dc:title><dc:language>{lang}</dc:language><dc:creator>Test</dc:creator>
 </metadata>
 <manifest>
  <item id='one' href='one.xhtml' media-type='application/xhtml+xml'/>
  <item id='two' href='two.xhtml' media-type='application/xhtml+xml'/>
  <item id='ncx' href='toc.ncx' media-type='application/x-dtbncx+xml'/>
 </manifest>
 <spine toc='ncx'><itemref idref='one'/><itemref idref='two'/></spine>
</package>"""

NCX = """<?xml version='1.0' encoding='utf-8'?>
<ncx xmlns='http://www.daisy.org/z3986/2005/ncx/'><navMap>{points}</navMap></ncx>"""

POINT = """<navPoint><navLabel><text>{title}</text></navLabel><content src='{href}'/></navPoint>"""

XHTML = """<?xml version='1.0' encoding='utf-8'?>
<html xmlns='http://www.w3.org/1999/xhtml'><body>
 <div>{heading}</div><div>{body}</div>
</body></html>"""


class IngestPairingTest(unittest.TestCase):
    def test_find_calibre_uses_standard_windows_install_location(self):
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / "Calibre2" / "ebook-convert.exe"
            executable.parent.mkdir()
            executable.touch(mode=0o755)
            with mock.patch.object(ingest.shutil, "which", return_value=None), \
                    mock.patch.dict(ingest.os.environ, {"ProgramFiles": tmp}, clear=True):
                actual = Path(ingest.find_calibre())
                self.assertTrue(actual.samefile(executable))

    def make_oeb(self, root, title, lang, headings):
        root = Path(root); root.mkdir()
        (root / "content.opf").write_text(OPF.format(title=title, lang=lang), encoding="utf-8")
        points = []
        for i, heading in enumerate(headings, 1):
            href = "one.xhtml" if i == 1 else "two.xhtml"
            points.append(POINT.format(title=heading, href=href))
            body = ("This is ordinary modern-book body text. " * 8) if lang == "en" \
                else ("這是一般現代圖書的正文內容。" * 16)
            (root / href).write_text(XHTML.format(heading=heading, body=body), encoding="utf-8")
        (root / "toc.ncx").write_text(NCX.format(points="".join(points)), encoding="utf-8")

    def test_numbered_chapters_pair_without_book_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            en_dir, zh_dir = os.path.join(tmp, "en"), os.path.join(tmp, "zh")
            self.make_oeb(en_dir, "Any Book", "en", ["Chapter 1 Beginning", "Chapter 2 Next"])
            self.make_oeb(zh_dir, "任何書", "zh", ["第一章 開始", "第二章 後續"])
            en = ingest.parse_oeb(en_dir, "en")
            zh = ingest.parse_oeb(zh_dir, "zh")
            profile = pairing.build_profile(en, zh)
            self.assertEqual([p["id"] for p in profile["pairs"]], ["ch01", "ch02"])
            self.assertEqual(profile["unpaired"], {"en": [], "zh": []})
            self.assertEqual(en["sections"][0]["heading_blocks"][0]["text"],
                             "Chapter 1 Beginning")
            self.assertGreater(en["sections"][0]["char_count"], 100)
            locator = en["sections"][0]["blocks"][0]["locator"]
            self.assertEqual(locator["href"], "one.xhtml")
            self.assertGreater(locator["position"], 0)

    def test_sentence_and_bead_locators_preserve_oeb_provenance(self):
        class Segmenter:
            @staticmethod
            def segment(_text):
                return ["First sentence. ", "Second sentence."]

        blocks = [{
            "text": "First sentence. Second sentence.", "sep": "",
            "section_id": "en-s0001",
            "locator": {"href": "one.xhtml", "position": 4},
        }]
        sentences = segment.segment(blocks, "en", Segmenter())
        self.assertEqual(sentences[0]["locator"],
                         {"href": "one.xhtml", "position": 4, "start": 0, "end": 15})
        self.assertEqual(sentences[1]["section_id"], "en-s0001")
        doc = emit.to_reader_json(
            "book", "ch01", "One", sentences, sentences,
            [([0], [0]), ([1], [1])], [0.9, 0.8], 0.55)
        self.assertEqual(doc["beads"][0]["locators"]["en"][0]["href"], "one.xhtml")

    def test_spine_only_text_is_preserved_and_split_continuations_are_merged(self):
        opf = """<?xml version='1.0' encoding='utf-8'?>
<package xmlns='http://www.idpf.org/2007/opf' version='2.0'>
 <metadata xmlns:dc='http://purl.org/dc/elements/1.1/'>
  <dc:title>Split Book</dc:title><dc:language>en</dc:language><dc:creator>Test</dc:creator>
 </metadata>
 <manifest>
  <item id='intro' href='intro.xhtml' media-type='application/xhtml+xml'/>
  <item id='one-a' href='chapter_split_000.xhtml' media-type='application/xhtml+xml'/>
  <item id='one-b' href='chapter_split_001.xhtml' media-type='application/xhtml+xml'/>
  <item id='extra' href='interlude.xhtml' media-type='application/xhtml+xml'/>
  <item id='two' href='two.xhtml' media-type='application/xhtml+xml'/>
  <item id='ncx' href='toc.ncx' media-type='application/x-dtbncx+xml'/>
 </manifest>
 <spine toc='ncx'>
  <itemref idref='intro'/><itemref idref='one-a'/><itemref idref='one-b'/>
  <itemref idref='extra'/><itemref idref='two'/>
 </spine>
</package>"""
        points = "".join([
            POINT.format(title="Introduction", href="intro.xhtml"),
            POINT.format(title="Chapter 1", href="chapter_split_000.xhtml"),
            POINT.format(title="Chapter 2", href="two.xhtml"),
        ])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "content.opf").write_text(opf, encoding="utf-8")
            (root / "toc.ncx").write_text(NCX.format(points=points), encoding="utf-8")
            docs = {
                "intro.xhtml": ("Introduction", "Front matter."),
                "chapter_split_000.xhtml": ("Chapter 1", "Chapter opening."),
                "chapter_split_001.xhtml": ("", "Continuation that must stay in chapter one."),
                "interlude.xhtml": ("Archive transcript", "Text omitted by the EPUB navigation."),
                "two.xhtml": ("Chapter 2", "Second chapter."),
            }
            for href, (heading, body) in docs.items():
                (root / href).write_text(
                    XHTML.format(heading=heading, body=body), encoding="utf-8")

            en = ingest.parse_oeb(root, "en")
            zh = ingest.parse_oeb(root, "zh")

        en_chapter = next(section for section in en["sections"]
                          if section["id"] == "en-s0002")
        self.assertEqual(en_chapter["source_hrefs"],
                         ["chapter_split_000.xhtml", "chapter_split_001.xhtml"])
        self.assertIn("Continuation that must stay in chapter one.",
                      [block["text"] for block in en_chapter["blocks"]])
        synthetic = next(section for section in en["sections"]
                         if section.get("requires_review"))
        self.assertEqual(synthetic["id"], "en-spine-0004")
        self.assertEqual(synthetic["href"], "interlude.xhtml")
        self.assertEqual([section["id"] for section in en["sections"]
                          if section.get("origin") == "toc"],
                         ["en-s0001", "en-s0002", "en-s0003"])
        self.assertEqual(en["spine_coverage"], {
            "text_documents": 5,
            "represented": 5,
            "complete": True,
            "unrepresented": [],
            "synthetic_sections": ["en-spine-0004"],
        })

        review = {
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0002"], "zh": ["zh-s0002"], "role": "first"},
                {"en": ["en-s0003"], "zh": ["zh-s0003"], "role": "last"},
            ],
        }
        unresolved = pairing.build_profile(en, zh, review=review)
        self.assertIn("unreviewed-spine-content",
                      [item["code"] for item in unresolved["diagnostics"]["blockers"]])
        review["excluded"] = {
            "en": ["en-spine-0004"], "zh": ["zh-spine-0004"],
        }
        resolved = pairing.build_profile(en, zh, review=review)
        self.assertTrue(resolved["diagnostics"]["publishable"])

    def test_chinese_numbers(self):
        self.assertEqual(ingest.classify_title("第十二章 例子"), ("chapter", 12))
        self.assertEqual(ingest.classify_title("第三部 新篇"), ("part", 3))
        self.assertEqual(ingest.classify_title("PART IV"), ("part", 4))
        self.assertEqual(ingest.classify_title("Book 24: Restless Spirits"),
                         ("chapter", 24))
        self.assertEqual(ingest.classify_title("卷二十四"), ("chapter", 24))
        self.assertEqual(ingest.classify_title("Book II", has_children=True),
                         ("part", 2))
        self.assertEqual(ingest.classify_title("第二卷", has_children=True),
                         ("part", 2))
        self.assertEqual(ingest.classify_title("TWENTY-TWO"), ("chapter", 22))
        self.assertEqual(ingest.classify_title("Chapter Thirty-One"), ("chapter", 31))
        self.assertEqual(ingest.classify_title("Chapter One Hundred and One"),
                         ("chapter", 101))
        self.assertEqual(ingest.classify_title("XXIV"), ("chapter", 24))
        self.assertEqual(ingest.classify_title("二十二"), ("chapter", 22))
        self.assertEqual(ingest.classify_title("第二卷序言"), ("section", None))
        self.assertEqual(ingest.classify_title("译后记"), ("section", None))

    def test_mapped_spine_fallback_is_an_explicit_body_decision(self):
        en = self.structure("en", range(1, 2))
        zh = {"source": {"sha256": "zh-hash"}, "sections": [{
            "id": "zh-spine-0001", "title": "第一章",
            "unit_type": "section", "number": 1, "part_number": None,
            "char_count": 900, "blocks": [], "origin": "spine",
            "requires_review": True,
        }]}
        review = {"status": "reviewed", "anchors": [{
            "en": ["en-s0001"], "zh": ["zh-spine-0001"],
            "role": "first-last",
        }]}

        profile = pairing.build_profile(en, zh, review=review)

        self.assertEqual(profile["review"]["included"]["zh"], ["zh-spine-0001"])
        self.assertNotIn(
            "unreviewed-spine-content",
            [item["code"] for item in profile["diagnostics"]["blockers"]])
        self.assertTrue(profile["diagnostics"]["publishable"])

    @staticmethod
    def structure(side, numbers, prefix=0, ratios=None):
        sections = []
        for i in range(prefix):
            sections.append({"id": "%s-s%04d" % (side, i + 1), "title": "Matter %d" % i,
                             "unit_type": "section", "number": None,
                             "part_number": None, "char_count": 300, "blocks": []})
        for index, number in enumerate(numbers, prefix + 1):
            chars = 1000 if ratios is None else ratios[number - 1]
            sections.append({"id": "%s-s%04d" % (side, index), "title": str(number),
                             "unit_type": "chapter", "number": number,
                             "part_number": None, "char_count": chars, "blocks": []})
        return {"sections": sections, "source": {"sha256": side + "-hash"}}

    def test_two_boundary_anchors_derive_androids_22_chapters(self):
        en = self.structure("en", range(1, 23), prefix=2)
        zh = self.structure("zh", range(1, 23), prefix=1)
        en["sections"].append({"id": "en-s0025", "title": "Afterword",
                               "unit_type": "section", "number": None,
                               "part_number": None, "char_count": 800, "blocks": []})
        zh["sections"].append({"id": "zh-s0024", "title": "译后记",
                               "unit_type": "section", "number": None,
                               "part_number": None, "char_count": 800, "blocks": []})
        review = {
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0003"], "zh": ["zh-s0002"], "role": "first"},
                {"en": ["en-s0024"], "zh": ["zh-s0023"], "role": "last"},
            ],
            "excluded": {"en": ["en-s0001", "en-s0002", "en-s0025"],
                         "zh": ["zh-s0001", "zh-s0024"]},
            "no_counterpart": {"en": [], "zh": []},
        }
        profile = pairing.build_profile(en, zh, review=review)
        self.assertEqual(len(profile["pairs"]), 22)
        self.assertEqual(profile["pairs"][0]["method"], "human-anchor")
        self.assertEqual(profile["pairs"][-1]["method"], "human-anchor")
        self.assertEqual(profile["pairs"][10]["en"], ["en-s0013"])
        self.assertEqual(profile["pairs"][10]["zh"], ["zh-s0012"])
        self.assertTrue(profile["diagnostics"]["publishable"])
        self.assertTrue(profile["diagnostics"]["coverage"]["en"]["complete"])

    def test_anchor_interval_pairs_consecutive_runs_with_different_part_and_offset(self):
        en = self.structure("en", range(23, 29))
        zh = self.structure("zh", range(1, 7))
        for section in zh["sections"]:
            section["part_number"] = 2
        review = {
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0001"], "zh": ["zh-s0001"], "role": "first"},
                {"en": ["en-s0006"], "zh": ["zh-s0006"], "role": "last"},
            ],
        }

        profile = pairing.build_profile(en, zh, review=review)

        self.assertEqual(len(profile["pairs"]), 6)
        self.assertEqual(
            [pair["method"] for pair in profile["pairs"]],
            ["human-anchor"] + ["anchor-relative-number-sequence"] * 4 +
            ["human-anchor"])
        self.assertEqual(profile["unpaired"], {"en": [], "zh": []})
        self.assertTrue(profile["diagnostics"]["publishable"])

    def test_anchor_relative_pairing_leaves_unequal_runs_for_review(self):
        en = self.structure("en", range(1, 6))
        zh = self.structure("zh", range(1, 7))
        for section in zh["sections"]:
            section["part_number"] = 1
        review = {
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0001"], "zh": ["zh-s0001"], "role": "first"},
                {"en": ["en-s0005"], "zh": ["zh-s0006"], "role": "last"},
            ],
        }

        profile = pairing.build_profile(en, zh, review=review)

        self.assertEqual(len(profile["pairs"]), 2)
        self.assertEqual(profile["unpaired"]["en"],
                         ["en-s0002", "en-s0003", "en-s0004"])
        self.assertEqual(profile["unpaired"]["zh"],
                         ["zh-s0002", "zh-s0003", "zh-s0004", "zh-s0005"])
        self.assertFalse(profile["diagnostics"]["publishable"])

    def test_manual_body_override_pairs_a_nonchapter_between_anchors(self):
        en = self.structure("en", range(1, 3))
        en["sections"].insert(1, {
            "id": "en-s0099", "title": "Interview excerpt",
            "unit_type": "section", "number": None, "part_number": None,
            "char_count": 600, "blocks": [],
        })
        zh = self.structure("zh", range(1, 4))
        review = {
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0001"], "zh": ["zh-s0001"], "role": "first"},
                {"en": ["en-s0002"], "zh": ["zh-s0003"], "role": "last"},
            ],
            "included": {"en": ["en-s0099"], "zh": []},
        }

        profile = pairing.build_profile(en, zh, review=review)

        promoted_pair = next(pair for pair in profile["pairs"]
                             if "en-s0099" in pair["en"])
        self.assertEqual(promoted_pair["zh"], ["zh-s0002"])
        self.assertEqual(promoted_pair["method"], "anchor-relative-singleton")
        self.assertEqual(profile["review"]["included"]["en"], ["en-s0099"])
        self.assertTrue(profile["diagnostics"]["publishable"])

    def test_nonchapter_hard_anchor_implies_a_body_override(self):
        en = self.structure("en", range(1, 3))
        en["sections"].insert(1, {
            "id": "en-s0099", "title": "Interview excerpt",
            "unit_type": "section", "number": None, "part_number": None,
            "char_count": 600, "blocks": [],
        })
        zh = self.structure("zh", range(1, 4))
        review = {
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0001"], "zh": ["zh-s0001"], "role": "first"},
                {"en": ["en-s0099"], "zh": ["zh-s0002"], "role": "anchor"},
                {"en": ["en-s0002"], "zh": ["zh-s0003"], "role": "last"},
            ],
        }

        profile = pairing.build_profile(en, zh, review=review)

        self.assertEqual(profile["review"]["included"]["en"], ["en-s0099"])
        self.assertEqual(profile["pairs"][1]["en"], ["en-s0099"])
        self.assertTrue(profile["diagnostics"]["publishable"])

    def test_reviewed_many_to_many_groups_are_publishable(self):
        en = self.structure("en", range(1, 5))
        zh = self.structure("zh", range(1, 6))
        review = {
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0001"],
                 "zh": ["zh-s0001", "zh-s0002"], "role": "first"},
                {"en": ["en-s0002", "en-s0003"],
                 "zh": ["zh-s0003", "zh-s0004"], "role": "anchor"},
                {"en": ["en-s0004"],
                 "zh": ["zh-s0005"], "role": "last"},
            ],
        }
        profile = pairing.build_profile(en, zh, review=review)
        self.assertTrue(profile["diagnostics"]["publishable"])
        self.assertEqual(profile["diagnostics"]["coverage"]["en"]["paired"], 4)
        self.assertEqual(profile["diagnostics"]["coverage"]["zh"]["paired"], 5)
        self.assertEqual(profile["pairs"][1]["en"], ["en-s0002", "en-s0003"])
        self.assertEqual(profile["pairs"][1]["zh"], ["zh-s0003", "zh-s0004"])

    def test_reviewed_profile_rejects_mixed_boundary_schemes(self):
        en = self.structure("en", range(1, 4))
        zh = self.structure("zh", range(1, 4))
        review = {
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0001"], "zh": ["zh-s0001"], "role": "first"},
                {"en": ["en-s0002"], "zh": ["zh-s0002"], "role": "first-last"},
                {"en": ["en-s0003"], "zh": ["zh-s0003"], "role": "last"},
            ],
        }
        with self.assertRaisesRegex(ValueError, "exactly one first and last"):
            pairing.build_profile(en, zh, review=review)

    def test_pair_validation_rejects_noncontiguous_group(self):
        en = self.structure("en", range(1, 4))
        zh = self.structure("zh", range(1, 2))
        pairs = [{"en": ["en-s0001", "en-s0003"], "zh": ["zh-s0001"],
                  "confidence": 1.0}]
        with self.assertRaisesRegex(ValueError, "contiguous"):
            pairing.validate_pairs(pairs, en, zh)

    def test_unnumbered_pair_ids_are_safe_for_output_filenames(self):
        section = {"title": "A very long archive transcript heading " * 10,
                   "number": None, "part_number": None}
        pair_id = pairing._pair_id(section, set())
        self.assertLessEqual(len(pair_id), 64)
        self.assertFalse(pair_id.endswith("-"))

    def test_opening_preview_is_sentence_aware_and_bounded(self):
        section = {"blocks": [
            {"type": "paragraph", "text": "  First sentence.  Second sentence!  "},
            {"type": "paragraph", "text": "第三句。第四句不應顯示。"},
        ]}
        preview = pairing.opening_preview(section, max_chars=100, max_sentences=3)
        self.assertEqual(preview, "First sentence. Second sentence! 第三句。…")
        self.assertLessEqual(len(pairing.opening_preview(
            {"blocks": [{"text": "A" * 500}]}, max_chars=80)), 81)

    def test_fixed_number_offset_blocks_publication(self):
        en = self.structure("en", range(1, 5))
        zh = self.structure("zh", range(1, 6))
        review = pairing.normalize_review({
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0001"], "zh": ["zh-s0002"], "role": "first"},
                {"en": ["en-s0004"], "zh": ["zh-s0005"], "role": "last"},
            ],
            "excluded": {"en": [], "zh": ["zh-s0001"]},
        })
        pairs = [{"id": "p%d" % i, "en": ["en-s%04d" % i],
                  "zh": ["zh-s%04d" % (i + 1)], "confidence": 0.8}
                 for i in range(1, 5)]
        profile = {"review": review, "pairs": pairs}
        diagnostics = pairing.structure_diagnostics(profile, en, zh)
        self.assertIn("fixed-number-offset", [b["code"] for b in diagnostics["blockers"]])
        self.assertFalse(diagnostics["publishable"])

    def test_llm_pairing_is_partitioned_by_human_anchors(self):
        en = self.structure("en", range(1, 6))
        zh = self.structure("zh", range(1, 6))
        for structure in (en, zh):
            for section in structure["sections"]:
                section["number"] = None

        class Client:
            def __init__(self):
                self.prompts = []

            def complete_json_array(self, system, prompt, item_schema, field):
                self.prompts.append(prompt)
                return "[]"

        review = {
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0001"], "zh": ["zh-s0001"], "role": "first"},
                {"en": ["en-s0003"], "zh": ["zh-s0004"], "role": "anchor"},
                {"en": ["en-s0005"], "zh": ["zh-s0005"], "role": "last"},
            ],
        }
        client = Client()
        profile = pairing.build_profile(en, zh, client, review)
        self.assertEqual(len(client.prompts), 1)
        self.assertIn("en-s0002", client.prompts[0])
        self.assertIn("zh-s0003", client.prompts[0])
        self.assertNotIn("en-s0004", client.prompts[0])
        self.assertEqual([p["method"] for p in profile["pairs"]],
                         ["human-anchor", "human-anchor", "human-anchor"])

    def test_abnormal_length_pair_warns_but_does_not_block_publication(self):
        en = self.structure("en", range(1, 5), ratios=[1000, 1000, 1000, 1000])
        zh = self.structure("zh", range(1, 5), ratios=[500, 500, 12000, 500])
        base = {
            "status": "reviewed",
            "anchors": [
                {"en": ["en-s0001"], "zh": ["zh-s0001"], "role": "first"},
                {"en": ["en-s0004"], "zh": ["zh-s0004"], "role": "last"},
            ],
        }
        warned = pairing.build_profile(en, zh, review=base)
        self.assertIn("abnormal-length-ratio",
                      [w["code"] for w in warned["diagnostics"]["warnings"]])
        self.assertNotIn("abnormal-length-ratio",
                         [b["code"] for b in warned["diagnostics"]["blockers"]])
        self.assertTrue(warned["diagnostics"]["publishable"])
        base["no_counterpart"] = {"en": ["en-s0003"], "zh": ["zh-s0003"]}
        safe = pairing.build_profile(en, zh, review=base)
        self.assertTrue(safe["diagnostics"]["publishable"])
        self.assertEqual([warning["code"] for warning in safe["diagnostics"]["warnings"]],
                         ["edition-mismatch"])

    def test_alignment_quality_gate(self):
        chapters = [{"beads": 100, "gaps": 2,
                     "score_stats": {"count": 100, "sum": 78.0, "linked_zero": 0}}]
        diagnostics = quality.alignment_diagnostics(chapters)
        self.assertTrue(diagnostics["publishable"])
        self.assertEqual(diagnostics["score_basis"], "linked-beads-only")
        chapters[0]["gaps"] = 3
        self.assertIn("excessive-gaps",
                      [b["code"] for b in quality.alignment_diagnostics(chapters)["blockers"]])

    def test_alignment_score_does_not_count_gaps_twice(self):
        chapters = [{"beads": 100, "gaps": 25,
                     "score_stats": {"count": 100, "sum": 60.0,
                                     "linked_count": 75, "linked_sum": 60.0,
                                     "linked_zero": 0}}]
        diagnostics = quality.alignment_diagnostics(chapters, max_gap_rate=0.30)
        self.assertTrue(diagnostics["publishable"])
        self.assertEqual(diagnostics["average_score"], 0.8)
        self.assertEqual(diagnostics["all_bead_average_score"], 0.6)

    def test_alignment_gap_rate_uses_sentence_units_not_beads(self):
        chapters = [{
            "beads": 7888, "gaps": 344,
            "sentences": {"en": 8506, "zh": 9771},
            "gap_sentences": {"en": 20, "zh": 324},
            "score_stats": {"count": 7888, "sum": 5866.0,
                            "linked_count": 7544, "linked_sum": 5866.0,
                            "linked_zero": 0},
        }]
        diagnostics = quality.alignment_diagnostics(chapters)
        self.assertTrue(diagnostics["publishable"])
        self.assertEqual(diagnostics["gap_rate"], 0.0188)
        self.assertEqual(diagnostics["gap_bead_rate"], 0.0436)
        self.assertEqual(diagnostics["sentence_gap_rates"],
                         {"en": 0.0024, "zh": 0.0332})
        self.assertEqual(diagnostics["gap_rate_basis"], "unpaired-sentence-units")

    def test_reviewed_abridgment_warns_about_gaps_but_keeps_link_gate(self):
        chapters = [{"beads": 100, "gaps": 40,
                     "score_stats": {"count": 100, "sum": 48.0,
                                     "linked_count": 60, "linked_sum": 48.0,
                                     "linked_zero": 0}}]
        diagnostics = quality.alignment_diagnostics(
            chapters, coverage_mode="abridged")
        self.assertTrue(diagnostics["publishable"])
        self.assertEqual([warning["code"] for warning in diagnostics["warnings"]],
                         ["excessive-gaps"])

        chapters[0]["score_stats"]["linked_sum"] = 30.0
        blocked = quality.alignment_diagnostics(chapters, coverage_mode="abridged")
        self.assertIn("low-average-score",
                      [item["code"] for item in blocked["blockers"]])

    def test_abridged_mode_demotes_weak_links_without_losing_text(self):
        beads = [([0], [0]), ([1, 2], [1]), ([3], [])]
        demoted, scores, count = emit.demote_links_below(beads, [0.9, 0.4, 0.0], 0.55)
        self.assertEqual(count, 1)
        self.assertEqual(demoted,
                         [([0], [0]), ([1, 2], []), ([], [1]), ([3], [])])
        self.assertEqual(scores, [0.9, 0.0, 0.0, 0.0])

    def test_nonpositive_links_are_demoted_inclusively(self):
        beads = [([0], [0]), ([1], [1]), ([2], [2])]
        demoted, scores, count = emit.demote_links_below(
            beads, [0.8, 0.0, -0.1], 0.0, inclusive=True)
        self.assertEqual(count, 2)
        self.assertEqual(demoted,
                         [([0], [0]), ([1], []), ([], [1]), ([2], []), ([], [2])])
        self.assertEqual(scores, [0.8, 0.0, 0.0, 0.0, 0.0])

    def test_structure_llm_retries_and_rejects_unknown_ids(self):
        def section(section_id, title):
            return {"id": section_id, "title": title, "part_number": None,
                    "number": None, "char_count": 300,
                    "blocks": [{"text": title + " opening"}]}

        class Client:
            def __init__(self):
                self.responses = [
                    '["not-an-object"]',
                    '[{"en":["en-1"],"zh":["unknown"],"confidence":0.5}]',
                    '[{"en":["en-1"],"zh":["zh-1"],"confidence":0.8}]',
                ]
                self.prompts = []

            def complete_json_array(self, system, prompt, item_schema, field):
                self.prompts.append(prompt)
                return self.responses.pop(0)

        client = Client()
        result = pairing._llm_pairs(
            client, [section("en-1", "Alpha")], [section("zh-1", "甲")])
        self.assertEqual(result[0]["zh"], ["zh-1"])
        self.assertEqual(len(client.prompts), 3)
        self.assertIn("Its exact output was:", client.prompts[1])

    def test_manifest_keeps_chapters_from_incremental_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            emit.upsert_book_manifest("test", "Title", "EN", "ZH",
                                      [{"id": "ch01", "title": "One", "file": "test/ch01.json"}], tmp)
            emit.upsert_book_manifest("test", "Title", "EN", "ZH",
                                      [{"id": "ch02", "title": "Two", "file": "test/ch02.json"}], tmp)
            with open(os.path.join(tmp, "manifest.json"), encoding="utf-8") as f:
                manifest = json.load(f)
            self.assertEqual([c["id"] for c in manifest["books"][0]["chapters"]],
                             ["ch01", "ch02"])

    def test_manifest_is_seeded_from_tracked_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            example = {"books": [{"id": "demo", "chapters": []}]}
            with open(os.path.join(tmp, "manifest.example.json"), "w", encoding="utf-8") as f:
                json.dump(example, f)

            manifest_path = emit.ensure_manifest(tmp)

            with open(manifest_path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), example)


if __name__ == "__main__":
    unittest.main()
