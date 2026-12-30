import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import main
from scrape import YOUTUBE_ID


class EvidenceTests(unittest.TestCase):
    def test_preserve_first_actual_upload(self):
        with TemporaryDirectory() as path, patch("builtins.print"):
            folder = Path(path)
            first = folder / "first-sync.json"
            main.save_summary(folder, {"mode": "smoke", "files_embedded": 3})
            main.save_summary(folder, {"mode": "sync", "files_embedded": 0})
            self.assertFalse(first.exists())
            for n in [20, 1, 0]:
                main.save_summary(folder, {"mode": "sync", "files_embedded": n})
            main.save_summary(folder, {"mode": "scrape-only"})
            self.assertEqual(json.loads(first.read_text())["files_embedded"], 20)
            self.assertEqual(
                json.loads((folder / "last-sync.json").read_text())["files_embedded"], 0
            )
            self.assertEqual(
                json.loads((folder / "last-run.json").read_text())["mode"], "scrape-only"
            )

    def test_read_existing_store_only(self):
        client = Mock()
        docs = {
            YOUTUBE_ID: [SimpleNamespace(state="STATE_ACTIVE")],
            "other": [
                SimpleNamespace(state="STATE_PENDING"),
                SimpleNamespace(state="STATE_FAILED"),
            ],
        }
        with (
            patch(
                "main.indexer.connect", return_value=(client, "fileSearchStores/test")
            ) as connect,
            patch("main.indexer.manifest", return_value=docs),
            patch("builtins.print"),
        ):
            report = main.status()
        connect.assert_called_once_with(create=False)
        client.close.assert_called_once()
        self.assertEqual(
            report,
            {
                "managed_articles": 2,
                "articles_with_active_parts": 1,
                "active_parts": 1,
                "pending_parts": 1,
                "failed_parts": 1,
                "youtube_active_parts": 1,
            },
        )
