"""Issue #755: RateLimited and QuotaExhausted say when to try again; OpenAlex's budget is read."""

import json
from datetime import datetime, timedelta, timezone

import pytest
import requests

from zotero_cli.core.exceptions import QuotaExhausted, RateLimited
from zotero_cli.core.models import ProviderUsage
from zotero_cli.infra.core_api import CoreAPIClient
from zotero_cli.infra.openalex_api import OpenAlexAPIClient


def _refusal(client, monkeypatch, headers=None, body=None):
    response = requests.Response()
    response.status_code = 429
    response.headers.update(headers or {})
    if body is not None:
        response._content = json.dumps(body).encode()
    error = requests.exceptions.HTTPError("429", response=response)
    monkeypatch.setattr(client, "_get", lambda *a, **k: (_ for _ in ()).throw(error))
    return client


def test_a_short_wait_is_rate_limited_with_the_seconds_asked(monkeypatch):
    client = _refusal(CoreAPIClient(), monkeypatch, {"Retry-After": "12"})

    with pytest.raises(RateLimited) as raised:
        client.count("q")

    assert not isinstance(raised.value, QuotaExhausted)
    assert raised.value.retry_after == 12.0


def test_no_retry_after_is_none(monkeypatch):
    client = _refusal(CoreAPIClient(), monkeypatch)

    with pytest.raises(RateLimited) as raised:
        client.count("q")

    assert raised.value.retry_after is None


def test_a_wait_longer_than_a_command_would_wait_is_a_spent_allowance(monkeypatch):
    client = _refusal(CoreAPIClient(), monkeypatch, {"Retry-After": "7200"})
    before = datetime.now(timezone.utc)

    with pytest.raises(QuotaExhausted) as raised:
        client.count("q")

    assert raised.value.retry_after == 7200.0
    assert raised.value.resets_at is not None
    assert raised.value.resets_at - before == pytest.approx(
        timedelta(hours=2), abs=timedelta(seconds=5)
    )
    assert raised.value.resets_at.tzinfo is not None
    assert "comes back at" in str(raised.value)


def test_openalex_daily_budget_resets_at_the_next_midnight_utc(monkeypatch):
    client = _refusal(OpenAlexAPIClient(), monkeypatch, body={"reason": "daily_budget"})

    with pytest.raises(QuotaExhausted) as raised:
        list(client.search("q"))

    resets = raised.value.resets_at
    assert resets is not None
    now = datetime.now(timezone.utc)
    assert (resets.hour, resets.minute, resets.second) == (0, 0, 0)
    assert timedelta(0) < resets - now <= timedelta(days=1)


def test_openalex_budget_headers_are_read_from_every_answer():
    client = OpenAlexAPIClient()
    response = requests.Response()
    response.headers.update(
        {
            "x-ratelimit-limit-usd": "0.1",
            "x-ratelimit-remaining-usd": "0.0956",
            "x-ratelimit-reset": "21661",
        }
    )

    client._note_usage(response)

    usage = client.last_usage
    assert isinstance(usage, ProviderUsage)
    assert (usage.limit, usage.remaining, usage.unit) == (0.1, 0.0956, "USD")
    assert usage.spent == pytest.approx(0.0044)
    assert usage.resets_at is not None
    assert usage.resets_at - datetime.now(timezone.utc) == pytest.approx(
        timedelta(seconds=21661), abs=timedelta(seconds=5)
    )


@pytest.mark.parametrize(
    "headers", [{}, {"x-ratelimit-limit-usd": "n/a", "x-ratelimit-remaining-usd": "1"}]
)
def test_missing_or_unreadable_budget_headers_leave_it_unknown(headers):
    client = OpenAlexAPIClient()
    response = requests.Response()
    response.headers.update(headers)

    client._note_usage(response)

    assert client.last_usage is None


def test_every_request_records_the_budget(monkeypatch):
    client = OpenAlexAPIClient()
    answer = requests.Response()
    answer.status_code = 200
    answer.headers.update({"x-ratelimit-limit-usd": "1", "x-ratelimit-remaining-usd": "0.5"})
    monkeypatch.setattr(client.session, "get", lambda *a, **k: answer)
    monkeypatch.setattr(client, "_apply_rate_limit", lambda **_: None)

    client._get(params={"search": "q"})

    usage = client.last_usage
    assert usage is not None
    assert usage.remaining == 0.5
    assert usage.resets_at is None
