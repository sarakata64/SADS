"""Quality gate for the static site: structure, accessibility basics and links.

Usage: python tools/check_site.py site
Exit code 0 when every page passes, 1 otherwise (each problem is printed).
"""

from __future__ import annotations

import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse


class Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.lang = ""
        self.title = ""
        self.in_title = False
        self.viewport = False
        self.description = False
        self.h1 = 0
        self.images_without_alt = 0
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "title":
            self.in_title = True
        elif tag == "meta" and a.get("name") == "viewport":
            self.viewport = True
        elif tag == "meta" and a.get("name") == "description" and a.get("content"):
            self.description = True
        elif tag == "h1":
            self.h1 += 1
        elif tag == "img" and "alt" not in a:
            self.images_without_alt += 1
        for attr in ("href", "src"):
            if attr in a and tag in ("a", "link", "script", "img", "source"):
                self.links.append(a[attr])

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data


def check(root: Path) -> list[str]:
    problems: list[str] = []
    pages = sorted(root.rglob("*.html"))
    if not (root / "index.html").is_file():
        problems.append("index.html is missing")
    titles: dict[str, Path] = {}
    for page in pages:
        rel = page.relative_to(root)
        text = page.read_text(encoding="utf-8")
        if not text.lstrip().lower().startswith("<!doctype html>"):
            problems.append(f"{rel}: missing <!doctype html>")
        p = Page()
        p.feed(text)
        if not p.lang:
            problems.append(f"{rel}: <html> has no lang")
        if not p.title.strip():
            problems.append(f"{rel}: no <title>")
        elif p.title.strip() in titles:
            problems.append(f"{rel}: same <title> as {titles[p.title.strip()]}")
        else:
            titles[p.title.strip()] = rel
        if not p.viewport:
            problems.append(f"{rel}: no viewport meta")
        if not p.description:
            problems.append(f"{rel}: no meta description")
        if p.h1 != 1:
            problems.append(f"{rel}: {p.h1} <h1> (exactly one expected)")
        if p.images_without_alt:
            problems.append(f"{rel}: {p.images_without_alt} <img> without alt")
        for link in p.links:
            url = urlparse(link)
            if url.scheme in ("http", "https"):
                if link.startswith(("http://", "https://")) and page.suffix == ".html":
                    if any(cdn in url.netloc for cdn in ("cdn", "googleapis", "unpkg")):
                        problems.append(f"{rel}: external asset {link} (serve it locally)")
                continue
            if url.scheme in ("mailto", "tel") or not url.path:
                continue
            target = (page.parent / url.path).resolve()
            if url.path.endswith("/"):
                target = target / "index.html"
            if not target.exists():
                problems.append(f"{rel}: broken link {link}")
    return problems


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "site")
    problems = check(root)
    pages = len(list(root.rglob("*.html")))
    for problem in problems:
        print(f"FAIL {problem}")
    print(f"{pages} pages checked, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
