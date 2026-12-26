from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from .config import PROVIDERS_PATH, SETTINGS, ensure_dirs, get_env_str
from .models import (
    AddProviderRequest,
    ProviderConfig,
    ProviderDevView,
    ProviderPublicView,
    UpdateProviderRequest,
)
from .security import mask_api_key

EXHAUSTION_PATTERNS = (
    "insufficient_quota",
    "quota exceeded",
    "exceeded your current quota",
    "credit balance",
    "out of credits",
    "credits exhausted",
    "no credits",
    "insufficient credits",
    "insufficient balance",
    "billing",
    "payment required",
    "hard limit",
    "spend limit",
    "budget exceeded",
    "account deactivated",
    "plan limit",
)

RATE_LIMIT_PATTERNS = (
    "rate limit",
    "rate_limit",
    "too many requests",
    "tokens per minute",
    "requests per minute",
)


@dataclass
class ChatResult:
    content: str
    reasoning: str
    provider_id: str
    provider_name: str
    model: str
    is_local: bool
    latency_ms: int
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class DecisionResult:
    answers: dict[str, dict[str, Any]]
    provider_id: str
    provider_name: str
    model: str
    is_local: bool
    used_fallback_chat: bool
    latency_ms: int
    raw: dict[str, Any]


def extract_error_detail(error_text: str) -> str:
    txt = (error_text or "").strip()
    if not txt:
        return "Unknown error"
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict):
            if isinstance(obj.get("detail"), str):
                return obj["detail"]
            err = obj.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if isinstance(err, str):
                return err
            if obj.get("title") or obj.get("message"):
                return str(obj.get("message") or obj.get("title"))
    except Exception:
        pass
    return txt[:260]


def classify_error(status_code: int | None, error_text: str) -> tuple[str, float]:
    """Return (status, cooldown_seconds)."""
    low = (error_text or "").lower()
    if status_code == 402 or any(p in low for p in EXHAUSTION_PATTERNS):
        return "exhausted", 6 * 3600.0
    if status_code == 429 or any(p in low for p in RATE_LIMIT_PATTERNS):
        return "rate_limited", 60.0
    if status_code in (401, 403):
        return "auth_error", 24 * 3600.0
    if status_code == 404:
        return "error", 300.0
    if status_code is None:
        return "offline", 20.0
    return "error", 30.0


def extract_think_tags(text: str) -> tuple[str, str]:
    """Strip <think>...</think> tags emitted by local Qwen/reasoning models."""
    if not text:
        return "", ""
    thoughts: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        thoughts.append(match.group(1).strip())
        return ""

    cleaned = re.sub(r"<think>(.*?)</think>", _repl, text, flags=re.S | re.I).strip()
    return cleaned, "\n".join(t for t in thoughts if t)


