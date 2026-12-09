"""Issue #757: a call can have a deadline, and a slow provider says how slow it was."""

import pytest
import requests

from zotero_cli.core.exceptions import RateLimited, Unavailable
from zotero_cli.infra import base_api_client
from zotero_cli.infra.base_api_client import BaseAPIClient


class _Client(BaseAPIClient):
    pass


class Clock:
    """A fake clock: sleeping, and a request that takes `cost` seconds, advance it."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(base_api_client.time, "monotonic", fake.monotonic)
    monkeypatch.setattr(base_api_client.time, "sleep", fake.sleep)
    return fake


class _Session:
    """Answers or raises `results` in turn; each request takes `cost` seconds of the fake clock."""

    def __init__(self, clock, results, cost):
        self.clock, self.pending, self.cost = clock, list(results), cost
        self.timeouts = []

    def get(self, url, params=None, timeout=None):
        self.timeouts.append(timeout)
        self.clock.now += self.cost
        result = self.pending.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def _client(clock, *results, cost=10.0):
    client = _Client(base_url="https://example.test", min_request_interval=0)
    client.session = _Session(clock, results, cost)  # type: ignore[assignment]
    return client


def _timeouts(client):
    """The timeout each request of `client` was given."""
    return client.session.timeouts


def _response(status=200, retry_after=None):
    response = requests.Response()
    response.status_code = status
    if retry_after is not None:
        response.headers["Retry-After"] = str(retry_after)
    response.url = "https://example.test/x"
    return response


SLOW = requests.exceptions.ReadTimeout("slow")


def test_without_a_deadline_three_timeouts_are_tried_and_counted(clock):
    client = _client(clock, SLOW, SLOW, SLOW)

    with pytest.raises(requests.exceptions.ReadTimeout) as raised:
        client._get("x")

    assert getattr(raised.value, "attempts") == 3
    assert getattr(raised.value, "elapsed") == pytest.approx(
        36.0
    )  # 3 x 10 s + waits of 2 s and 4 s
    message = str(client._failure(raised.value, "counting results for 'q'"))
    assert "after 3 attempts, 36 s" in message


def test_a_single_attempt_is_not_counted(clock):
    client = _client(clock, requests.exceptions.ConnectionError("down"))
    client.deadline = 5.0

    with pytest.raises(Unavailable) as raised:
        client._get("x")

    assert "after" in str(raised.value)
    assert "after 1 attempt," in str(raised.value)


def test_the_deadline_stops_the_retries(clock):
    client = _client(clock, SLOW, SLOW, SLOW)

    with pytest.raises(Unavailable, match=r"did not answer within 15 s \(after 2 attempts"):
        client._get("x", deadline=15)

    assert len(_timeouts(client)) == 2


def test_no_request_may_outlast_the_deadline(clock):
    client = _client(clock, _response(200), cost=1.0)

    client._get("x", deadline=4)

    assert _timeouts(client) == [4.0]


def test_the_hosts_own_timeout_still_applies_when_it_is_shorter(clock):
    client = _client(clock, _response(200), cost=1.0)

    client._get("x", deadline=500)

    assert _timeouts(client) == [10.0]


def test_a_wait_that_would_pass_the_deadline_is_not_taken(clock):
    client = _client(clock, _response(429, retry_after=20), cost=1.0)

    with pytest.raises(requests.exceptions.HTTPError) as raised:
        client._get("x", deadline=5)

    assert raised.value.response.status_code == 429
    assert len(_timeouts(client)) == 1
    assert clock.now == 1001.0  # it did not sleep
    assert isinstance(client._failure(raised.value, "x"), RateLimited)


def test_the_client_and_the_class_can_set_a_deadline(clock, monkeypatch):
    client = _client(clock, SLOW, SLOW, SLOW)
    client.deadline = 15.0
    with pytest.raises(Unavailable, match="within 15 s"):
        client._get("x")

    monkeypatch.setattr(BaseAPIClient, "default_deadline", 12.0)
    other = _client(clock, SLOW, SLOW, SLOW)
    with pytest.raises(Unavailable, match="within 12 s"):
        other._get("x")


def test_a_call_deadline_beats_the_clients(clock):
    client = _client(clock, SLOW, SLOW, SLOW)
    client.deadline = 1.0

    with pytest.raises(Unavailable, match="within 15 s"):
        client._get("x", deadline=15)


def test_the_unchanged_path_returns_the_response(clock):
    client = _client(clock, SLOW, _response(200), cost=1.0)

    assert client._get("x").status_code == 200
    assert len(_timeouts(client)) == 2


def test_a_busy_server_is_tried_again(clock):
    client = _client(clock, _response(503), _response(200), cost=1.0)

    assert client._get("x").status_code == 200
    assert len(_timeouts(client)) == 2
    assert clock.now == 1000.0 + 1.0 + 2.0 + 1.0  # a request, the 2 s wait, a request


@pytest.mark.parametrize("status", [502, 503, 504])
def test_a_server_that_stays_busy_fails_with_its_status_and_the_attempts(clock, status):
    client = _client(clock, *[_response(status)] * 3, cost=1.0)

    with pytest.raises(requests.exceptions.HTTPError) as raised:
        client._get("x")

    assert raised.value.response.status_code == status
    message = str(client._failure(raised.value, "counting results for 'q'"))
    assert f"HTTP {status}" in message
    assert "after 3 attempts" in message


def test_other_server_errors_are_not_retried(clock):
    client = _client(clock, _response(500), cost=1.0)

    with pytest.raises(requests.exceptions.HTTPError):
        client._get("x")

    assert len(_timeouts(client)) == 1
