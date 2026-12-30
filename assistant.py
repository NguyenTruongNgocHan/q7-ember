"""Use the exact same Interactions request locally and in an AI Studio preview."""

import json
import os
import re
from pathlib import Path

import httpx

import indexer
from scrape import YOUTUBE_ID

QUESTION = "How do I add a YouTube video?"
URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
REVISION = "2026-05-20"
ARTICLE = re.compile(
    r"""(?<![\w/=:])https://support\.optisigns\.com/hc/en-us/articles/"""
    r"""(?P<id>[0-9]+)(?:-[\w-]+)?(?:[?#][^\s<>"')\]]+)?"""
    r"""(?=$|[\s<>"')\]*,;!]|\.(?=\s|$))"""
)


def request_body(store):
    return {
        "model": os.getenv("MODEL") or "gemini-3.5-flash-lite",
        "system_instruction": Path("prompt.txt").read_text(encoding="utf-8").strip(),
        "input": QUESTION,
        "store": False,
        "tools": [{"type": "file_search", "file_search_store_names": [store]}],
    }


def studio_instructions(body):
    # Contains a store resource name but never an API key.
    return f"""Build a minimal support chat preview inside Google AI Studio. Do not deploy.
Use a Node server route with fetch. Read process.env.GEMINI_API_KEY on the server only.
Never log or return the key. Do not change the system instruction, model, or store.
Show a question input initialized to the sample question and a Send button. Only call on click.
POST {URL} with headers Content-Type: application/json, Api-Revision: {REVISION}
and x-goog-api-key from the server secret. Use this request JSON, replacing input with the user's message:
{json.dumps(body, ensure_ascii=False, indent=2)}
Display the user's message and unmodified text from steps of type model_output,
joining their content entries of type text. Preserve line breaks and complete citation URLs.
Render safe text, never raw HTML. Show a retrieval indicator based only on real file_search_result
steps or file_citation annotations. If absent, say retrieval unverified.
Display API errors. No mocks, no hard-coded answer, no other tools or data sources.
"""


def parse(data):
    steps = data.get("steps", [])
    blocks = [
        part
        for step in steps
        if step.get("type") == "model_output"
        for part in step.get("content", [])
        if part.get("type") == "text"
    ]
    answer = "\n".join(p.get("text", "") for p in blocks)
    evidence = any(s.get("type") == "file_search_result" for s in steps) or any(
        a.get("type") == "file_citation" for p in blocks for a in (p.get("annotations") or [])
    )
    return answer, evidence


def format_citations(answer):
    """Expose the model's existing inline sources as labeled lines. Never infer a URL."""
    sources = list(dict.fromkeys(match[0] for match in ARTICLE.finditer(answer)))
    if len(sources) > 3:
        raise RuntimeError("Review the three-source limit.")
    labeled = {
        match[0]
        for line in answer.splitlines()
        if "Article URL:" in line
        for match in ARTICLE.finditer(line.partition("Article URL:")[2])
    }
    extra = [f"Article URL: {url}" for url in sources if url not in labeled]
    return answer.rstrip() + "\n\n" + "\n".join(extra) if extra else answer


def validate(answer, evidence):
    if not evidence:
        raise RuntimeError("No File Search result or file citation returned. Check the store.")
    cited = [line for line in answer.splitlines() if "Article URL:" in line]
    ids = [
        match["id"]
        for line in cited
        for match in ARTICLE.finditer(line.partition("Article URL:")[2])
    ]
    if not (1 <= len(cited) <= 3 and 1 <= len(ids) <= 3 and YOUTUBE_ID in ids):
        raise RuntimeError(
            "Check the citation against the official YouTube article before submission."
        )
    if len(re.findall(r"^\s*(?:[-*•]|\d+\.)\s+", answer, re.MULTILINE)) > 5:
        raise RuntimeError("Review the five-bullet limit.")


def display(output, answer, evidence):
    formatted = output / "answer-formatted.txt"
    formatted.unlink(missing_ok=True)
    shown = format_citations(answer)
    validate(shown, evidence)
    text = f"{QUESTION}\n\n{shown}\n\nFile Search evidence: {evidence}\n"
    if shown != answer:
        print("Citation labels added locally from URLs in the original answer.")
    print(text)
    formatted.write_text(text, encoding="utf-8")


def replay():
    """Recheck the saved CLI response without making an API call."""
    output = Path("out")
    raw = (output / "answer.txt").read_text(encoding="utf-8")
    answer, marker, flag = raw.rpartition("\n\nFile Search evidence: ")
    prefix = QUESTION + "\n\n"
    if not marker or not answer.startswith(prefix) or flag.strip() not in {"True", "False"}:
        raise RuntimeError("Unexpected saved response format.")
    print("Offline replay of out/answer.txt (saved retrieval flag only).")
    display(output, answer[len(prefix) :], flag.strip() == "True")


def ask():
    client, store = indexer.connect(create=False)
    client.close()
    output = Path("out")
    output.mkdir(exist_ok=True)
    body = request_body(store)
    (output / "studio-build.txt").write_text(studio_instructions(body), encoding="utf-8")
    (output / "answer.txt").unlink(missing_ok=True)
    (output / "answer-formatted.txt").unlink(missing_ok=True)
    response = httpx.post(
        URL,
        headers={"x-goog-api-key": indexer.key(), "Api-Revision": REVISION},
        json=body,
        timeout=120,
    )
    if response.is_error:
        raise RuntimeError(
            f"Gemini HTTP {response.status_code}. Check project access, model and quota."
        )
    answer, evidence = parse(response.json())
    text = f"{QUESTION}\n\n{answer}\n\nFile Search evidence: {evidence}\n"
    (output / "answer.txt").write_text(text, encoding="utf-8")
    display(output, answer, evidence)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--replay", action="store_true", required=True, help="Check saved response offline"
    )
    parser.parse_args()
    replay()
