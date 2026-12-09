from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence

from .utils.terminal_safety import strip_controls


class WriteStatus(str, Enum):
    """What is known about a write after it was attempted (Issue #577)."""

    APPLIED = "applied"  # Zotero stored it
    NOT_APPLIED = "not_applied"  # Zotero refused it, or it was never sent: nothing changed
    CONFLICT = "conflict"  # not applied: the object changed since the version the caller read
    UNKNOWN = "unknown"  # the request may have landed (timeout, dropped connection, 5xx)


@dataclass(frozen=True)
class WriteOutcome:
    """The result of one write to Zotero, so a caller can tell a rejected write
    from one that may have landed. `key` and `version` are the stored object's,
    when known. `detail` is redacted text for a person to read."""

    status: WriteStatus
    http_status: Optional[int] = None
    key: Optional[str] = None
    version: Optional[int] = None
    detail: str = ""

    @property
    def applied(self) -> bool:
        return self.status is WriteStatus.APPLIED


@dataclass(frozen=True)
class ProviderUsage:
    """How much of a provider's allowance is left, as its last answer said (Issue #755), so a
    long job can stop before the refusal. `unit` names what is counted ("USD" for OpenAlex)."""

    limit: float
    remaining: float
    unit: str
    resets_at: Optional[datetime] = None

    @property
    def spent(self) -> float:
        return self.limit - self.remaining


@dataclass
class ResearchPaper:
    title: str
    abstract: str
    key: Optional[str] = None
    arxiv_id: Optional[str] = None
    authors: List[str] = field(default_factory=list)
    publication: Optional[str] = None
    year: Optional[str] = None
    doi: Optional[str] = None
    url: Optional[str] = None
    pdf_url: Optional[str] = None
    references: List[str] = field(default_factory=list)
    citation_count: Optional[int] = None
    extra: Optional[str] = None

    def without_controls(self) -> "ResearchPaper":
        """A copy with terminal control characters removed from every text field.
        Titles, abstracts and the rest come from a shared library or an upstream
        source, and an escape sequence written into an exported file is executed by
        whichever terminal later shows it (Issue #592, GHSA-3r38-p632-f79q)."""

        def clean(value: Any) -> Any:
            if isinstance(value, str):
                return strip_controls(value)
            if isinstance(value, list):
                return [clean(v) for v in value]
            return value

        return replace(
            self,
            title=clean(self.title),
            abstract=clean(self.abstract),
            key=clean(self.key),
            arxiv_id=clean(self.arxiv_id),
            authors=clean(self.authors),
            publication=clean(self.publication),
            year=clean(self.year),
            doi=clean(self.doi),
            url=clean(self.url),
            pdf_url=clean(self.pdf_url),
            references=clean(self.references),
            extra=clean(self.extra),
        )


@dataclass
class ZoteroQuery:
    """
    Encapsulates Zotero API search parameters.
    See: https://www.zotero.org/support/dev/web_api/v3/basics#search_syntax
    """

    q: Optional[str] = None
    qmode: Optional[str] = "titleCreatorYear"  # 'titleCreatorYear' or 'everything'
    item_type: Optional[str] = None
    # One value, or several that must ALL match (the Web API ANDs repeated `tag`
    # parameters). Each value may use `a || b` (either) and a leading `-` (exclude).
    tag: str | Sequence[str] | None = None
    # A collection key: only items filed in it.
    collection: Optional[str] = None
    since: Optional[int] = None
    sort: Optional[str] = "date"
    direction: Optional[str] = "desc"  # 'asc' or 'desc'

    def to_params(self) -> dict:
        params: Dict[str, Any] = {}
        if self.q:
            params["q"] = self.q
        if self.qmode:
            params["qmode"] = self.qmode
        if self.item_type:
            params["itemType"] = self.item_type
        if self.tag:
            params["tag"] = self.tag if isinstance(self.tag, str) else list(self.tag)
        if self.since:
            params["since"] = self.since
        if self.sort:
            params["sort"] = self.sort
        if self.direction:
            params["direction"] = self.direction
        return params


@dataclass
class Job:
    item_key: str
    task_type: str
    payload: Dict[str, Any]
    id: Optional[int] = None
    status: str = "PENDING"
    attempts: int = 0
    next_retry_at: Optional[str] = None
    last_error: Optional[str] = None
    library_id: Optional[str] = None


@dataclass
@dataclass
@dataclass(frozen=True)
class LibraryRef:
    """Which Zotero library something belongs to: a personal ("user") or a "group" library,
    and its numeric id (Issue #659). Item and collection keys are only unique inside one."""

    type: str
    id: str

    def same_as(self, other: "LibraryRef") -> bool:
        return self.type == other.type and str(self.id) == str(other.id)

    @staticmethod
    def from_manifest(raw: Any) -> "Optional[LibraryRef]":
        """The `library` entry of a .zaf manifest, or None (older archives have none)."""
        if not isinstance(raw, dict) or not raw.get("type") or raw.get("id") in (None, ""):
            return None
        return LibraryRef(str(raw["type"]), str(raw["id"]))


@dataclass
class KeyIdentity:
    """
    Identity resolved from a bare Zotero API key via GET /keys/<key> - the
    one Zotero REST endpoint that needs no library_id (Issue #178). For a
    personal library, user_id *is* the library_id a caller would otherwise
    have to already know.
    """

    user_id: int
    username: str
    access: Dict[str, Any]
