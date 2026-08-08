import json
import tempfile
import unittest
from pathlib import Path

from converter import (
    ConversionOptions,
    InvalidOutputNameError,
    build_output_name,
    convert_file,
    derive_default_name,
    extract_subtitles,
    format_timestamp,
    load_json,
    prepare_conversion,
    validate_output_name,
    write_prepared_conversion,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_JSON = PROJECT_ROOT / "sample" / "draft_content.json"


class SampleProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample_data = load_json(SAMPLE_JSON)

    def test_extracts_all_sample_cues(self):
        cues = extract_subtitles(self.sample_data)

        self.assertEqual(59, len(cues))
        self.assertEqual("ではかん", cues[0].text)
        self.assertEqual((0, 666_666), (cues[0].start_us, cues[0].end_us))
        self.assertEqual(5_800_000, cues[5].start_us)
        self.assertEqual("00:00:05,800", format_timestamp(cues[5].start_us))
        self.assertEqual("放送でって言ってた今", cues[-1].text)

    def test_default_name_comes_from_main_video(self):
        self.assertEqual(
            "220-1", derive_default_name(self.sample_data, SAMPLE_JSON)
        )

    def test_prepare_uses_requested_formats_and_name(self):
        with tempfile.TemporaryDirectory() as directory:
            options = ConversionOptions(
                formats=("srt", "txt"),
                output_directory=Path(directory),
                custom_name="日文字幕.srt",
            )
            prepared = prepare_conversion(SAMPLE_JSON, options)

            self.assertEqual(
                ("日文字幕.srt", "日文字幕.txt"),
                tuple(path.name for path in prepared.output_paths),
            )


class NamingTests(unittest.TestCase):
    def test_blank_name_uses_default(self):
        self.assertEqual("220-1", build_output_name("220-1", "  ", False))

    def test_single_name_removes_known_suffix(self):
        self.assertEqual(
            "我的字幕", build_output_name("220-1", " 我的字幕.TXT ", False)
        )

    def test_batch_name_becomes_prefix(self):
        self.assertEqual(
            "日文字幕_220-1", build_output_name("220-1", "日文字幕", True)
        )

    def test_rejects_windows_invalid_names(self):
        invalid_names = (".", "..", "bad:name", "CON", "LPT9.txt", "name.")
        for name in invalid_names:
            with self.subTest(name=name):
                with self.assertRaises(InvalidOutputNameError):
                    validate_output_name(name)

    def test_accepts_unicode_and_spaces(self):
        self.assertEqual("日本 語 字幕", validate_output_name(" 日本 語 字幕 "))


class ConversionTests(unittest.TestCase):
    def test_writes_srt_and_txt_with_identical_crlf_content(self):
        with tempfile.TemporaryDirectory() as directory:
            options = ConversionOptions(
                formats=("srt", "txt"),
                output_directory=Path(directory),
                custom_name="output",
            )
            result = convert_file(SAMPLE_JSON, options)

            self.assertEqual("success", result.status)
            self.assertEqual(2, len(result.outputs))
            srt_bytes = (Path(directory) / "output.srt").read_bytes()
            txt_bytes = (Path(directory) / "output.txt").read_bytes()
            self.assertEqual(srt_bytes, txt_bytes)
            self.assertIn(b"00:00:05,800 --> 00:00:06,533", srt_bytes)
            self.assertIn(b"\r\n\r\n2\r\n", srt_bytes)
            self.assertFalse(srt_bytes.startswith(b"\xef\xbb\xbf"))

    def test_existing_output_is_skipped_without_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory)
            existing = destination / "output.srt"
            existing.write_text("keep", encoding="utf-8")
            options = ConversionOptions(
                output_directory=destination,
                custom_name="output",
                overwrite=False,
            )

            result = convert_file(SAMPLE_JSON, options)

            self.assertEqual("skipped", result.status)
            self.assertEqual("keep", existing.read_text(encoding="utf-8"))

    def test_overwrite_replaces_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory)
            existing = destination / "output.srt"
            existing.write_text("old", encoding="utf-8")
            prepared = prepare_conversion(
                SAMPLE_JSON,
                ConversionOptions(
                    output_directory=destination, custom_name="output"
                ),
            )

            result = write_prepared_conversion(prepared, overwrite=True)

            self.assertEqual("success", result.status)
            self.assertNotEqual(b"old", existing.read_bytes())

    def test_invalid_json_returns_failed_result(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "broken.json"
            source.write_text("{broken", encoding="utf-8")
            result = convert_file(source, ConversionOptions())
            self.assertEqual("failed", result.status)
            self.assertIn("JSON 格式錯誤", result.message)

    def test_unrelated_json_is_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "other.json"
            source.write_text(json.dumps({"hello": "world"}), encoding="utf-8")
            result = convert_file(source, ConversionOptions())
            self.assertEqual("skipped", result.status)

    def test_content_fallback_and_stable_equal_time_order(self):
        data = {
            "tracks": [
                {
                    "type": "text",
                    "segments": [
                        {
                            "material_id": "second",
                            "target_timerange": {"start": 1000, "duration": 2000},
                        },
                        {
                            "material_id": "first",
                            "target_timerange": {"start": 1000, "duration": 1000},
                        },
                    ],
                }
            ],
            "materials": {
                "texts": [
                    {
                        "id": "first",
                        "type": "subtitle",
                        "base_content": json.dumps({"text": "B"}),
                    },
                    {
                        "id": "second",
                        "type": "subtitle",
                        "content": json.dumps({"text": "A"}),
                    },
                ]
            },
        }

        cues = extract_subtitles(data)

        self.assertEqual(["A", "B"], [cue.text for cue in cues])
        self.assertEqual([1, 2], [cue.index for cue in cues])


if __name__ == "__main__":
    unittest.main()
