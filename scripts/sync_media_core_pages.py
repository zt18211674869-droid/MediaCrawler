"""Refresh the public Media Core pages served from docs/ by GitHub Pages."""

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/zt18211674869-droid/MediaCrawler/blob/main/"
PAGES = (
    "index.html",
    "demo.html",
    "skills/guides/guide.css",
    "skills/guides/guaikei-collect.html",
    "skills/guides/voc-taxonomy-builder.html",
    "skills/guides/voc-excel-tagger.html",
    "skills/guides/social-voc-analysis.html",
    "skills/mcp/guaikei/overview.html",
    "skills/mcp/guaikei/index.html",
)


def sync_pages():
    for name in PAGES:
        source = ROOT / name
        text = source.read_text(encoding="utf-8")
        if name.startswith("skills/guides/"):
            # Skill implementation files remain in the repository.
            text = re.sub(
                r'href="\.\./([^"]+\.md)"',
                lambda match: f'href="{REPOSITORY}skills/{match[1]}"',
                text,
            )
        target = ROOT / "docs" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))


if __name__ == "__main__":
    sync_pages()
