import json
import unittest
from unittest.mock import patch

import httpx2
from google import genai
from google.genai import types

import assistant
import indexer
import scrape


class CleaningTests(unittest.TestCase):
    def test_markdown_preserves_structure_and_excludes_noise(self):
        doc = scrape.clean(
            {
                "id": 42,
                "title": "Video",
                "html_url": "https://example.org/42",
                "body": '<nav>menu</nav><h2>Play</h2><a href="../guide">Read</a>'
                '<pre><code class="language-py">a = 2\n  b = 3</code></pre>'
                '<script>track()</script><div class="ad">advert</div>',
            }
        )
        self.assertIn("Article URL: https://example.org/42", doc.header)
        for item in ("## Play", "[Read](../guide)", "```py\na = 2\n  b = 3\n```"):
            self.assertIn(item, doc.body)
        for item in ("menu", "track()", "advert"):
            self.assertNotIn(item, doc.body)

    def test_chunks_have_sources_and_preserve_unicode(self):
        doc = scrape.Article("1", "Title", "https://example.org/1", "ế" * 4100)
        parts = list(indexer.chunks(doc))
        self.assertGreater(len(parts), 1)
        self.assertTrue(
            all(p.startswith(doc.header) and len(p.encode()) <= indexer.MAX_BYTES for p in parts)
        )
        self.assertEqual("".join(p.removeprefix(doc.header).strip() for p in parts), doc.body)

    def test_select_tracks_old_and_pins_youtube(self):
        data = {str(i): {"created_at": i} for i in range(40)}
        with self.assertRaises(RuntimeError):
            scrape.select(data, [])
        data[scrape.YOUTUBE_ID] = {"created_at": -1}
        ids = scrape.select(data, ["0", "999"])
        self.assertEqual(len(set(ids)), 32)
        self.assertEqual(ids[0], scrape.YOUTUBE_ID)
        self.assertIn("0", ids)
        self.assertNotIn("999", ids)

    def test_pagination_and_dedup(self):
        item = {"id": 10, "body": "hello"}
        with patch("scrape.httpx.Client") as factory:
            get = factory.return_value.__enter__.return_value.get
            get.return_value.json.side_effect = [
                {"articles": [item], "next_page": scrape.BASE + "?page=2"},
                {"articles": [item, {"id": 20, "body": "ok"}, {"id": 30, "body": ""}]},
            ]
            self.assertEqual(set(scrape.fetch()), {"10", "20"})
            self.assertEqual(get.call_count, 2)

    def test_word_limit(self):
        doc = scrape.Article("1", "Test", "https://example.org", "a b " * 1000)
        parts = list(indexer.chunks(doc))
        self.assertTrue(all(len(s.split()) <= indexer.MAX_WORDS for s in parts))
        self.assertEqual(
            " ".join(p.removeprefix(doc.header).strip() for p in parts), doc.body.strip()
        )


