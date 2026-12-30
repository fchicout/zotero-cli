from unittest.mock import Mock, mock_open, patch

import pytest
import requests

from zotero_cli.core.models import ResearchPaper, ZoteroQuery
from zotero_cli.infra.http_client import ZoteroHttpClient
from zotero_cli.infra.zotero_api import ZoteroAPIClient


@pytest.fixture
def api_key():
    return "test_api_key"


@pytest.fixture
def group_id():
    return "1234567"


@pytest.fixture
def client(api_key, group_id):
    # Default is group mode
    client = ZoteroAPIClient(api_key, group_id, "group")
    # Mock the http session
    client.http.session = Mock(spec=requests.Session)
    client.http.session.headers = {}
    return client


def test_init_group_mode(api_key, group_id):
    c = ZoteroAPIClient(api_key, group_id, "group")
    assert c.http.api_prefix == f"https://api.zotero.org/groups/{group_id}"


def test_init_user_mode(api_key):
    user_id = "999"
    c = ZoteroAPIClient(api_key, user_id, "user")
    assert c.http.api_prefix == f"https://api.zotero.org/users/{user_id}"


def test_resolve_key_identity_returns_typed_identity(api_key):
    raw = {"userID": 555, "username": "researcher1", "access": {"user": {"library": True}}}
    with patch(
        "zotero_cli.infra.zotero_api.ZoteroHttpClient.resolve_key_identity", return_value=raw
    ) as mock_resolve:
        identity = ZoteroAPIClient.resolve_key_identity(api_key)

    mock_resolve.assert_called_once_with(api_key)
    assert identity.user_id == 555
    assert identity.username == "researcher1"
    assert identity.access == {"user": {"library": True}}


def test_resolve_key_identity_does_not_require_an_instance(api_key):
    """The whole point (Issue #178): no library_id-carrying ZoteroAPIClient
    needs to be constructed to call this."""
    raw = {"userID": 1, "username": "u", "access": {}}
    with patch(
        "zotero_cli.infra.zotero_api.ZoteroHttpClient.resolve_key_identity", return_value=raw
    ):
        ZoteroAPIClient.resolve_key_identity(api_key)  # called on the class, not an instance


def test_get_items_by_doi_client_side_scan(client):
    """Issue #205 (reopened): Zotero's q/qmode search does not index the
    structured DOI field under either mode - confirmed directly against
    the live Web API - so get_items_by_doi must not rely on
    search_items(ZoteroQuery(q=doi)) (which always returns zero results).
    It scans get_all_items() and filters locally with normalize_doi(), so
    a stored URL-form/differently-cased DOI still matches a bare query."""
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.headers = {}
    mock_response.json.return_value = [
        {"key": "OTHER", "version": 1, "data": {"itemType": "journalArticle", "DOI": "10.1/other"}},
        {
            "key": "MATCH",
            "version": 1,
            "data": {
                "itemType": "journalArticle",
                "DOI": "https://doi.org/10.1109/TSE.2026.3694876",
            },
        },
    ]
    client.http.session.get.return_value = mock_response

    results = list(client.get_items_by_doi("10.1109/tse.2026.3694876"))

    assert [r.key for r in results] == ["MATCH"]
    # Only one page was fetched (2 raw items < the 100-item page limit) -
    # confirms this went through get_all_items()'s pagination, not q= search.
    assert client.http.session.get.call_count == 1
    called_params = client.http.session.get.call_args.kwargs["params"]
    assert "q" not in called_params


def test_get_user_groups(client):
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = [{"id": 1, "data": {"name": "G1"}}]
    mock_response.headers = {}
    client.http.session.get.return_value = mock_response

    groups = client.get_user_groups("123")
    assert len(groups) == 1
    assert groups[0]["data"]["name"] == "G1"
    # HttpClient handles prefix, but here we override
    client.http.session.get.assert_called_with(
        "https://api.zotero.org/users/123/groups",
        params={"limit": 100, "start": 0},
        timeout=(5, 30),
    )


# --- Collection Methods ---


def test_get_all_collections_success(client):
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = [{"key": "C1", "data": {"name": "Col 1"}}]
    mock_response.headers = {"Last-Modified-Version": "100"}
    client.http.session.get.return_value = mock_response

    collections = client.get_all_collections()
    assert len(collections) == 1
    assert collections[0]["key"] == "C1"
    # assert client.http.last_library_version == 100 # Not testing http client internals here, but result


def test_get_all_collections_failure(client):
    """Issue #369: a request failure is an error, not an empty collection list."""
    from zotero_cli.core.exceptions import Unavailable

    client.http.session.get.side_effect = requests.exceptions.RequestException("API Error")
    with pytest.raises(Unavailable):
        client.get_all_collections()


