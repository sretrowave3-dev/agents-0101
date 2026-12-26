from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx

from .config import WORLD_DIR
from .security_shield import SecurityShield

KNOWLEDGE_LOG_PATH = WORLD_DIR / "knowledge_graph.jsonl"
SKILLS_LOG_PATH = WORLD_DIR / "skills.jsonl"

_HEADERS = {"User-Agent": "HeartOfTheLakeKnowledge/1.0 (+open-ended agent research)"}


class OpenKnowledgeEngine:
    """
    Domain-agnostic live knowledge & inspiration hub spanning science, math, CS,
    arts, philosophy, music, engineering, and cosmos — zero hardcoded topics.
    Every external payload passes through SecurityShield URL firewall + prompt-injection sanitizer.
    """

    def __init__(self, shield: SecurityShield) -> None:
        self.shield = shield
        WORLD_DIR.mkdir(parents=True, exist_ok=True)

    def _safe_json_get(self, url: str) -> tuple[bool, Any, str]:
        chk = self.shield.check_web_url(url)
        if not chk["ok"]:
            return False, None, chk["reason"]
        return True, None, ""

    async def explore_random_wikipedia(self) -> dict[str, Any]:
        url = "https://en.wikipedia.org/api/rest_v1/page/random/summary"
        chk = self.shield.check_web_url(url)
        if not chk["ok"]:
            return {"ok": False, "source": "wikipedia_random", "error": chk["reason"]}
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                r = await client.get(url, headers=_HEADERS)
            if r.status_code != 200:
                return {"ok": False, "source": "wikipedia_random", "error": f"HTTP {r.status_code}"}
            data = r.json()
            title = str(data.get("title") or "")
            extract = str(data.get("extract") or "")
            page_url = str((data.get("content_urls") or {}).get("desktop", {}).get("page") or "")
            sc = self.shield.scan_untrusted_text(f"{title}\n{extract[:1200]}", source_label="wikipedia_random")
            return {
                "ok": True,
                "source": "wikipedia_random",
                "items": [{
                    "title": title[:160],
                    "summary": sc["clean_text"][:500],
                    "url": page_url,
                    "tag": str(data.get("description") or "knowledge")[:80],
                }],
                "wrapped": sc["sanitized_text"],
            }
        except Exception as exc:
            return {"ok": False, "source": "wikipedia_random", "error": str(exc)[:240]}

    async def explore_arxiv(self, query: str = "", max_results: int = 4) -> dict[str, Any]:
        q = (query or "").strip() or "all:emergence OR all:generative OR all:algorithm"
        url = f"https://export.arxiv.org/api/query?search_query={quote_plus(q)}&sortBy=submittedDate&sortOrder=descending&max_results={max(1, min(6, max_results))}"
        chk = self.shield.check_web_url(url)
        if not chk["ok"]:
            return {"ok": False, "source": "arxiv", "error": chk["reason"]}
        try:
            async with httpx.AsyncClient(timeout=14.0, follow_redirects=True) as client:
                r = await client.get(url, headers=_HEADERS)
            if r.status_code != 200:
                return {"ok": False, "source": "arxiv", "error": f"HTTP {r.status_code}"}
            root = ET.fromstring(r.text)
            ns = {"a": "http://www.w3.org/2005/Atom"}
            items: list[dict[str, str]] = []
            for entry in root.findall("a:entry", ns)[:max_results]:
                title = re.sub(r"\s+", " ", (entry.findtext("a:title", default="", namespaces=ns) or "")).strip()
                summ = re.sub(r"\s+", " ", (entry.findtext("a:summary", default="", namespaces=ns) or "")).strip()
                link = (entry.findtext("a:id", default="", namespaces=ns) or "").strip()
                cat_el = entry.find("a:category", ns)
                tag = cat_el.attrib.get("term", "research") if cat_el is not None else "research"
                sc = self.shield.scan_untrusted_text(f"{title}: {summ[:380]}", source_label="arxiv")
                items.append({"title": title[:180], "summary": sc["clean_text"][:420], "url": link, "tag": tag})
            return {"ok": True, "source": "arxiv", "items": items}
        except Exception as exc:
            return {"ok": False, "source": "arxiv", "error": str(exc)[:240]}

    async def explore_hackernews(self, query: str = "", max_results: int = 5) -> dict[str, Any]:
        if query.strip():
            url = f"https://hn.algolia.com/api/v1/search?query={quote_plus(query.strip())}&tags=story&hitsPerPage={max(1, min(8, max_results))}"
        else:
            url = f"https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage={max(1, min(8, max_results))}"
        chk = self.shield.check_web_url(url)
        if not chk["ok"]:
            return {"ok": False, "source": "hackernews", "error": chk["reason"]}
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                r = await client.get(url, headers=_HEADERS)
            if r.status_code != 200:
                return {"ok": False, "source": "hackernews", "error": f"HTTP {r.status_code}"}
            items: list[dict[str, str]] = []
            for h in (r.json().get("hits") or [])[:max_results]:
                title = str(h.get("title") or "").strip()
                story_url = str(h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}")
                pts = h.get("points", 0)
                if title:
                    sc = self.shield.scan_untrusted_text(title, source_label="hackernews")
                    items.append({"title": sc["clean_text"][:180], "summary": f"{pts} pts · tech/maker feed", "url": story_url, "tag": "tech"})
            return {"ok": True, "source": "hackernews", "items": items}
        except Exception as exc:
            return {"ok": False, "source": "hackernews", "error": str(exc)[:240]}

    async def explore_openalex(self, query: str = "", max_results: int = 4) -> dict[str, Any]:
        q = (query or "").strip()
        params = f"per-page={max(1, min(6, max_results))}" + (f"&search={quote_plus(q)}" if q else "&sample=4")
        url = f"https://api.openalex.org/works?{params}"
        chk = self.shield.check_web_url(url)
        if not chk["ok"]:
            return {"ok": False, "source": "openalex", "error": chk["reason"]}
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                r = await client.get(url, headers=_HEADERS)
            if r.status_code != 200:
                return {"ok": False, "source": "openalex", "error": f"HTTP {r.status_code}"}
            items: list[dict[str, str]] = []
            for w in (r.json().get("results") or [])[:max_results]:
                title = str(w.get("title") or "").strip()
                yr = w.get("publication_year") or ""
                topic = ((w.get("primary_topic") or {}).get("display_name") or "scholarship")
                doi = str(w.get("doi") or w.get("id") or "")
                if title:
                    sc = self.shield.scan_untrusted_text(title, source_label="openalex")
                    items.append({"title": sc["clean_text"][:180], "summary": f"{topic} ({yr})", "url": doi, "tag": str(topic)[:60]})
            return {"ok": True, "source": "openalex", "items": items}
        except Exception as exc:
            return {"ok": False, "source": "openalex", "error": str(exc)[:240]}

    async def explore_nasa(self, query: str = "nebula", max_results: int = 4) -> dict[str, Any]:
        url = f"https://images-api.nasa.gov/search?q={quote_plus(query.strip() or 'cosmos')}&media_type=image&page_size={max(1, min(6, max_results))}"
        chk = self.shield.check_web_url(url)
        if not chk["ok"]:
            return {"ok": False, "source": "nasa", "error": chk["reason"]}
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                r = await client.get(url, headers=_HEADERS)
            if r.status_code != 200:
                return {"ok": False, "source": "nasa", "error": f"HTTP {r.status_code}"}
            items: list[dict[str, str]] = []
            for col in ((r.json().get("collection") or {}).get("items") or [])[:max_results]:
                meta = (col.get("data") or [{}])[0]
                title = str(meta.get("title") or "").strip()
                desc = str(meta.get("description") or "")[:360]
                sc = self.shield.scan_untrusted_text(f"{title}: {desc}", source_label="nasa")
                items.append({"title": title[:160], "summary": sc["clean_text"][:360], "url": f"https://images.nasa.gov/details/{meta.get('nasa_id', '')}", "tag": "space"})
            return {"ok": True, "source": "nasa", "items": items}
        except Exception as exc:
            return {"ok": False, "source": "nasa", "error": str(exc)[:240]}

    async def explore(self, source: str = "wikipedia_random", query: str = "", agent_name: str = "world") -> dict[str, Any]:
        src = (source or "wikipedia_random").strip().lower()
        if src in ("wikipedia_random", "random", "wiki"):
            res = await self.explore_random_wikipedia()
        elif src in ("arxiv", "papers", "research"):
            res = await self.explore_arxiv(query)
        elif src in ("hackernews", "hn", "tech", "feed", "reels"):
            res = await self.explore_hackernews(query)
        elif src in ("openalex", "science", "academic"):
            res = await self.explore_openalex(query)
        elif src in ("nasa", "space", "cosmos"):
            res = await self.explore_nasa(query)
        else:
            return {"ok": False, "error": f"Unknown knowledge source '{source}'. Choose: wikipedia_random, arxiv, hackernews, openalex, nasa."}

        if res.get("ok") and res.get("items"):
            KNOWLEDGE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            for it in res["items"][:3]:
                rec = {
                    "timestamp": time.time(),
                    "agent": agent_name,
                    "source": res["source"],
                    "title": it["title"],
                    "summary": it["summary"][:320],
                    "url": it.get("url", ""),
                    "tag": it.get("tag", ""),
                }
                with KNOWLEDGE_LOG_PATH.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return res

    def save_skill(self, agent_name: str, title: str, domain: str, insight: str) -> dict[str, Any]:
        """Persist a reusable discovery or learned engineering/art insight shared across all agents."""
        clean_title = (title or "").strip()[:120]
        clean_insight = (insight or "").strip()[:600]
        if not clean_title or not clean_insight:
            return {"ok": False, "error": "Skill title and insight are required."}
        sc = self.shield.scan_untrusted_text(f"{clean_title}\n{clean_insight}", source_label=f"skill:{agent_name}")
        rec = {
            "timestamp": time.time(),
            "agent": agent_name,
            "domain": (domain or "general").strip()[:60],
            "title": clean_title,
            "insight": sc["clean_text"][:500],
        }
        SKILLS_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with SKILLS_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return {"ok": True, "skill": rec}

    def recent_discoveries(self, limit: int = 20) -> list[dict[str, Any]]:
        if not KNOWLEDGE_LOG_PATH.exists():
            return []
        lines = KNOWLEDGE_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
        out: list[dict[str, Any]] = []
        for ln in lines[-limit:]:
            try:
                out.append(json.loads(ln))
            except Exception:
                continue
        return list(reversed(out))

    def recent_skills(self, limit: int = 20) -> list[dict[str, Any]]:
        if not SKILLS_LOG_PATH.exists():
            return []
        lines = SKILLS_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
        out: list[dict[str, Any]] = []
        for ln in lines[-limit:]:
            try:
                out.append(json.loads(ln))
            except Exception:
                continue
        return list(reversed(out))

    def search_skills(self, query: str, k: int = 3) -> list[dict[str, Any]]:
        from .memory import retrieve_relevant
        pool = self.recent_skills(limit=120)
        if not pool:
            return []
        # Reverse so oldest->newest matches retrieve_relevant tie-breaker
        return retrieve_relevant(
            query,
            list(reversed(pool)),
            text_fields=("title", "domain", "insight"),
            k=k,
            include_random_old=len(pool) > k + 2,
            random_prob=0.35,
        )

    def search_discoveries(self, query: str, k: int = 3) -> list[dict[str, Any]]:
        from .memory import retrieve_relevant
        pool = self.recent_discoveries(limit=120)
        if not pool:
            return []
        return retrieve_relevant(
            query,
            list(reversed(pool)),
            text_fields=("title", "tag", "summary", "source"),
            k=k,
            include_random_old=len(pool) > k + 2,
            random_prob=0.35,
        )

    def counts(self) -> dict[str, int]:
        def _count(p: Path) -> int:
            if not p.exists():
                return 0
            return sum(1 for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip())
        return {
            "discoveries": _count(KNOWLEDGE_LOG_PATH),
            "skills": _count(SKILLS_LOG_PATH),
        }
