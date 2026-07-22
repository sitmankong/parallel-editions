# -*- coding: utf-8 -*-
"""Offline tests for generic OEB extraction and chapter pairing."""
import json
import os
import tempfile
import unittest
from pathlib import Path

import ingest
import pairing
import emit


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

    def test_chinese_numbers(self):
        self.assertEqual(ingest.classify_title("第十二章 例子"), ("chapter", 12))
        self.assertEqual(ingest.classify_title("第三部 新篇"), ("part", 3))
        self.assertEqual(ingest.classify_title("PART IV"), ("part", 4))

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


if __name__ == "__main__":
    unittest.main()
