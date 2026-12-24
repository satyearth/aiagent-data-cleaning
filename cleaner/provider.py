"""Opt-in provider boundary. Previewed requests never contain free-form chat or records."""

import ipaddress
import json
import re
import socket
import time
from threading import Event
from typing import Literal
from urllib.parse import urlsplit

import httpx
from openai import OpenAI
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from cleaner.config import Settings
from cleaner.profiling import Profile

type Topic = Literal["duplicates", "missing", "summary"]


class Advice(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    topic: Topic


def advice_body(settings: Settings, stats: Profile) -> dict:
    return {
        "model": settings.model,
        "messages": [
            {
                "role": "system",
                "content": "Choose the most important true data quality issue to review. "
                'Return only JSON like {"topic":"duplicates"} or {"topic":"missing"}. '
                'If both are false return {"topic":"summary"}.',
            },
            {
                "role": "user",
                "content": json.dumps(
                    {"duplicates": stats.duplicates > 0, "missing": stats.missing > 0}
                ),
            },
        ],
        "max_tokens": 64,
    }


def request_advice(settings: Settings, stats: Profile) -> Topic | None:
    if not settings.configured or settings.provider != "NVIDIA":
        return None
    flags = {"duplicates": stats.duplicates > 0, "missing": stats.missing > 0}
    try:
        with OpenAI(
            base_url="https://integrate.api.nvidia.com/v1",
            api_key=settings.api_key.get_secret_value(),
            max_retries=0,
            timeout=settings.timeout,
            http_client=httpx.Client(trust_env=False, follow_redirects=False),
        ) as client:
            response = client.chat.completions.create(**advice_body(settings, stats))
        topic = Advice.model_validate_json(response.choices[0].message.content or "").topic
    except Exception:
        # SDK failures and malformed responses can contain headers or model text.
        return None
    if topic == "summary":
        return topic if not any(flags.values()) else None
    return topic if flags[topic] else None


class Capabilities(BaseModel, frozen=True):
    label: str
    base: str
    local: bool = False
    discovery: bool = True
    token_field: Literal["max_tokens", "max_completion_tokens"]


def _api(
    label: str, url: str, modern: bool = False, local: bool = False, discovery: bool = True
) -> Capabilities:
    return Capabilities(
        label=label,
        base=url,
        local=local,
        discovery=discovery,
        token_field="max_completion_tokens" if modern else "max_tokens",
    )


PROVIDERS = {
    "OPENAI": _api("OpenAI", "https://api.openai.com/v1", True),
    "GEMINI": _api("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai"),
    "ANTHROPIC": _api("Anthropic Claude", "https://api.anthropic.com/v1"),
    "NVIDIA": _api("NVIDIA NIM", "https://integrate.api.nvidia.com/v1"),
    "DEEPSEEK": _api("DeepSeek", "https://api.deepseek.com"),
    "XAI": _api("xAI Grok", "https://api.grok.com/v1", True),
    "GROQ": _api("Groq", "https://api.groq.com/openai/v1", True),
    "MISTRAL": _api("Mistral AI", "https://api.mistral.ai/v1"),
    "OPENROUTER": _api("OpenRouter", "https://openrouter.ai/api/v1"),
    "TOGETHER": _api("Together AI", "https://api.together.ai/v1"),
    "CEREBRAS": _api("Cerebras", "https://api.cerebras.ai/v1", True),
    "HF": _api("Hugging Face", "https://router.huggingface.co/v1"),
    "AZURE": _api("Azure OpenAI", "", True, discovery=False),
    "OLLAMA": _api("Ollama", "http://127.0.0.1:11434/v1", local=True),
    "LM_STUDIO": _api("LM Studio", "http://127.0.0.1:1234/v1", local=True),
    "CUSTOM": _api("Custom OpenAI-compatible", ""),
}


class ModelInfo(BaseModel, frozen=True):
    id: str = Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9._:/@+-]{0,255}$")
    chat: bool | None = None


class ProviderError(BaseModel, frozen=True):
    code: Literal[
        "authentication",
        "configuration",
        "timeout",
        "rate limit",
        "connection",
        "malformed response",
        "cancelled",
        "request rejected",
        "consent",
        "model",
    ]


class Unavailable(Exception):
    def __init__(self, code: str):
        self.error = ProviderError.model_validate({"code": code})
        super().__init__(f"Provider unavailable ({self.error.code}).")


class SafeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


type Issue = Literal["mixed", "spacing", "case", "invalid", "ambiguous", "skew", "placeholder"]


class Metric(SafeModel):
    column: int
    kind: Literal["empty", "identifier", "numerical", "categorical", "date", "unavailable"]
    missing: int
    outliers: int | None
    issues: tuple[Issue, ...]


class Choice(SafeModel):
    operation: Literal[
        "trim", "collapse_spaces", "mean", "median", "mode", "datetime", "snake_case", "numeric"
    ]
    column: int = Field(ge=0, le=2000)


