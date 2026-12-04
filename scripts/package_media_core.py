"""Build a portable Media Core zip using only the Python standard library."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import argparse

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ("guaikei-collect", "voc-taxonomy-builder", "voc-excel-tagger", "social-voc-analysis")
SITE = "https://zt18211674869-droid.github.io/MediaCrawler/"


def build(target):
    files = ["demo.html"]
    for name in (*SKILLS, "guides", "mcp"):
        folder = ROOT / "skills" / name
        entry = folder / ("SKILL.md" if name in SKILLS else
                          "guide.css" if name == "guides" else "guaikei/overview.html")
        if not entry.is_file():
            raise FileNotFoundError(entry)
        for path in sorted(folder.rglob("*")):
            rel = path.relative_to(ROOT)
            if not path.is_file() or any(x.startswith(".") or x == "__pycache__" for x in rel.parts):
                continue
            if path.suffix.lower() in {".py", ".js", ".json", ".yaml", ".md", ".css", ".html", ".xlsx"}:
                files.append(rel.as_posix())
    readme = (ROOT / "README.md").read_text(encoding="utf-8").split("## 目录")[0]
    readme = readme.replace(f"]({SITE})", "](index.html)").replace(SITE, "")
    skills_readme = (ROOT / "skills/README.md").read_text(encoding="utf-8")
    skills_readme = (
        skills_readme.replace(f"]({SITE})", "](../index.html)")
        .replace(f"]({SITE}skills/", "](")
        .replace(f"]({SITE}", "](../")
    )
    with ZipFile(target, "x", ZIP_DEFLATED) as archive:
        archive.writestr("Media Core/README.md", readme)
        archive.writestr("Media Core/skills/README.md", skills_readme)
        archive.write(ROOT / "docs/index.html", "Media Core/index.html")
        for name in files:
            archive.write(ROOT / name, "Media Core/" + name)
    print(target, len(files) + 3, "files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path, help="New zip file to create")
    build(parser.parse_args().target)