class IndexTests(unittest.TestCase):
    """Run the real Gemini client against an in-memory HTTP transport."""

    def setUp(self):
        self.store = "fileSearchStores/test"
        self.files = {}
        self.writes = 0
        self.fail = False
        self.pending = False
        self.client = genai.Client(
            api_key="offline",
            vertexai=False,
            http_options={
                "api_version": "v1beta",
                "client_args": {"transport": httpx2.MockTransport(self.handle), "trust_env": False},
            },
        )
        self.addCleanup(self.client.close)

    def handle(self, request):
        path = request.url.path

        def reply(data, headers=None):
            return httpx2.Response(200, json=data, headers=headers)

        if path.endswith(":uploadToFileSearchStore"):
            self.writes += 1
            self.config = json.loads(request.content)
            self.assertEqual(
                types.ChunkingConfig.model_validate(
                    self.config["chunkingConfig"]
                ).white_space_config.max_tokens_per_chunk,
                512,
            )
            return reply(
                {}, {"x-goog-upload-url": "https://generativelanguage.googleapis.com/offline"}
            )
        if path == "/offline":
            self.assertTrue(request.content)
            name = f"{self.store}/documents/id-{self.writes}"
            self.files[name] = {
                "name": name,
                "state": "STATE_FAILED" if self.fail else "STATE_ACTIVE",
                "customMetadata": [
                    {"key": x["key"], "stringValue": x.get("string_value", x.get("stringValue"))}
                    for x in self.config["customMetadata"]
                ],
            }
            self.op = {
                "name": self.store + "/operations/one",
                "done": True,
                "response": {"documentName": name, "parent": self.store},
            }
            if self.pending:
                return reply(
                    {"name": self.op["name"], "done": False}, {"x-goog-upload-status": "final"}
                )
            return reply(self.op, {"x-goog-upload-status": "final"})
        if path.endswith("/operations/one"):
            return reply(self.op)
        if path.endswith("/documents"):
            return reply({"documents": list(self.files.values())})
        if "/documents/" in path:
            name = path.removeprefix("/v1beta/")
            if request.method == "DELETE":
                self.assertEqual(request.url.params.get("force", "").lower(), "true")
                del self.files[name]
                return reply({})
            return reply(self.files[name])
        raise AssertionError(f"Unexpected request {path}")

    def refresh(self, parts):
        old = indexer.manifest(self.client, self.store)
        return indexer.sync(self.client, self.store, {"42": parts}, old)

    def test_delta_and_cleanup(self):
        self.assertEqual(self.refresh(["first", "second"])["added"], 1)
        self.assertEqual(self.refresh(["first", "second"])["skipped"], 1)
        self.assertEqual(self.writes, 2)
        report = self.refresh(["first", "changed"])
        self.assertEqual(report["updated"], 1)
        self.assertEqual(report["chunks_embedded"], 1)
        self.assertEqual(len(self.files), 2)
        self.assertEqual(self.refresh(["first"])["updated"], 1)
        self.assertEqual(len(self.files), 1)

    def test_failed_replacement_keeps_original_then_recovers(self):
        self.refresh(["old"])
        self.fail = True
        with self.assertRaises(RuntimeError):
            self.refresh(["new"])
        self.assertIn(self.store + "/documents/id-1", self.files)
        self.fail = False
        self.refresh(["new"])
        self.assertEqual(list(self.files), [self.store + "/documents/id-3"])

    @patch("indexer.time.sleep")
    def test_waits_for_completion(self, sleep):
        self.pending = True
        self.assertEqual(self.refresh(["first"])["files_embedded"], 1)
        sleep.assert_called_once()

    def test_unrelated_files_untouched(self):
        name = self.store + "/documents/other"
        self.files[name] = {"name": name, "state": "STATE_ACTIVE"}
        self.refresh(["first"])
        self.assertIn(name, self.files)


class AssistantTests(unittest.TestCase):
    @patch.dict("os.environ", {"API_KEY": "offline-key"})
    def test_only_file_search(self):
        body = assistant.request_body("fileSearchStores/test")
        self.assertEqual(
            body["tools"],
            [{"type": "file_search", "file_search_store_names": ["fileSearchStores/test"]}],
        )
        self.assertEqual(body["input"], "How do I add a YouTube video?")
        self.assertNotIn("offline-key", assistant.studio_instructions(body))

    def test_require_retrieval_and_url(self):
        answer = (
            "Use Apps.\nArticle URL: https://support.optisigns.com/hc/en-us/articles/360051014713"
        )
        part = {"type": "text", "text": answer, "annotations": [{"type": "file_citation"}]}
        parsed = assistant.parse({"steps": [{"type": "model_output", "content": [part]}]})
        assistant.validate(*parsed)
        with self.assertRaises(RuntimeError):
            assistant.validate(answer, False)
        with self.assertRaises(RuntimeError):
            assistant.validate("Try YouTube", True)