type Goal = Literal["general", "missing", "dates", "sql", "power_bi", "text"]


class PlanningRequest(SafeModel):
    version: int
    goal: Goal
    rows: int
    columns: int
    duplicates: int
    missing: int
    metrics: tuple[Metric, ...] = Field(max_length=40)
    options: tuple[Choice, ...] = Field(max_length=32)


class Selection(SafeModel):
    version: int
    steps: tuple[Choice, ...] = Field(min_length=1, max_length=10)


class Reply(SafeModel):
    content: SecretStr


class Preview(SafeModel):
    endpoint: str
    body: str
    provider: str


def endpoint(settings: Settings) -> str:
    spec = PROVIDERS.get(settings.provider)
    if not spec:
        raise Unavailable("configuration")
    url = (settings.base_url or spec.base).rstrip("/")
    if spec.base and not spec.local:
        if url != spec.base:
            raise Unavailable("configuration")
        return url
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        raise Unavailable("configuration") from None
    if (
        not host
        or not url.isascii()
        or re.search(r"[\s\\?#@%]", url)
        or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*", parts.path)
    ):
        raise Unavailable("configuration")
    if spec.local:
        if (
            host not in {"127.0.0.1", "localhost", "::1"}
            or parts.scheme not in {"http", "https"}
            or parts.path != "/v1"
            or not port
            or port < 1024
        ):
            raise Unavailable("configuration")
        address = "[::1]" if host == "::1" else "127.0.0.1"
        return f"{parts.scheme}://{address}:{port}/v1"
    if (
        parts.scheme != "https"
        or port not in {None, 443}
        or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", host)
    ):
        raise Unavailable("configuration")
    if settings.provider == "AZURE" and not (
        re.fullmatch(r"[a-z0-9-]+\.openai\.azure\.com", host) and parts.path == "/openai/v1"
    ):
        raise Unavailable("configuration")
    return url


