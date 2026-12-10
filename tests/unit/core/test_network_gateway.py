from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from zotero_cli.core.exceptions import RetryableError
from zotero_cli.core.services.network_gateway import NetworkGateway


def make_stream_response(status_code, is_redirect=False, headers=None, body=b""):
    """Issue #239: NetworkGateway now fetches via `client.send(request,
    stream=True)` and reads the body itself (to enforce a size cap), so a
    mocked response needs a working async `aiter_bytes`/`aclose` rather
    than a pre-populated `.content`."""

    async def _aiter_bytes():
        if body:
            yield body

    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = status_code
    mock_resp.is_redirect = is_redirect
    mock_resp.headers = headers or {}
    mock_resp.aiter_bytes = MagicMock(return_value=_aiter_bytes())
    mock_resp.aclose = AsyncMock()
    mock_resp.request = httpx.Request("GET", "http://example.com")
    return mock_resp


@pytest.fixture
async def gateway():
    gw = NetworkGateway()
    yield gw
    await gw.close()


@pytest.fixture(autouse=True)
def no_ssrf_check():
    """These tests exercise 403/429/redirect behavior, not the
    SSRF guard itself (Issue #235, covered by test_network_gateway_ssrf.py)
    - suppress it here so this file's mocked `example.com` URLs don't
    trigger a real DNS lookup."""
    with patch("zotero_cli.core.utils.url_safety.validate_public_url"):
        yield


@pytest.mark.anyio
async def test_successful_request(gateway):
    mock_resp = make_stream_response(200)
    gateway._client.send = AsyncMock(return_value=mock_resp)
    original_build_request = gateway._client.build_request
    gateway._client.build_request = MagicMock(side_effect=original_build_request)

    response = await gateway.get("http://example.com")
    assert response.status_code == 200

    # Issue #407: the honest zotero-cli User-Agent, never a browser's
    call_args = gateway._client.build_request.call_args
    assert call_args.kwargs["headers"]["User-Agent"].startswith("zotero-cli/")


@pytest.mark.anyio
async def test_user_agent_carries_the_configured_contact_address():
    gw = NetworkGateway("zotero-cli/1.0 (+https://example.org; mailto:me@example.org)")
    try:
        mock_resp = make_stream_response(200)
        gw._client.send = AsyncMock(return_value=mock_resp)  # type: ignore[method-assign]
        await gw.get("http://example.com")
        request = gw._client.send.call_args.args[0]
        assert request.headers["User-Agent"].endswith("mailto:me@example.org)")
    finally:
        await gw.close()


@pytest.mark.anyio
async def test_rate_limit_429(gateway):
    mock_resp = make_stream_response(429, headers={"Retry-After": "120"})
    gateway._client.send = AsyncMock(return_value=mock_resp)

    with pytest.raises(RetryableError) as exc:
        await gateway.get("http://example.com")

    assert exc.value.retry_after == 120


@pytest.mark.anyio
async def test_403_is_not_retried_under_another_identity(gateway):
    """Issue #407: a 403 used to be resent (API key included) with a
    different browser User-Agent - circumvention provider terms forbid."""
    gateway._client.send = AsyncMock(
        side_effect=[make_stream_response(403), make_stream_response(200)]
    )

    with pytest.raises(httpx.HTTPStatusError):
        await gateway.get("http://example.com")

    assert gateway._client.send.call_count == 1


@pytest.mark.anyio
async def test_persistent_403_with_no_auth_header_raises_generic_http_error(gateway):
    """A persistent 403 with only a User-Agent header (no API key) is a
    not a bad-credential signal, so it's a plain HTTP error."""
    mock_resp_403 = make_stream_response(403)
    gateway._client.send = AsyncMock(return_value=mock_resp_403)

    with pytest.raises(httpx.HTTPStatusError):
        await gateway.get("http://example.com")


@pytest.mark.anyio
async def test_persistent_403_with_api_key_header_raises_clear_error(gateway):
    """Issue #223: a persistent 403 with an API key/auth header present
    (e.g. x-api-key for Semantic Scholar) means the credential itself is
    likely invalid, so this must fail fast with an actionable message, not
    a generic HTTPStatusError, and without resending the key."""
    mock_resp_403 = make_stream_response(403)
    gateway._client.send = AsyncMock(return_value=mock_resp_403)

    with pytest.raises(ValueError, match="x-api-key"):
        await gateway.get("http://example.com", headers={"x-api-key": "bad-key"})
    assert gateway._client.send.call_count == 1


@pytest.mark.anyio
async def test_strips_sensitive_headers_on_cross_origin_redirect(gateway):
    """Issue #241: httpx's built-in redirect handling strips Authorization
    on a cross-origin hop, but NetworkGateway follows redirects manually
    (Issue #235) and must apply the same protection itself - including to
    non-standard auth headers like x-api-key (used by
    SemanticScholarResolver)."""
    redirect_resp = make_stream_response(
        302, is_redirect=True, headers={"location": "http://other-host.example/final"}
    )
    final_resp = make_stream_response(200)

    gateway._client.send = AsyncMock(side_effect=[redirect_resp, final_resp])

    await gateway.get("http://example.com/start", headers={"x-api-key": "secret-key"})

    assert gateway._client.send.call_count == 2
    second_request = gateway._client.send.call_args_list[1].args[0]
    assert "x-api-key" not in second_request.headers


@pytest.mark.anyio
async def test_keeps_sensitive_headers_on_same_origin_redirect(gateway):
    """A same-origin redirect (e.g. http -> https on the same host, or a
    path-only redirect) is not the cross-origin case Issue #241 is about
    - the auth header must still reach the final hop."""
    redirect_resp = make_stream_response(
        302, is_redirect=True, headers={"location": "http://example.com/final"}
    )
    final_resp = make_stream_response(200)

    gateway._client.send = AsyncMock(side_effect=[redirect_resp, final_resp])

    await gateway.get("http://example.com/start", headers={"x-api-key": "secret-key"})

    second_request = gateway._client.send.call_args_list[1].args[0]
    assert second_request.headers["x-api-key"] == "secret-key"


@pytest.mark.anyio
async def test_response_over_size_cap_is_rejected(gateway):
    """Issue #239: a response body exceeding the size cap must be aborted
    mid-stream rather than fully buffered into memory - exercised through
    the real streaming/cutoff logic (a low max_bytes stands in for the
    real 50MB cap, so the test doesn't need a huge payload)."""
    from zotero_cli.core.utils.url_safety import ResponseTooLargeError, read_capped_async

    async def capped_at_4_bytes(response, _max_bytes=None):
        return await read_capped_async(response, max_bytes=4)

    mock_resp = make_stream_response(200, body=b"x" * 10)
    gateway._client.send = AsyncMock(return_value=mock_resp)

    with patch(
        "zotero_cli.core.utils.url_safety.read_capped_async",
        side_effect=capped_at_4_bytes,
    ):
        with pytest.raises(ResponseTooLargeError):
            await gateway.get("http://example.com")

    mock_resp.aclose.assert_awaited()
