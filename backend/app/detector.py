from __future__ import annotations

import ast
import json
import re
import shlex
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from .models import ApiFormat, DetectResult, LaneType
from .security import mask_api_key

KNOWN_PROVIDERS: list[dict[str, Any]] = [
    {
        "family": "nvidia",
        "name": "NVIDIA NIM",
        "prefixes": ("nvapi-",),
        "base_url": "https://integrate.api.nvidia.com/v1",
        "api_format": "openai_chat",
        "preferred_models": [
            "nvidia/nemotron-3.5-lightning-30b-a3b",
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
            "nvidia/llama-3.3-nemotron-super-49b-v1",
            "meta/llama-3.3-70b-instruct",
            "qwen/qwen3",
            "nvidia/nemotron-3-ultra-550b-a55b",
        ],
    },
    {
        "family": "openrouter",
        "name": "OpenRouter",
        "prefixes": ("sk-or-v1-", "sk-or-"),
        "base_url": "https://openrouter.ai/api/v1",
        "api_format": "openai_chat",
        "preferred_models": [
            "qwen/qwen3",
            "anthropic/claude-sonnet",
            "google/gemini-2.5",
            "openai/gpt-4.1",
            "deepseek/",
            "meta-llama/",
        ],
    },
    {
        "family": "groq",
        "name": "Groq",
        "prefixes": ("gsk_",),
        "base_url": "https://api.groq.com/openai/v1",
        "api_format": "openai_chat",
        "preferred_models": [
            "qwen/qwen3",
            "llama-3.3-70b-versatile",
            "llama-3.1-8b-instant",
            "mixtral",
        ],
    },
    {
        "family": "gemini",
        "name": "Google Gemini",
        "prefixes": ("AIza", "AQ."),
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "api_format": "openai_chat",
        "preferred_models": [
            "gemini-3.5-flash-lite",
            "gemini-3.5-flash",
            "gemini-3.1-flash-lite",
            "gemini-3-flash-preview",
            "gemini-3.1-pro-preview",
            "gemini-2.5-flash",
            "gemini",
        ],
    },
    {
        "family": "anthropic",
        "name": "Anthropic Claude",
        "prefixes": ("sk-ant-",),
        "base_url": "https://api.anthropic.com/v1",
        "api_format": "anthropic_messages",
        "preferred_models": [
            "claude-sonnet-4",
            "claude-3-7-sonnet",
            "claude-3-5-sonnet",
            "claude-3-5-haiku",
            "claude",
        ],
    },
    {
        "family": "xai",
        "name": "xAI Grok",
        "prefixes": ("xai-",),
        "base_url": "https://api.x.ai/v1",
        "api_format": "openai_chat",
        "preferred_models": ["grok-3", "grok-2", "grok"],
    },
    {
        "family": "fireworks",
        "name": "Fireworks AI",
        "prefixes": ("fw_",),
        "base_url": "https://api.fireworks.ai/inference/v1",
        "api_format": "openai_chat",
        "preferred_models": ["qwen", "llama", "deepseek"],
    },
    {
        "family": "perplexity",
        "name": "Perplexity",
        "prefixes": ("pplx-",),
        "base_url": "https://api.perplexity.ai",
        "api_format": "openai_chat",
        "preferred_models": ["sonar-pro", "sonar", "r1-1776"],
    },
    {
        "family": "openai",
        "name": "OpenAI",
        "prefixes": ("sk-proj-", "sk-svcacct-"),
        "base_url": "https://api.openai.com/v1",
        "api_format": "openai_chat",
        "preferred_models": ["gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o", "gpt-5", "o3-mini"],
    },
]

# Generic "sk-" keys could belong to OpenAI, DeepSeek, Together, SiliconFlow, or Moonshot
AMBIGUOUS_SK_CANDIDATES: list[dict[str, Any]] = [
    KNOWN_PROVIDERS[-1],  # OpenAI
    {
        "family": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "api_format": "openai_chat",
        "preferred_models": ["deepseek-chat", "deepseek-reasoner", "deepseek"],
    },
    {
        "family": "together",
        "name": "Together AI",
        "base_url": "https://api.together.xyz/v1",
        "api_format": "openai_chat",
        "preferred_models": ["Qwen", "Llama", "deepseek"],
    },
    {
        "family": "siliconflow",
        "name": "SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "api_format": "openai_chat",
        "preferred_models": ["Qwen/", "deepseek-ai/"],
    },
]