class PublicTransport(httpx.HTTPTransport):
    """Connect to a checked public IP while retaining the original TLS name and Host."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        ips = [ipaddress.ip_address(str(a[4][0])) for a in answers]
        if not ips or any(
            not ip.is_global
            or ip.is_multicast
            or (
                isinstance(ip, ipaddress.IPv6Address)
                and (
                    ip.ipv4_mapped
                    or ip.sixtofour
                    or ip.teredo
                    or ip in ipaddress.ip_network("64:ff9b::/96")
                )
            )
            for ip in ips
        ):
            raise Unavailable("configuration")
        request.extensions["sni_hostname"] = host
        request.url = request.url.copy_with(host=str(ips[0]))
        return super().handle_request(request)


INSTRUCTION = (
    "Select up to 10 justified options in order. Return only JSON "
    '{"version":<given version>,"steps":[{"operation":<allowed name>,"column":<given number>}]} . '
    "Choose at most one imputation per column. No other keys, code or explanations."
)


def _extract_json_text(text: str) -> str:
    """Strip <think> blocks and markdown code fences from reasoning-model replies."""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
    return cleaned


class Provider:
    """A client belongs to one saved configuration in one chat. No shared secret cache."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.base = endpoint(settings)
        self.spec = PROVIDERS[settings.provider]
        self.models: tuple[ModelInfo, ...] = ()
        self.expires = 0.0

    def get_capabilities(self) -> Capabilities:
        return self.spec

    def _send(self, url: str, body: str | None = None, cancel: Event | None = None) -> object:
        cfg = self.settings
        key = cfg.api_key.get_secret_value()
        if (not key and not self.spec.local) or self._secret_in(url):
            raise Unavailable("configuration")
        headers = {"Content-Type": "application/json", "Accept-Encoding": "identity"}
        if cfg.provider == "ANTHROPIC":
            headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        elif cfg.provider == "GEMINI" and body is None:
            headers["x-goog-api-key"] = key
        elif cfg.provider == "AZURE":
            headers["api-key"] = key
        elif key:
            headers["Authorization"] = "Bearer " + key
        stop = cancel or Event()
        for attempt in range(cfg.retries + 1):
            if stop.is_set():
                raise Unavailable("cancelled")
            delay = 0.4 * 2**attempt
            retry = True
            try:
                transport = (
                    PublicTransport(trust_env=False)
                    if cfg.provider in {"CUSTOM", "AZURE"}
                    else None
                )
                with (
                    httpx.Client(
                        timeout=cfg.timeout,
                        trust_env=False,
                        follow_redirects=False,
                        transport=transport,
                    ) as client,
                    client.stream(
                        "GET" if body is None else "POST", url, content=body, headers=headers
                    ) as response,
                ):
                    status = response.status_code
                    if status == 200:
                        if response.headers.get("content-encoding", "identity") != "identity":
                            raise Unavailable("malformed response")
                        data = bytearray()
                        for chunk in response.iter_bytes(chunk_size=16384):
                            if stop.is_set():
                                raise Unavailable("cancelled")
                            data.extend(chunk)
                            if len(data) > (4_000_000 if body is None else 131072):
                                raise Unavailable("malformed response")
                        return json.loads(data)
                    if status in (401, 403):
                        raise Unavailable("authentication")
                    if status not in {408, 429, 500, 502, 503, 504}:
                        raise Unavailable("request rejected")
                    failure = "rate limit" if status == 429 else "connection"
                    wait = response.headers.get("Retry-After", "")
                    if wait:
                        retry = wait.isdecimal() and len(wait) < 3 and int(wait) <= 5
                        if retry:
                            delay = max(delay, int(wait))
            except Unavailable:
                raise
            except httpx.TimeoutException:
                failure = "timeout"
            except (OSError, httpx.TransportError):
                failure = "connection"
            except Exception:
                raise Unavailable("malformed response") from None
            if not retry or attempt >= cfg.retries:
                raise Unavailable(failure)
            stop.wait(delay)
        raise Unavailable("connection")

    def list_models(self, *, refresh: bool = False) -> tuple[ModelInfo, ...]:
        if not self.spec.discovery:
            raise Unavailable("configuration")
        if not refresh and time.monotonic() < self.expires:
            return self.models
        gemini = self.settings.provider == "GEMINI"
        base = self.base.removesuffix("/openai") if gemini else self.base
        data = self._send(base + "/models")
        items = (
            data
            if isinstance(data, list) and self.settings.provider == "TOGETHER"
            else (data.get("models" if gemini else "data") if isinstance(data, dict) else None)
        )
        if not isinstance(items, list):
            raise Unavailable("malformed response")
        models = []
        for row in items[:1000]:
            if not isinstance(row, dict):
                continue
            name = row.get("name" if gemini else "id")
            if not isinstance(name, str) or self._secret_in(name):
                continue
            kind = row.get("type")
            try:
                models.append(
                    ModelInfo(
                        id=name.removeprefix("models/") if gemini else name,
                        chat=False if kind in ("embedding", "image", "audio", "rerank") else None,
                    )
                )
            except ValueError:
                continue
        if not models:
            raise Unavailable("malformed response")
        self.models = tuple(models)
        self.expires = time.monotonic() + 300
        return self.models

    def _secret_in(self, text: str) -> bool:
        key = self.settings.api_key.get_secret_value()
        return bool(key and key in text)

    def preview(self, request: PlanningRequest | None = None) -> Preview:
        model = self.settings.model
        if not self.settings.configured or self._secret_in(model) or self._secret_in(self.base):
            raise Unavailable("configuration")
        try:
            ModelInfo(id=model)
        except ValueError:
            raise Unavailable("model") from None
        if any(m.id == model and m.chat is False for m in self.models) or (
            self.settings.provider == "OLLAMA" and model.lower().endswith((":cloud", "-cloud"))
        ):
            raise Unavailable("model")
        prompt = INSTRUCTION + "\n" + request.model_dump_json() if request else "Reply with OK."
        body: dict[str, object] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            self.spec.token_field: 1024 if request else 256,
        }
        route = "/messages" if self.settings.provider == "ANTHROPIC" else "/chat/completions"
        if self.settings.provider == "OPENROUTER":
            body["provider"] = {"allow_fallbacks": False}
        if self.settings.provider == "NVIDIA":
            body["chat_template_kwargs"] = {"enable_thinking": False}
        return Preview(
            provider=self.settings.provider,
            endpoint=self.base + route,
            body=json.dumps(body, ensure_ascii=True, separators=(",", ":")),
        )

    def generate_response(
        self, request: PlanningRequest | None, approved: Preview, cancel: Event | None = None
    ) -> Reply:
        actual = self.preview(request)
        if approved != actual:
            raise Unavailable("consent")
        data = self._send(actual.endpoint, actual.body, cancel)
        try:
            if not isinstance(data, dict):
                raise ValueError
            if self.settings.provider == "ANTHROPIC":
                text = next(item["text"] for item in data["content"] if item["type"] == "text")
            else:
                text = data["choices"][0]["message"]["content"]
            if (
                not isinstance(text, str)
                or not text.strip()
                or len(text) > 16000
                or self._secret_in(text)
            ):
                raise ValueError
            return Reply(content=SecretStr(_extract_json_text(text) if request else text))
        except Exception:
            raise Unavailable("malformed response") from None

    def test_connection(self) -> bool:
        self.generate_response(None, self.preview())
        return True

    def generate_structured_plan(
        self, request: PlanningRequest, approved: Preview, cancel: Event | None = None
    ) -> Selection:
        reply = self.generate_response(request, approved, cancel)
        try:
            result = Selection.model_validate_json(reply.content.get_secret_value())
            if result.version != request.version or any(
                c not in request.options for c in result.steps
            ):
                raise ValueError
            return result
        except ValueError:
            raise Unavailable("malformed response") from None
