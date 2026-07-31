import unittest
import tempfile
from pathlib import Path
from unittest import mock

from tools import alignment_engine


class _Stream:
    def __init__(self):
        self.options = None

    def reconfigure(self, **options):
        self.options = options


class AlignmentEngineTest(unittest.TestCase):
    def test_console_output_replaces_unencodable_book_text(self):
        stdout = _Stream()
        stderr = _Stream()
        with mock.patch.object(alignment_engine.sys, "stdout", stdout), \
                mock.patch.object(alignment_engine.sys, "stderr", stderr):
            alignment_engine.configure_console_io()

        expected = {"encoding": "utf-8", "errors": "backslashreplace"}
        self.assertEqual(stdout.options, expected)
        self.assertEqual(stderr.options, expected)

    def test_console_configuration_is_safe_without_reconfigure(self):
        with mock.patch.object(alignment_engine.sys, "stdout", object()), \
                mock.patch.object(alignment_engine.sys, "stderr", None):
            alignment_engine.configure_console_io()

    def test_labse_cache_requires_a_complete_sentence_transformers_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = (Path(tmp) / "hub" /
                        "models--sentence-transformers--LaBSE" / "snapshots" / "revision")
            snapshot.mkdir(parents=True)
            self.assertFalse(alignment_engine.model_cache_ready(tmp))
            for relative in (
                    "modules.json", "config.json", "model.safetensors", "vocab.txt",
                    "1_Pooling/config.json", "2_Dense/config.json",
                    "2_Dense/model.safetensors"):
                path = snapshot / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("test", encoding="utf-8")
            self.assertTrue(alignment_engine.model_cache_ready(tmp))

    def test_complete_cache_enables_offline_hub_mode(self):
        with mock.patch.object(alignment_engine, "model_cache_ready", return_value=True), \
                mock.patch.dict(alignment_engine.os.environ, {}, clear=True):
            self.assertTrue(alignment_engine.configure_offline_model_cache())
            self.assertEqual(alignment_engine.os.environ["HF_HUB_OFFLINE"], "1")


if __name__ == "__main__":
    unittest.main()
