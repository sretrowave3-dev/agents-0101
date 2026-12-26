from __future__ import annotations

import math
import random
import re
from collections import Counter
from typing import Any

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
    "has", "have", "he", "her", "his", "i", "in", "into", "is", "it", "its",
    "me", "my", "no", "not", "of", "on", "or", "our", "out", "she", "so",
    "some", "that", "the", "their", "them", "then", "there", "these", "they",
    "this", "to", "up", "was", "we", "were", "what", "when", "where", "which",
    "who", "will", "with", "would", "you", "your", "just", "very", "also",
    "been", "can", "could", "did", "do", "does", "had", "if", "more", "now",
    "one", "only", "over", "should", "than", "very", "about", "after", "before",
    "said", "wrote", "made", "used", "ran", "file", "tool", "zone", "agent",
}


def tokenize(text: str) -> list[str]:
    if not text:
        return []
    words = re.findall(r"[a-zA-Z0-9_+#.-]{2,}", text.lower())
    return [w for w in words if w not in _STOPWORDS and not w.isdigit()]


def _idf_table(docs_tokens: list[list[str]]) -> dict[str, float]:
    n = len(docs_tokens)
    if n == 0:
        return {}
    df: Counter[str] = Counter()
    for toks in docs_tokens:
        for t in set(toks):
            df[t] += 1
    return {t: math.log((n + 1) / (c + 1)) + 1.0 for t, c in df.items()}


def _tfidf_cosine(q_toks: list[str], d_toks: list[str], idf: dict[str, float]) -> float:
    if not q_toks or not d_toks:
        return 0.0
    qc = Counter(q_toks)
    dc = Counter(d_toks)
    shared = set(qc) & set(dc)
    if not shared:
        return 0.0
    dot = sum(qc[t] * dc[t] * (idf.get(t, 1.0) ** 2) for t in shared)
    q_norm = math.sqrt(sum((v * idf.get(t, 1.0)) ** 2 for t, v in qc.items()))
    d_norm = math.sqrt(sum((v * idf.get(t, 1.0)) ** 2 for t, v in dc.items()))
    if q_norm == 0.0 or d_norm == 0.0:
        return 0.0
    return dot / (q_norm * d_norm)


def retrieve_relevant(
    query: str,
    items: list[dict[str, Any]],
    text_fields: tuple[str, ...] = ("text",),
    k: int = 4,
    include_random_old: bool = False,
    random_prob: float = 0.45,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """
    Rank entries by local TF-IDF cosine relevance (zero external API latency/cost).
    Optionally mixes in one random older item to prevent echo-chamber repetition.
    """
    if not items or k <= 0:
        return []
    q_toks = tokenize(query)
    docs_toks: list[list[str]] = []
    for it in items:
        combined = " ".join(str(it.get(f) or "") for f in text_fields)
        tags = it.get("tags")
        if isinstance(tags, list):
            combined += " " + " ".join(str(x) for x in tags)
        docs_toks.append(tokenize(combined))

    idf = _idf_table(docs_toks + ([q_toks] if q_toks else []))
    scored: list[tuple[float, int, dict[str, Any]]] = []
    for idx, it in enumerate(items):
        sim = _tfidf_cosine(q_toks, docs_toks[idx], idf)
        # Tiny recency tiebreaker only so equal-score memories prefer fresher context slightly
        recency = idx / max(1, len(items))
        score = sim + (0.04 * recency if sim > 0 else 0.0)
        scored.append((score, idx, it))

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    picked: list[dict[str, Any]] = []
    picked_ids: set[int] = set()

    # Keep only items with real keyword overlap first
    for score, idx, it in scored:
        if len(picked) >= k:
            break
        if score <= 0:
            break
        picked.append(it)
        picked_ids.add(idx)

    # Backfill from most recent if fewer than k matched (leaving room for random older memory)
    reserve_random = 1 if (include_random_old and len(items) > k + 2) else 0
    target_fill = max(1, k - reserve_random)
    if len(picked) < target_fill:
        for idx in range(len(items) - 1, -1, -1):
            if len(picked) >= target_fill:
                break
            if idx not in picked_ids:
                picked.append(items[idx])
                picked_ids.add(idx)

    # Occasional random older memory/skill to inject novelty
    if include_random_old and len(picked) < k:
        chooser = rng or random
        if chooser.random() < random_prob or len(picked) == 0:
            older_pool = [
                (idx, it)
                for idx, it in enumerate(items[: max(1, len(items) - 3)])
                if idx not in picked_ids
            ]
            if older_pool:
                _, rand_item = chooser.choice(older_pool)
                picked.append({**rand_item, "_surfaced_random": True})

    return picked[:k]
