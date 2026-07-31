import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
DEMO_JOBS = ROOT / "demo" / "library" / "jobs"
sys.path.insert(0, str(ROOT / "tools"))

import app as app_mod  # noqa: E402
import demo_showcase  # noqa: E402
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

    def test_showcase_reset_creates_one_example_for_each_live_demo_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = demo_showcase.reset_showcase(Path(tmp) / "showcase")

            states = {
                path.parent.name: json.loads(path.read_text(encoding="utf-8"))
                for path in (root / "jobs").glob("*/job.json")
            }
            self.assertEqual(
                {
                    "tao-te-ching": "awaiting_structure_review",
                    "mdn-how-web-works": "structure_confirmed",
                    "aesop-1840": "ready",
                },
                {book_id: state["status"] for book_id, state in states.items()},
            )
            self.assertNotIn("analects", states)

            samples = root / "import-samples"
            self.assertTrue(zipfile.is_zipfile(samples / "analects-original-en.epub"))
            self.assertTrue(zipfile.is_zipfile(samples / "analects-translation-zh.epub"))

            manifest = json.loads(
                (root / "data" / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(["aesop-1840"], [book["id"] for book in manifest["books"]])

            tao_profile = json.loads(
                (root / "jobs" / "tao-te-ching" / "pipeline" / "tao-te-ching"
                 / "structure-profile.json").read_text(encoding="utf-8")
            )
            self.assertEqual("draft", tao_profile["review"]["status"])
            self.assertEqual([], tao_profile["review"]["anchors"])
            self.assertFalse(
                (root / "jobs" / "tao-te-ching" / "pipeline" / "tao-te-ching"
                 / "report.json").exists()
            )
            self.assertFalse(
                (root / "jobs" / "mdn-how-web-works" / "pipeline"
                 / "mdn-how-web-works" / "report.json").exists()
            )

            for state in states.values():
                self.assertTrue(Path(state["paths"]["source"]).is_file())
                self.assertTrue(Path(state["paths"]["translation"]).is_file())

            library = app_mod.LocalLibrary(
                root / "jobs", root / "data", read_only=True, demo_job_root=None
            )
            try:
                self.assertEqual(
                    set(states), {book["id"] for book in library.list_books()}
                )
                self.assertEqual(
                    "draft",
                    library.detail("tao-te-ching")["profile"]["review"]["status"],
                )
                self.assertTrue(library.publication("aesop-1840")["entries"])
            finally:
                library.shutdown()

    def test_showcase_reset_does_not_replace_an_unmarked_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "not-a-showcase"
            root.mkdir()
            (root / "keep.txt").write_text("keep", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not a demo showcase"):
                demo_showcase.reset_showcase(root)
            self.assertEqual("keep", (root / "keep.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
