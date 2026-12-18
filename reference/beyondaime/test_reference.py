import os
import tempfile
import unittest
from pathlib import Path

from run import correct


class ReferenceTests(unittest.TestCase):
    def test_integer_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "answer.txt"
            self.assertFalse(correct(path, 7))
            for raw in (b"7", b"  007\n", b"0" * 4095 + b"7"):
                path.write_bytes(raw)
                self.assertTrue(correct(path, 7))
            for raw in (b"", b"6", b"7 7", b"7.0", b"+7", b"7\xff", b"0" * 4096 + b"7"):
                path.write_bytes(raw)
                self.assertFalse(correct(path, 7))
            path.unlink()
            os.mkfifo(path)
            self.assertFalse(correct(path, 7))
            path.unlink()
            target = path.with_name("target")
            target.write_text("7")
            path.symlink_to(target)
            self.assertFalse(correct(path, 7))
