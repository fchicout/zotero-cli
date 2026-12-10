"""Issue #719: what NetworkGateway promises, pinned through a real httpx transport.

These tests name no internal function, so they hold the behaviour steady while the redirect,
header-stripping and size-cap code moves into `safe_async_get`. Public IP literals stand in for
hosts (no DNS lookup); the transport answers instead of the network."""

from typing import Callable, Dict, List

import httpx
import pytest

from zotero_cli.core.exceptions import RetryableError
from zotero_cli.core.services.network_gateway import NetworkGateway
from zotero_cli.core.utils.url_safety import UnsafeURLError

HOME = "http://93.184.216.34"
OTHER = "http://8.8.8.8"
CREDENTIALS = [
    "Authorization",
    "X-API-Key",
    "Zotero-API-Key",
    "Cookie",
    "authorization",
    "x-api-key",
]


class Wire:
    """Answers each request from `handler` and remembers what was asked."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]):
        self.seen: List[httpx.Request] = []
        self._handler = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        return self._handler(request)


def redirect_to(location: str) -> httpx.Response:
    return httpx.Response(302, headers={"Location": location})


@pytest.fixture
async def make_gateway():
    made: List[NetworkGateway] = []

    def build(handler: Callable[[httpx.Request], httpx.Response]):
        wire = Wire(handler)
        gateway = NetworkGateway()
        gateway._client = httpx.AsyncClient(
            transport=httpx.MockTransport(wire), follow_redirects=False
        )
        made.append(gateway)
        return gateway, wire

    yield build
    for gateway in made:
        await gateway.close()


def two_hop(target: str) -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: (
        redirect_to(target) if request.url.path == "/start" else httpx.Response(200, text="ok")
    )


@pytest.mark.anyio
@pytest.mark.parametrize("header", CREDENTIALS)
async def test_a_cross_origin_redirect_drops_the_credential(make_gateway, header):
    gateway, wire = make_gateway(two_hop(f"{OTHER}/final"))

    await gateway.get(f"{HOME}/start", headers={header: "secret", "Accept": "text/html"})

    final = wire.seen[-1]
    assert str(final.url) == f"{OTHER}/final"
    assert header.lower() not in {k.lower() for k in final.headers}
    assert final.headers["Accept"] == "text/html"


@pytest.mark.anyio
@pytest.mark.parametrize("header", CREDENTIALS)
async def test_a_same_origin_redirect_keeps_the_credential(make_gateway, header):
    gateway, wire = make_gateway(two_hop(f"{HOME}/final"))

    await gateway.get(f"{HOME}/start", headers={header: "secret"})

    assert wire.seen[-1].headers[header] == "secret"


@pytest.mark.anyio
async def test_a_different_port_is_a_different_origin(make_gateway):
    gateway, wire = make_gateway(two_hop(f"{HOME}:8080/final"))

    await gateway.get(f"{HOME}/start", headers={"X-API-Key": "secret"})

    assert "x-api-key" not in wire.seen[-1].headers


@pytest.mark.anyio
async def test_a_stripped_credential_stays_stripped_on_the_next_hop(make_gateway):
    def handler(request: httpx.Request) -> httpx.Response:
        return {
            "/start": redirect_to(f"{OTHER}/middle"),
            "/middle": redirect_to(f"{HOME}/final"),
        }.get(request.url.path, httpx.Response(200))

    gateway, wire = make_gateway(handler)

    await gateway.get(f"{HOME}/start", headers={"X-API-Key": "secret"})

    assert [str(r.url) for r in wire.seen] == [f"{HOME}/start", f"{OTHER}/middle", f"{HOME}/final"]
    assert "x-api-key" not in wire.seen[-1].headers


@pytest.mark.anyio
async def test_a_redirect_loop_is_cut_off(make_gateway):
    gateway, wire = make_gateway(lambda request: redirect_to(f"{HOME}/again"))

    with pytest.raises(UnsafeURLError, match="Too many redirects"):
        await gateway.get(f"{HOME}/start")

    assert 3 <= len(wire.seen) <= 20


@pytest.mark.anyio
async def test_a_redirect_into_a_private_address_is_refused_before_it_is_fetched(make_gateway):
    gateway, wire = make_gateway(
        lambda request: redirect_to("http://169.254.169.254/latest/meta-data")
    )

    with pytest.raises(UnsafeURLError):
        await gateway.get(f"{HOME}/start")

    assert [str(r.url) for r in wire.seen] == [f"{HOME}/start"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/x",
        "http://10.0.0.5/x",
        "http://[::1]/x",
        "file:///etc/passwd",
        "ftp://93.184.216.34/x",
    ],
)
async def test_unsafe_addresses_and_schemes_are_never_fetched(make_gateway, url):
    gateway, wire = make_gateway(lambda request: httpx.Response(200))

    with pytest.raises(UnsafeURLError):
        await gateway.get(url)

    assert wire.seen == []


@pytest.mark.anyio
@pytest.mark.parametrize("status", [429, 503])
async def test_rate_limits_are_retryable_and_carry_retry_after(make_gateway, status):
    gateway, _ = make_gateway(lambda request: httpx.Response(status, headers={"Retry-After": "7"}))

    with pytest.raises(RetryableError) as raised:
        await gateway.get(f"{HOME}/x")

    assert raised.value.retry_after == 7


@pytest.mark.anyio
async def test_a_rate_limit_without_retry_after_waits_a_minute(make_gateway):
    gateway, _ = make_gateway(lambda request: httpx.Response(429))

    with pytest.raises(RetryableError) as raised:
        await gateway.get(f"{HOME}/x")

    assert raised.value.retry_after == 60


@pytest.mark.anyio
async def test_a_403_with_a_credential_names_the_credential_and_is_not_retried(make_gateway):
    gateway, wire = make_gateway(lambda request: httpx.Response(403))

    with pytest.raises(ValueError, match="X-API-Key"):
        await gateway.get(f"{HOME}/x", headers={"X-API-Key": "bad"})

    assert len(wire.seen) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("status", [403, 404, 500])
async def test_other_error_statuses_raise_http_status_error(make_gateway, status):
    gateway, wire = make_gateway(lambda request: httpx.Response(status))

    with pytest.raises(httpx.HTTPStatusError):
        await gateway.get(f"{HOME}/x")

    assert len(wire.seen) == 1


@pytest.mark.anyio
async def test_a_success_returns_the_body(make_gateway):
    gateway, _ = make_gateway(lambda request: httpx.Response(200, text="hello"))

    response = await gateway.get(f"{HOME}/x")

    assert response.text == "hello"


@pytest.mark.anyio
async def test_requests_say_who_they_are(make_gateway):
    gateway, wire = make_gateway(lambda request: httpx.Response(200))

    await gateway.get(f"{HOME}/x")
    await gateway.get(f"{HOME}/x", headers={"User-Agent": "mine/1"})

    assert wire.seen[0].headers["User-Agent"].startswith("zotero-cli")
    assert wire.seen[1].headers["User-Agent"] == "mine/1"


@pytest.mark.anyio
async def test_a_body_over_the_cap_is_refused(make_gateway):
    from zotero_cli.core.utils.url_safety import MAX_RESPONSE_BYTES, ResponseTooLargeError

    declared: Dict[str, str] = {"Content-Length": str(MAX_RESPONSE_BYTES + 1)}
    gateway, _ = make_gateway(lambda request: httpx.Response(200, headers=declared, content=b"x"))

    with pytest.raises(ResponseTooLargeError):
        await gateway.get(f"{HOME}/x")
