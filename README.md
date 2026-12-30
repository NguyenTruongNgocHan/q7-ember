# Q7 Ember

This Python job converts OptiSigns help articles to Markdown and uploads changes to Gemini File Search. The assistant uses the [support prompt](prompt.txt) and the indexed articles to answer questions.

## Run locally

Copy [`.env.sample`](.env.sample) to `.env` and set `API_KEY` to your Gemini key. Leave `FILE_SEARCH_STORE_NAME` blank for the first sync, then save the printed `fileSearchStores/...` name there.

From the project root, use a Python 3.12 virtual environment.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python main.py
python main.py --ask
```

`python main.py --scrape-only` exports Markdown to `out/articles/` without an API key.

**Docker** · `docker build -t q7-ember .` then `docker run --rm --env-file .env q7-ember`.

## Daily refresh

The job tracks the 30 newest English articles, the YouTube guide and previously indexed articles. It splits at paragraph boundaries where possible and repeats the title and URL in each part. Each part is limited to 480 words and 6,200 UTF-8 bytes. File Search uses a 512-token limit with zero overlap.

SHA-256 hashes identify changed parts. Replacements must be active before old parts are removed. Each newly active Markdown part counts as one uploaded file and one application chunk.

Set `API_KEY` and `FILE_SEARCH_STORE_NAME` as repository secrets. [The workflow](.github/workflows/daily.yml) runs daily at 01:17 UTC. [Manual run #1](https://github.com/NguyenTruongNgocHan/q7-ember/actions/runs/52817463912) checked 31 articles and 126 parts. [Run report](docs/refresh-52817463912.json) · 31 skipped, 0 added, 0 updated, 0 uploads.

## How do I add a YouTube video?

[Google AI Studio Build Preview](docs/youtube.png) cited the [YouTube guide](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns) using the same File Search store.

<a href="docs/youtube.png"><img src="docs/youtube.png" width="320" alt="OptiBot answers the YouTube question in five steps with verified citations."></a>
