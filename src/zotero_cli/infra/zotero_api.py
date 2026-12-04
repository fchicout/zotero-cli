import hashlib
import logging
import os
from typing import Any, Callable, Dict, Iterator, List, Optional, TypeVar, cast

import requests

from zotero_cli.core import annotations as annotation_records
from zotero_cli.core.exceptions import AuthError, NotFound, ZoteroCliError
from zotero_cli.core.interfaces import ZoteroGateway
from zotero_cli.core.logging_config import redact
from zotero_cli.core.models import (
    KeyIdentity,
    ResearchPaper,
    WriteOutcome,
    WriteStatus,
    ZoteroQuery,
)
from zotero_cli.core.utils.collection_resolver import resolve_collection_key
from zotero_cli.core.utils.normalization import normalize_doi, strip_doi_prefix
from zotero_cli.core.utils.url_safety import (
    ResponseTooLargeError,
    UnsafeURLError,
    iter_capped_content,
    safe_get,
)
from zotero_cli.core.zotero_item import ZoteroItem
from zotero_cli.infra.http_client import ZoteroHttpClient, is_duplicate_write

logger = logging.getLogger(__name__)

T = TypeVar("T")

# The Web API's maximum page size.
PAGE_SIZE = 100


def _total_results(response: requests.Response) -> Optional[int]:
    """The `Total-Results` header as an int, or None if absent/unparseable."""
    try:
        return int(response.headers["Total-Results"])
    except (KeyError, TypeError, ValueError):
        return None


