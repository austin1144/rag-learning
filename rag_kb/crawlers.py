"""One crawler ("agent") per source. Each does two things:

  discover()  -> which pages exist right now, with a cheap version hint when the site offers one
  fetch(ref)  -> the page as clean Markdown, or "not modified" / "gone"

They are deterministic programs, not LLM agents: the pages live at known places
(an API, a sitemap, an llms.txt index), so nothing needs a model to decide where to click.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from xml.etree import ElementTree

from .config import Config
from .http import PoliteClient, Response
from .parsing import clean_markdown, html_to_markdown, title_from_url, wiki_extract_to_markdown


@dataclass
class DocRef:
    url: str
    title: str | None = None
    version_hint: str | None = None  # e.g. Wikipedia revision id or sitemap <lastmod>
    fetch_url: str | None = None


@dataclass
class FetchResult:
    status: str  # "ok" | "not_modified" | "gone" | "error"
    title: str | None = None
    text: str = ""
    etag: str | None = None
    last_modified: str | None = None
    detail: str = ""


class Crawler:
    def __init__(self, name: str, spec: dict, cfg: Config, client: PoliteClient):
        self.name, self.spec, self.cfg, self.client = name, spec, cfg, client
        self.max_docs = int(spec.get("max_docs", 100))

    def discover(self) -> list[DocRef]:
        raise NotImplementedError

    def fetch(self, ref: DocRef, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
        raise NotImplementedError


class WikipediaCrawler(Crawler):
    """Uses the MediaWiki API instead of scraping HTML: one batched call returns the current
    revision id of every page, so unchanged articles cost no further requests."""

    API = "https://en.wikipedia.org/w/api.php"

    def _api(self, **params: str) -> Response:
        # robots.txt disallows /w/ for page crawlers, but the API is the route Wikimedia asks programs
        # to use (with a descriptive User-Agent and modest request rate), so the robots check is skipped here.
        base = {"action": "query", "format": "json", "formatversion": "2", "redirects": "1"}
        return self.client.get(self.API, params={**base, **params}, check_robots=False)

    def discover(self) -> list[DocRef]:
        titles = list(dict.fromkeys(self.spec["titles"]))[: self.max_docs]
        refs: list[DocRef] = []
        for i in range(0, len(titles), 50):  # API limit: 50 titles per request
            r = self._api(prop="revisions|info", rvprop="ids", inprop="url", titles="|".join(titles[i : i + 50]))
            _require_ok(r)
            for page in json.loads(r.text)["query"]["pages"]:
                if page.get("missing") or "revisions" not in page:
                    print(f"  [wikipedia] no such article: {page.get('title')}")
                    continue
                refs.append(DocRef(url=page["canonicalurl"], title=page["title"], version_hint=str(page["revisions"][0]["revid"])))
        return refs

    def fetch(self, ref: DocRef, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
        r = self._api(prop="extracts", explaintext="1", exsectionformat="wiki", titles=ref.title)
        if r.status != 200:
            return FetchResult("error", detail=f"HTTP {r.status}")
        pages = json.loads(r.text)["query"]["pages"]
        if not pages or pages[0].get("missing"):
            return FetchResult("gone")
        return FetchResult("ok", title=ref.title, text=wiki_extract_to_markdown(pages[0].get("extract", "")))


class WebCrawler(Crawler):
    """Generic site crawler driven by sources.yaml. Discovery kinds:

    sitemap   - sitemap.xml; keywords are matched against the URL; <lastmod> becomes the version hint
    llms_txt  - llms.txt Markdown index; keywords are matched against title + description + URL;
                nested llms.txt indexes are followed one level
    urls      - explicit list, always included
    """

    _LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)(.*)")

    def discover(self) -> list[DocRef]:
        found: dict[str, DocRef] = {}
        pinned: dict[str, DocRef] = {}
        for rule in self.spec["discover"]:
            kind = rule["kind"]
            if kind == "urls":
                for u in rule["urls"]:
                    pinned[_canonical(u)] = DocRef(url=_canonical(u), fetch_url=u)
            elif kind == "sitemap":
                for ref in self._from_sitemap(rule):
                    found.setdefault(ref.url, ref)
            elif kind == "llms_txt":
                for ref in self._from_llms_txt(rule["url"], rule, depth=0):
                    found.setdefault(ref.url, ref)
            else:
                raise ValueError(f"unknown discover kind: {kind}")
        for url, ref in found.items():  # keep the version hint a sitemap gave us for a pinned URL
            if url in pinned:
                pinned[url].version_hint = ref.version_hint
        # Pinned pages first, then newest-first where the site tells us, so max_docs keeps fresh content.
        rest = sorted((r for u, r in found.items() if u not in pinned), key=lambda r: r.version_hint or "", reverse=True)
        return (list(pinned.values()) + rest)[: self.max_docs]

    def _keep(self, url: str, text: str, rule: dict) -> bool:
        if rule.get("include_url") and not re.search(rule["include_url"], url):
            return False
        if rule.get("exclude_url") and re.search(rule["exclude_url"], url):
            return False
        return bool(self.cfg.keyword_re.search(text))

    def _from_sitemap(self, rule: dict) -> list[DocRef]:
        r = self.client.get(rule["url"])
        _require_ok(r)
        refs = []
        for node in ElementTree.fromstring(r.text.encode()).iter():
            if not node.tag.endswith("}url"):
                continue
            fields = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in node}
            loc = fields.get("loc", "")
            slug = loc.rstrip("/").rsplit("/", 1)[-1]
            if loc and self._keep(loc, slug, rule):
                refs.append(DocRef(url=_canonical(loc), fetch_url=loc, version_hint=fields.get("lastmod") or None))
        return refs

    def _from_llms_txt(self, url: str, rule: dict, depth: int) -> list[DocRef]:
        r = self.client.get(url)
        _require_ok(r)
        refs = []
        for line in r.text.splitlines():
            m = self._LINK.search(line)
            if not m:
                continue
            title, link, desc = m.group(1), m.group(2), m.group(3)
            if link.endswith("llms.txt"):
                if depth == 0 and link != url and not (rule.get("exclude_url") and re.search(rule["exclude_url"], link)):
                    refs += self._from_llms_txt(link, rule, depth + 1)
            elif link.endswith("llms-full.txt"):
                continue
            elif self._keep(link, f"{title} {desc} {link.rsplit('/', 1)[-1]}", rule):
                refs.append(DocRef(url=_canonical(link), title=title, fetch_url=link))
        return refs

    def fetch(self, ref: DocRef, etag: str | None = None, last_modified: str | None = None) -> FetchResult:
        r = self.client.get(ref.fetch_url or ref.url, etag=etag, last_modified=last_modified)
        if r.not_modified:
            return FetchResult("not_modified")
        if r.gone:
            return FetchResult("gone")
        if r.status != 200:
            return FetchResult("error", detail=f"HTTP {r.status}")
        if "markdown" in r.content_type or "text/plain" in r.content_type:
            title, text = clean_markdown(r.text)
        else:
            title, text = html_to_markdown(r.text)
        # Title preference: the site's own index entry, then the page's H1 / <title>, then the URL slug.
        title = ref.title or title or title_from_url(ref.url)
        return FetchResult("ok", title=title, text=text, etag=r.etag, last_modified=r.last_modified)


def _canonical(url: str) -> str:
    """One identity per page: drop fragments, query strings, trailing slashes and the `.md` twin suffix."""
    url = url.split("#")[0].split("?")[0].rstrip("/")
    return url[:-3] if url.endswith(".md") else url


def _require_ok(r: Response) -> None:
    if r.status != 200:
        raise RuntimeError(f"discovery failed: HTTP {r.status} for {r.url}")


def build_crawlers(cfg: Config, client: PoliteClient, only: list[str] | None = None) -> list[Crawler]:
    kinds = {"wikipedia": WikipediaCrawler, "web": WebCrawler}
    return [
        kinds[spec["type"]](name, spec, cfg, client)
        for name, spec in cfg.sources.items()
        if not only or name in only
    ]
