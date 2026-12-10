"""Issue #719: `safe_async_get` never carries a credential to another origin.

It follows redirects itself, so it has to do what a browser or httpx does: a header that
authenticates (Authorization, X-API-Key, Zotero-API-Key, Cookie) goes only to the origin it was
meant for. Public IP literals stand in for hosts; a transport answers instead of the network."""

from typing import List

import httpx
import pytest

from zotero_cli.core.utils.url_safety import UnsafeURLError, safe_async_get

HOME = "http://93.184.216.34"
OTHER = "http://8.8.8.8"
CREDENTIALS = ["Authorization", "X-API-Key", "Zotero-API-Key", "Cookie", "x-api-key"]


def client_for(seen: List[httpx.Request], target: str) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": target})
        return httpx.Response(200, text="ok")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


@pytest.mark.anyio
@pytest.mark.parametrize("header", CREDENTIALS)
async def test_a_cross_origin_redirect_drops_the_credential(header):
    seen: List[httpx.Request] = []
    async with client_for(seen, f"{OTHER}/final") as client:
        await safe_async_get(client, f"{HOME}/start", headers={header: "secret", "Accept": "x/y"})

    assert header.lower() not in {k.lower() for k in seen[-1].headers}
    assert seen[-1].headers["Accept"] == "x/y"


@pytest.mark.anyio
@pytest.mark.parametrize("header", CREDENTIALS)
async def test_a_same_origin_redirect_keeps_the_credential(header):
    seen: List[httpx.Request] = []
    async with client_for(seen, f"{HOME}/final") as client:
        await safe_async_get(client, f"{HOME}/start", headers={header: "secret"})

    assert seen[-1].headers[header] == "secret"


@pytest.mark.anyio
async def test_a_credential_dropped_once_is_not_restored_on_a_later_hop():
    seen: List[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        hops = {"/start": f"{OTHER}/middle", "/middle": f"{HOME}/final"}
        if request.url.path in hops:
            return httpx.Response(302, headers={"Location": hops[request.url.path]})
        return httpx.Response(200)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False
    ) as client:
        await safe_async_get(client, f"{HOME}/start", headers={"X-API-Key": "secret"})

    assert len(seen) == 3
    assert "x-api-key" not in seen[-1].headers


@pytest.mark.anyio
async def test_a_redirect_loop_is_cut_off():
    seen: List[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"Location": f"{HOME}/again"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False
    ) as client:
        with pytest.raises(UnsafeURLError, match="Too many redirects"):
            await safe_async_get(client, f"{HOME}/start")

    assert len(seen) >= 3
