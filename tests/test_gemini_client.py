"""Mocked tests for GeminiClient parsing, batching, retries, and key redaction."""

from __future__ import annotations

import json
import logging
import math
from types import SimpleNamespace
from typing import Any

import pytest
from google.genai import errors

from tx2assets.llm import (
    GeminiClient,
    LLMAuthError,
    LLMError,
    LLMInvalidResponseError,
    LLMRateLimitError,
)
from tx2assets.segmenter import SegmentDraft


class _FakeModelsAPI:
    def __init__(self, outcomes: list[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(text=outcome)


class _FakeGenAIClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.models = _FakeModelsAPI(outcomes)


def _response_json(items: list[tuple[str, list[str], bool]]) -> str:
    payload = {
        "segments": [
            {
                "segment_id": seg_id,
                "entities": {
                    "people": people,
                    "places": [],
                    "dates": [],
                    "events": [],
                    "organizations": [],
                    "concepts": [],
                },
                "visual_intent": ["portrait"] if not skip else [],
                "skip": skip,
            }
            for seg_id, people, skip in items
        ]
    }
    return json.dumps(payload)


def _api_error(
    code: int,
    *,
    status: str = "ERROR",
    message: str = "error",
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> errors.APIError:
    body: dict[str, Any] = {"error": {"code": code, "status": status, "message": message}}
    if details is not None:
        body["error"]["details"] = [details]
    resp = SimpleNamespace(headers=headers or {}) if headers is not None else None
    return errors.APIError(code, body, response=resp)  # type: ignore[arg-type]


def test_valid_response_parsed_and_mapped_by_segment_id() -> None:
    # Return t_02 before t_01 to verify segment_id re-alignment
    payload = _response_json([("t_02", [], True), ("t_01", ["Ada Lovelace"], False)])
    fake_sdk = _FakeGenAIClient([payload])
    client = GeminiClient(api_key="AIza-test-secret-123", batch_size=5, client=fake_sdk)

    drafts = [
        SegmentDraft(id="t_01", text="Ada Lovelace wrote notes."),
        SegmentDraft(id="t_02", text="Think about that."),
    ]
    results = client.extract(drafts)

    assert [r.segment_id for r in results] == ["t_01", "t_02"]
    assert results[0].entities.people == ["Ada Lovelace"]
    assert results[0].skip is False
    assert results[1].skip is True
    assert client.extract([]) == []
    assert "AIza-test-secret-123" not in repr(client)


def test_missing_segment_id_triggers_retry_then_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tx2assets.llm.gemini.time.sleep", lambda _s: None)
    incomplete = _response_json([("t_01", ["Ada"], False)])
    complete = _response_json([("t_01", ["Ada"], False), ("t_02", ["Grace"], False)])
    fake_sdk = _FakeGenAIClient([incomplete, complete])
    client = GeminiClient(api_key="secret", max_retries=2, client=fake_sdk)

    results = client.extract(
        [SegmentDraft(id="t_01", text="Ada."), SegmentDraft(id="t_02", text="Grace.")]
    )

    assert len(fake_sdk.models.calls) == 2
    assert [r.segment_id for r in results] == ["t_01", "t_02"]


def test_invalid_json_then_valid_json_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tx2assets.llm.gemini.time.sleep", lambda _s: None)
    valid = _response_json([("t_01", ["Bob"], False)])
    fake_sdk = _FakeGenAIClient(["{not valid json", valid])
    client = GeminiClient(api_key="secret", max_retries=2, client=fake_sdk)

    results = client.extract([SegmentDraft(id="t_01", text="Bob.")])

    assert len(fake_sdk.models.calls) == 2
    assert results[0].entities.people == ["Bob"]


def test_invalid_json_every_attempt_raises_invalid_response_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tx2assets.llm.gemini.time.sleep", lambda _s: None)
    fake_sdk = _FakeGenAIClient(["bad-1", "bad-2", ""])
    client = GeminiClient(api_key="secret", max_retries=2, client=fake_sdk)

    with pytest.raises(LLMInvalidResponseError):
        client.extract([SegmentDraft(id="t_01", text="Hello.")])

    assert len(fake_sdk.models.calls) == 3


def test_rate_limit_429_retries_and_honors_retry_delay_then_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("tx2assets.llm.gemini.time.sleep", sleeps.append)

    err = _api_error(
        429,
        status="RESOURCE_EXHAUSTED",
        message="Quota hit",
        details={"retryDelay": "7.5s"},
    )
    valid = _response_json([("t_01", ["Marie Curie"], False)])
    fake_sdk = _FakeGenAIClient([err, valid])
    client = GeminiClient(
        api_key="secret", max_retries=2, base_delay_s=0.5, max_delay_s=20.0, client=fake_sdk
    )

    results = client.extract([SegmentDraft(id="t_01", text="Marie Curie.")])

    assert len(fake_sdk.models.calls) == 2
    assert len(sleeps) == 1
    assert sleeps[0] >= 7.5
    assert results[0].entities.people == ["Marie Curie"]


def test_rate_limit_beyond_max_retries_raises_rate_limit_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tx2assets.llm.gemini.time.sleep", lambda _s: None)
    err = _api_error(429, status="RESOURCE_EXHAUSTED", headers={"Retry-After": "3"})
    fake_sdk = _FakeGenAIClient([err, err, err])
    client = GeminiClient(api_key="secret", max_retries=2, client=fake_sdk)

    with pytest.raises(LLMRateLimitError) as exc_info:
        client.extract([SegmentDraft(id="t_01", text="Hello.")])

    assert exc_info.value.retry_after == 3.0
    assert len(fake_sdk.models.calls) == 3


@pytest.mark.parametrize("status_code", [401, 403])
def test_auth_errors_fail_fast_with_zero_retries(
    status_code: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("tx2assets.llm.gemini.time.sleep", sleeps.append)
    fake_key = "AIzaSuperSecretAuthKey999"
    err = _api_error(
        status_code,
        status="UNAUTHENTICATED",
        message=f"Rejected key {fake_key}",
    )
    fake_sdk = _FakeGenAIClient([err, _response_json([("t_01", [], True)])])
    client = GeminiClient(api_key=fake_key, max_retries=4, client=fake_sdk)

    with pytest.raises(LLMAuthError) as exc_info:
        client.extract([SegmentDraft(id="t_01", text="Hello.")])

    assert len(fake_sdk.models.calls) == 1
    assert sleeps == []
    assert fake_key not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)


def test_server_5xx_retries_and_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tx2assets.llm.gemini.time.sleep", lambda _s: None)
    err = _api_error(503, status="UNAVAILABLE", message="Backend busy")
    valid = _response_json([("t_01", ["NASA"], False)])
    fake_sdk = _FakeGenAIClient([err, valid])
    client = GeminiClient(api_key="secret", max_retries=2, client=fake_sdk)

    results = client.extract([SegmentDraft(id="t_01", text="NASA.")])
    assert len(fake_sdk.models.calls) == 2
    assert results[0].entities.people == ["NASA"]


def test_batching_produces_ceil_n_over_batch_size_calls() -> None:
    drafts = [SegmentDraft(id=f"t_{i:02d}", text=f"Segment {i}.") for i in range(1, 13)]
    batch_size = 5
    outcomes = [
        _response_json([(s.id, [], True) for s in drafts[i : i + batch_size]])
        for i in range(0, len(drafts), batch_size)
    ]
    fake_sdk = _FakeGenAIClient(outcomes)
    client = GeminiClient(api_key="secret", batch_size=batch_size, client=fake_sdk)

    results = client.extract(drafts)

    assert len(fake_sdk.models.calls) == math.ceil(12 / 5)
    assert [r.segment_id for r in results] == [d.id for d in drafts]


def test_api_key_never_appears_in_logs_or_errors(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tx2assets.llm.gemini.time.sleep", lambda _s: None)
    secret = "AIzaVerySecretTokenForRedactionTest"
    err_500 = _api_error(500, status="INTERNAL", message=f"Upstream saw {secret}")
    fake_sdk = _FakeGenAIClient([err_500, err_500])
    client = GeminiClient(api_key=secret, max_retries=1, client=fake_sdk)

    with caplog.at_level(logging.DEBUG, logger="tx2assets"):
        with pytest.raises(LLMError) as exc_info:
            client.extract([SegmentDraft(id="t_01", text="Hello.")])

    assert secret not in str(exc_info.value)
    assert secret not in caplog.text


def test_gemini_client_init_validation() -> None:
    with pytest.raises(LLMAuthError):
        GeminiClient(api_key="  ", client=object())
    with pytest.raises(ValueError, match="batch_size"):
        GeminiClient(api_key="secret", batch_size=0, client=object())
    with pytest.raises(ValueError, match="max_retries"):
        GeminiClient(api_key="secret", max_retries=-1, client=object())
    with pytest.raises(ValueError, match="temperature"):
        GeminiClient(api_key="secret", temperature=0.8, client=object())


def test_duplicate_segment_id_and_non_retryable_400_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tx2assets.llm.gemini.time.sleep", lambda _s: None)

    dup_payload = _response_json([("t_01", ["Ada"], False), ("t_01", ["Grace"], False)])
    dup_sdk = _FakeGenAIClient([dup_payload, dup_payload])
    dup_client = GeminiClient(api_key="secret", max_retries=1, client=dup_sdk)
    with pytest.raises(LLMInvalidResponseError, match="Duplicate segment_id"):
        dup_client.extract([SegmentDraft(id="t_01", text="Ada.")])

    bad_req = _api_error(400, status="INVALID_ARGUMENT", message="Bad request")
    bad_sdk = _FakeGenAIClient([bad_req])
    bad_client = GeminiClient(api_key="secret", max_retries=2, client=bad_sdk)
    with pytest.raises(LLMError, match="400"):
        bad_client.extract([SegmentDraft(id="t_01", text="Hello.")])
    assert len(bad_sdk.models.calls) == 1

    timeout_sdk = _FakeGenAIClient([TimeoutError("timed out"), TimeoutError("timed out")])
    timeout_client = GeminiClient(api_key="secret", max_retries=1, client=timeout_sdk)
    with pytest.raises(LLMError, match="transport error"):
        timeout_client.extract([SegmentDraft(id="t_01", text="Hello.")])
    assert len(timeout_sdk.models.calls) == 2
