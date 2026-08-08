import tempfile
import unittest
from pathlib import Path

from app import classify_dropped_input


class DroppedInputTests(unittest.TestCase):
    def test_json_file_selects_single_file_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            json_path = Path(directory) / "draft content.json"
            json_path.write_text("{}", encoding="utf-8")
            self.assertEqual("file", classify_dropped_input(json_path))

    def test_directory_selects_batch_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual("folder", classify_dropped_input(Path(directory)))

    def test_non_json_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            text_path = Path(directory) / "subtitle.txt"
            text_path.write_text("text", encoding="utf-8")
            with self.assertRaises(ValueError):
                classify_dropped_input(text_path)


if __name__ == "__main__":
    unittest.main()