# --- Item Fetching Methods ---


def test_get_items_by_tag_pagination(client):
    res1 = Mock()
    res1.status_code = 200
    res1.json.return_value = [
        {"key": f"K{i}", "data": {"title": f"T{i}"}, "meta": {}, "version": 1} for i in range(100)
    ]
    res1.headers = {"Last-Modified-Version": "101"}

    res2 = Mock()
    res2.status_code = 200
    res2.json.return_value = []
    res2.headers = {"Last-Modified-Version": "101"}

    client.http.session.get.side_effect = [res1, res2]

    items = list(client.get_items_by_tag("test-tag"))
    assert len(items) == 100
    assert client.http.session.get.call_count == 2


def test_get_item_success(client):
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "key": "K1",
        "data": {"title": "T1"},
        "meta": {},
        "version": 1,
    }
    mock_response.headers = {}
    client.http.session.get.return_value = mock_response

    item = client.get_item("K1")
    assert item is not None
    assert item.key == "K1"


def test_get_items_in_collection_top_only(client):
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = [
        {"key": "K1", "data": {"title": "Top Item"}, "meta": {}, "version": 1}
    ]
    mock_response.headers = {}
    client.http.session.get.return_value = mock_response

    items = list(client.get_items_in_collection("C1", top_only=True))
    assert len(items) == 1

    # Verify correct endpoint
    args, kwargs = client.http.session.get.call_args
    assert "/collections/C1/items/top" in args[0]


def test_get_orphan_items_all(client):
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = [
        {"key": "K1", "data": {"title": "Orphan Item"}, "meta": {}, "version": 1}
    ]
    mock_response.headers = {}
    client.http.session.get.return_value = mock_response

    items = list(client.get_orphan_items(top_only=False))
    assert len(items) == 1
    assert items[0].key == "K1"

    # Verify correct endpoint and parameters
    args, kwargs = client.http.session.get.call_args
    assert args[0].endswith("/items")
    assert kwargs["params"]["collection"] == "none"


def test_get_orphan_items_top_only(client):
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = [
        {"key": "K2", "data": {"title": "Top Orphan Item"}, "meta": {}, "version": 1}
    ]
    mock_response.headers = {}
    client.http.session.get.return_value = mock_response

    items = list(client.get_orphan_items(top_only=True))
    assert len(items) == 1
    assert items[0].key == "K2"

    # Verify correct endpoint and parameters
    args, kwargs = client.http.session.get.call_args
    assert args[0].endswith("/items/top")
    assert kwargs["params"]["collection"] == "none"


# --- Item Modification Methods ---


def test_create_item_success(client):
    paper = ResearchPaper(
        title="Test",
        abstract="Test Abstract",
        authors=["A. Smith"],
        year="2023",
        arxiv_id="1",
        doi="10/1",
        url="u",
    )

    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"successful": {"0": {"key": "K1"}}}
    mock_response.headers = {}
    client.http.session.post.return_value = mock_response

    success = client.create_item(paper, "COL_ID")
    assert success is True

    # Verify payload
    args, kwargs = client.http.session.post.call_args
    payload = kwargs["json"][0]
    assert payload["title"] == "Test"


def test_create_note_success(client):
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"successful": {"0": {"key": "N1"}}}
    mock_response.headers = {}
    client.http.session.post.return_value = mock_response

    success = client.create_note("K1", "<div>Note</div>")
    assert success is True


# --- Delete Item (Retry Logic handled by Http Client but tested via API Client) ---


def test_delete_item_sends_the_item_version_and_fails_on_412(client):
    """Issue #384: the item's own version goes in If-Unmodified-Since-Version;
    a 412 (the item changed since) is a failure, not retried under a newer
    version and not reported as success."""
    res412 = Mock()
    res412.status_code = 412
    res412.headers = {"Last-Modified-Version": "50"}
    client.http.session.delete.return_value = res412

    assert client.delete_item("K1", 40) is False
    assert client.http.session.delete.call_count == 1
    headers = client.http.session.delete.call_args.kwargs["headers"]
    assert headers["If-Unmodified-Since-Version"] == "40"


def test_delete_item_succeeds_on_204_with_the_item_version(client):
    res204 = Mock()
    res204.status_code = 204
    res204.headers = {"Last-Modified-Version": "51"}
    client.http.session.delete.return_value = res204

    assert client.delete_item("K1", 40) is True
    headers = client.http.session.delete.call_args.kwargs["headers"]
    assert headers["If-Unmodified-Since-Version"] == "40"