class ZoteroAPIClient(ZoteroGateway):
    """
    Implementation of ZoteroGateway using ZoteroHttpClient.
    Focuses on Domain Object mapping (JSON -> ZoteroItem) and Business Logic.
    """

    def __init__(self, api_key: str, library_id: str, library_type: str = "group"):
        self.http = ZoteroHttpClient(api_key, library_id, library_type)

    @staticmethod
    def resolve_key_identity(api_key: str) -> KeyIdentity:
        """
        Resolves the userID/username/access scopes for a bare Zotero API
        key, with no library_id required (Issue #178) - this is how a
        caller discovers their personal library_id (== userID) in the
        first place, e.g. an account-setup flow that hasn't asked for a
        library/group yet. A `@staticmethod` deliberately, since the
        instance constructor above requires the library_id this method
        exists to produce.
        """
        data = ZoteroHttpClient.resolve_key_identity(api_key)
        return KeyIdentity(
            user_id=data["userID"],
            username=data.get("username", ""),
            access=data.get("access", {}),
        )

    def _safe_execute(self, operation: str, default_val: T, func: Callable[[], T]) -> T:
        """`default_val` only when the object genuinely doesn't exist (404).
        Any other failure - a rejected key, an outage, a server error -
        propagates as a typed error (Issue #369): it used to be reported as
        "not found" or an empty list, with exit status 0."""
        try:
            return func()
        except NotFound as e:
            logger.info("ZoteroAPIClient: %s: not found (%s)", operation, e)
            return default_val

    def _parse_write_response(self, response: requests.Response) -> Optional[str]:
        if is_duplicate_write(response):
            # The object exists (created by an earlier attempt of this same
            # request), but Zotero doesn't say its key again (Issue #409).
            logger.warning(
                "ZoteroAPIClient: the object was already created by an earlier attempt of this "
                "request; its key is not known here, so it is reported as not created."
            )
            return None
        data = cast(Dict[str, Any], response.json())
        if "successful" in data and data["successful"]:
            first_index = next(iter(data["successful"].keys()))
            return str(data["successful"][first_index]["key"])
        if "failed" in data and data["failed"]:
            logger.warning(f"ZoteroAPIClient: Write failed details: {data['failed']}")
        return None

    def _paginate(
        self, endpoint: str, params: Optional[Dict] = None, use_prefix: bool = True
    ) -> Iterator[Dict[str, Any]]:
        """
        Yields every object of a listing endpoint, following `start` until
        `Total-Results` is reached (or, without that header, until a short
        page). Errors propagate: callers decide between failing and a
        default, never a silently truncated list (Issue #394).
        """
        page_params = dict(params or {})
        page_params["limit"] = PAGE_SIZE
        start = 0
        while True:
            page_params["start"] = start
            response = self.http.get(endpoint, params=page_params, use_prefix=use_prefix)
            batch = response.json()
            if not isinstance(batch, list):
                raise ValueError(f"expected a list from {endpoint}, got {type(batch).__name__}")
            yield from cast(List[Dict[str, Any]], batch)
            start += len(batch)
            total = _total_results(response)
            if not batch or (total is not None and start >= total):
                break
            if total is None and len(batch) < PAGE_SIZE:
                break

    def _paginate_items(self, endpoint: str, params: Optional[Dict] = None) -> Iterator[ZoteroItem]:
        # An error mid-listing propagates (Issue #369): stopping quietly used
        # to hand callers a truncated list (a partial backup, export or
        # report) with exit status 0.
        for raw in self._paginate(endpoint, params):
            yield ZoteroItem.from_raw_zotero_item(raw)

    # --- Read Operations ---

    def get_user_groups(self, user_id: str) -> List[Dict[str, Any]]:
        return self._safe_execute(
            "fetching user groups",
            [],
            lambda: list(self._paginate(f"users/{user_id}/groups", use_prefix=False)),
        )

    def get_all_collections(self) -> List[Dict[str, Any]]:
        return self._safe_execute(
            "fetching collections",
            [],
            lambda: list(self._paginate("collections")),
        )

    def create_search(self, name: str, conditions: List[Dict[str, Any]]) -> Optional[str]:
        try:
            response = self.http.post(
                "searches", json_data=[{"name": name, "conditions": conditions}]
            )
            return self._parse_write_response(response)
        except (ZoteroCliError, requests.RequestException, ValueError, KeyError):
            logger.exception("ZoteroAPIClient: Error creating saved search")
            return None

    def get_all_searches(self) -> List[Dict[str, Any]]:
        return self._safe_execute(
            "fetching saved searches",
            [],
            lambda: list(self._paginate("searches")),
        )

    def get_collection(self, collection_key: str) -> Optional[Dict[str, Any]]:
        return self._safe_execute(
            f"fetching collection {collection_key}",
            None,
            lambda: cast(
                Optional[Dict[str, Any]], self.http.get(f"collections/{collection_key}").json()
            ),
        )

    def get_tags(self) -> List[str]:
        return self._safe_execute(
            "fetching tags", [], lambda: [t["tag"] for t in self._paginate("tags")]
        )

    def get_tags_for_item(self, item_key: str) -> List[str]:
        return self._safe_execute(
            f"fetching tags for item {item_key}",
            [],
            lambda: [t["tag"] for t in self._paginate(f"items/{item_key}/tags")],
        )

    @staticmethod
    def _search_endpoint(query: ZoteroQuery) -> str:
        return f"collections/{query.collection}/items" if query.collection else "items"

    def search_items(self, query: ZoteroQuery) -> Iterator[ZoteroItem]:
        return self._paginate_items(self._search_endpoint(query), params=query.to_params())

    def count_search_results(self, query: ZoteroQuery) -> Optional[int]:
        """How many items a search matches, from one `limit=1` request's
        Total-Results header (None if the header is missing). Used to decide
        between a scan and per-parent lookups (Issue #441)."""
        response = self.http.get(
            self._search_endpoint(query), params={**query.to_params(), "limit": 1}
        )
        return _total_results(response)

    def verify_credentials(self) -> bool:
        """
        Verifies that the API key and Library ID are valid by making a lightweight request.
        """
        try:
            # We use items with limit 1 as a lightweight check
            self.http.get("items", params={"limit": 1})
            return True
        except AuthError:
            # Only a rejected key is "invalid credentials". An outage or a
            # rate limit propagates with its own message (Issue #408).
            return False

    def get_items_by_tag(self, tag: str) -> Iterator[ZoteroItem]:
        return self.search_items(ZoteroQuery(tag=tag))

    def get_items_by_doi(self, doi: str) -> Iterator[ZoteroItem]:
        """
        Zotero's `q`/`qmode` search does not index the structured DOI
        field under either `qmode` value (Issue #205, reopened) -
        confirmed directly against the live Web API: `q=<doi>` with both
        `qmode=titleCreatorYear` and `qmode=everything` returns zero
        results for a DOI that genuinely exists on an item in the
        library. A client-side scan is the only approach that actually
        works: paginate every item and filter locally with
        `normalize_doi()`, so bare/URL-form/case differences in how a
        DOI was stored don't matter either. This is a full library scan
        per call - acceptably slow for a duplicate-detection check
        that's normally called once per candidate during a snowball
        import, not a hot path.
        """
        target = normalize_doi(doi)
        if not target:
            return
        # Only top-level items carry a DOI: skipping attachments and notes
        # about halves the pages (Issue #438).
        for item in self._paginate_items("items/top"):
            if item.doi and normalize_doi(item.doi) == target:
                yield item

    def get_all_items(self) -> Iterator[ZoteroItem]:
        return self.search_items(ZoteroQuery())

    def get_trash_items(self) -> Iterator[ZoteroItem]:
        return self._paginate_items("items/trash")

    def get_orphan_items(self, top_only: bool = False) -> Iterator[ZoteroItem]:
        endpoint = "items/top" if top_only else "items"
        return self._paginate_items(endpoint, params={"collection": "none"})

    def get_items_in_collection(
        self, collection_id: str, top_only: bool = False
    ) -> Iterator[ZoteroItem]:
        endpoint = f"collections/{collection_id}/items"
        if top_only:
            endpoint += "/top"
        return self._paginate_items(endpoint)

    def get_item(self, item_key: str) -> Optional[ZoteroItem]:
        def _fetch() -> ZoteroItem:
            raw = self.http.get(f"items/{item_key}").json()
            if not isinstance(raw, dict):
                # A malformed/non-existent key (e.g. a bare DOI passed where a
                # short alphanumeric Zotero item key is expected) can route to
                # an endpoint that returns a list rather than a 404 - fail with
                # a clear message instead of an opaque AttributeError from
                # ZoteroItem.from_raw_zotero_item (Issue #207).
                raise NotFound(
                    f"'{item_key}' is not a valid Zotero item key "
                    f"(expected an item object, got {type(raw).__name__})"
                )
            return ZoteroItem.from_raw_zotero_item(cast(Dict[str, Any], raw))

        return self._safe_execute(f"fetching item {item_key}", None, _fetch)

    def get_item_children(self, item_key: str) -> List[Dict[str, Any]]:
        return self._safe_execute(
            f"fetching children for {item_key}",
            [],
            lambda: list(self._paginate(f"items/{item_key}/children")),
        )

    def get_annotations(self, item_key: str) -> List[Dict[str, Any]]:
        """Annotations are children of a PDF attachment: of the attachment itself if
        `item_key` is one, else of each attachment child of the item (Issue #558)."""
        item = self.get_item(item_key)
        if item is None:
            return []
        if item.item_type == "attachment":
            parents = [item_key]
        else:
            parents = [
                str(child.get("key") or child.get("data", {}).get("key"))
                for child in self.get_item_children(item_key)
                if child.get("data", {}).get("itemType") == "attachment"
            ]
        found: List[Dict[str, Any]] = []
        for parent in parents:
            for raw in self._paginate(f"items/{parent}/children"):
                record = annotation_records.from_api(raw)
                if record is not None:
                    found.append(record)
        return annotation_records.in_reading_order(found)

    def get_collection_id_by_name(self, name: str) -> Optional[str]:
        """Resolves a collection key or name to one key (None if no match).
        Raises AmbiguousCollectionError when a name matches several
        collections, instead of silently taking the first (Issue #381)."""
        return resolve_collection_key(self.get_all_collections(), name)

    # --- Write Operations ---

    def create_collection(self, name: str, parent_key: Optional[str] = None) -> Optional[str]:
        payload = {"name": name}
        if parent_key:
            payload["parentCollection"] = parent_key

        try:
            response = self.http.post("collections", json_data=[payload])
            return self._parse_write_response(response)
        except Exception:
            logger.exception("ZoteroAPIClient: Error creating collection")
            return None

    def delete_collection(self, collection_key: str, version: int) -> bool:
        """Deletes the collection only if it's still at `version` (Issue
        #384: it used to send the library version and, on a 412, retry
        blindly and report success whatever happened)."""
        try:
            if not version:
                current = self.get_collection(collection_key)
                if not current:
                    return False
                version = int(current.get("version") or current.get("data", {}).get("version") or 0)
            response = self.http.delete(f"collections/{collection_key}", version=version)
            if response.status_code == 412:
                logger.warning(
                    f"Collection {collection_key} changed since version {version}; not deleted."
                )
                return False
            return True
        except Exception:
            logger.exception(f"ZoteroAPIClient: Error deleting collection {collection_key}")
            return False

    def rename_collection(self, collection_key: str, version: int, name: str) -> bool:
        try:
            return self._patch_at_version(
                f"collections/{collection_key}", {"name": name}, version, collection_key
            )
        except Exception:
            logger.exception(f"ZoteroAPIClient: Error renaming collection {collection_key}")
            return False

    def _patch_at_version(
        self, endpoint: str, payload: Dict[str, Any], version: int, key: str
    ) -> bool:
        """PATCH one object guarded by the object's own version. A 412 means it changed since
        `version` was read: nothing was written, so that is a failure, not a success. (The
        write used to be guarded by the last library version instead, which is usually newer
        than the object's, so Zotero refused it and the command still reported success.)"""
        response = self.http.patch(endpoint, json_data=payload, version=version)
        if response.status_code == 412:
            logger.warning(f"{key} changed since version {version}; nothing was written.")
            return False
        return True

    def add_tags(self, item_key: str, tags: List[str]) -> bool:
        if not tags:
            return True
        item = self.get_item(item_key)
        if not item:
            return False

        current_tags = [t["tag"] for t in item.raw_data.get("data", {}).get("tags", [])]
        updated_tags = set(current_tags) | set(tags)
        tag_payload = [{"tag": t} for t in updated_tags]

        return self.update_item(item_key, item.version, {"tags": tag_payload})

    def delete_tags(self, tags: List[str], version: int) -> bool:
        if not tags:
            return True
        # Chunking: Zotero supports up to 50 tags per request
        chunk_size = 50
        success = True
        for i in range(0, len(tags), chunk_size):
            chunk = tags[i : i + chunk_size]
            tags_query = " || ".join(chunk)
            try:
                self.http.delete("tags", params={"tag": tags_query}, version_check=True)
            except Exception:
                logger.exception("ZoteroAPIClient: Error deleting tags chunk")
                success = False
        return success

    def create_item(self, paper: ResearchPaper, collection_id: str) -> bool:
        creators = self._creators_payload(paper)

        # Detect thesis items (from BDTD or other academic repositories)
        is_thesis = self._is_thesis_paper(paper)

        if is_thesis:
            item_payload = self._build_thesis_payload(paper, creators, collection_id)
        else:
            item_payload = self._build_article_payload(paper, creators, collection_id)

        try:
            response = self.http.post("items", json_data=[item_payload])
            item_key = self._parse_write_response(response)

            # Download and attach PDF for thesis items if available
            if item_key and is_thesis and paper.pdf_url:
                self._attach_thesis_pdf(item_key, paper.pdf_url)

            return bool(item_key)
        except Exception:
            logger.exception("ZoteroAPIClient: Error creating item")
            return False

    @staticmethod
    def _creators_payload(paper: ResearchPaper) -> List[Dict[str, str]]:
        creators: List[Dict[str, str]] = []
        for author in paper.authors:
            parts = author.rsplit(" ", 1)
            if len(parts) == 2:
                creators.append(
                    {"creatorType": "author", "firstName": parts[0], "lastName": parts[1]}
                )
            else:
                creators.append({"creatorType": "author", "name": author})
        return creators

    @staticmethod
    def _build_article_payload(
        paper: ResearchPaper, creators: List[Dict[str, str]], collection_id: str
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "itemType": "journalArticle",
            "title": paper.title,
            "abstractNote": paper.abstract,
            "creators": creators,
            "collections": [collection_id],
        }

        if paper.url:
            payload["url"] = paper.url
        elif paper.arxiv_id:
            payload["url"] = f"https://arxiv.org/abs/{paper.arxiv_id}"

        if paper.arxiv_id:
            payload["libraryCatalog"] = "arXiv"
            extra_lines = [f"arXiv: {paper.arxiv_id}"]
            if paper.extra:
                extra_lines.append(paper.extra)
            payload["extra"] = "\n".join(extra_lines)
        elif paper.extra:
            payload["extra"] = paper.extra

        if paper.doi:
            payload["DOI"] = strip_doi_prefix(paper.doi)
        if paper.publication:
            payload["publicationTitle"] = paper.publication
        if paper.year:
            payload["date"] = paper.year

        return payload

    def _attach_thesis_pdf(self, item_key: str, pdf_url: str) -> None:
        """Download a thesis' PDF from the provider and attach it; a failure is logged
        and never fails the item creation."""
        dest = None
        try:
            import tempfile
            from pathlib import Path

            # pdf_url originates from a third-party metadata
            # provider (untrusted input) - fetched via safe_get,
            # which validates the URL and every redirect hop
            # against a public-address allowlist before fetching
            # (Issue #235), instead of trusting requests' default
            # redirect-following.
            resp = safe_get(pdf_url, stream=True, timeout=30)

            if resp.status_code == 200:
                # Non-predictable temp path (Issue #240) - a
                # manually joined
                # tempfile.gettempdir()/f"thesis_{item_key}.pdf"
                # path is fully deterministic, letting a local
                # attacker on a shared host pre-plant a symlink
                # there. tempfile.mkstemp creates the file itself
                # (O_CREAT|O_EXCL, mode 0600), so there's nothing
                # for an attacker to have pre-planted.
                fd, dest_str = tempfile.mkstemp(prefix="thesis_", suffix=".pdf")
                dest = Path(dest_str)
                is_pdf = True
                first_chunk = True
                with os.fdopen(fd, "wb") as f:
                    # iter_capped_content enforces a hard size cap
                    # (Issue #239) - a malicious/compromised
                    # metadata source could otherwise exhaust disk
                    # via an arbitrarily large or slow-drip body.
                    for chunk in iter_capped_content(resp, chunk_size=8192):
                        if first_chunk:
                            # Verify the %PDF magic bytes before
                            # ever uploading this into the library
                            # (Issue #235).
                            is_pdf = chunk.startswith(b"%PDF")
                            first_chunk = False
                        f.write(chunk)

                if is_pdf:
                    self.upload_attachment(item_key, str(dest))
                else:
                    logger.warning(
                        f"ZoteroAPIClient: {pdf_url!r} did not return a valid "
                        "PDF signature; skipping upload."
                    )
                dest.unlink(missing_ok=True)
        except UnsafeURLError as attach_err:
            logger.warning(
                f"ZoteroAPIClient: refusing unsafe PDF URL for thesis {item_key}: {attach_err}"
            )
        except ResponseTooLargeError as attach_err:
            logger.warning(
                f"ZoteroAPIClient: PDF response too large for thesis {item_key}: {attach_err}"
            )
            if dest is not None:
                dest.unlink(missing_ok=True)
        except Exception:
            logger.exception(
                f"ZoteroAPIClient: Failed to download and attach PDF for thesis {item_key}"
            )
            if dest is not None:
                dest.unlink(missing_ok=True)

    def _is_thesis_paper(self, paper: ResearchPaper) -> bool:
        """Detects if a ResearchPaper represents a thesis/dissertation."""
        # Check extra field for degree level marker
        if paper.extra and "Degree Level:" in paper.extra:
            return True
        # Check URL for academic repository patterns
        if paper.url:
            lower_url = paper.url.lower()
            repo_markers = ["bdtd.ibict.br", "/tede/", "/jspui/handle/tede/"]
            if any(marker in lower_url for marker in repo_markers):
                return True
        return False

    def _build_thesis_payload(
        self, paper: ResearchPaper, creators: list, collection_id: str
    ) -> dict:
        """Builds a Zotero 'thesis' item payload from a ResearchPaper."""
        # Extract degree level and clean extra
        degree_level = ""
        extra_lines_clean = []
        if paper.extra:
            for line in paper.extra.split("\n"):
                if line.startswith("Degree Level:"):
                    degree_level = line.split(":", 1)[1].strip()
                else:
                    extra_lines_clean.append(line)

        # Map common BDTD format values to human-readable thesis types
        thesis_type_map = {
            "masterThesis": "Master's Thesis",
            "doctoralDissertation": "Doctoral Dissertation",
            "masterthesis": "Master's Thesis",
            "doctoraldissertation": "Doctoral Dissertation",
        }
        thesis_type = thesis_type_map.get(degree_level, degree_level)

        item_payload = {
            "itemType": "thesis",
            "title": paper.title,
            "abstractNote": paper.abstract,
            "creators": creators,
            "collections": [collection_id],
            "thesisType": thesis_type,
        }

        # Map institution -> university
        if paper.publication:
            item_payload["university"] = paper.publication

        if paper.url:
            item_payload["url"] = paper.url
        if paper.doi:
            item_payload["DOI"] = strip_doi_prefix(paper.doi)
        if paper.year:
            item_payload["date"] = paper.year

        extra_clean = "\n".join(extra_lines_clean).strip()
        if extra_clean:
            item_payload["extra"] = extra_clean

        return item_payload

    def get_item_template(self, item_type: str) -> Dict[str, Any]:
        return self._safe_execute(
            f"fetching template for {item_type}",
            {},
            lambda: cast(
                Dict[str, Any],
                self.http.get("items/new", params={"itemType": item_type}, use_prefix=False).json(),
            ),
        )

    def create_generic_item(self, item_data: Dict[str, Any]) -> Optional[str]:
        try:
            response = self.http.post("items", json_data=[item_data])
            return self._parse_write_response(response)
        except Exception:
            logger.exception("ZoteroAPIClient: Error creating generic item")
            return None

    def update_item(self, item_key: str, version: int, item_data: Dict[str, Any]) -> bool:
        try:
            if not version:
                # The caller doesn't know the item's version: use the current one.
                current = self.get_item(item_key)
                if current is None:
                    return False
                version = current.version
            return self._patch_at_version(f"items/{item_key}", item_data, version, item_key)
        except Exception:
            logger.exception(f"ZoteroAPIClient: Error updating item {item_key}")
            return False

    def update_items(self, items_data: List[Dict[str, Any]]) -> bool:
        if not items_data:
            return True
        try:
            # Zotero API supports up to 50 items in a single multi-item request
            chunk_size = 50
            all_success = True
            for i in range(0, len(items_data), chunk_size):
                chunk = items_data[i : i + chunk_size]
                response = self.http.post("items", json_data=chunk, version_check=False)
                # Parse response to check for individual failures if needed
                # For now, response.raise_for_status() in http.post handles errors
                if response.status_code not in [200, 204, 207]:
                    all_success = False
            return all_success
        except Exception:
            logger.exception("ZoteroAPIClient: Error updating bulk items")
            return False

    def create_note(self, parent_item_key: str, note_content: str) -> bool:
        return self.create_note_result(parent_item_key, note_content).applied

    def update_note(
        self, note_key: str, version: int, note_content: str, parent_item_key: Optional[str] = None
    ) -> bool:
        return self.update_note_result(note_key, version, note_content, parent_item_key).applied

    def create_note_result(self, parent_item_key: str, note_content: str) -> WriteOutcome:
        payload = [{"itemType": "note", "parentItem": parent_item_key, "note": note_content}]
        try:
            response = self.http.post("items", json_data=payload)
        except Exception as exc:
            return self._failed_write(exc, f"creating a note for {parent_item_key}")
        if is_duplicate_write(response):
            # An earlier attempt of this same request was stored; Zotero doesn't
            # repeat its key, so look for the note (best effort).
            return WriteOutcome(
                WriteStatus.APPLIED,
                412,
                key=self._find_note(parent_item_key, note_content),
                detail="Zotero had already stored this note (an earlier attempt succeeded).",
            )
        try:
            data = cast(Dict[str, Any], response.json())
        except ValueError:
            return WriteOutcome(
                WriteStatus.UNKNOWN,
                response.status_code,
                detail="Zotero answered, but not with JSON: the note may or may not be stored.",
            )
        successful = data.get("successful")
        if successful:
            stored = successful[next(iter(successful))]
            return WriteOutcome(
                WriteStatus.APPLIED,
                response.status_code,
                key=str(stored["key"]),
                version=self._written_version(response, stored),
            )
        failed = data.get("failed")
        if failed:
            first = failed[next(iter(failed))]
            code = first.get("code") if isinstance(first, dict) else None
            logger.warning(f"ZoteroAPIClient: note write failed: {failed}")
            return WriteOutcome(
                WriteStatus.NOT_APPLIED,
                code if isinstance(code, int) else response.status_code,
                detail=redact(str(first))[:300],
            )
        return WriteOutcome(
            WriteStatus.UNKNOWN,
            response.status_code,
            detail="Zotero's answer listed neither a stored nor a failed note.",
        )

    def update_note_result(
        self,
        note_key: str,
        version: int,
        note_content: str,
        parent_item_key: Optional[str] = None,
        retry_on_conflict: bool = False,
    ) -> WriteOutcome:
        payload: Dict[str, Any] = {"note": note_content}
        if parent_item_key:
            payload["parentItem"] = parent_item_key
        if not version:
            # The caller doesn't know the note's version (some callers pass 0): use
            # the current one, as delete_item does. The write is then unguarded.
            try:
                current = self.get_item(note_key)
            except Exception as exc:
                return self._failed_write(exc, f"reading note {note_key}")
            if current is None:
                return WriteOutcome(
                    WriteStatus.NOT_APPLIED, 404, detail=f"Note {note_key} does not exist."
                )
            version = current.version
        outcome = self._patch_note(note_key, version, payload)
        if outcome.status is WriteStatus.CONFLICT and retry_on_conflict:
            # Opt-in last-writer-wins: write once more against the note's current
            # version, and report what that second write did.
            try:
                current = self.get_item(note_key)
            except Exception as exc:
                return self._failed_write(exc, f"re-reading note {note_key}")
            if current is None:
                return WriteOutcome(
                    WriteStatus.NOT_APPLIED, 404, detail=f"Note {note_key} no longer exists."
                )
            outcome = self._patch_note(note_key, current.version, payload)
        return outcome

    def _patch_note(self, note_key: str, version: int, payload: Dict[str, Any]) -> WriteOutcome:
        """One PATCH of a note, guarded by the note's own version (a 412 is a
        conflict: someone else changed it since `version`)."""
        try:
            response = self.http.patch(f"items/{note_key}", json_data=payload, version=version)
        except Exception as exc:
            return self._failed_write(exc, f"updating note {note_key}")
        if response.status_code == 412:
            return WriteOutcome(
                WriteStatus.CONFLICT,
                412,
                key=note_key,
                detail=f"Note {note_key} changed since version {version}; nothing was written.",
            )
        return WriteOutcome(
            WriteStatus.APPLIED,
            response.status_code,
            key=note_key,
            version=self._written_version(response, {}),
        )

    def _written_version(
        self, response: requests.Response, stored: Dict[str, Any]
    ) -> Optional[int]:
        """The version Zotero gave the object it just wrote: the object's own, else the
        library version after the write."""
        for candidate in (
            stored.get("version"),
            response.headers.get("Last-Modified-Version"),
            self.http.last_library_version,
        ):
            try:
                if candidate:
                    return int(candidate)
            except (TypeError, ValueError):
                continue
        return None

    def _find_note(self, parent_item_key: str, note_content: str) -> Optional[str]:
        try:
            for child in self.get_item_children(parent_item_key):
                data = child.get("data", child)
                if data.get("itemType") == "note" and data.get("note") == note_content:
                    return str(child.get("key") or data.get("key"))
        except Exception:
            logger.debug("Could not look up the note that was already created", exc_info=True)
        return None

    @staticmethod
    def _failed_write(exc: Exception, what: str) -> WriteOutcome:
        """Turn a failed write into an outcome instead of swallowing it. A rejection
        (4xx) left Zotero unchanged; a 5xx, a timeout or a dropped connection may not
        have; a 412 is a version conflict."""
        cause = getattr(exc, "__cause__", None)
        response = getattr(cause, "response", None)
        status = getattr(response, "status_code", None)
        detail = redact(str(exc))[:300]
        logger.warning(f"ZoteroAPIClient: error {what}: {detail}")
        if status == 412:
            return WriteOutcome(WriteStatus.CONFLICT, status, detail=detail)
        if isinstance(status, int) and 400 <= status < 500:
            return WriteOutcome(WriteStatus.NOT_APPLIED, status, detail=detail)
        return WriteOutcome(WriteStatus.UNKNOWN, status, detail=detail)

    def delete_item(self, item_key: str, version: int) -> bool:
        """Deletes the item only if it's still at `version` (Issue #384: it
        used to send the library version and, on a 412, retry blindly and
        report success even when the item survived). A falsy version means
        "whatever the current one is" and is looked up first."""
        try:
            if not version:
                current = self.get_item(item_key)
                if not current:
                    return False
                version = current.version
            response = self.http.delete(f"items/{item_key}", version=version)
            if response.status_code == 412:
                logger.warning(f"Item {item_key} changed since version {version}; not deleted.")
                return False
            return True
        except Exception:
            logger.exception(f"ZoteroAPIClient: Error deleting item {item_key}")
            return False

    def trash_item(self, item_key: str, version: int = 0) -> bool:
        """Moves the item to Zotero's trash by setting its `deleted` flag -
        the same property Zotero Desktop syncs, so it shows in Desktop's
        trash and can be restored there (Issue #402, verified against a real
        library). The item keeps its collections."""
        return self._set_deleted(item_key, version, True)

    def restore_item(self, item_key: str, version: int = 0) -> bool:
        return self._set_deleted(item_key, version, False)

    def _set_deleted(self, item_key: str, version: int, deleted: bool) -> bool:
        """Only the item's own version is accepted (Issue #384's rule): a 412
        means it changed since it was read, and nothing is written."""
        try:
            if not version:
                current = self.get_item(item_key)
                if not current:
                    return False
                version = current.version
            response = self.http.patch(
                f"items/{item_key}", json_data={"deleted": 1 if deleted else 0}, version=version
            )
            if response.status_code == 412:
                logger.warning(f"Item {item_key} changed since version {version}; not updated.")
                return False
            return True
        except Exception:
            logger.exception(f"ZoteroAPIClient: Error setting deleted={deleted} on {item_key}")
            return False

    def update_item_metadata(self, item_key: str, version: int, metadata: Dict[str, Any]) -> bool:
        return self.update_item(item_key, version, metadata)

    def upload_attachment(
        self,
        parent_item_key: Optional[str],
        file_path: str,
        mime_type: str = "application/pdf",
        item_data: Optional[Dict[str, Any]] = None,
    ) -> bool:
        return (
            self.upload_attachment_item(parent_item_key, file_path, mime_type, item_data)
            is not None
        )

    def upload_attachment_item(
        self,
        parent_item_key: Optional[str],
        file_path: str,
        mime_type: str = "application/pdf",
        item_data: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """`upload_attachment`, returning the key of the new attachment (None if it failed):
        what a restore needs to hang the annotations of a PDF on it (Issue #685)."""
        attachment_key: Optional[str] = None
        try:
            filename = os.path.basename(file_path)
            filesize = os.path.getsize(file_path)
            mtime = int(os.path.getmtime(file_path) * 1000)

            md5_hash = hashlib.md5(usedforsecurity=False)
            with open(file_path, "rb") as f:
                for chunk in iter(lambda: f.read(4096), b""):
                    md5_hash.update(chunk)
            md5 = md5_hash.hexdigest()

            # 1. Create Attachment Item placeholder
            item: Dict[str, Any] = {
                "itemType": "attachment",
                "linkMode": "imported_file",
                "title": filename,
                "contentType": mime_type,
            }
            item.update(item_data or {})
            if parent_item_key:
                item["parentItem"] = parent_item_key
            payload = [item]

            res = self.http.post("items", json_data=payload)
            attachment_key = self._parse_write_response(res)
            if not attachment_key:
                return None

            # 2. Get Upload Authorization
            # `filename` of the item (restore passes the archived one), else the file's own name
            auth_data = {
                "md5": md5,
                "filename": item.get("filename") or filename,
                "filesize": filesize,
                "mtime": mtime,
            }
            # If-None-Match: * signals "no existing version of this attachment"
            # - true here since it was just created in step 1. Zotero 428s
            # this request if If-Unmodified-Since-Version is also sent
            # (Issue #191) - there's no prior version of *this* attachment to
            # be "unmodified since".
            headers = {
                "If-None-Match": "*",
                "Content-Type": "application/x-www-form-urlencoded",
            }

            # Add params=1 as query param to get upload parameters
            auth_res = self.http.post_form(
                f"items/{attachment_key}/file?params=1", data=auth_data, headers=headers
            )
            auth_resp_data = auth_res.json()

            if auth_resp_data.get("exists") == 1:
                return attachment_key

            upload_url = auth_resp_data["url"]
            upload_params = auth_resp_data.get("params", {})
            upload_key = auth_resp_data.get("uploadKey")

            # 3. Perform the actual upload (typically to S3)
            with open(file_path, "rb") as f:
                self.http.upload_file(upload_url, data=upload_params, files={"file": f})

            # 4. Register the upload with Zotero - also needs If-None-Match: *
            # (Issue #191); Zotero rejects this call with 428 "If-Match/
            # If-None-Match header not provided" without it.
            reg_data = {"upload": upload_key}
            reg_headers = {
                "If-None-Match": "*",
                "Content-Type": "application/x-www-form-urlencoded",
            }
            self.http.post_form(f"items/{attachment_key}/file", data=reg_data, headers=reg_headers)

            return attachment_key

        except Exception:
            logger.exception("ZoteroAPIClient: Error uploading attachment")
            if attachment_key:
                # Steps 2-4 failed after step 1 already created the
                # attachment placeholder item - clean it up rather than
                # leaving an empty orphaned item behind (Issue #191).
                self.delete_item(attachment_key, 0)
            return None

    def download_attachment(self, item_key: str, save_path: str) -> bool:
        try:
            # Zotero answers with a redirect to its file storage (S3).
            # Follow it ourselves, without the session's Zotero-API-Key
            # header: requests would otherwise send the library key to
            # the storage host too.
            response = self.http.get(f"items/{item_key}/file", stream=True, allow_redirects=False)
            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get("Location")
                response.close()
                if not location:
                    return False
                response = safe_get(location, stream=True, timeout=60)
            response.raise_for_status()

            with open(save_path, "wb") as f:
                for chunk in iter_capped_content(response, chunk_size=8192):
                    f.write(chunk)
            return True
        except Exception:
            logger.exception(f"ZoteroAPIClient: Error downloading attachment {item_key}")
            return False

    def update_attachment_link(self, item_key: str, version: int, new_path: str) -> bool:
        # Changes linkMode to 'linked_file' and sets the path
        payload = {"linkMode": "linked_file", "path": new_path, "version": version}
        return self.update_item(item_key, version, payload)
