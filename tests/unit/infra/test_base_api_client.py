"""
Issue #268: reactive retry/backoff alone doesn't stop a burst of requests
from tripping a provider's rate limit in the first place. BaseAPIClient
now self-throttles proactively before every request; these tests exercise
that pacing directly rather than through a specific metadata-provider
subclass.
"""

from unittest.mock import MagicMock, patch

import pytest

from zotero_cli.infra.base_api_client import BaseAPIClient


class _DummyClient(BaseAPIClient):
    """BaseAPIClient is ABC-shaped only by convention (no abstractmethods
    of its own), so a minimal concrete subclass is enough to test `_get`."""


def test_apply_rate_limit_sleeps_on_back_to_back_calls():
    client = _DummyClient(base_url="https://example.test", min_request_interval=0.34)

    with patch("zotero_cli.core.utils.host_throttle.time.sleep") as sleep:
        client._apply_rate_limit()  # First call: no prior request, no sleep.
        sleep.assert_not_called()
        client._apply_rate_limit()  # Second call straight after: waits about the interval.

    sleep.assert_called_once()
    assert 0.2 < sleep.call_args[0][0] <= 0.34


def test_two_clients_of_one_host_pace_each_other():
    """Issue #715: the pacing is per host in the process, not per client object."""
    first = _DummyClient(base_url="https://example.test/a", min_request_interval=0.34)
    second = _DummyClient(base_url="https://example.test/b", min_request_interval=0.34)

    with patch("zotero_cli.core.utils.host_throttle.time.sleep") as sleep:
        first._apply_rate_limit()
        second._apply_rate_limit()

    sleep.assert_called_once()


def test_different_hosts_do_not_pace_each_other():
    first = _DummyClient(base_url="https://one.test", min_request_interval=0.34)
    second = _DummyClient(base_url="https://two.test", min_request_interval=0.34)

    with patch("zotero_cli.core.utils.host_throttle.time.sleep") as sleep:
        first._apply_rate_limit()
        second._apply_rate_limit()

    sleep.assert_not_called()


def test_apply_rate_limit_disabled_when_min_interval_is_zero():
    """A subclass can opt out with min_request_interval=0."""
    client = _DummyClient(base_url="https://example.test", min_request_interval=0)

    with patch("zotero_cli.core.utils.host_throttle.time.sleep") as sleep:
        client._apply_rate_limit()
        client._apply_rate_limit()

    sleep.assert_not_called()


def test_get_applies_rate_limit_before_request():
    client = _DummyClient(base_url="https://example.test")

    with (
        patch.object(client.session, "get", return_value=MagicMock(status_code=200)),
        patch.object(client, "_apply_rate_limit") as mock_throttle,
    ):
        client._get(endpoint="works/123")

    mock_throttle.assert_called_once()


def test_default_user_agent_has_no_builtin_email_and_the_real_version():
    """Issue #337: every user's traffic carried the maintainer's address."""
    from zotero_cli import __version__
    from zotero_cli.infra.base_api_client import user_agent

    anonymous = user_agent()
    assert "mailto" not in anonymous
    assert "@" not in anonymous
    assert f"zotero-cli/{__version__}" in anonymous
    assert user_agent("me@example.org").endswith("; mailto:me@example.org)")


# --- Issue #420: a shared, bounded 429 / Retry-After policy ---------------------


def _response(status, retry_after=None):
    import requests

    response = requests.Response()
    response.status_code = status
    if retry_after is not None:
        response.headers["Retry-After"] = str(retry_after)
    response.url = "https://example.test/x"
    return response


def _client(*responses):
    client = _DummyClient(base_url="https://example.test", min_request_interval=0)
    client.session = MagicMock()
    client.session.get.side_effect = list(responses)
    return client


def test_429_waits_the_requested_time_then_retries(caplog):
    client = _client(_response(429, 3), _response(200))

    with patch("zotero_cli.infra.base_api_client.time.sleep") as sleep, caplog.at_level("WARNING"):
        assert client._get("x").status_code == 200

    sleep.assert_called_once_with(pytest.approx(3.0, abs=0.05))  # the throttle waits it out
    assert client.session.get.call_count == 2
    assert "_DummyClient" in caplog.text
    assert "rate limited" in caplog.text


def test_429_without_retry_after_backs_off_and_is_bounded():
    import requests

    from zotero_cli.infra.base_api_client import MAX_RATE_LIMIT_RETRIES

    client = _client(*[_response(429)] * (MAX_RATE_LIMIT_RETRIES + 1))

    with patch("zotero_cli.infra.base_api_client.time.sleep") as sleep:
        with pytest.raises(requests.exceptions.HTTPError):
            client._get("x")

    assert client.session.get.call_count == MAX_RATE_LIMIT_RETRIES + 1
    assert sleep.call_count == MAX_RATE_LIMIT_RETRIES


