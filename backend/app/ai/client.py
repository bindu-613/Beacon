from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import TypeVar

import httpx

from app.ai.base import LLMError, LLMProvider, LLMResponse
from app.core.config import Settings

logger = logging.getLogger("incident_tracker.llm")

ANTHROPIC_VERSION = "2023-06-01"

DEFAULT_MODELS: dict[str, str] = {
    "anthropic": "claude-3-5-haiku-latest",
    "openai": "gpt-4o-mini",
    "bedrock": "anthropic.claude-3-5-haiku-20241022-v1:0",
    "mock": "mock-local",
}

DEFAULT_BASE_URLS: dict[str, str] = {
    "anthropic": "https://api.anthropic.com",
    "openai": "https://api.openai.com",
}

_RETRYABLE_STATUS = {408, 409, 425, 429}

T = TypeVar("T")


class _HTTPProvider:
    """Shared request handling for the HTTP-backed providers."""

    name = "http"
    model = "unknown"

    def __init__(self, *, model: str, api_key: str | None, base_url: str, timeout: float) -> None:
        self.model = model
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    def _headers(self) -> dict[str, str]:
        raise NotImplementedError

    def _payload(self, *, system: str, prompt: str, max_tokens: int) -> dict[str, object]:
        raise NotImplementedError

    def _endpoint(self) -> str:
        raise NotImplementedError

    def _parse(self, data: dict) -> LLMResponse:
        raise NotImplementedError

    def complete(self, *, system: str, prompt: str, max_tokens: int) -> LLMResponse:
        if not self._api_key:
            raise LLMError(
                f"{self.name} provider is not configured: set LLM_API_KEY or "
                f"{self.name.upper()}_API_KEY",
                retryable=False,
            )

        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(
                    f"{self._base_url}{self._endpoint()}",
                    headers=self._headers(),
                    json=self._payload(system=system, prompt=prompt, max_tokens=max_tokens),
                )
        except httpx.TimeoutException as exc:
            raise LLMError(f"{self.name} request timed out") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"{self.name} request failed: {exc}") from exc

        if response.status_code >= 400:
            retryable = response.status_code in _RETRYABLE_STATUS or response.status_code >= 500
            # Response bodies can echo prompts, so only the status code is kept.
            raise LLMError(
                f"{self.name} returned HTTP {response.status_code}", retryable=retryable
            )

        try:
            return self._parse(response.json())
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"{self.name} returned an unexpected response shape") from exc


