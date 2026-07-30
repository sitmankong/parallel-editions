import unittest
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

        self.assertEqual(stdout.options, {"errors": "backslashreplace"})
        self.assertEqual(stderr.options, {"errors": "backslashreplace"})


if __name__ == "__main__":
    unittest.main()
