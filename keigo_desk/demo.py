"""Stateless hosted demo backend: server-side model secrets, zero server-stored user drafts."""
import os
import re
import threading
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone

from . import coach
from .coach import AppError, DEFAULT_MODEL, completion_url

UUID_PATTERN = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
NVIDIA_DEFAULT_ENDPOINT = "https://integrate.api.nvidia.com/v1"
NVIDIA_DEFAULT_MODEL = "z-ai/glm-5.3-flash"
NVIDIA_DEFAULT_LABEL = "GLM 5.3 Flash (NVIDIA)"
LLMJP_DEFAULT_ENDPOINT = "https://api.maas.mdx1.jp/v1"
LLMJP_DEFAULT_LABEL = "LLM-jp 4.1 33B Thinking"
MAX_DEMO_JOBS = 8
RATE_WINDOW_SECONDS = 600
DEFAULT_RATE_LIMIT = 15


def _profile(pid, label, model_name, endpoint, api_key, max_tokens=None, *,
             reasoning_effort=None, json_mode=False):
    name = coach.clean_text(model_name, 300, "invalid_model")
    clean_label = coach.clean_text(label, 300, "invalid_model")
    clean_endpoint = coach.clean_text(endpoint, 2048, "invalid_url")
    completion_url(clean_endpoint)
    key = coach.clean_text(api_key, 4096, "invalid_key")
    if any(not 33 <= ord(c) <= 126 for c in key):
        raise AppError("invalid_key")
    item = {"id": pid, "label": clean_label, "name": name, "endpoint": clean_endpoint, "api_key": key}
    if max_tokens:
        item["max_tokens"] = int(max_tokens)
    if reasoning_effort:
        item["reasoning_effort"] = reasoning_effort
    if json_mode:
        item["json_mode"] = True
    return item


def load_demo_profiles(env=None):
    env = os.environ if env is None else env
    profiles = OrderedDict()
    llmjp_key = (env.get("LLMJP_API_KEY") or "").strip()
    if llmjp_key:
        profiles["llmjp"] = _profile(
            "llmjp",
            env.get("LLMJP_LABEL") or LLMJP_DEFAULT_LABEL,
            env.get("LLMJP_MODEL") or DEFAULT_MODEL,
            env.get("LLMJP_ENDPOINT") or LLMJP_DEFAULT_ENDPOINT,
            llmjp_key,
            int(env["LLMJP_MAX_TOKENS"]) if env.get("LLMJP_MAX_TOKENS") else 8192,
        )
    nvidia_key = (env.get("NVIDIA_API_KEY") or env.get("NVIDIA") or "").strip()
    if nvidia_key:
        # GLM-5.3-Flash defaults to max reasoning effort, which can exhaust completion tokens.
        effort = (env.get("NVIDIA_REASONING_EFFORT") or "low").strip()
        profiles["nvidia"] = _profile(
            "nvidia",
            env.get("NVIDIA_LABEL") or NVIDIA_DEFAULT_LABEL,
            env.get("NVIDIA_MODEL") or NVIDIA_DEFAULT_MODEL,
            env.get("NVIDIA_ENDPOINT") or NVIDIA_DEFAULT_ENDPOINT,
            nvidia_key,
            int(env.get("NVIDIA_MAX_TOKENS") or 4096),
            reasoning_effort=effort if effort != "none" else None,
            json_mode=env.get("NVIDIA_JSON_MODE", "1").strip() != "0",
        )
    return profiles


class DemoService:
    def __init__(self, profiles, *, rate_limit=DEFAULT_RATE_LIMIT, window=RATE_WINDOW_SECONDS,
                 max_jobs=MAX_DEMO_JOBS):
        if not profiles:
            raise ValueError("Public demo requires NVIDIA_API_KEY or LLMJP_API_KEY.")
        self._profiles = OrderedDict(profiles)
        self._rate_limit = rate_limit
        self._window = window
        self._max_jobs = max_jobs
        self._in_flight = 0
        self._hits = OrderedDict()
        self._lock = threading.Lock()

    def public_state(self):
        first = next(iter(self._profiles))
        return {
            "demo": True,
            "preferences": {"ui": "en", "explanation": "en", "level": "customer", "active_model": first},
            "models": [{"id": p["id"], "name": p["label"]} for p in self._profiles.values()],
        }

    def _acquire(self, client_ip):
        now = time.monotonic()
        cutoff = now - self._window
        with self._lock:
            if self._in_flight >= self._max_jobs:
                raise AppError("model_busy", 429)
            bucket = self._hits.get(client_ip)
            if bucket is not None:
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()
                self._hits.move_to_end(client_ip)
            else:
                bucket = deque()
                self._hits[client_ip] = bucket
                if len(self._hits) > 4096:
                    self._hits.popitem(last=False)
            if len(bucket) >= self._rate_limit:
                raise AppError("model_busy", 429)
            bucket.append(now)
            self._in_flight += 1

    def _release(self):
        with self._lock:
            self._in_flight -= 1

    def correct(self, client_ip, body):
        cid = body.get("id")
        if not isinstance(cid, str) or not re.fullmatch(UUID_PATTERN, cid):
            raise AppError("invalid_value")
        draft = coach.clean_text(body.get("draft"), coach.MAX_DRAFT, "invalid_draft", trim=False)
        subject = coach.clean_text(body.get("subject", ""), 300, "invalid_subject", required=False)
        level, language = body.get("level"), body.get("explanation")
        if (not isinstance(level, str) or level not in coach.LEVELS
                or not isinstance(language, str) or language not in coach.LANGUAGES):
            raise AppError("invalid_value")
        mid = body.get("model")
        profile = self._profiles.get(mid) if isinstance(mid, str) else None
        if profile is None:
            raise AppError("no_model", 404)
        self._acquire(client_ip or "unknown")
        try:
            result = coach.correct(profile, draft, subject, level, language)
        finally:
            self._release()
        return {
            "id": cid,
            "created": datetime.now(timezone.utc).isoformat(),
            "model": profile["label"],
            "level": level,
            "subject": subject,
            "original": draft,
            "corrected": result["corrected"],
            "changes": result["changes"],
            "advice": result["advice"],
            "diff": coach.diff_ops(draft, result["corrected"]),
        }
