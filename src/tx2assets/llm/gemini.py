"""Google Gemini LLMClient implementation using the google-genai SDK."""

from __future__ import annotations

import logging
import random
import re
import time
from typing import Any

from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from tx2assets.config import DEFAULT_LLM_MODEL, redact_secret
from tx2assets.llm.base import (
    BatchExtractionResponse,
    LLMAuthError,
    LLMError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    SegmentExtraction,
)
from tx2assets.prompts import SYSTEM_PROMPT, build_user_prompt
from tx2assets.segmenter import SegmentDraft

logger = logging.getLogger("tx2assets")

_RETRY_DELAY_RE = re.compile(r"(\d+(?:\.\d+)?)s")


def _extract_retry_delay_s(exc: errors.APIError) -> float | None:
    """Extract server-advised retry delay in seconds from headers or error details."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers and hasattr(headers, "get"):
        retry_after = headers.get("retry-after") or headers.get("Retry-After")
        if retry_after is not None:
            try:
                return max(0.0, float(retry_after))
            except (TypeError, ValueError):
                pass

    details = getattr(exc, "details", None)
    if isinstance(details, dict):
        error_obj = details.get("error", details)
        if isinstance(error_obj, dict):
            detail_list = error_obj.get("details")
            if isinstance(detail_list, list):
                for item in detail_list:
                    if isinstance(item, dict) and "retryDelay" in item:
                        match = _RETRY_DELAY_RE.search(str(item["retryDelay"]))
                        if match:
                            return max(0.0, float(match.group(1)))
    return None


def _is_auth_error(exc: errors.APIError) -> bool:
    return exc.code in (401, 403) or exc.status in ("UNAUTHENTICATED", "PERMISSION_DENIED")


def _is_rate_limit_error(exc: errors.APIError) -> bool:
    return exc.code == 429 or exc.status == "RESOURCE_EXHAUSTED"


def _is_retryable_api_error(exc: errors.APIError) -> bool:
    return exc.code is not None and (500 <= exc.code < 600 or exc.code in (408, 409))


class GeminiClient:
    """Gemini-backed LLMClient with structured JSON output, batching, and retries."""

    def __init__(
        self,
        *,
        model: str = DEFAULT_LLM_MODEL,
        api_key: str,
        max_retries: int = 4,
        batch_size: int = 5,
        temperature: float = 0.1,
        base_delay_s: float = 1.0,
        max_delay_s: float = 60.0,
        timeout_s: float | None = 30.0,
        client: Any | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LLMAuthError("GEMINI_API_KEY is required.")
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1.")
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0.")
        if not 0.0 <= temperature <= 0.2:
            raise ValueError("temperature must be between 0.0 and 0.2 for deterministic output.")

        self.model = model
        self._api_key = api_key.strip()
        self.max_retries = max_retries
        self.batch_size = batch_size
        self.temperature = temperature
        self.base_delay_s = base_delay_s
        self.max_delay_s = max_delay_s
        self.timeout_s = timeout_s
        if client is not None:
            self._client = client
        else:
            http_options = (
                types.HttpOptions(timeout=int(timeout_s * 1000)) if timeout_s is not None else None
            )
            self._client = genai.Client(api_key=self._api_key, http_options=http_options)

    def __repr__(self) -> str:
        return (
            f"GeminiClient(model={self.model!r}, batch_size={self.batch_size}, "
            f"max_retries={self.max_retries})"
        )

    def _compute_delay(self, attempt: int, retry_after: float | None = None) -> float:
        exp_delay = min(self.max_delay_s, self.base_delay_s * (2**attempt))
        jitter = random.uniform(0.0, 0.25 * exp_delay)
        computed = exp_delay + jitter
        if retry_after is not None:
            return min(self.max_delay_s, max(computed, retry_after))
        return min(self.max_delay_s, computed)

    def _safe_error_text(self, exc: Exception) -> str:
        raw = getattr(exc, "message", None) or str(exc)
        return redact_secret(str(raw), self._api_key)

    def _parse_and_align(
        self, raw_text: str | None, batch: list[SegmentDraft]
    ) -> list[SegmentExtraction]:
        if not raw_text or not raw_text.strip():
            raise LLMInvalidResponseError("Empty response text from Gemini.")

        try:
            parsed = BatchExtractionResponse.model_validate_json(raw_text)
        except ValidationError as exc:
            raise LLMInvalidResponseError(
                redact_secret(f"Malformed JSON or schema mismatch: {exc}", self._api_key)
            ) from exc

        by_id: dict[str, SegmentExtraction] = {}
        for item in parsed.segments:
            if item.segment_id in by_id:
                raise LLMInvalidResponseError(
                    f"Duplicate segment_id {item.segment_id!r} in Gemini response."
                )
            by_id[item.segment_id] = item

        missing = [seg.id for seg in batch if seg.id not in by_id]
        if missing:
            raise LLMInvalidResponseError(
                f"Gemini response missing segment_id(s): {', '.join(missing)}"
            )

        return [by_id[seg.id] for seg in batch]

    def _extract_batch(self, batch: list[SegmentDraft]) -> list[SegmentExtraction]:
        prompt = build_user_prompt(batch)
        gen_config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=self.temperature,
            response_mime_type="application/json",
            response_json_schema=BatchExtractionResponse.model_json_schema(),
        )

        total_attempts = self.max_retries + 1
        for attempt in range(total_attempts):
            start = time.monotonic()
            try:
                response = self._client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=gen_config,
                )
                elapsed = time.monotonic() - start
                logger.debug(
                    "Gemini call model=%s batch_size=%d attempt=%d/%d latency_s=%.3f",
                    self.model,
                    len(batch),
                    attempt + 1,
                    total_attempts,
                    elapsed,
                )
                return self._parse_and_align(getattr(response, "text", None), batch)
            except errors.APIError as exc:
                elapsed = time.monotonic() - start
                safe_msg = self._safe_error_text(exc)
                logger.debug(
                    "Gemini APIError model=%s batch_size=%d attempt=%d/%d latency_s=%.3f code=%s",
                    self.model,
                    len(batch),
                    attempt + 1,
                    total_attempts,
                    elapsed,
                    exc.code,
                )
                if _is_auth_error(exc):
                    raise LLMAuthError(
                        f"Gemini authentication failed ({exc.code}): {safe_msg}"
                    ) from exc

                if _is_rate_limit_error(exc):
                    retry_after = _extract_retry_delay_s(exc)
                    if attempt >= self.max_retries:
                        raise LLMRateLimitError(
                            f"Gemini rate limit exceeded after {total_attempts} attempts: "
                            f"{safe_msg}",
                            retry_after=retry_after,
                        ) from exc
                    delay = self._compute_delay(attempt, retry_after=retry_after)
                    logger.warning(
                        "Gemini rate limit; retrying model=%s batch_size=%d "
                        "attempt=%d/%d delay_s=%.2f",
                        self.model,
                        len(batch),
                        attempt + 1,
                        total_attempts,
                        delay,
                    )
                    time.sleep(delay)
                    continue

                if _is_retryable_api_error(exc):
                    if attempt >= self.max_retries:
                        raise LLMError(
                            f"Gemini transient error ({exc.code}) after "
                            f"{total_attempts} attempts: {safe_msg}"
                        ) from exc
                    delay = self._compute_delay(attempt)
                    logger.warning(
                        "Gemini transient API error (%s); retrying model=%s "
                        "batch_size=%d attempt=%d/%d delay_s=%.2f",
                        exc.code,
                        self.model,
                        len(batch),
                        attempt + 1,
                        total_attempts,
                        delay,
                    )
                    time.sleep(delay)
                    continue

                raise LLMError(f"Gemini API error ({exc.code}): {safe_msg}") from exc
            except LLMInvalidResponseError as exc:
                if attempt >= self.max_retries:
                    raise
                delay = self._compute_delay(attempt)
                logger.warning(
                    "Invalid Gemini response; retrying model=%s batch_size=%d "
                    "attempt=%d/%d delay_s=%.2f reason=%s",
                    self.model,
                    len(batch),
                    attempt + 1,
                    total_attempts,
                    delay,
                    redact_secret(str(exc), self._api_key),
                )
                time.sleep(delay)
            except (OSError, TimeoutError) as exc:
                safe_msg = self._safe_error_text(exc)
                if attempt >= self.max_retries:
                    raise LLMError(
                        f"Gemini transport error after {total_attempts} attempts: {safe_msg}"
                    ) from exc
                delay = self._compute_delay(attempt)
                logger.warning(
                    "Gemini transport error; retrying model=%s batch_size=%d "
                    "attempt=%d/%d delay_s=%.2f",
                    self.model,
                    len(batch),
                    attempt + 1,
                    total_attempts,
                    delay,
                )
                time.sleep(delay)

        raise LLMError("Unreachable retry loop exit.")  # pragma: no cover

    def extract(self, segments: list[SegmentDraft]) -> list[SegmentExtraction]:
        """Extract entities for all segments in batches of `self.batch_size`."""
        if not segments:
            return []

        results: list[SegmentExtraction] = []
        for start in range(0, len(segments), self.batch_size):
            batch = segments[start : start + self.batch_size]
            results.extend(self._extract_batch(batch))
        return results