def test_delete_item_without_a_version_uses_the_current_one(client):
    current = Mock()
    current.version = 77
    res204 = Mock()
    res204.status_code = 204
    res204.headers = {}
    client.http.session.delete.return_value = res204

    with patch.object(client, "get_item", return_value=current):
        assert client.delete_item("K1", 0) is True
    headers = client.http.session.delete.call_args.kwargs["headers"]
    assert headers["If-Unmodified-Since-Version"] == "77"


# --- Trash / restore through the `deleted` flag (Issue #402) ---


def _patch_response(status):
    res = Mock()
    res.status_code = status
    res.headers = {"Last-Modified-Version": "60"}
    return res


def test_trash_item_sets_the_deleted_flag_with_the_item_version(client):
    client.http.session.patch.return_value = _patch_response(204)

    assert client.trash_item("K1", 40) is True
    call = client.http.session.patch.call_args
    assert call.kwargs["headers"]["If-Unmodified-Since-Version"] == "40"
    assert call.kwargs["json"] == {"deleted": 1}
    assert call.args[0].endswith("/items/K1")


def test_restore_item_clears_the_deleted_flag(client):
    client.http.session.patch.return_value = _patch_response(204)

    assert client.restore_item("K1", 41) is True
    call = client.http.session.patch.call_args
    assert call.kwargs["json"] == {"deleted": 0}
    assert call.kwargs["headers"]["If-Unmodified-Since-Version"] == "41"


def test_trash_item_fails_on_412_without_retrying(client):
    """The item changed since it was read: nothing is written, nothing retried."""
    client.http.session.patch.return_value = _patch_response(412)

    assert client.trash_item("K1", 40) is False
    assert client.http.session.patch.call_count == 1


def test_trash_item_without_a_version_uses_the_current_one(client):
    current = Mock()
    current.version = 88
    client.http.session.patch.return_value = _patch_response(204)

    with patch.object(client, "get_item", return_value=current):
        assert client.trash_item("K1") is True
    assert (
        client.http.session.patch.call_args.kwargs["headers"]["If-Unmodified-Since-Version"] == "88"
    )


def test_trash_item_swallows_transport_errors_as_false(client):
    client.http.session.patch.side_effect = Exception("boom")

    assert client.trash_item("K1", 40) is False
    assert client.restore_item("K1", 40) is False


def test_trash_item_of_a_missing_item_is_false(client):
    with patch.object(client, "get_item", return_value=None):
        assert client.trash_item("NOPE") is False
    client.http.session.patch.assert_not_called()


def test_patch_sends_the_objects_own_version_not_the_library_one(client):
    client.http.session.patch.return_value = _patch_response(204)

    client.http.patch("items/K1", json_data={"title": "x"}, version_check=True, version=5)
    assert (
        client.http.session.patch.call_args.kwargs["headers"]["If-Unmodified-Since-Version"] == "5"
    )
    client.http.last_library_version = 999
    client.http.patch("items/K1", json_data={"title": "x"}, version_check=True)
    assert (
        client.http.session.patch.call_args.kwargs["headers"]["If-Unmodified-Since-Version"]
        == "999"
    )


def test_delete_collection_fails_on_412(client):
    res412 = Mock()
    res412.status_code = 412
    res412.headers = {}
    client.http.session.delete.return_value = res412

    assert client.delete_collection("C1", 9) is False
    assert client.http.session.delete.call_count == 1
    headers = client.http.session.delete.call_args.kwargs["headers"]
    assert headers["If-Unmodified-Since-Version"] == "9"


# --- Upload Attachment (Complex) ---


@patch("os.path.getsize")
@patch("os.path.basename")
@patch("os.path.getmtime")
@patch("builtins.open", new_callable=mock_open, read_data=b"file content")
@patch("zotero_cli.infra.http_client.requests.post")  # Patch the requests used in upload_file
def test_upload_attachment_full_sequence(
    mock_req_post, mock_file, mock_mtime, mock_basename, mock_getsize, client
):
    mock_basename.return_value = "test.pdf"
    mock_mtime.return_value = 1000.0
    mock_getsize.return_value = 12

    # 1. Create Attachment
    res_create = Mock()
    res_create.status_code = 200
    res_create.json.return_value = {"successful": {"0": {"key": "ATTACH_KEY"}}}
    res_create.headers = {}

    # 2. Authorization
    res_auth = Mock()
    res_auth.status_code = 200
    res_auth.json.return_value = {
        "exists": 0,
        "url": "http://s3.upload",
        "params": {"p1": "v1"},
        "uploadKey": "UPLOAD_KEY",
    }
    res_auth.headers = {}

    # 4. Register
    res_reg = Mock()
    res_reg.status_code = 200
    res_reg.headers = {}

    # Session calls: POST (create), POST (auth), POST (register)
    client.http.session.post.side_effect = [res_create, res_auth, res_reg]

    # 3. Actual Upload (requests.post via http.upload_file)
    res_upload = Mock()
    res_upload.status_code = 200
    mock_req_post.return_value = res_upload

    success = client.upload_attachment("PARENT_KEY", "/path/to/test.pdf")

    assert success is True
    assert client.http.session.post.call_count == 3
    mock_req_post.assert_called_once()