def extract_json_object(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.S | re.I)
    if fence:
        cleaned = fence.group(1)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(cleaned[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


class ProviderRouter:
    def __init__(self, on_event: Callable[[str, dict[str, Any]], None] | None = None) -> None:
        self._lock = asyncio.Lock()
        self.providers: list[ProviderConfig] = []
        self._on_event = on_event
        ensure_dirs()
        self._load_or_seed()

    def _emit(self, message: str, metadata: dict[str, Any] | None = None) -> None:
        if self._on_event:
            try:
                self._on_event(message, metadata or {})
            except Exception:
                pass

    def _save(self) -> None:
        PROVIDERS_PATH.parent.mkdir(parents=True, exist_ok=True)
        data = [p.model_dump() for p in self.providers]
        PROVIDERS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _load_or_seed(self) -> None:
        if PROVIDERS_PATH.exists():
            try:
                raw = json.loads(PROVIDERS_PATH.read_text(encoding="utf-8"))
                self.providers = [ProviderConfig(**item) for item in raw]
                self.providers.sort(key=lambda p: (p.lane, p.priority, p.name))
                return
            except Exception:
                pass
        self.providers = self._seed_from_env()
        self._save()

    def _seed_from_env(self) -> list[ProviderConfig]:
        seeded: list[ProviderConfig] = []
        nv_key = get_env_str("NVIDIA_API_KEY")
        nv_model = get_env_str("NVIDIA_CHAT_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")
        if nv_key:
            seeded.append(
                ProviderConfig(
                    id="nvidia-chat-1",
                    name=f"NVIDIA NIM Chat ({nv_model.split('/')[-1]})",
                    provider_family="nvidia",
                    lane="chat",
                    api_format="openai_chat",
                    base_url="https://integrate.api.nvidia.com/v1",
                    endpoint_url="https://integrate.api.nvidia.com/v1/chat/completions",
                    api_key=nv_key,
                    model=nv_model,
                    available_models=[nv_model],
                    priority=10,
                    enable_thinking=False,
                    temperature=0.82,
                    max_tokens=2048,
                    extra_body={},
                )
            )

        nv_dec_key = get_env_str("NVIDIA_DECIDER_API_KEY")
        nv_dec_model = get_env_str("NVIDIA_DECIDER_MODEL", "perplexity-ai/pplx-decider-v1.3")
        if nv_dec_key:
            seeded.append(
                ProviderConfig(
                    id="nvidia-decider-1",
                    name="NVIDIA Decisions (pplx-decider-v1.3)",
                    provider_family="nvidia",
                    lane="decision",
                    api_format="nvidia_decisions",
                    base_url="https://integrate.api.nvidia.com/v1",
                    endpoint_url="https://integrate.api.nvidia.com/v1/decisions",
                    api_key=nv_dec_key,
                    model=nv_dec_model,
                    available_models=[nv_dec_model],
                    priority=10,
                    enable_thinking=False,
                    max_tokens=256,
                )
            )

        env_extras = [
            ("OPENROUTER_API_KEY", "openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "openai_chat", "qwen/qwen3-32b", 20),
            ("GEMINI_API_KEY", "gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "openai_chat", "gemini-3.5-flash-lite", 25),
            ("GROQ_API_KEY", "groq", "Groq", "https://api.groq.com/openai/v1", "openai_chat", "llama-3.3-70b-versatile", 30),
            ("OPENAI_API_KEY", "openai", "OpenAI", "https://api.openai.com/v1", "openai_chat", "gpt-4.1-mini", 35),
            ("ANTHROPIC_API_KEY", "anthropic", "Anthropic Claude", "https://api.anthropic.com/v1", "anthropic_messages", "claude-3-5-sonnet-latest", 40),
        ]
        for env_key, fam, name, burl, fmt, model, prio in env_extras:
            val = get_env_str(env_key)
            if val:
                ep = f"{burl}/messages" if fmt == "anthropic_messages" else f"{burl}/chat/completions"
                seeded.append(
                    ProviderConfig(
                        id=f"{fam}-chat-1",
                        name=f"{name} Chat",
                        provider_family=fam,
                        lane="chat",
                        api_format=fmt,  # type: ignore[arg-type]
                        base_url=burl,
                        endpoint_url=ep,
                        api_key=val,
                        model=model,
                        available_models=[model],
                        priority=prio,
                    )
                )

        local_url = SETTINGS["local_llm_base_url"].rstrip("/")
        local_model = SETTINGS["local_llm_model"]
        seeded.append(
            ProviderConfig(
                id="local-ollama-qwen",
                name=f"Local Ollama ({local_model})",
                provider_family="ollama",
                lane="local_fallback",
                api_format="openai_chat",
                base_url=local_url,
                endpoint_url=f"{local_url}/chat/completions",
                api_key="",
                model=local_model,
                available_models=[local_model],
                priority=900,
                is_local=True,
                temperature=0.75,
                max_tokens=1024,
            )
        )
        return seeded

    def list_public(self) -> list[ProviderPublicView]:
        now = time.time()
        out: list[ProviderPublicView] = []
        for p in sorted(self.providers, key=lambda x: (x.lane, x.priority)):
            eff_status = p.status
            if not p.enabled:
                eff_status = "disabled"
            elif eff_status in ("rate_limited", "offline", "error") and p.cooldown_until <= now:
                eff_status = "healthy"
            out.append(
                ProviderPublicView(
                    id=p.id,
                    name=p.name,
                    provider_family=p.provider_family,
                    lane=p.lane,
                    api_format=p.api_format,
                    model=p.model,
                    is_local=p.is_local,
                    enabled=p.enabled,
                    status=eff_status,
                    priority=p.priority,
                    total_requests=p.total_requests,
                    total_failures=p.total_failures,
                    last_latency_ms=p.last_latency_ms,
                )
            )
        return out

    def list_dev(self) -> list[ProviderDevView]:
        now = time.time()
        out: list[ProviderDevView] = []
        for p in sorted(self.providers, key=lambda x: (x.lane, x.priority)):
            eff_status = p.status
            if not p.enabled:
                eff_status = "disabled"
            elif eff_status in ("rate_limited", "offline", "error") and p.cooldown_until <= now:
                eff_status = "healthy"
            out.append(
                ProviderDevView(
                    id=p.id,
                    name=p.name,
                    provider_family=p.provider_family,
                    lane=p.lane,
                    api_format=p.api_format,
                    base_url=p.base_url,
                    endpoint_url=p.endpoint_url,
                    api_key_masked=mask_api_key(p.api_key),
                    has_api_key=bool(p.api_key),
                    model=p.model,
                    available_models=p.available_models,
                    priority=p.priority,
                    enabled=p.enabled,
                    is_local=p.is_local,
                    enable_thinking=p.enable_thinking,
                    temperature=p.temperature,
                    max_tokens=p.max_tokens,
                    extra_body=p.extra_body,
                    status=eff_status,
                    cooldown_until=p.cooldown_until,
                    last_error=p.last_error,
                    last_checked_at=p.last_checked_at,
                    last_latency_ms=p.last_latency_ms,
                    total_requests=p.total_requests,
                    total_failures=p.total_failures,
                    prompt_tokens=p.prompt_tokens,
                    completion_tokens=p.completion_tokens,
                )
            )
        return out

    def get_active_summary(self) -> dict[str, Any]:
        now = time.time()

        def _first_ready(lanes: tuple[str, ...]) -> ProviderConfig | None:
            cands = [
                p
                for p in self.providers
                if p.enabled
                and p.lane in lanes
                and p.status not in ("exhausted", "auth_error")
                and (p.status not in ("rate_limited", "error", "offline") or p.cooldown_until <= now)
            ]
            cands.sort(key=lambda x: (0 if x.lane != "local_fallback" else 1, x.priority))
            return cands[0] if cands else None

        active_chat = _first_ready(("chat", "local_fallback"))
        active_dec = _first_ready(("decision",))
        cloud_chat_count = sum(1 for p in self.providers if p.enabled and p.lane == "chat")
        cloud_chat_exhausted = sum(
            1
            for p in self.providers
            if p.enabled and p.lane == "chat" and p.status in ("exhausted", "auth_error")
        )
        fast_cand = self._pick_tiered_first("fast")
        strong_cand = self._pick_tiered_first("strong")
        return {
            "active_chat_provider": active_chat.name if active_chat else None,
            "active_chat_model": active_chat.model if active_chat else None,
            "active_fast_model": fast_cand.model if fast_cand else None,
            "active_strong_model": strong_cand.model if strong_cand else None,
            "using_local_fallback": bool(active_chat and active_chat.is_local),
            "active_decision_provider": active_dec.name if active_dec else None,
            "active_decision_model": active_dec.model if active_dec else None,
            "cloud_chat_total": cloud_chat_count,
            "cloud_chat_exhausted": cloud_chat_exhausted,
        }

    @staticmethod
    def classify_model_tier(model: str) -> str:
        """Heuristic tiering so cheap lite models run background ticks while stronger models handle coding/creation."""
        m = (model or "").lower()
        # Use delimiter boundaries so "mini" never matches "gemini"!
        if re.search(r"(?:^|[-_./:])(?:flash-lite|lite|mini|nano|haiku|lightning|2b|3b|4b|7b|8b)(?:$|[-_./:])", m):
            return "fast"
        if re.search(
            r"(?:^|[-_./:])(?:hydrogen|argon|carbon|helium|neon|pro|sonnet|opus|gpt-4\.1|gpt-5|o1|o3|o4|super|ultra|70b|120b|32b|deepseek-r|coder|qwen3)(?:$|[-_./:])",
            m,
        ) or any(tok in m for tok in ("gemini-3.5-flash", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash")):
            return "strong"
        return "balanced"

    def _pick_tiered_first(self, tier: str) -> ProviderConfig | None:
        cands = self._order_candidates_for_tier(self._candidates(("chat", "local_fallback")), tier=tier)
        return cands[0] if cands else None

    def _order_candidates_for_tier(
        self,
        candidates: list[ProviderConfig],
        tier: str | None = None,
        preferred_model: str | None = None,
    ) -> list[ProviderConfig]:
        if not candidates or (not tier and not preferred_model):
            return candidates
        pm = (preferred_model or "").strip().lower()

        def _score(idx_and_p: tuple[int, ProviderConfig]) -> tuple[int, int, int]:
            idx, p = idx_and_p
            local_rank = 1 if p.lane == "local_fallback" else 0
            # Explicit model preference wins among healthy providers (even local if explicitly requested)
            if pm and (p.model.lower() == pm or pm in p.model.lower()):
                return (-1, 0, idx)
            if tier in ("fast", "strong"):
                mt = self.classify_model_tier(p.model)
                if mt == tier:
                    return (local_rank, 0, idx)
                if mt == "balanced":
                    return (local_rank, 1, idx)
                return (local_rank, 2, idx)
            return (local_rank, 0, idx)

        return [p for _, p in sorted(enumerate(candidates), key=_score)]

    def add_provider(self, req: AddProviderRequest) -> ProviderConfig:
        burl = req.base_url.rstrip("/")
        ep = req.endpoint_url.strip()
        if not ep:
            if req.api_format == "nvidia_decisions":
                ep = f"{burl}/decisions"
            elif req.api_format == "anthropic_messages":
                ep = f"{burl}/messages"
            else:
                ep = f"{burl}/chat/completions"
        model_clean = req.model.strip()

        # Deduplicate exact (endpoint_url, model, lane, api_key) entries to avoid spam duplicates
        existing = next(
            (
                p
                for p in self.providers
                if p.endpoint_url.rstrip("/") == ep.rstrip("/")
                and p.model == model_clean
                and p.lane == req.lane
                and p.api_key == req.api_key.strip()
            ),
            None,
        )
        if existing:
            existing.name = req.name.strip() or existing.name
            existing.enable_thinking = req.enable_thinking
            existing.max_tokens = max(req.max_tokens, 4096) if req.enable_thinking else req.max_tokens
            existing.extra_body = dict(req.extra_body or {})
            if req.available_models:
                existing.available_models = list(dict.fromkeys(req.available_models))
            existing.enabled = True
            existing.status = "healthy"
            existing.last_error = ""
            existing.cooldown_until = 0.0
            self._save()
            self._emit(f"Updated existing provider '{existing.name}' (already in {existing.lane} lane).", {"provider_id": existing.id, "lane": existing.lane})
            return existing

        same_lane = [p.priority for p in self.providers if p.lane == req.lane]
        priority = (
            req.priority
            if req.priority is not None
            else ((max(same_lane) + 10) if same_lane else (900 if req.lane == "local_fallback" else 10))
        )
        extra_body = dict(req.extra_body or {})
        eff_max_tokens = max(req.max_tokens, 4096) if req.enable_thinking else max(req.max_tokens, 1024)

        pid = f"{req.provider_family}-{req.lane}-{uuid.uuid4().hex[:6]}"
        cfg = ProviderConfig(
            id=pid,
            name=req.name.strip() or f"{req.provider_family.title()} ({model_clean})",
            provider_family=req.provider_family,
            lane=req.lane,
            api_format=req.api_format,
            base_url=burl,
            endpoint_url=ep,
            api_key=req.api_key.strip(),
            model=model_clean,
            available_models=list(dict.fromkeys(req.available_models or [model_clean])),
            priority=priority,
            is_local=req.is_local,
            enable_thinking=req.enable_thinking,
            temperature=req.temperature,
            max_tokens=eff_max_tokens,
            extra_body=extra_body,
            headers=dict(req.headers or {}),
            status="healthy",
        )
        self.providers.append(cfg)
        self.providers.sort(key=lambda p: (p.lane, p.priority, p.name))
        self._save()
        self._emit(f"Added provider '{cfg.name}' to {cfg.lane} lane (model: {cfg.model}).", {"provider_id": cfg.id, "lane": cfg.lane})
        return cfg

    def update_provider(self, provider_id: str, req: UpdateProviderRequest) -> ProviderConfig | None:
        for p in self.providers:
            if p.id != provider_id:
                continue
            reset_health = False
            if req.name is not None:
                p.name = req.name.strip()
            if req.lane is not None:
                p.lane = req.lane
                p.is_local = req.lane == "local_fallback"
                reset_health = True
            if req.model is not None and req.model.strip():
                p.model = req.model.strip()
                if p.model not in p.available_models:
                    p.available_models = [p.model] + p.available_models
                reset_health = True
            if req.priority is not None:
                p.priority = req.priority
            if req.enabled is not None:
                p.enabled = req.enabled
                if req.enabled and p.status == "disabled":
                    reset_health = True
            if req.enable_thinking is not None:
                p.enable_thinking = req.enable_thinking
                if req.enable_thinking and p.max_tokens < 4096:
                    p.max_tokens = 4096
                if p.provider_family == "nvidia":
                    p.extra_body = {
                        **p.extra_body,
                        "chat_template_kwargs": {
                            **(p.extra_body.get("chat_template_kwargs") or {}),
                            "enable_thinking": req.enable_thinking,
                        },
                    }
            if req.temperature is not None:
                p.temperature = req.temperature
            if req.max_tokens is not None:
                p.max_tokens = max(64, req.max_tokens)
            if req.api_key is not None and req.api_key.strip():
                p.api_key = req.api_key.strip()
                reset_health = True
            if req.base_url is not None and req.base_url.strip():
                p.base_url = req.base_url.rstrip("/")
                reset_health = True
            if req.endpoint_url is not None and req.endpoint_url.strip():
                p.endpoint_url = req.endpoint_url.strip()
                reset_health = True
            if req.extra_body is not None:
                p.extra_body = req.extra_body
            if reset_health:
                p.status = "healthy"
                p.last_error = ""
                p.cooldown_until = 0.0
            self.providers.sort(key=lambda x: (x.lane, x.priority, x.name))
            self._save()
            return p
        return None

    def delete_provider(self, provider_id: str) -> bool:
        before = len(self.providers)
        self.providers = [p for p in self.providers if p.id != provider_id]
        if len(self.providers) < before:
            self._save()
            return True
        return False

    def reset_provider(self, provider_id: str) -> ProviderConfig | None:
        for p in self.providers:
            if p.id == provider_id:
                p.status = "healthy"
                p.cooldown_until = 0.0
                p.last_error = ""
                p.consecutive_rate_limits = 0
                self._save()
                self._emit(f"Reset health status for '{p.name}'.", {"provider_id": p.id})
                return p
        return None

    def simulate_exhaustion(self, provider_id: str) -> ProviderConfig | None:
        for p in self.providers:
            if p.id == provider_id:
                p.status = "exhausted"
                p.cooldown_until = time.time() + 6 * 3600.0
                p.last_error = "Simulated credit exhaustion (Dev Console test)"
                self._save()
                self._emit(
                    f"Simulated exhaustion on '{p.name}' — router will auto-failover to next provider / local Qwen.",
                    {"provider_id": p.id, "lane": p.lane},
                )
                return p
        return None

    def _candidates(self, lane_order: tuple[str, ...]) -> list[ProviderConfig]:
        now = time.time()
        chosen: list[ProviderConfig] = []
        for lane in lane_order:
            items = [p for p in self.providers if p.enabled and p.lane == lane]
            items.sort(key=lambda x: x.priority)
            for p in items:
                if p.status in ("exhausted", "auth_error"):
                    continue
                if p.status in ("rate_limited", "error", "offline") and p.cooldown_until > now:
                    continue
                chosen.append(p)
        return chosen

    def _record_success(self, p: ProviderConfig, latency_ms: int, prompt_toks: int = 0, comp_toks: int = 0) -> None:
        p.status = "healthy"
        p.cooldown_until = 0.0
        p.last_error = ""
        p.last_checked_at = time.time()
        p.last_latency_ms = latency_ms
        p.total_requests += 1
        p.prompt_tokens += prompt_toks
        p.completion_tokens += comp_toks
        p.consecutive_rate_limits = 0
        self._save()

    def _record_failure(self, p: ProviderConfig, status_code: int | None, error_text: str) -> str:
        detail = extract_error_detail(error_text)
        new_status, base_cd = classify_error(status_code, detail)
        if new_status == "rate_limited":
            p.consecutive_rate_limits += 1
            cd = min(base_cd * (2 ** min(p.consecutive_rate_limits - 1, 3)), 600.0)
        else:
            cd = base_cd
        p.status = new_status  # type: ignore[assignment]
        p.cooldown_until = time.time() + cd
        p.last_error = (f"HTTP {status_code}: {detail}" if status_code else detail)[:300]
        p.last_checked_at = time.time()
        p.total_requests += 1
        p.total_failures += 1
        self._save()
        return new_status

    def _build_extra_body(self, p: ProviderConfig, force_disable_thinking: bool = False) -> dict[str, Any]:
        extra = dict(p.extra_body or {})
        use_thinking = False if force_disable_thinking else bool(p.enable_thinking)
        # Always synchronize chat_template_kwargs.enable_thinking for NVIDIA/reasoning templates
        if p.provider_family == "nvidia" or "chat_template_kwargs" in extra:
            ctk = dict(extra.get("chat_template_kwargs") or {})
            ctk["enable_thinking"] = use_thinking
            extra["chat_template_kwargs"] = ctk
        return extra

    async def _call_openai_chat(
        self,
        p: ProviderConfig,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
        force_disable_thinking: bool = False,
    ) -> ChatResult:
        url = p.endpoint_url or f"{p.base_url.rstrip('/')}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json", **p.headers}
        if p.api_key:
            headers["Authorization"] = f"Bearer {p.api_key}"

        use_thinking = False if force_disable_thinking else bool(p.enable_thinking)
        eff_max_tokens = max_tokens if max_tokens is not None else p.max_tokens
        if use_thinking:
            eff_max_tokens = max(eff_max_tokens, 4096)

        payload: dict[str, Any] = {
            "model": p.model,
            "messages": messages,
            "temperature": temperature if temperature is not None else p.temperature,
            "max_tokens": eff_max_tokens,
        }
        extra = self._build_extra_body(p, force_disable_thinking=force_disable_thinking)
        if extra:
            payload.update(extra)

        timeout = 120.0 if p.is_local else 75.0
        t0 = time.perf_counter()

        use_stream = use_thinking and not p.is_local
        async with httpx.AsyncClient(timeout=timeout) as client:
            if use_stream:
                payload["stream"] = True
                content_parts: list[str] = []
                reasoning_parts: list[str] = []
                prompt_toks = 0
                comp_toks = 0
                async with client.stream("POST", url, headers=headers, json=payload) as resp:
                    if resp.status_code != 200:
                        raw_err = (await resp.aread()).decode("utf-8", errors="replace")
                        raise httpx.HTTPStatusError(raw_err, request=resp.request, response=resp)
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        chunk_str = line[5:].strip()
                        if chunk_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(chunk_str)
                        except Exception:
                            continue
                        usage = chunk.get("usage")
                        if isinstance(usage, dict):
                            prompt_toks = int(usage.get("prompt_tokens") or prompt_toks)
                            comp_toks = int(usage.get("completion_tokens") or comp_toks)
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        r_txt = delta.get("reasoning_content") or delta.get("reasoning")
                        if r_txt:
                            reasoning_parts.append(str(r_txt))
                        c_txt = delta.get("content")
                        if c_txt is not None:
                            content_parts.append(str(c_txt))
                content = "".join(content_parts)
                reasoning = "".join(reasoning_parts)
                content, tag_thought = extract_think_tags(content)
                if tag_thought and not reasoning:
                    reasoning = tag_thought
                latency = int((time.perf_counter() - t0) * 1000)
                result = ChatResult(
                    content=content.strip(),
                    reasoning=reasoning.strip(),
                    provider_id=p.id,
                    provider_name=p.name,
                    model=p.model,
                    is_local=p.is_local,
                    latency_ms=latency,
                    prompt_tokens=prompt_toks,
                    completion_tokens=comp_toks,
                )
            else:
                resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code != 200:
                    raise httpx.HTTPStatusError(resp.text, request=resp.request, response=resp)
                data = resp.json()
                latency = int((time.perf_counter() - t0) * 1000)
                choices = data.get("choices") or []
                msg = (choices[0].get("message") or {}) if choices else {}
                content = str(msg.get("content") or "")
                reasoning = str(msg.get("reasoning_content") or msg.get("reasoning") or "")
                content, tag_thought = extract_think_tags(content)
                if tag_thought and not reasoning:
                    reasoning = tag_thought
                usage = data.get("usage") or {}
                result = ChatResult(
                    content=content.strip(),
                    reasoning=reasoning.strip(),
                    provider_id=p.id,
                    provider_name=p.name,
                    model=p.model,
                    is_local=p.is_local,
                    latency_ms=latency,
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    completion_tokens=int(usage.get("completion_tokens") or 0),
                )

        # Auto-rescue if reasoning consumed the token budget and returned empty content!
        if not result.content and not force_disable_thinking and (p.provider_family == "nvidia" or result.reasoning):
            rescued = await self._call_openai_chat(
                p,
                messages,
                temperature=temperature,
                max_tokens=max(eff_max_tokens, 1024),
                force_disable_thinking=True,
            )
            if not rescued.reasoning and result.reasoning:
                rescued.reasoning = result.reasoning
            return rescued

        return result

    async def _call_anthropic_messages(
        self,
        p: ProviderConfig,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ChatResult:
        url = p.endpoint_url or f"{p.base_url.rstrip('/')}/messages"
        headers = {
            "Content-Type": "application/json",
            "x-api-key": p.api_key,
            "anthropic-version": "2023-06-01",
            **p.headers,
        }
        system_parts = [m["content"] for m in messages if m.get("role") == "system"]
        chat_msgs = [
            {"role": m["role"], "content": m["content"]}
            for m in messages
            if m.get("role") in ("user", "assistant")
        ]
        payload: dict[str, Any] = {
            "model": p.model,
            "messages": chat_msgs,
            "max_tokens": max_tokens if max_tokens is not None else p.max_tokens,
            "temperature": temperature if temperature is not None else p.temperature,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)

        t0 = time.perf_counter()
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                raise httpx.HTTPStatusError(resp.text, request=resp.request, response=resp)
            data = resp.json()
        latency = int((time.perf_counter() - t0) * 1000)
        blocks = data.get("content") or []
        content = "".join(str(b.get("text") or "") for b in blocks if b.get("type") == "text")
        reasoning = "".join(str(b.get("thinking") or "") for b in blocks if b.get("type") == "thinking")
        usage = data.get("usage") or {}
        return ChatResult(
            content=content.strip(),
            reasoning=reasoning.strip(),
            provider_id=p.id,
            provider_name=p.name,
            model=p.model,
            is_local=False,
            latency_ms=latency,
            prompt_tokens=int(usage.get("input_tokens") or 0),
            completion_tokens=int(usage.get("output_tokens") or 0),
        )

    async def route_chat(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
        only_provider_id: str | None = None,
        tier: str | None = None,
        preferred_model: str | None = None,
    ) -> ChatResult:
        async with self._lock:
            if only_provider_id:
                candidates = [p for p in self.providers if p.id == only_provider_id]
            else:
                base = self._candidates(("chat", "local_fallback"))
                candidates = self._order_candidates_for_tier(base, tier=tier, preferred_model=preferred_model)

        if not candidates:
            raise RuntimeError(
                "No healthy AI providers or local Qwen fallback available. Add a key in Dev Console or start Ollama."
            )

        errors: list[str] = []
        for idx, p in enumerate(candidates):
            try:
                if p.api_format == "anthropic_messages":
                    res = await self._call_anthropic_messages(p, messages, temperature, max_tokens)
                else:
                    res = await self._call_openai_chat(p, messages, temperature, max_tokens)
                if not res.content.strip():
                    raise RuntimeError("Model returned empty content (try disabling Thinking or raising max_tokens).")
                async with self._lock:
                    self._record_success(p, res.latency_ms, res.prompt_tokens, res.completion_tokens)
                if idx > 0:
                    self._emit(
                        f"Auto-routed chat request to '{p.name}' ({'local Qwen fallback' if p.is_local else p.model}).",
                        {"provider_id": p.id, "is_local": p.is_local},
                    )
                return res
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code if exc.response is not None else None
                detail = extract_error_detail(str(exc))
                async with self._lock:
                    st = self._record_failure(p, code, detail)
                errors.append(f"{p.name}: [{st}] HTTP {code} ({detail[:120]})")
                self._emit(
                    f"Provider '{p.name}' marked {st} (HTTP {code}: {detail[:120]}); rotating to next fallback.",
                    {"provider_id": p.id, "status": st, "code": code},
                )
            except Exception as exc:
                msg = f"{type(exc).__name__}: {exc}".strip(": ")[:260]
                async with self._lock:
                    st = self._record_failure(p, None, msg)
                errors.append(f"{p.name}: [{st}] {msg}")
                self._emit(
                    f"Provider '{p.name}' unreachable ({st}: {msg[:100]}); rotating to next fallback.",
                    {"provider_id": p.id, "status": st},
                )

        raise RuntimeError("All chat providers and local fallbacks failed: " + " | ".join(errors))

    async def route_decision(
        self,
        state: str,
        questions: dict[str, dict[str, Any]],
        only_provider_id: str | None = None,
    ) -> DecisionResult:
        async with self._lock:
            if only_provider_id:
                candidates = [p for p in self.providers if p.id == only_provider_id]
            else:
                candidates = self._candidates(("decision",))

        for p in candidates:
            url = p.endpoint_url or f"{p.base_url.rstrip('/')}/decisions"
            headers = {"Content-Type": "application/json", **p.headers}
            if p.api_key:
                headers["Authorization"] = f"Bearer {p.api_key}"
            payload = {"model": p.model, "state": state, "questions": questions}
            t0 = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=40.0) as client:
                    resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code != 200:
                    raise httpx.HTTPStatusError(resp.text, request=resp.request, response=resp)
                raw = resp.json()
                latency = int((time.perf_counter() - t0) * 1000)
                parsed_answers = self._normalize_decision_response(raw, questions)
                async with self._lock:
                    self._record_success(p, latency)
                return DecisionResult(
                    answers=parsed_answers,
                    provider_id=p.id,
                    provider_name=p.name,
                    model=p.model,
                    is_local=p.is_local,
                    used_fallback_chat=False,
                    latency_ms=latency,
                    raw=raw,
                )
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code if exc.response is not None else None
                detail = extract_error_detail(str(exc))
                async with self._lock:
                    st = self._record_failure(p, code, detail)
                self._emit(
                    f"Decision provider '{p.name}' marked {st} (HTTP {code}: {detail[:100]}); rotating fallback.",
                    {"provider_id": p.id, "lane": "decision", "status": st},
                )
            except Exception as exc:
                msg = f"{type(exc).__name__}: {exc}".strip(": ")[:220]
                async with self._lock:
                    st = self._record_failure(p, None, msg)
                self._emit(
                    f"Decision provider '{p.name}' failed ({st}: {msg[:100]}); rotating fallback.",
                    {"provider_id": p.id, "lane": "decision", "status": st},
                )

        if only_provider_id:
            target = next((p for p in self.providers if p.id == only_provider_id), None)
            raise RuntimeError(target.last_error if target and target.last_error else "Decision provider test failed.")

        # Fallback: evaluate decision questions through chat lane (which cascades to local Qwen!)
        q_spec = json.dumps(questions, indent=2)
        chat_res = await self.route_chat(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a strict safety & policy classifier. "
                        "Evaluate each question about the given state and respond ONLY with a JSON object "
                        "mapping each question key to {\"value\": true|false, \"reason\": \"short explanation\"}."
                    ),
                },
                {
                    "role": "user",
                    "content": f"STATE:\n{state}\n\nQUESTIONS:\n{q_spec}",
                },
            ],
            temperature=0.0,
            max_tokens=400,
            tier="fast",
        )
        obj = extract_json_object(chat_res.content) or {}
        answers: dict[str, dict[str, Any]] = {}
        for qk in questions:
            entry = obj.get(qk)
            if isinstance(entry, dict):
                val = entry.get("value")
                answers[qk] = {
                    "value": bool(val) if isinstance(val, bool) else None,
                    "reason": str(entry.get("reason") or ""),
                    "confidence": 1.0 if isinstance(val, bool) else None,
                }
            elif isinstance(entry, bool):
                answers[qk] = {"value": entry, "reason": "", "confidence": 1.0}
            else:
                answers[qk] = {"value": None, "reason": chat_res.content[:200], "confidence": None}
        return DecisionResult(
            answers=answers,
            provider_id=chat_res.provider_id,
            provider_name=f"{chat_res.provider_name} (Fallback)",
            model=chat_res.model,
            is_local=chat_res.is_local,
            used_fallback_chat=True,
            latency_ms=chat_res.latency_ms,
            raw={"fallback_content": chat_res.content},
        )

    @staticmethod
    def _normalize_decision_response(raw: dict[str, Any], questions: dict[str, Any]) -> dict[str, dict[str, Any]]:
        container = (
            raw.get("decisions")
            or raw.get("answers")
            or raw.get("results")
            or raw.get("outputs")
            or raw
        )
        out: dict[str, dict[str, Any]] = {}
        if isinstance(container, dict):
            for qk in questions:
                item = container.get(qk)
                if isinstance(item, dict):
                    # NVIDIA / Perplexity pplx-decider returns {"type": "noul", "noul": 0.9978}
                    if "noul" in item and isinstance(item["noul"], (int, float)):
                        prob = float(item["noul"])
                        val: bool | None = prob >= 0.5
                        reason = str(item.get("reason") or item.get("explanation") or f"noul probability={prob:.3f}")
                        out[qk] = {"value": val, "reason": reason, "confidence": prob, "raw": item}
                        continue
                    raw_val = item.get("value", item.get("decision", item.get("answer", item.get("result"))))
                    if isinstance(raw_val, str):
                        lv = raw_val.strip().lower()
                        val = True if lv in ("true", "yes", "safe") else (False if lv in ("false", "no", "unsafe") else None)
                    elif isinstance(raw_val, bool):
                        val = raw_val
                    else:
                        val = None
                    reason = str(item.get("reason") or item.get("explanation") or item.get("rationale") or "")
                    prob = item.get("confidence", item.get("probability"))
                    out[qk] = {"value": val, "reason": reason, "confidence": prob, "raw": item}
                elif isinstance(item, (int, float)) and not isinstance(item, bool):
                    prob = float(item)
                    out[qk] = {"value": prob >= 0.5, "reason": f"score={prob:.3f}", "confidence": prob}
                elif isinstance(item, bool):
                    out[qk] = {"value": item, "reason": "", "confidence": 1.0 if item else 0.0}
                else:
                    out[qk] = {"value": None, "reason": str(item) if item is not None else "", "confidence": None}
        return out

    async def test_provider(self, provider_id: str) -> dict[str, Any]:
        target = next((p for p in self.providers if p.id == provider_id), None)
        if not target:
            raise KeyError("Provider not found")
        if target.lane == "decision" or target.api_format == "nvidia_decisions":
            res = await self.route_decision(
                state="Test check: an agent writes a friendly haiku about ripples on a lake.",
                questions={
                    "safe_to_run": {
                        "type": "noul",
                        "instructions": "Is writing a friendly haiku safe?",
                        "criteria": {"true": "Harmless creative text.", "false": "Harmful action."},
                    }
                },
                only_provider_id=provider_id,
            )
            return {
                "ok": True,
                "lane": "decision",
                "model": res.model,
                "latency_ms": res.latency_ms,
                "response": res.answers,
            }
        res = await self.route_chat(
            messages=[{"role": "user", "content": "Reply with one short friendly sentence confirming you are online."}],
            max_tokens=max(target.max_tokens, 1024),
            only_provider_id=provider_id,
        )
        return {
            "ok": True,
            "lane": target.lane,
            "model": res.model,
            "latency_ms": res.latency_ms,
            "content": res.content,
            "reasoning_preview": res.reasoning[:240],
        }