def test_429_asking_for_a_long_wait_fails_at_once(caplog):
    """A daily quota that resets at midnight can't be waited out in a command."""
    import requests

    client = _client(_response(429, 3600))

    with patch("zotero_cli.infra.base_api_client.time.sleep") as sleep, caplog.at_level("WARNING"):
        with pytest.raises(requests.exceptions.HTTPError):
            client._get("x")

    sleep.assert_not_called()
    assert client.session.get.call_count == 1
    assert "Retry-After 3600s" in caplog.text


def test_retry_after_accepts_an_http_date():
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime

    from zotero_cli.infra.base_api_client import retry_after_seconds

    when = datetime.now(timezone.utc) + timedelta(seconds=20)
    response = _response(429, format_datetime(when, usegmt=True))
    seconds = retry_after_seconds(response)
    assert seconds is not None
    assert 15 <= seconds <= 21
    assert retry_after_seconds(_response(429, "garbage")) is None
    assert retry_after_seconds(_response(429)) is None


def test_other_errors_are_not_treated_as_rate_limits():
    import requests

    client = _client(_response(500))
    with patch("zotero_cli.infra.base_api_client.time.sleep") as sleep:
        with pytest.raises(requests.exceptions.HTTPError):
            client._get("x")
    sleep.assert_not_called()
    assert client.session.get.call_count == 1


# --- Issue #828: a refusal is known to every caller; a place is held for the request ---------------


def _host_throttle():
    from zotero_cli.core.utils.host_throttle import HOST_THROTTLE

    return HOST_THROTTLE


def test_a_429_cools_the_host_for_every_other_client():
    first = _client(_response(429, 3), _response(200))

    with patch("zotero_cli.infra.base_api_client.time.sleep"):
        first._get("x")  # waits out the 3 s it was asked and goes on

    other = _DummyClient(base_url="https://example.test/elsewhere", min_request_interval=0)
    other.session = MagicMock(spec=["get"])
    other.session.get.return_value = _response(200)
    _host_throttle().cool("example.test", 12)
    with patch("zotero_cli.infra.base_api_client.time.sleep"):
        with patch("zotero_cli.core.utils.host_throttle.time.sleep") as slept:
            other._get("y")

    assert slept.call_args.args[0] == pytest.approx(12, abs=0.5)


def test_giving_up_after_a_429_leaves_the_host_alone_for_its_cooldown():
    import requests

    client = _client(_response(429, 3600))

    with pytest.raises(requests.exceptions.HTTPError):
        client._get("x")

    assert _host_throttle().cooldown_left("example.test") > 3000  # what the provider asked for


def test_a_429_that_gave_no_wait_and_was_not_retried_costs_the_policy_cooldown():
    import requests

    from zotero_cli.infra.base_api_client import MAX_RATE_LIMIT_RETRIES

    client = _client(*[_response(429)] * (MAX_RATE_LIMIT_RETRIES + 1))

    with patch("zotero_cli.infra.base_api_client.time.sleep"):
        with pytest.raises(requests.exceptions.HTTPError):
            client._get("x")

    assert _host_throttle().cooldown_left("example.test") >= client.policy.cooldown - 1


def test_a_cooldown_too_long_to_wait_out_is_refused_without_a_request():
    from zotero_cli.core.exceptions import RateLimited

    client = _client(_response(200))
    _host_throttle().cool("example.test", 3600)

    with pytest.raises(RateLimited) as refused:
        client._get("x")

    assert refused.value.retry_after is not None
    assert refused.value.retry_after > 3000
    client.session.get.assert_not_called()


def test_a_503_with_retry_after_cools_the_host():
    import requests

    client = _client(*[_response(503, 20)] * 3)

    with patch("zotero_cli.infra.base_api_client.time.sleep"):
        with pytest.raises(requests.exceptions.HTTPError):
            client._get("x")

    assert _host_throttle().cooldown_left("example.test") > 0


def test_a_503_without_retry_after_cools_nothing():
    import requests

    client = _client(*[_response(503)] * 3)

    with patch("zotero_cli.infra.base_api_client.time.sleep"):
        with pytest.raises(requests.exceptions.HTTPError):
            client._get("x")

    assert _host_throttle().cooldown_left("example.test") == 0


def test_the_place_held_for_a_request_is_released_when_it_fails():
    from zotero_cli.core.utils.host_throttle import HOST_THROTTLE
    from zotero_cli.core.utils.rate_policies import POLICIES, RatePolicy

    POLICIES["one.test"] = RatePolicy("one.test", max_concurrent=1)
    try:
        client = _DummyClient(base_url="https://one.test", min_request_interval=0)
        client.session = MagicMock(spec=["get"])
        client.session.get.side_effect = OSError("boom")

        with pytest.raises(OSError):
            client._get("x")

        assert HOST_THROTTLE.acquire("one.test", 0, max_concurrent=1, max_wait=0.5).waited < 0.1
    finally:
        del POLICIES["one.test"]


def test_the_deadline_bounds_how_long_a_turn_may_be_waited_for():
    from zotero_cli.core.exceptions import RateLimited

    client = _client(_response(200))
    client.deadline = 2.0
    _host_throttle().cool("example.test", 20)

    with pytest.raises(RateLimited, match="may wait"):
        client._get("x")

    client.session.get.assert_not_called()
