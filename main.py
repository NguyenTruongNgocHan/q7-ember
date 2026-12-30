"""Run one refresh and exit. The scheduler is external."""

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

import assistant
import indexer
import scrape


def status():
    """Inspect existing File Search documents without writing or asking the model."""
    client, store = indexer.connect(create=False)
    try:
        managed = indexer.manifest(client, store)
    finally:
        client.close()
    active = {key: sum(d.state == "STATE_ACTIVE" for d in group) for key, group in managed.items()}
    report = {
        "managed_articles": len(managed),
        "articles_with_active_parts": sum(n > 0 for n in active.values()),
        "active_parts": sum(active.values()),
        "pending_parts": sum(d.state == "STATE_PENDING" for g in managed.values() for d in g),
        "failed_parts": sum(d.state == "STATE_FAILED" for g in managed.values() for d in g),
        "youtube_active_parts": active.get(scrape.YOUTUBE_ID, 0),
    }
    print(json.dumps(report, indent=2))
    return report


def save_summary(root, report):
    summary = json.dumps(report, indent=2) + "\n"
    (root / "last-run.json").write_text(summary, encoding="utf-8")
    if report["mode"] == "sync":
        (root / "last-sync.json").write_text(summary, encoding="utf-8")
        first = root / "first-sync.json"
        if report["files_embedded"] and not first.exists():
            first.write_text(summary, encoding="utf-8")
    print(summary, end="")


def refresh(scrape_only=False, smoke=False):
    root = Path("out")
    folder = root / "articles"
    folder.mkdir(parents=True, exist_ok=True)
    (root / "last-run.json").unlink(missing_ok=True)
    if not scrape_only:
        indexer.key()
    articles = scrape.fetch()
    old = {}
    if not scrape_only:
        client, store_id = indexer.connect()
        old = indexer.manifest(client, store_id)
    selected = [scrape.YOUTUBE_ID] if smoke else scrape.select(articles, old)
    prepared, paths = {}, set()
    for key in selected:
        doc = scrape.clean(articles[key])
        paths.add(doc.save(folder))
        prepared[key] = list(indexer.chunks(doc))
        if not prepared[key]:
            raise RuntimeError(f"No chunks for {key}")
    for previous in folder.glob("[0-9]*-*.md"):
        if not smoke and previous not in paths:
            previous.unlink()
    report = {
        "mode": "scrape-only" if scrape_only else ("smoke" if smoke else "sync"),
        "available": len(articles),
        "articles": len(prepared),
        "prepared_chunks": sum(map(len, prepared.values())),
        "youtube_url": articles[scrape.YOUTUBE_ID]["html_url"],
    }
    if not scrape_only:
        try:
            report.update(indexer.sync(client, store_id, prepared, old))
        finally:
            client.close()
        report["missing_from_source"] = len(set(old) - articles.keys())
    report["finished_utc"] = datetime.now(UTC).isoformat()
    report["commit"] = os.getenv("GITHUB_SHA", "local")
    save_summary(root, report)


if __name__ == "__main__":
    load_dotenv(".env")
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--scrape-only", action="store_true", help="Export Markdown without Gemini")
    group.add_argument(
        "--smoke",
        action="store_true",
        help="Index only the YouTube guide and ask the sample question",
    )
    group.add_argument(
        "--ask", action="store_true", help="Ask the sample question without indexing"
    )
    group.add_argument(
        "--status", action="store_true", help="Read document counts in the existing Gemini store"
    )
    args = parser.parse_args()
    if args.status:
        status()
    elif args.ask:
        assistant.ask()
    else:
        refresh(args.scrape_only, args.smoke)
        if args.smoke:
            assistant.ask()
