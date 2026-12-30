"""Incremental indexing with Gemini File Search. No local state is required."""

import hashlib
import io
import os
import re
import time
from collections import defaultdict

from google import genai
from google.genai import types

OWNER = "q7-ember-v1"
MAX_BYTES = 6200
MAX_WORDS = 480


def chunks(article):
    """Prefer intact paragraphs and code blocks. Keep provenance in each part."""
    byte_limit = MAX_BYTES - len(article.header.encode()) - 1
    word_limit = MAX_WORDS - len(article.header.split())
    if byte_limit < 256 or word_limit < 20:
        raise ValueError("Header too long")

    def fits(text):
        return len(text.encode()) <= byte_limit and len(text.split()) <= word_limit

    current, block, fence = "", "", ""
    for line in (article.body + "\n\n").splitlines(keepends=True):
        block += line
        if fence:
            if line.strip() == fence:
                fence = ""
        elif match := re.match(r"^(`{3,})", line):
            fence = match[1]
        if line.strip() or fence:
            continue
        if current.strip() and not fits(current + block):
            yield article.header + current.rstrip() + "\n"
            current = ""
        # Hard split oversized blocks only. The full Markdown file remains intact.
        while not fits(block):
            prefix = block.encode()[:byte_limit].decode(errors="ignore")
            words = list(re.finditer(r"\S+", prefix))
            if len(words) > word_limit:
                cut = words[word_limit].start()
            else:
                end = max(prefix.rfind("\n"), prefix.rfind(" "))
                cut = end + 1 if end > len(prefix) // 2 else len(prefix)
            if block[:cut].strip():
                yield article.header + block[:cut].rstrip() + "\n"
            block = block[cut:]
        current += block
        block = ""
    if block:
        raise ValueError(f"Unclosed fence in {article.id}")
    if current.strip():
        yield article.header + current.rstrip() + "\n"


def key():
    value = os.getenv("API_KEY") or os.getenv("GEMINI_API_KEY")
    if not value or not value.strip():
        raise RuntimeError("Set API_KEY in .env or use --scrape-only")
    return value.strip()


def connect(create=True):
    client = genai.Client(
        api_key=key(), vertexai=False, http_options={"api_version": "v1beta", "timeout": 90000}
    )
    stores = client.file_search_stores
    name = os.getenv("FILE_SEARCH_STORE_NAME", "").strip()
    if name:
        if not re.fullmatch(r"fileSearchStores/[a-z0-9-]+", name):
            raise ValueError("Use the full resource name fileSearchStores/...")
        stores.get(name=name)
    else:
        label = os.getenv("STORE_LABEL") or "q7-ember-en"
        matches = [s.name for s in stores.list() if s.display_name == label]
        if len(matches) > 1 or (not matches and not create):
            raise RuntimeError("Set FILE_SEARCH_STORE_NAME to an existing store")
        name = (
            matches[0]
            if matches
            else stores.create(
                config={"display_name": label, "embedding_model": "models/gemini-embedding-2"}
            ).name
        )
    print("Store:", name, flush=True)
    return client, name


def metadata(doc):
    return {m.key: m.string_value for m in doc.custom_metadata or []}


def manifest(client, store):
    result = defaultdict(list)
    for doc in client.file_search_stores.documents.list(parent=store):
        attrs = metadata(doc)
        if attrs.get("owner") == OWNER:
            result[attrs["article"]].append(doc)
    return result


def upload(client, store, attrs, content):
    filename = f"{attrs['article']}-{int(attrs['part']):03d}.md"
    config = types.UploadToFileSearchStoreConfig(
        mime_type="text/markdown",
        display_name=filename,
        custom_metadata=[{"key": k, "string_value": v} for k, v in attrs.items()],
        chunking_config={
            "white_space_config": {"max_tokens_per_chunk": 512, "max_overlap_tokens": 0}
        },
    )
    op = client.file_search_stores.upload_to_file_search_store(
        file_search_store_name=store, file=io.BytesIO(content.encode()), config=config
    )
    deadline = time.monotonic() + 240
    while not op.done:
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Upload timed out for {filename}. Rerun after the operation finishes."
            )
        time.sleep(3)
        op = client.operations.get(op)
    if op.error or not op.response or not op.response.document_name:
        raise RuntimeError(f"Indexing failed for {filename}: {op.error}")
    name = op.response.document_name
    if "/" not in name:
        name = f"{store}/documents/{name}"
    docs = client.file_search_stores.documents
    doc = docs.get(name=name)
    while doc.state == "STATE_PENDING" and time.monotonic() < deadline:
        time.sleep(3)
        doc = docs.get(name=name)
    if doc.state != "STATE_ACTIVE" or metadata(doc) != attrs:
        raise RuntimeError(f"Cannot verify document {filename}, state={doc.state}")
    return name


def sync_article(client, store, article_id, parts, old):
    if any(d.state == "STATE_PENDING" for d in old):
        raise RuntimeError(f"Article {article_id} still pending. Wait before retrying.")
    keep = set()
    uploaded = 0
    for i, content in enumerate(parts, 1):
        attrs = {
            "owner": OWNER,
            "article": article_id,
            "part": str(i),
            "sha256": hashlib.sha256(content.encode()).hexdigest(),
        }
        match = next((d for d in old if d.state == "STATE_ACTIVE" and metadata(d) == attrs), None)
        if match:
            keep.add(match.name)
        else:
            upload(client, store, attrs, content)
            uploaded += 1
    # Never detach the old version until every replacement is active.
    stale = [d for d in old if d.name not in keep]
    for doc in stale:
        client.file_search_stores.documents.delete(name=doc.name, config={"force": True})
    if not uploaded and not stale:
        return "skipped", 0
    return ("updated" if old else "added"), uploaded


def sync(client, store, prepared, old):
    counts = {"added": 0, "updated": 0, "skipped": 0, "files_embedded": 0, "chunks_embedded": 0}
    # Serialize writes. On quota errors stop immediately and resume on the next run.
    for article_id, parts in prepared.items():
        status, count = sync_article(client, store, article_id, parts, old.get(article_id, []))
        counts[status] += 1
        counts["files_embedded"] += count
        counts["chunks_embedded"] += count
        print(f"{article_id} {status} active_new_parts={count}", flush=True)
    return counts
