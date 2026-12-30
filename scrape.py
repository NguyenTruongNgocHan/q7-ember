"""Collect public English help articles and produce deterministic Markdown."""

import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from markdownify import MarkdownConverter

BASE = "https://support.optisigns.com/api/v2/help_center/en-us/articles.json"
YOUTUBE_ID = "360051014713"


def fetch():
    articles = {}
    url = BASE + "?per_page=100"
    visited = set()
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        while url:
            if url in visited or not url.startswith(BASE + "?"):
                raise ValueError("Invalid pagination link")
            visited.add(url)
            for attempt in range(4):
                try:
                    response = client.get(url)
                    response.raise_for_status()
                    break
                except httpx.HTTPStatusError as exc:
                    if (
                        exc.response.status_code != 429 and exc.response.status_code < 500
                    ) or attempt == 3:
                        raise
                    retry = exc.response.headers.get("Retry-After", "")
                    time.sleep(int(retry) if retry.isdigit() else 2**attempt)
                except httpx.TransportError:
                    if attempt == 3:
                        raise
                    time.sleep(2**attempt)
            data = response.json()
            for item in data["articles"]:
                if not item.get("draft") and (item.get("body") or "").strip():
                    articles[str(item["id"])] = item
            url = data.get("next_page")
    return articles


def select(articles, tracked):
    # Keep tracking previous articles as newer ones enter the initial window.
    if YOUTUBE_ID not in articles or len(articles) < 30:
        raise RuntimeError("Expected the YouTube guide and at least 30 distinct articles")
    recent = sorted(articles, key=lambda i: (articles[i]["created_at"], i), reverse=True)
    return list(dict.fromkeys([YOUTUBE_ID, *recent[:30], *sorted(set(tracked) & articles.keys())]))


class Converter(MarkdownConverter):
    def convert_pre(self, el, text, parent_tags):
        code = el.get_text().strip("\n")
        tag = el.find("code") or el
        lang = next((s[9:] for s in tag.get("class", []) if s.startswith("language-")), "")
        fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", code)), default=0))
        return f"\n\n{fence}{lang}\n{code}\n{fence}\n\n"

    def convert_a(self, el, text, parent_tags):
        if el.get("name") and not text.strip():
            return '<a id="' + el["name"].replace('"', "&quot;") + '"></a>'
        return super().convert_a(el, text, parent_tags)


@dataclass(frozen=True)
class Article:
    id: str
    title: str
    url: str
    body: str

    @property
    def header(self):
        return f"# {self.title}\n\nArticle URL: {self.url}\n\n"

    def save(self, folder: Path):
        slug = re.sub(r"[^a-z0-9]+", "-", self.title.lower()).strip("-")[:70]
        path = folder / f"{self.id}-{slug}.md"
        path.write_text(self.header + self.body + "\n", encoding="utf-8", newline="\n")
        return path


def clean(item):
    soup = BeautifulSoup(item["body"], "html.parser")
    for tag in soup.select(
        "nav, script, style, noscript, footer, form, .ad, .ads, .advertisement, [role=navigation]"
    ):
        tag.decompose()
    for tag in soup.select("iframe[src]"):
        link = soup.new_tag("a", href=tag["src"])
        link.string = tag.get("title") or "Embedded video"
        tag.replace_with(link)
    for tag in soup.select("pre br"):
        tag.replace_with("\n")
    converter = Converter(heading_style="ATX", bullets="-", keep_inline_images_in=["a", "p", "li"])
    body = converter.convert_soup(soup).strip()
    if not body:
        raise ValueError(f"Empty Markdown for article {item['id']}")
    return Article(str(item["id"]), item["title"].strip(), item["html_url"], body)