def _upload_and_first_payload(client, tmp_path, parent, item_data=None):
    """Runs a real upload of a small file and returns the item the client created first."""
    path = tmp_path / "paper.pdf"
    path.write_bytes(b"%PDF-1.7 x")
    created = Mock(spec=requests.Response, status_code=200, headers={})
    created.json.return_value = {"successful": {"0": {"key": "ATTACH_KEY"}}}
    authorised = Mock(spec=requests.Response, status_code=200, headers={})
    authorised.json.return_value = {"exists": 1}  # nothing to send: the file is already there
    client.http.session.post.side_effect = [created, authorised]

    assert client.upload_attachment(parent, str(path), "application/pdf", item_data) is True

    return client.http.session.post.call_args_list[0].kwargs["json"][0]


def test_a_stand_alone_attachment_is_created_without_a_parent_and_in_its_collections(
    client, tmp_path
):
    """Issue #681."""
    item = _upload_and_first_payload(client, tmp_path, None, {"collections": ["COL1", "COL2"]})

    assert "parentItem" not in item
    assert item["collections"] == ["COL1", "COL2"]
    assert item["itemType"] == "attachment"
    assert item["title"] == "paper.pdf"


def test_an_attachment_of_an_item_keeps_its_parent_and_has_no_collections(client, tmp_path):
    item = _upload_and_first_payload(client, tmp_path, "PARENT_KEY")

    assert item["parentItem"] == "PARENT_KEY"
    assert "collections" not in item


def test_upload_attachment_item_returns_the_key_of_the_new_attachment(client, tmp_path):
    """Issue #685: a restore needs it to hang the annotations on the restored PDF."""
    path = tmp_path / "paper.pdf"
    path.write_bytes(b"%PDF-1.7 x")
    created = Mock(spec=requests.Response, status_code=200, headers={})
    created.json.return_value = {"successful": {"0": {"key": "ATTACH_KEY"}}}
    authorised = Mock(spec=requests.Response, status_code=200, headers={})
    authorised.json.return_value = {"exists": 1}
    client.http.session.post.side_effect = [created, authorised]

    assert client.upload_attachment_item("PARENT_KEY", str(path)) == "ATTACH_KEY"


def test_upload_attachment_item_returns_none_when_the_item_cannot_be_created(client, tmp_path):
    path = tmp_path / "paper.pdf"
    path.write_bytes(b"%PDF-1.7 x")
    refused = Mock(spec=requests.Response, status_code=200, headers={})
    refused.json.return_value = {"successful": {}, "failed": {"0": {"code": 400, "message": "no"}}}
    client.http.session.post.side_effect = [refused]

    assert client.upload_attachment_item("PARENT_KEY", str(path)) is None
    assert client.upload_attachment("PARENT_KEY", str(path)) is False


def test_a_saved_search_is_created_with_its_name_and_conditions(client):
    """Issue #678."""
    created = Mock(spec=requests.Response, status_code=200, headers={})
    created.json.return_value = {"successful": {"0": {"key": "SEARCHKY"}}}
    client.http.session.post.return_value = created
    conditions = [{"condition": "collection", "operator": "is", "value": "COL12345"}]

    key = client.create_search("Unread in Reviews", conditions)

    assert key == "SEARCHKY"
    call = client.http.session.post.call_args
    assert call.args[0].endswith("/searches")
    assert call.kwargs["json"] == [{"name": "Unread in Reviews", "conditions": conditions}]


def test_a_refused_saved_search_gives_none(client, monkeypatch):
    client.http.session.post.side_effect = requests.ConnectionError("down")
    # The retries happen; the waits between them (30 s in all) don't need to.
    waits: list[float] = []
    monkeypatch.setattr(ZoteroHttpClient._post_with_retries.retry, "sleep", waits.append)

    assert client.create_search("Anything", []) is None
    assert client.http.session.post.call_count == 5
    assert len(waits) == 4