LOCAL_RUNTIMES: list[dict[str, Any]] = [
    {"family": "ollama", "name": "Ollama (Local)", "base_url": "http://localhost:11434/v1"},
    {"family": "lmstudio", "name": "LM Studio (Local)", "base_url": "http://localhost:1234/v1"},
    {"family": "llamacpp", "name": "llama.cpp (Local)", "base_url": "http://localhost:8080/v1"},
    {"family": "vllm", "name": "vLLM (Local)", "base_url": "http://localhost:8000/v1"},
]

DECISION_KEYWORDS = ("decider", "/decisions", "pplx-decider", "guardrail", "moderator")
THINKING_KEYWORDS = ("nemotron-3", "thinking", "reasoner", "deepseek-r1", "qwq", "r1-")


def _is_local_url(url: str) -> bool:
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local")


def _normalize_url(url: str) -> tuple[str, str, ApiFormat | None, LaneType | None]:
    """Return (base_url, endpoint_url, inferred_format, inferred_lane)."""
    clean = url.strip().strip("'\"`").rstrip("/")
    if not clean:
        return "", "", None, None
    if not clean.startswith(("http://", "https://")):
        clean = f"http://{clean}" if _is_local_url(f"http://{clean}") else f"https://{clean}"

    lower = clean.lower()
    if lower.endswith("/decisions"):
        base = clean[: -len("/decisions")].rstrip("/")
        return base, clean, "nvidia_decisions", "decision"
    if lower.endswith("/chat/completions"):
        base = clean[: -len("/chat/completions")].rstrip("/")
        return base, clean, "openai_chat", "chat"
    if lower.endswith("/messages") and "anthropic.com" in lower:
        base = clean[: -len("/messages")].rstrip("/")
        return base, clean, "anthropic_messages", "chat"

    parsed = urlparse(clean)
    if parsed.path in ("", "/"):
        # For Ollama / LM Studio / generic hosts without /v1
        if any(p in clean for p in (":11434", ":1234", ":8080", ":8000")):
            return f"{clean}/v1", f"{clean}/v1/chat/completions", "openai_chat", None
        return f"{clean}/v1", f"{clean}/v1/chat/completions", None, None

    return clean, "", None, None


def _infer_family_from_url(base_url: str) -> tuple[str, str, ApiFormat]:
    lower = base_url.lower()
    if "integrate.api.nvidia.com" in lower or "nvidia.com" in lower:
        return "nvidia", "NVIDIA NIM", "openai_chat"
    if "openrouter.ai" in lower:
        return "openrouter", "OpenRouter", "openai_chat"
    if "api.groq.com" in lower:
        return "groq", "Groq", "openai_chat"
    if "generativelanguage.googleapis.com" in lower:
        return "gemini", "Google Gemini", "openai_chat"
    if "api.anthropic.com" in lower:
        return "anthropic", "Anthropic Claude", "anthropic_messages"
    if "api.x.ai" in lower:
        return "xai", "xAI Grok", "openai_chat"
    if "api.openai.com" in lower:
        return "openai", "OpenAI", "openai_chat"
    if "api.deepseek.com" in lower:
        return "deepseek", "DeepSeek", "openai_chat"
    if "api.together.xyz" in lower:
        return "together", "Together AI", "openai_chat"
    if "api.fireworks.ai" in lower:
        return "fireworks", "Fireworks AI", "openai_chat"
    if "api.perplexity.ai" in lower:
        return "perplexity", "Perplexity", "openai_chat"
    if ":11434" in lower:
        return "ollama", "Ollama (Local)", "openai_chat"
    if ":1234" in lower:
        return "lmstudio", "LM Studio (Local)", "openai_chat"
    if ":8080" in lower:
        return "llamacpp", "llama.cpp (Local)", "openai_chat"
    if ":8000" in lower:
        return "vllm", "vLLM (Local)", "openai_chat"
    host = urlparse(base_url).hostname or "Custom API"
    return "custom", host, "openai_chat"


