import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
DEMO_JOBS = ROOT / "demo" / "library" / "jobs"
sys.path.insert(0, str(ROOT / "tools"))

import app as app_mod  # noqa: E402
EXPECTED_BOOKS = {
    "analects",
    "tao-te-ching",
    "aesop-1840",
    "mdn-how-web-works",
}


class DemoDataTests(unittest.TestCase):
    def test_example_manifest_contains_only_reusable_demos(self):
        manifest = json.loads((DATA / "manifest.example.json").read_text(encoding="utf-8"))
        self.assertEqual(EXPECTED_BOOKS, {book["id"] for book in manifest["books"]})

    def test_every_demo_entry_has_valid_parallel_beads(self):
        manifest = json.loads((DATA / "manifest.example.json").read_text(encoding="utf-8"))
        for book in manifest["books"]:
            self.assertIn(book["left"]["lang"], {"en", "zh"})
            self.assertIn(book["right"]["lang"], {"en", "zh"})
            self.assertNotEqual(book["left"]["lang"], book["right"]["lang"])
            for entry in book["chapters"]:
                with self.subTest(book=book["id"], entry=entry["id"]):
                    path = DATA / entry["file"]
                    self.assertTrue(path.is_file(), path)
                    document = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(book["id"], document["meta"]["book"])
                    self.assertEqual(entry["id"], document["meta"]["chapter"])
                    self.assertEqual("bertalign-labse", document["meta"]["aligner"])
                    self.assertEqual("tools/pipeline/run.py",
                                     document["meta"]["generated_by"])
                    self.assertIn("rights", document["meta"])
                    self.assertTrue(document["beads"])
                    ids = [bead["id"] for bead in document["beads"]]
                    self.assertEqual(len(ids), len(set(ids)))
                    for bead in document["beads"]:
                        self.assertIn(bead["conf"], {"gold", "loose"})
                        self.assertTrue(bead["en"].strip() or bead["zh"].strip())
                        self.assertIsInstance(bead["score"], (int, float))
                        self.assertIn("locators", bead)
                        self.assertNotIn("\ufffd", bead["en"] + bead["zh"])

    def test_mdn_demo_keeps_attribution_and_share_alike_notice(self):
        manifest = json.loads((DATA / "manifest.example.json").read_text(encoding="utf-8"))
        book = next(item for item in manifest["books"]
                    if item["id"] == "mdn-how-web-works")
        document = json.loads((DATA / book["chapters"][0]["file"]).read_text(encoding="utf-8"))
        rights = document["meta"]["rights"]
        self.assertIn("MDN contributors", rights)
        self.assertIn("CC BY-SA 2.5 or later", rights)
        self.assertEqual(
            "530c1f54e63834411aa38789b1ac82e3831c4dfa",
            document["meta"]["source_commit"],
        )

    def test_packaged_demos_use_full_epub_publication_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir()
            shutil.copy2(DATA / "manifest.example.json", data_dir / "manifest.json")
            for book_id in EXPECTED_BOOKS:
                shutil.copytree(DATA / book_id, data_dir / book_id)
            library = app_mod.LocalLibrary(
                Path(tmp) / "local-jobs", data_dir, read_only=True,
                demo_job_root=DEMO_JOBS)

            for book_id in EXPECTED_BOOKS:
                with self.subTest(book=book_id):
                    publication = library.publication(book_id)
                    self.assertTrue(publication["entries"])
                    entry_id = publication["entries"][0]["id"]
                    payload = library.publication_entry(book_id, entry_id)
                    for side in ("en", "zh"):
                        self.assertTrue(payload["sides"][side]["documents"])
                        href = payload["sides"][side]["documents"][0]
                        oeb_path = Path(library.oeb_path(book_id, side, href))
                        self.assertTrue(oeb_path.is_file())
                        self.assertIn("<p", oeb_path.read_text(encoding="utf-8"))

    def test_packaged_demo_json_has_no_local_absolute_paths(self):
        for path in DEMO_JOBS.rglob("*.json"):
            with self.subTest(path=path):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("C:\\Users\\", text)
                self.assertNotIn("/Users/", text)


if __name__ == "__main__":
    unittest.main()