def test_a_restored_attachment_keeps_its_title_and_is_uploaded_under_its_own_file_name(
    client, tmp_path
):
    """Issue #684: both used to be the name of the temporary file."""
    archived = {
        "title": "Full Text PDF",
        "filename": "Ferrag et al. - 2026 - 6G-bench.pdf",
        "linkMode": "imported_url",
        "url": "https://example.org/getPDF",
        "accessDate": "2026-08-23T18:51:17Z",
        "tags": [{"tag": "read"}],
    }
    item = _upload_and_first_payload(client, tmp_path, "PARENT_KEY", archived)

    assert item["title"] == "Full Text PDF"
    assert item["linkMode"] == "imported_url"
    assert item["url"] == "https://example.org/getPDF"
    assert item["accessDate"] == "2026-08-23T18:51:17Z"
    assert item["tags"] == [{"tag": "read"}]
    authorisation = client.http.session.post.call_args_list[1].kwargs["data"]
    assert authorisation["filename"] == "Ferrag et al. - 2026 - 6G-bench.pdf"


def test_without_a_filename_in_the_item_data_the_file_name_is_used(client, tmp_path):
    _upload_and_first_payload(client, tmp_path, "PARENT_KEY")

    assert client.http.session.post.call_args_list[1].kwargs["data"]["filename"] == "paper.pdf"


def test_item_data_cannot_replace_the_parent(client, tmp_path):
    item = _upload_and_first_payload(client, tmp_path, "PARENT_KEY", {"parentItem": "OTHER"})

    assert item["parentItem"] == "PARENT_KEY"


# --- Generic CRUD Tests ---


def test_create_generic_item(client):
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"successful": {"0": {"key": "GEN_KEY"}}}
    mock_response.headers = {}
    client.http.session.post.return_value = mock_response

    key = client.create_generic_item({"itemType": "book", "title": "My Book"})
    assert key == "GEN_KEY"
    args, kwargs = client.http.session.post.call_args
    assert kwargs["json"][0]["itemType"] == "book"


def test_update_item(client):
    mock_response = Mock()
    mock_response.status_code = 204
    mock_response.headers = {}
    client.http.session.patch.return_value = mock_response
    client.http.last_library_version = 900  # newer than the item: must not be what is sent

    success = client.update_item("K1", 7, {"title": "New Title"})
    assert success is True
    # Verify session call
    args, kwargs = client.http.session.patch.call_args
    # The URL will be full prefix + endpoint
    assert "items/K1" in args[0]
    assert kwargs["json"] == {"title": "New Title"}
    assert kwargs["headers"]["If-Unmodified-Since-Version"] == "7"


def test_get_collection_success(client):
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"key": "C1", "data": {"name": "Col 1"}}
    mock_response.headers = {}
    client.http.session.get.return_value = mock_response

    col = client.get_collection("C1")
    assert col["key"] == "C1"
    assert "/collections/C1" in client.http.session.get.call_args[0][0]


def test_delete_collection_success(client):
    mock_response = Mock()
    mock_response.status_code = 204
    mock_response.headers = {}
    client.http.session.delete.return_value = mock_response

    success = client.delete_collection("C1", 1)
    assert success is True
    assert "/collections/C1" in client.http.session.delete.call_args[0][0]


def test_rename_collection_success(client):
    mock_response = Mock()
    mock_response.status_code = 204
    mock_response.headers = {}
    client.http.session.patch.return_value = mock_response

    success = client.rename_collection("C1", 1, "New Name")
    assert success is True
    # Verify payload
    args, kwargs = client.http.session.patch.call_args
    assert kwargs["json"]["name"] == "New Name"


# --- New Read Methods ---


def test_get_tags_for_item(client):
    client.http.session.get.return_value.json.return_value = [{"tag": "T1"}, {"tag": "T2"}]
    client.http.session.get.return_value.status_code = 200
    client.http.session.get.return_value.headers = {}
    tags = client.get_tags_for_item("K1")
    assert tags == ["T1", "T2"]
    assert "items/K1/tags" in client.http.session.get.call_args[0][0]


def test_delete_tags_chunking(client):
    # 60 tags should result in 2 chunks (50 + 10)
    tags = [f"tag{i}" for i in range(60)]
    mock_resp = Mock()
    mock_resp.status_code = 204
    mock_resp.headers = {}
    client.http.session.delete.return_value = mock_resp

    success = client.delete_tags(tags, 1)
    assert success is True
    assert client.http.session.delete.call_count == 2