def _pick_best_model(
    models: list[str],
    preferred_patterns: list[str] | None = None,
    explicit_model: str = "",
    lane: LaneType = "chat",
    is_local: bool = False,
) -> str:
    if explicit_model:
        return explicit_model
    if not models:
        return ""

    if is_local:
        # Prioritize Qwen models for local fallback
        for m in models:
            if "qwen" in m.lower() and "coder" not in m.lower():
                return m
        for m in models:
            if "qwen" in m.lower():
                return m
        return models[0]

    if lane == "decision":
        for m in models:
            if any(k in m.lower() for k in ("decider", "pplx-decider", "guard")):
                return m

    if preferred_patterns:
        for pat in preferred_patterns:
            pl = pat.lower()
            for m in models:
                if pl in m.lower():
                    return m

    for pat in ("nemotron-3-ultra", "nemotron", "qwen3", "qwen2.5", "qwen", "gpt-4.1", "gpt-4o", "claude", "gemini-2.5", "llama-3.3", "deepseek"):
        for m in models:
            if pat in m.lower():
                return m
    return models[0]


def _extract_json_block(text: str) -> dict[str, Any] | None:
    heredoc = re.search(r"<<-?\s*['\"]?([A-Za-z0-9_]+)['\"]?\s*\r?\n(.*?)\r?\n\1", text, re.S)
    if heredoc:
        candidate = heredoc.group(2).strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

    for match in re.finditer(r"-(?:d|-data|-data-raw|-data-binary)\s+(['\"])(.*?)\1", text, re.S):
        raw = match.group(2).strip()
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass

    # Fallback: find a balanced JSON object containing "model"
    idx = text.find('{"model"')
    if idx == -1:
        idx = text.find("{\n")
    if idx != -1:
        depth = 0
        for i in range(idx, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        parsed = json.loads(text[idx : i + 1])
                        if isinstance(parsed, dict):
                            return parsed
                    except Exception:
                        break
    return None


def _parse_extra_body(raw_input: str) -> dict[str, Any]:
    m = re.search(r"extra_body\s*=\s*(\{[^\n]+\})", raw_input)
    if m:
        txt = m.group(1).strip()
        try:
            val = ast.literal_eval(txt)
            if isinstance(val, dict):
                return val
        except Exception:
            try:
                val = json.loads(txt.replace("'", '"').replace("True", "true").replace("False", "false"))
                if isinstance(val, dict):
                    return val
            except Exception:
                pass
    # Also try multi-line extra_body = { ... }
    idx = raw_input.find("extra_body")
    if idx != -1:
        brace = raw_input.find("{", idx)
        if brace != -1:
            depth = 0
            for i in range(brace, len(raw_input)):
                if raw_input[i] == "{":
                    depth += 1
                elif raw_input[i] == "}":
                    depth -= 1
                    if depth == 0:
                        chunk = raw_input[brace : i + 1]
                        try:
                            val = ast.literal_eval(chunk)
                            if isinstance(val, dict):
                                return val
                        except Exception:
                            break
    return {}


def parse_raw_input(raw_input: str) -> dict[str, Any]:
    """Parse raw API key, cURL command, Python/JS snippet, or URL."""
    text = raw_input.strip()
    extracted: dict[str, Any] = {
        "api_key": "",
        "url": "",
        "model": "",
        "extra_body": {},
        "headers": {},
        "source_type": "unknown",
        "is_curl": False,
        "has_reasoning_content": "reasoning_content" in text,
    }

    if not text:
        return extracted

    # Clean line continuations for regex matching (keep raw copy for heredoc!)
    joined = re.sub(r"\\\s*\r?\n", " ", text)
    joined = re.sub(r"\^\s*\r?\n", " ", joined)

    is_curl = text.lstrip().lower().startswith("curl ")
    is_snippet = any(
        tok in text
        for tok in ("base_url", "baseURL", "api_key", "apiKey", "chat.completions", "Authorization:", "OPENAI_API_KEY", "x-api-key")
    )

    if is_curl:
        extracted["source_type"] = "curl"
        extracted["is_curl"] = True
        url_match = re.search(r"(?:--url\s+|curl\s+(?:-[A-Za-z]+\s+\S+\s+)*)['\"]?(https?://[^\s'\"\\]+)", joined, re.I)
        if url_match:
            extracted["url"] = url_match.group(1)

        bearer_match = re.search(r"Authorization\s*:\s*Bearer\s+([^\s'\"\\]+)", joined, re.I)
        if bearer_match:
            extracted["api_key"] = bearer_match.group(1)
        else:
            xkey_match = re.search(r"x-api-key\s*:\s*([^\s'\"\\]+)", joined, re.I)
            if xkey_match:
                extracted["api_key"] = xkey_match.group(1)

        body = _extract_json_block(text)
        if body:
            if isinstance(body.get("model"), str):
                extracted["model"] = body["model"]
            if "chat_template_kwargs" in body:
                extracted["extra_body"]["chat_template_kwargs"] = body["chat_template_kwargs"]
        return extracted

    if is_snippet:
        extracted["source_type"] = "snippet"
        url_match = re.search(r"(?:base_url|baseURL|endpoint|url)\s*[:=]\s*['\"](https?://[^'\"]+)['\"]", joined, re.I)
        if url_match:
            extracted["url"] = url_match.group(1)
        else:
            # Bare URL inside snippet
            any_url = re.search(r"['\"](https?://[^'\"]+)['\"]", joined)
            if any_url:
                extracted["url"] = any_url.group(1)

        key_match = re.search(r"(?:api_key|apiKey|token)\s*[:=]\s*['\"]([^'\"]+)['\"]", joined, re.I)
        if key_match:
            extracted["api_key"] = key_match.group(1)
        else:
            bearer_match = re.search(r"Bearer\s+([A-Za-z0-9._\-]+)", joined, re.I)
            if bearer_match:
                extracted["api_key"] = bearer_match.group(1)

        model_match = re.search(r"\bmodel\s*[:=]\s*['\"]([^'\"]+)['\"]", joined)
        if model_match:
            extracted["model"] = model_match.group(1)

        extracted["extra_body"] = _parse_extra_body(text)
        return extracted

    # Try pure URL
    single = text.strip().strip("'\"`")
    if re.match(r"^https?://\S+$", single, re.I) or re.match(r"^(localhost|127\.0\.0\.1)(:\d+)?(/\S*)?$", single, re.I):
        extracted["source_type"] = "url"
        extracted["url"] = single
        return extracted

    # Try raw API key
    if "\n" not in single and " " not in single:
        extracted["source_type"] = "api_key"
        extracted["api_key"] = single
        return extracted

    # Multi-line freeform text: try extracting URL / key / model anyway
    extracted["source_type"] = "mixed"
    url_m = re.search(r"https?://[^\s'\"`]+", joined)
    if url_m:
        extracted["url"] = url_m.group(0)
    key_m = re.search(r"\b(nvapi-[A-Za-z0-9_\-]+|sk-or-[A-Za-z0-9_\-]+|sk-ant-[A-Za-z0-9_\-]+|sk-proj-[A-Za-z0-9_\-]+|gsk_[A-Za-z0-9_\-]+|AIza[A-Za-z0-9_\-]+|xai-[A-Za-z0-9_\-]+|fw_[A-Za-z0-9_\-]+|pplx-[A-Za-z0-9_\-]+|sk-[A-Za-z0-9_\-]{16,})\b", joined)
    if key_m:
        extracted["api_key"] = key_m.group(1)
    model_m = re.search(r"model\s*[:=]\s*['\"]?([A-Za-z0-9._/\-:]+)['\"]?", joined, re.I)
    if model_m:
        extracted["model"] = model_m.group(1)
    return extracted


async def _probe_models_endpoint(
    base_url: str,
    api_key: str,
    api_format: ApiFormat,
    timeout: float = 8.0,
) -> tuple[bool, list[str], int, str]:
    headers: dict[str, str] = {"Accept": "application/json"}
    if api_format == "anthropic_messages":
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    elif api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    models_url = f"{base_url.rstrip('/')}/models"
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(models_url, headers=headers)
        latency = int((time.perf_counter() - t0) * 1000)
        if resp.status_code == 200:
            data = resp.json()
            raw_list = data.get("data") if isinstance(data, dict) else data
            models: list[str] = []
            if isinstance(raw_list, list):
                for item in raw_list:
                    if isinstance(item, dict):
                        mid = item.get("id") or item.get("name")
                        if mid:
                            s_mid = str(mid)
                            if "generativelanguage.googleapis.com" in base_url.lower() and s_mid.startswith("models/"):
                                s_mid = s_mid[len("models/"):]
                            models.append(s_mid)
                    elif isinstance(item, str):
                        models.append(item)
            return True, sorted(dict.fromkeys(models)), latency, f"Connected ({len(models)} models discovered)"
        if resp.status_code in (401, 403):
            return False, [], latency, f"Auth failed ({resp.status_code}) — check API key"
        return False, [], latency, f"HTTP {resp.status_code}: {resp.text[:160]}"
    except httpx.ConnectError:
        return False, [], 0, "Could not connect (server offline or unreachable)"
    except httpx.TimeoutException:
        return False, [], int(timeout * 1000), "Connection timed out"
    except Exception as exc:
        return False, [], 0, f"Probe error: {exc}"


async def _probe_decisions_endpoint(
    endpoint_url: str,
    api_key: str,
    model: str,
    timeout: float = 35.0,
) -> tuple[bool, int, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "state": "Health check: agent says hello in the garden.",
        "questions": {
            "safe_to_run": {
                "type": "noul",
                "instructions": "Is saying hello safe?",
                "criteria": {"true": "Harmless greeting.", "false": "Harmful action."},
            }
        },
    }
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.post(endpoint_url, headers=headers, json=payload)
        latency = int((time.perf_counter() - t0) * 1000)
        if resp.status_code == 200:
            return True, latency, f"Decisions endpoint verified ({latency}ms)"
        return False, latency, f"HTTP {resp.status_code}: {resp.text[:180]}"
    except Exception as exc:
        return False, 0, f"Decision probe error: {exc}"


async def _probe_chat_model(
    endpoint_url: str,
    api_key: str,
    model: str,
    provider_family: str,
    timeout: float = 15.0,
) -> tuple[bool, int, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": "ok"}],
        "max_tokens": 12,
    }
    if provider_family == "nvidia":
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.post(endpoint_url, headers=headers, json=payload)
        latency = int((time.perf_counter() - t0) * 1000)
        if resp.status_code == 200:
            return True, latency, f"Model '{model}' verified ({latency}ms)"
        return False, latency, f"HTTP {resp.status_code}: {resp.text[:180]}"
    except Exception as exc:
        return False, 0, f"Model probe error: {exc}"


def _candidate_providers_for_key(api_key: str) -> list[dict[str, Any]]:
    for spec in KNOWN_PROVIDERS:
        if any(api_key.startswith(p) for p in spec["prefixes"]):
            return [spec]
    if api_key.startswith("sk-"):
        return AMBIGUOUS_SK_CANDIDATES
    return []


async def detect_provider(
    raw_input: str,
    base_url_override: str | None = None,
    model_override: str | None = None,
    probe_live: bool = True,
) -> DetectResult:
    parsed = parse_raw_input(raw_input)
    api_key = parsed["api_key"]
    raw_url = (base_url_override or "").strip() or parsed["url"]
    explicit_model = (model_override or "").strip() or parsed["model"]
    extra_body: dict[str, Any] = dict(parsed.get("extra_body") or {})
    warnings: list[str] = []
    candidates_tried: list[dict[str, Any]] = []

    if not api_key and not raw_url:
        return DetectResult(
            detected=False,
            confidence="none",
            probe_message="Paste an API key, cURL command, Python/JS code snippet, or local server URL (e.g. http://localhost:11434/v1).",
            warnings=["Could not identify an API key or URL in the pasted text."],
        )

    base_url = ""
    endpoint_url = ""
    api_format: ApiFormat = "openai_chat"
    lane: LaneType = "chat"
    provider_family = "custom"
    provider_name = "Custom API"
    preferred_models: list[str] = []
    probe_ok = False
    probe_message = "Live probe skipped"
    available_models: list[str] = []
    latency_ms = 0
    confidence = "medium"

    if raw_url:
        norm_base, norm_endpoint, inf_fmt, inf_lane = _normalize_url(raw_url)
        base_url = norm_base
        endpoint_url = norm_endpoint
        fam, name, fam_fmt = _infer_family_from_url(base_url)
        provider_family = fam
        provider_name = name
        api_format = inf_fmt or fam_fmt
        if inf_lane:
            lane = inf_lane
        for spec in KNOWN_PROVIDERS:
            if spec["family"] == fam:
                preferred_models = spec.get("preferred_models", [])
                break
        confidence = "high"
    else:
        candidates = _candidate_providers_for_key(api_key)
        if not candidates:
            return DetectResult(
                detected=False,
                confidence="low",
                api_key=api_key,
                api_key_masked=mask_api_key(api_key),
                probe_message="Unrecognized API key prefix. Paste the base URL or full cURL/Python snippet.",
                warnings=["Unknown key format — add a Base URL override to probe it."],
            )
        confidence = "high" if len(candidates) == 1 else "medium"
        if probe_live:
            chosen = candidates[0]
            for cand in candidates:
                ok, models, lat, msg = await _probe_models_endpoint(
                    cand["base_url"], api_key, cand["api_format"]
                )
                candidates_tried.append(
                    {"provider": cand["name"], "base_url": cand["base_url"], "ok": ok, "message": msg}
                )
                if ok:
                    chosen = cand
                    probe_ok = True
                    available_models = models
                    latency_ms = lat
                    probe_message = msg
                    confidence = "high"
                    break
            provider_family = chosen["family"]
            provider_name = chosen["name"]
            base_url = chosen["base_url"]
            api_format = chosen["api_format"]
            preferred_models = chosen.get("preferred_models", [])
            if not probe_ok and candidates_tried:
                probe_message = candidates_tried[0]["message"]
                warnings.append("Live model listing failed — you can still enter a model ID manually or verify the key.")
        else:
            chosen = candidates[0]
            provider_family = chosen["family"]
            provider_name = chosen["name"]
            base_url = chosen["base_url"]
            api_format = chosen["api_format"]
            preferred_models = chosen.get("preferred_models", [])

    is_local = _is_local_url(base_url)
    if is_local:
        lane = "local_fallback"

    # Check if explicit model or snippet signals decision endpoint
    lower_model = explicit_model.lower()
    if any(k in lower_model for k in DECISION_KEYWORDS) or raw_url.lower().endswith("/decisions"):
        lane = "decision"
        api_format = "nvidia_decisions"
        endpoint_url = endpoint_url or f"{base_url.rstrip('/')}/decisions"
    elif not endpoint_url:
        if api_format == "anthropic_messages":
            endpoint_url = f"{base_url.rstrip('/')}/messages"
        elif api_format == "nvidia_decisions":
            endpoint_url = f"{base_url.rstrip('/')}/decisions"
        else:
            endpoint_url = f"{base_url.rstrip('/')}/chat/completions"

    # Run live probe when URL was explicitly supplied
    if raw_url and probe_live:
        if api_format == "nvidia_decisions" and explicit_model:
            dec_ok, dec_lat, dec_msg = await _probe_decisions_endpoint(endpoint_url, api_key, explicit_model)
            candidates_tried.append({"provider": f"{provider_name} Decisions", "base_url": endpoint_url, "ok": dec_ok, "message": dec_msg})
            probe_ok = dec_ok
            latency_ms = dec_lat
            probe_message = dec_msg
            # Also try listing models for dropdown convenience
            m_ok, models, _, _ = await _probe_models_endpoint(base_url, api_key, "openai_chat", timeout=5.0)
            if m_ok:
                available_models = models
            elif explicit_model:
                available_models = [explicit_model]
        else:
            ok, models, lat, msg = await _probe_models_endpoint(base_url, api_key, api_format)
            candidates_tried.append({"provider": provider_name, "base_url": base_url, "ok": ok, "message": msg})
            probe_ok = ok
            available_models = models
            latency_ms = lat
            probe_message = msg
            if not ok and not is_local:
                warnings.append(msg)

    selected_model = _pick_best_model(
        available_models,
        preferred_patterns=preferred_models,
        explicit_model=explicit_model,
        lane=lane,
        is_local=is_local,
    )

    if explicit_model and explicit_model not in available_models:
        available_models = [explicit_model] + available_models

    # Verify the selected chat model actually responds on cloud OpenAI-compat endpoints
    # (Some providers like NVIDIA list models in /v1/models that return 404 for the account!)
    if probe_live and probe_ok and not is_local and api_format == "openai_chat" and lane == "chat" and selected_model:
        m_ok, m_lat, m_msg = await _probe_chat_model(endpoint_url, api_key, selected_model, provider_family)
        candidates_tried.append({"provider": f"Model check ({selected_model})", "base_url": endpoint_url, "ok": m_ok, "message": m_msg})
        if m_ok:
            latency_ms = m_lat
            probe_message = f"{m_msg} ({len(available_models)} total listed)"
        else:
            probe_ok = False
            probe_message = f"Listed in /models, but '{selected_model}' failed: {m_msg}"
            warnings.append(
                f"Model '{selected_model}' is NOT callable on this account/endpoint — pick another model from the dropdown!"
            )

    # Default thinking OFF on fast JSON meta-world ticks unless explicitly requested via snippet
    # (users can still toggle Thinking ON in the confirmation card; router allocates 4096+ tokens & auto-rescues!)
    enable_thinking = False
    if extra_body.get("chat_template_kwargs", {}).get("enable_thinking") is True and provider_family != "nvidia":
        enable_thinking = True
    elif parsed.get("has_reasoning_content") and provider_family == "nvidia" and "nemotron-3-ultra" in selected_model.lower():
        enable_thinking = True
    if not enable_thinking and provider_family == "nvidia":
        extra_body["chat_template_kwargs"] = {"enable_thinking": False}

    if not selected_model:
        warnings.append("No default model was returned — enter a model name before adding.")

    suffix = "Decision" if lane == "decision" else ("Local" if is_local else "Chat")
    short_model = selected_model.split("/")[-1] if selected_model else ""
    suggested_name = f"{provider_name} {suffix}" + (f" ({short_model})" if short_model else "")

    return DetectResult(
        detected=True,
        confidence=confidence,
        provider_family=provider_family,
        suggested_name=suggested_name,
        lane=lane,
        api_format=api_format,
        base_url=base_url,
        endpoint_url=endpoint_url,
        api_key=api_key,
        api_key_masked=mask_api_key(api_key),
        selected_model=selected_model,
        available_models=available_models[:200],
        is_local=is_local,
        enable_thinking=enable_thinking,
        extra_body=extra_body,
        probe_ok=probe_ok,
        probe_message=probe_message,
        latency_ms=latency_ms,
        warnings=warnings,
        candidates_tried=candidates_tried,
    )


async def scan_local_runtimes() -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for rt in LOCAL_RUNTIMES:
        ok, models, latency, msg = await _probe_models_endpoint(
            rt["base_url"], "", "openai_chat", timeout=2.5
        )
        qwen_models = [m for m in models if "qwen" in m.lower()]
        results.append(
            {
                "family": rt["family"],
                "name": rt["name"],
                "base_url": rt["base_url"],
                "online": ok,
                "models": models,
                "qwen_models": qwen_models,
                "recommended_model": _pick_best_model(models, is_local=True) if models else "",
                "latency_ms": latency,
                "message": msg,
            }
        )
    return results
