"""Refresh the Pages files and the GitHub repository preview."""

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/zt18211674869-droid/MediaCrawler/blob/main/"
SITE = "https://zt18211674869-droid.github.io/MediaCrawler/"
PAGES = (
    "demo.html",
    "skills/guides/guide.css",
    "skills/guides/guaikei-collect.html",
    "skills/guides/voc-taxonomy-builder.html",
    "skills/guides/voc-excel-tagger.html",
    "skills/guides/social-voc-analysis.html",
    "skills/mcp/guaikei/overview.html",
    "skills/mcp/guaikei/index.html",
)


def sync_repository_preview():
    homepage = (ROOT / "docs/index.html").read_text(encoding="utf-8")
    preview = re.sub(
        r'href="((?:demo\.html|skills/)[^"]*)"',
        lambda match: f'href="{SITE}{match[1]}" target="_blank" rel="noopener noreferrer"',
        homepage,
    )
    online_address = (
        '<p id="online-address" style="padding-top:16px;font-size:14px">'
        '在线入口 <a href="' + SITE + '" target="_blank" rel="noopener noreferrer">'
        + SITE + "</a></p>"
    )
    preview = preview.replace("<main>", "<main>\n" + online_address, 1)
    # The repository preview needs absolute links. A local checkout can still
    # navigate offline, and the portable archive uses the original HTML.
    local_navigation = f"""<script>
if (location.protocol === "file:") {{
    document.getElementById("online-address").hidden = true;
    const site = "{SITE}";
    for (const link of document.querySelectorAll('a[target="_blank"]')) {{
        const href = link.getAttribute("href");
        if (href.startsWith(site)) {{
            link.setAttribute("href", href.slice(site.length) || "index.html");
            link.removeAttribute("target");
            link.removeAttribute("rel");
        }}
    }}
}}
</script>
"""
    preview = preview.replace("</body>", local_navigation + "</body>")
    (ROOT / "index.html").write_bytes(preview.encode("utf-8"))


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
    sync_repository_preview()


if __name__ == "__main__":
    sync_pages()