def test_get_item_template(client):
    mock_resp = Mock()
    mock_resp.status_code = 200
    mock_resp.headers = {}
    mock_resp.json.return_value = {"itemType": "thesis", "title": ""}
    client.http.session.get.return_value = mock_resp

    template = client.get_item_template("thesis")
    assert template["itemType"] == "thesis"
    client.http.session.get.assert_called_with(
        "https://api.zotero.org/items/new", params={"itemType": "thesis"}, timeout=(5, 30)
    )


def test_update_items_success(client):
    mock_resp = Mock()
    mock_resp.status_code = 200
    mock_resp.headers = {}
    client.http.session.post.return_value = mock_resp

    items = [{"key": f"K{i}", "version": 1, "title": f"T{i}"} for i in range(60)]
    success = client.update_items(items)
    assert success is True
    assert client.http.session.post.call_count == 2  # 50 + 10 chunking


def test_update_items_failure(client):
    client.http.session.post.side_effect = Exception("API Error")
    success = client.update_items([{"key": "K1"}])
    assert success is False


def test_update_note_412_is_not_applied_and_not_retried(client):
    """Issue #577: a 412 means someone else changed the note. It used to be re-sent under
    the library version, overwriting their edit, and reported as a success."""
    res412 = Mock()
    res412.status_code = 412
    res412.headers = {}
    client.http.session.patch.return_value = res412
    client.http.last_library_version = 150

    success = client.update_note("N1", 100, "New content")

    assert success is False
    assert client.http.session.patch.call_count == 1
    sent = client.http.session.patch.call_args.kwargs
    assert sent["headers"]["If-Unmodified-Since-Version"] == "100"


def test_update_item_metadata(client):
    mock_resp = Mock()
    mock_resp.status_code = 204
    mock_resp.headers = {}
    client.http.session.patch.return_value = mock_resp

    success = client.update_item_metadata("K1", 1, {"title": "New"})
    assert success is True


@patch("builtins.open", new_callable=mock_open)
def test_download_attachment_success(mock_file, client):
    mock_resp = Mock()
    mock_resp.status_code = 200
    mock_resp.headers = {}
    mock_resp.is_redirect = False
    mock_resp.is_permanent_redirect = False
    mock_resp.iter_content.return_value = [b"chunk1", b"chunk2"]
    client.http.session.get.return_value = mock_resp

    success = client.download_attachment("K1", "save.pdf")
    assert success is True
    mock_file.assert_called_once_with("save.pdf", "wb")
    mock_file().write.assert_any_call(b"chunk1")
    mock_file().write.assert_any_call(b"chunk2")


@patch("builtins.open", new_callable=mock_open)
def test_download_attachment_follows_storage_redirect_without_the_api_key(mock_file, client):
    """Zotero redirects file downloads to S3; the Zotero-API-Key header
    must not travel with that request."""
    redirect = Mock(status_code=302, is_redirect=True, is_permanent_redirect=False)
    redirect.headers = {"Location": "https://zoterofilestorage.s3.amazonaws.com/x?sig=1"}
    client.http.session.get.return_value = redirect

    s3_resp = Mock(status_code=200)
    s3_resp.iter_content.return_value = [b"%PDF-1.7"]
    with patch("zotero_cli.infra.zotero_api.safe_get", return_value=s3_resp) as safe_get:
        assert client.download_attachment("K1", "save.pdf") is True

    assert client.http.session.get.call_args.kwargs["allow_redirects"] is False
    safe_get.assert_called_once()
    assert safe_get.call_args.args[0] == "https://zoterofilestorage.s3.amazonaws.com/x?sig=1"
    sent_headers = safe_get.call_args.kwargs.get("headers") or {}
    assert not any(h.lower() == "zotero-api-key" for h in sent_headers)
    mock_file().write.assert_any_call(b"%PDF-1.7")


def test_download_attachment_failure(client):
    client.http.session.get.side_effect = Exception("Download error")
    success = client.download_attachment("K1", "save.pdf")
    assert success is False


def test_update_attachment_link(client):
    mock_resp = Mock()
    mock_resp.status_code = 204
    mock_resp.headers = {}
    client.http.session.patch.return_value = mock_resp

    success = client.update_attachment_link("K1", 1, "new_path.pdf")
    assert success is True


def test_is_thesis_paper(client):
    # Case 1: Degree Level in extra
    paper1 = ResearchPaper(title="T1", abstract="A1", extra="Degree Level: masterThesis")
    assert client._is_thesis_paper(paper1) is True

    # Case 2: URL has academic repository markers
    paper2 = ResearchPaper(title="T2", abstract="A2", url="http://bdtd.ibict.br/tede/123")
    assert client._is_thesis_paper(paper2) is True

    # Case 3: Standard journal article
    paper3 = ResearchPaper(title="T3", abstract="A3", url="http://example.com/paper")
    assert client._is_thesis_paper(paper3) is False