class AnthropicProvider(_HTTPProvider):
    name = "anthropic"

    def _endpoint(self) -> str:
        return "/v1/messages"

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self._api_key or "",
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

    def _payload(self, *, system: str, prompt: str, max_tokens: int) -> dict[str, object]:
        return {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": 0,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
        }

    def _parse(self, data: dict) -> LLMResponse:
        blocks = data.get("content") or []
        text = "".join(
            block.get("text", "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )
        usage = data.get("usage") or {}
        return LLMResponse(
            text=text,
            model=str(data.get("model") or self.model),
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
        )


class OpenAIProvider(_HTTPProvider):
    name = "openai"

    def _endpoint(self) -> str:
        return "/v1/chat/completions"

    def _headers(self) -> dict[str, str]:
        return {
            "authorization": f"Bearer {self._api_key}",
            "content-type": "application/json",
        }

    def _payload(self, *, system: str, prompt: str, max_tokens: int) -> dict[str, object]:
        return {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        }

    def _parse(self, data: dict) -> LLMResponse:
        choices = data.get("choices") or []
        message = choices[0].get("message") or {}
        usage = data.get("usage") or {}
        return LLMResponse(
            text=message.get("content") or "",
            model=str(data.get("model") or self.model),
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
        )


class BedrockProvider:
    """AWS Bedrock via the optional ``boto3`` extra."""

    name = "bedrock"

    def __init__(self, *, model: str, region: str, timeout: float) -> None:
        self.model = model
        self._region = region
        self._timeout = timeout

    def _client(self):
        try:
            import boto3  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - depends on optional extra
            raise LLMError(
                "bedrock provider requires boto3: pip install 'incident-tracker-backend[bedrock]'",
                retryable=False,
            ) from exc

        return boto3.client(
            "bedrock-runtime",
            region_name=self._region,
            config=_botocore_config(self._timeout),
        )

    def complete(self, *, system: str, prompt: str, max_tokens: int) -> LLMResponse:
        client = self._client()
        try:
            response = client.converse(
                modelId=self.model,
                system=[{"text": system}],
                messages=[{"role": "user", "content": [{"text": prompt}]}],
                inferenceConfig={"maxTokens": max_tokens, "temperature": 0},
            )
        except Exception as exc:  # boto3 raises a wide tree of client errors
            raise LLMError(f"bedrock request failed: {type(exc).__name__}") from exc

        content = (response.get("output") or {}).get("message", {}).get("content") or []
        text = "".join(block.get("text", "") for block in content if isinstance(block, dict))
        usage = response.get("usage") or {}
        return LLMResponse(
            text=text,
            model=self.model,
            input_tokens=usage.get("inputTokens"),
            output_tokens=usage.get("outputTokens"),
        )


def _botocore_config(timeout: float):
    from botocore.config import Config  # type: ignore[import-not-found]

    return Config(connect_timeout=timeout, read_timeout=timeout, retries={"max_attempts": 1})


class MockProvider:
    """Deterministic offline provider, so the feature works without API keys."""

    name = "mock"

    def __init__(self, model: str = DEFAULT_MODELS["mock"]) -> None:
        self.model = model

    def complete(self, *, system: str, prompt: str, max_tokens: int) -> LLMResponse:
        # The task marker lives in the system prompt; accept it in either field.
        # The mock must never masquerade as an analysis: its reply says plainly
        # that no model was called, and the UI labels the panel as demo mode.
        if "TASK: root_cause" in system or "TASK: root_cause" in prompt:
            payload = {
                "likely_cause": (
                    "Demo mode: no LLM provider is configured, so no root cause analysis was "
                    "performed. Set LLM_PROVIDER plus an API key to have a model reason over the "
                    "incident and its notes."
                ),
                "confidence": 0.0,
                "evidence": [
                    "Placeholder produced by the offline mock provider",
                    "The incident description and notes were not sent to any model",
                ],
                "next_steps": [
                    "Configure LLM_PROVIDER (anthropic, openai or bedrock) with an API key",
                    "Regenerate this analysis once a provider is configured",
                ],
            }
        else:
            payload = {
                "summary": (
                    "Demo mode: no LLM provider is configured, so this is a placeholder rather than "
                    "a summary of the incident. Set LLM_PROVIDER plus an API key to have a model "
                    "read the description and timeline."
                ),
                "key_points": [
                    "Placeholder produced by the offline mock provider",
                    "The incident description and notes were not sent to any model",
                    "Configure LLM_PROVIDER=anthropic|openai|bedrock to generate real insights",
                ],
            }
        text = json.dumps(payload)
        return LLMResponse(
            text=text,
            model=self.model,
            input_tokens=len(prompt) // 4,
            output_tokens=len(text) // 4,
        )


def build_provider(settings: Settings) -> LLMProvider:
    """Instantiate the provider selected by ``LLM_PROVIDER``."""
    provider = settings.llm_provider.strip().lower()
    model = settings.llm_model or DEFAULT_MODELS.get(provider, "unknown")
    timeout = settings.llm_timeout_seconds

    if provider == "mock":
        return MockProvider(model=model)
    if provider == "anthropic":
        return AnthropicProvider(
            model=model,
            api_key=settings.llm_api_key or settings.anthropic_api_key,
            base_url=settings.llm_base_url or DEFAULT_BASE_URLS["anthropic"],
            timeout=timeout,
        )
    if provider == "openai":
        return OpenAIProvider(
            model=model,
            api_key=settings.llm_api_key or settings.openai_api_key,
            base_url=settings.llm_base_url or DEFAULT_BASE_URLS["openai"],
            timeout=timeout,
        )
    if provider == "bedrock":
        return BedrockProvider(model=model, region=settings.aws_region, timeout=timeout)

    raise LLMError(
        f"unknown LLM_PROVIDER '{settings.llm_provider}'; "
        "expected one of: mock, anthropic, openai, bedrock",
        retryable=False,
    )


def log_llm_call(
    *,
    provider: str,
    model: str,
    extra: dict[str, object],
    attempts: int,
    latency_ms: float,
    success: bool,
    response: LLMResponse | None = None,
    error: str | None = None,
) -> None:
    """Emit exactly one structured line per LLM call (never prompts or keys)."""
    payload: dict[str, object] = {
        "event": "llm_call",
        "provider": provider,
        "model": model,
        "attempts": attempts,
        "latency_ms": latency_ms,
        "success": success,
        "input_tokens": response.input_tokens if response else None,
        "output_tokens": response.output_tokens if response else None,
    }
    payload.update(extra)

    if success:
        logger.info("llm call completed", extra=payload)
    else:
        payload["error"] = (error or "unknown error")[:300]
        logger.warning("llm call failed", extra=payload)


def complete_with_retry(
    provider: LLMProvider,
    *,
    system: str,
    prompt: str,
    max_tokens: int,
    settings: Settings,
    extra: dict[str, object],
    parse: Callable[[LLMResponse], T] | None = None,
) -> LLMResponse:
    """Call the provider, retrying once on timeouts/5xx/invalid payloads.

    Logs a single line per call (not per attempt). Raises :class:`LLMError`
    when every attempt fails.
    """
    attempts = 0
    started = time.perf_counter()
    last_error: LLMError | None = None

    while attempts <= settings.llm_max_retries:
        attempts += 1
        response: LLMResponse | None = None
        try:
            response = provider.complete(system=system, prompt=prompt, max_tokens=max_tokens)
            if parse is not None:
                parse(response)
        except LLMError as exc:
            last_error = exc
            if not exc.retryable or attempts > settings.llm_max_retries:
                break
            continue
        except Exception as exc:  # noqa: BLE001 - a provider bug must not 500 the request
            last_error = LLMError(f"{provider.name} provider raised {type(exc).__name__}")
            break
        else:
            log_llm_call(
                provider=provider.name,
                model=provider.model,
                extra=extra,
                attempts=attempts,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
                success=True,
                response=response,
            )
            return response

    log_llm_call(
        provider=provider.name,
        model=provider.model,
        extra=extra,
        attempts=attempts,
        latency_ms=round((time.perf_counter() - started) * 1000, 2),
        success=False,
        error=str(last_error),
    )
    raise LLMError(
        str(last_error) or "llm call failed", retryable=False
    )
