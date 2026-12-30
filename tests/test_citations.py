import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import assistant

URL = "https://support.optisigns.com/hc/en-us/articles/360051014713"
LINK = f"[Guide]({URL}-How-to-Use-YouTube-with-OptiSigns)."


class CitationTests(unittest.TestCase):
    def test_inline_source_preserved_once(self):
        raw = f"Read {LINK} More: {LINK}"
        shown = assistant.format_citations(raw)
        self.assertTrue(shown.startswith(raw))
        self.assertEqual(shown.count("Article URL:"), 1)
        self.assertEqual(assistant.format_citations(shown), shown)
        assistant.validate(shown, True)

    def test_invalid_sources(self):
        for raw in (
            "No links",
            URL + "9",
            URL.replace(".com/", ".com.example/"),
            URL + "/other",
            URL + "abc",
        ):
            with self.subTest(raw=raw), self.assertRaises(RuntimeError):
                assistant.validate(assistant.format_citations(raw), True)

    def test_limits_and_retrieval(self):
        with self.assertRaises(RuntimeError):
            assistant.validate(assistant.format_citations(LINK), False)
        with self.assertRaises(RuntimeError):
            assistant.format_citations(" ".join(URL + str(i) for i in range(4)))
        with self.assertRaises(RuntimeError):
            assistant.validate(assistant.format_citations("* Item\n" * 6 + LINK), True)

    def test_offline_replay_preserves_raw(self):
        with (
            TemporaryDirectory() as root,
            patch("builtins.print"),
            patch("assistant.httpx.post") as post,
        ):
            output = Path(root)
            raw = f"{assistant.QUESTION}\n\n{LINK}\n\nFile Search evidence: True\n"
            path = output / "answer.txt"
            path.write_text(raw, encoding="utf-8")
            with patch("assistant.Path", return_value=output):
                assistant.replay()
            self.assertEqual(path.read_text(encoding="utf-8"), raw)
            self.assertIn(
                "Article URL:", (output / "answer-formatted.txt").read_text(encoding="utf-8")
            )
            post.assert_not_called()