def test_build_thesis_payload(client):
    paper = ResearchPaper(
        title="My Thesis",
        abstract="Abstract of my thesis",
        publication="My University",
        url="http://example.com/thesis",
        doi="10.1234/thesis",
        year="2024",
        extra="Degree Level: doctoralDissertation\nAdvisor: Prof. Smith\nSome extra info",
    )
    creators = [{"creatorType": "author", "name": "John Doe"}]

    payload = client._build_thesis_payload(paper, creators, "COL_123")

    assert payload["itemType"] == "thesis"
    assert payload["title"] == "My Thesis"
    assert payload["abstractNote"] == "Abstract of my thesis"
    assert payload["creators"] == creators
    assert payload["collections"] == ["COL_123"]
    assert payload["thesisType"] == "Doctoral Dissertation"
    assert payload["university"] == "My University"
    assert payload["url"] == "http://example.com/thesis"
    assert payload["DOI"] == "10.1234/thesis"
    assert payload["date"] == "2024"
    assert payload["extra"] == "Advisor: Prof. Smith\nSome extra info"


@patch("zotero_cli.infra.zotero_api.safe_get")
@patch("pathlib.Path.unlink")
def test_create_item_thesis_with_pdf(mock_unlink, mock_get, client):
    paper = ResearchPaper(
        title="BDTD Thesis",
        abstract="Thesis abstract",
        extra="Degree Level: masterThesis",
        pdf_url="http://bdtd.ibict.br/thesis.pdf",
    )

    # Mock post item response
    mock_post_resp = Mock()
    mock_post_resp.status_code = 200
    mock_post_resp.json.return_value = {"successful": {"0": {"key": "THESIS_KEY"}}}
    mock_post_resp.headers = {}
    client.http.session.post.return_value = mock_post_resp

    # Mock PDF download response - Issue #235: create_item now fetches via
    # safe_get (SSRF-validated) instead of bare requests.get, and verifies
    # the %PDF magic bytes on the first streamed chunk before uploading.
    mock_pdf_resp = Mock()
    mock_pdf_resp.status_code = 200
    mock_pdf_resp.iter_content.return_value = [b"%PDF-1.4 pdf chunk"]
    mock_get.return_value = mock_pdf_resp

    # Mock upload_attachment
    client.upload_attachment = Mock(return_value=True)

    with patch("zotero_cli.infra.zotero_api.open", mock_open()):
        success = client.create_item(paper, "COL_123")
        assert success is True
        client.upload_attachment.assert_called_once()
        mock_unlink.assert_called_once()


@patch("zotero_cli.infra.zotero_api.safe_get")
def test_create_item_thesis_pdf_download_exception(mock_get, client):
    paper = ResearchPaper(
        title="BDTD Thesis Failed",
        abstract="Thesis abstract",
        extra="Degree Level: masterThesis",
        pdf_url="http://bdtd.ibict.br/thesis.pdf",
    )

    # Mock post item response
    mock_post_resp = Mock()
    mock_post_resp.status_code = 200
    mock_post_resp.json.return_value = {"successful": {"0": {"key": "THESIS_KEY"}}}
    mock_post_resp.headers = {}
    client.http.session.post.return_value = mock_post_resp

    # Mock PDF download exception
    mock_get.side_effect = Exception("Network Timeout")
    client.upload_attachment = Mock()

    # We patch open locally in zotero_api to prevent any potential crashes in other imports
    with patch("zotero_cli.infra.zotero_api.open", mock_open()):
        # Should handle the exception gracefully without failing the overall create_item
        success = client.create_item(paper, "COL_123")
        assert success is True
        client.upload_attachment.assert_not_called()


def test_create_item_thesis_refuses_unsafe_pdf_url(client):
    """Issue #235: paper.pdf_url originates from a third-party metadata
    provider - an internal/private-address URL must not be fetched, and
    must not fail the overall item creation."""
    paper = ResearchPaper(
        title="BDTD Thesis",
        abstract="Thesis abstract",
        extra="Degree Level: masterThesis",
        pdf_url="http://169.254.169.254/latest/meta-data/",
    )

    mock_post_resp = Mock()
    mock_post_resp.status_code = 200
    mock_post_resp.json.return_value = {"successful": {"0": {"key": "THESIS_KEY"}}}
    mock_post_resp.headers = {}
    client.http.session.post.return_value = mock_post_resp

    client.upload_attachment = Mock()

    success = client.create_item(paper, "COL_123")
    assert success is True
    client.upload_attachment.assert_not_called()


@patch("zotero_cli.infra.zotero_api.safe_get")
@patch("pathlib.Path.unlink")
def test_create_item_thesis_rejects_non_pdf_content(mock_unlink, mock_get, client):
    """A response that isn't actually a PDF (wrong magic bytes) must not
    be uploaded (Issue #235)."""
    paper = ResearchPaper(
        title="BDTD Thesis",
        abstract="Thesis abstract",
        extra="Degree Level: masterThesis",
        pdf_url="http://bdtd.ibict.br/thesis.pdf",
    )

    mock_post_resp = Mock()
    mock_post_resp.status_code = 200
    mock_post_resp.json.return_value = {"successful": {"0": {"key": "THESIS_KEY"}}}
    mock_post_resp.headers = {}
    client.http.session.post.return_value = mock_post_resp

    mock_pdf_resp = Mock()
    mock_pdf_resp.status_code = 200
    mock_pdf_resp.iter_content.return_value = [b"<html>not a pdf</html>"]
    mock_get.return_value = mock_pdf_resp

    client.upload_attachment = Mock()

    with patch("zotero_cli.infra.zotero_api.open", mock_open()):
        success = client.create_item(paper, "COL_123")

    assert success is True


@patch("zotero_cli.infra.zotero_api.safe_get")
@patch("pathlib.Path.unlink")
def test_create_item_thesis_cleans_up_when_response_too_large(mock_unlink, mock_get, client):
    """Issue #239: a thesis PDF response exceeding the size cap must not
    be uploaded, and the partially-written temp file must be cleaned up
    rather than left behind (the disk-exhaustion vector this cap exists
    to prevent) - without failing the overall item creation."""
    from zotero_cli.core.utils.url_safety import ResponseTooLargeError

    paper = ResearchPaper(
        title="BDTD Thesis",
        abstract="Thesis abstract",
        extra="Degree Level: masterThesis",
        pdf_url="http://bdtd.ibict.br/thesis.pdf",
    )

    mock_post_resp = Mock()
    mock_post_resp.status_code = 200
    mock_post_resp.json.return_value = {"successful": {"0": {"key": "THESIS_KEY"}}}
    mock_post_resp.headers = {}
    client.http.session.post.return_value = mock_post_resp

    mock_pdf_resp = Mock()
    mock_pdf_resp.status_code = 200

    def fake_iter_content(chunk_size=None):
        yield b"%PDF-1.4 partial"
        raise ResponseTooLargeError("too big")

    mock_pdf_resp.iter_content.side_effect = fake_iter_content
    mock_get.return_value = mock_pdf_resp

    client.upload_attachment = Mock()

    with patch("zotero_cli.infra.zotero_api.open", mock_open()):
        success = client.create_item(paper, "COL_123")

    assert success is True
    client.upload_attachment.assert_not_called()
    mock_unlink.assert_called_once()
    client.upload_attachment.assert_not_called()
    mock_unlink.assert_called_once()


def test_search_with_a_small_limit_is_one_request(client):
    """Issue #438: `search aa --limit 5` paged through every hit."""
    from itertools import islice

    page = Mock()
    page.status_code = 200
    page.headers = {"Total-Results": "300"}
    page.json.return_value = [
        {"key": f"K{n:07d}", "version": 1, "data": {"itemType": "journalArticle"}}
        for n in range(100)
    ]
    client.http.session.get.return_value = page

    found = list(islice(client.search_items(ZoteroQuery(q="aa")), 5))

    assert len(found) == 5
    assert client.http.session.get.call_count == 1


def test_get_items_by_doi_scans_top_level_items_only(client):
    """Issue #438: attachments and notes have no DOI; skipping them about
    halves the pages of the scan."""
    page = Mock()
    page.status_code = 200
    page.headers = {}
    page.json.return_value = []
    client.http.session.get.return_value = page

    list(client.get_items_by_doi("10.1/x"))

    url = client.http.session.get.call_args.args[0]
    assert url.endswith("/items/top")


@patch("builtins.open", new_callable=mock_open)
def test_download_attachment_refuses_a_body_over_the_size_cap(mock_file, client):
    """Issue #611: the S3 download is capped like every other download."""
    mock_resp = Mock(
        spec=requests.Response, status_code=200, is_redirect=False, is_permanent_redirect=False
    )
    mock_resp.headers = {"Content-Length": str(10**12)}
    mock_resp.iter_content.return_value = [b"x"]
    client.http.session.get.return_value = mock_resp

    assert client.download_attachment("K1", "save.pdf") is False
