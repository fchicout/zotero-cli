"""VuFind's search API (Issue #746): `search`, `count` and `search_page` for the Brazilian and
Latin-American repositories that run it (BDTD, OASIS.BR, La Referencia), and how a VuFind record
becomes a paper. A repository is a subclass with a base URL."""

import logging
from typing import Any, Dict, List, Optional, Tuple, cast

from zotero_cli.core.models import ResearchPaper
from zotero_cli.core.query_spec import (
    LIMIT_LANGUAGES,
    LIMIT_YEARS,
    QuerySpec,
    attach_limits,
    split_limits,
)
from zotero_cli.core.utils.languages import ISO3_BIBLIOGRAPHIC
from zotero_cli.infra.paged_search import PagedSearchClient

logger = logging.getLogger(__name__)

DOI_ORG = "doi.org/"

# Fields requested from a VuFind API - shared between a record lookup and search() so both map
# the same record shape.
RECORD_FIELDS = [
    "id",
    "title",
    "authors",
    "urls",
    "summary",
    "publicationDates",
    "institutions",
    "formats",
    "languages",
    "subjects",
]

# VuFind's repeated-query-param syntax for requesting specific fields.
FIELD_PARAM = "field[]"


# VuFind's repeated filter parameter, and the year-range filter it takes.
FILTER_PARAM = "filter[]"


class VuFindClient(PagedSearchClient):
    # The most records one request may ask for.
    max_per_page = 20

    # Both limits are request parameters, not part of `lookfor` (Issue #807): `filter[]=publishDate:
    # [2020 TO 2024]` and `filter[]=language:por`, the language in the three-letter MARC code.
    supported_limits = frozenset({LIMIT_YEARS, LIMIT_LANGUAGES})
    language_codes = ISO3_BIBLIOGRAPHIC

    def build_query(self, spec: QuerySpec) -> str:
        """The question, with the limits carried after it (`attach_limits`) for `_page_request` to
        turn into `filter[]` parameters."""
        self.enforce_limits(spec)
        applied = self.applied_limits(spec)
        limits: Dict[str, str] = {}
        if LIMIT_YEARS in applied:
            low = "*" if spec.year_from is None else str(spec.year_from)
            high = "*" if spec.year_to is None else str(spec.year_to)
            limits["years"] = f"{low} TO {high}"
        if LIMIT_LANGUAGES in applied:
            limits["languages"] = ",".join(self.language_values(spec))
        return attach_limits(super().build_query(spec), **limits)

    @staticmethod
    def _filters(limits: Dict[str, str]) -> List[str]:
        filters = []
        if limits.get("years"):
            filters.append(f"publishDate:[{limits['years']}]")
        languages = [code for code in limits.get("languages", "").split(",") if code]
        # Repeated filters are ANDed; the `~` prefix puts values in one OR group.
        prefix = "~" if len(languages) > 1 else ""
        filters.extend(f"{prefix}language:{code}" for code in languages)
        return filters

    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        question, limits = split_limits(query)
        # VuFind pages by number (from 1) and size, so `offset` is a multiple of `limit`.
        params: Dict[str, Any] = {
            "lookfor": question,
            "type": "AllFields",
            FIELD_PARAM: ["id"] if count_only else RECORD_FIELDS,
            "limit": limit,
            "page": offset // limit + 1,
        }
        filters = self._filters(limits)
        if filters:
            params[FILTER_PARAM] = filters
        return "search", params

    def _total(self, data: Dict[str, Any]) -> int:
        return int(data.get("resultCount") or 0)

    def _records(self, data: Dict[str, Any]) -> List[Any]:
        return list(data.get("records") or [])

    def _map_hit(self, record: Any) -> ResearchPaper:
        """A search result: its PDF is not resolved here (see BDTDAPIClient)."""
        return self._paper_from_record(record, pdf_url=None)

    def _map_to_research_paper(self, record: Any) -> ResearchPaper:
        return self._paper_from_record(record, pdf_url=None)

    def _paper_from_record(self, item: Dict[str, Any], pdf_url: Optional[str]) -> ResearchPaper:
        # Fields are read in the order the record lists them, so a malformed record fails
        # on the same field it always did.
        title = (item.get("title") or "").strip()
        abstract = self._abstract_of(item)
        authors = self._authors_of(item)
        year = self._first_listed(item.get("publicationDates"))
        publication = self._first_listed(item.get("institutions"))  # the institution
        urls_data = item.get("urls", [])
        url = self._first_url(urls_data)
        extra = self._extra_of(item)
        return ResearchPaper(
            title=title,
            abstract=abstract,
            authors=authors,
            publication=publication,
            year=year,
            doi=self._doi_of(url, urls_data),
            url=url,
            pdf_url=pdf_url,
            extra=extra,
        )

    @staticmethod
    def _abstract_of(item: Dict[str, Any]) -> str:
        summaries = item.get("summary")
        if summaries and isinstance(summaries, list):
            return "\n\n".join(str(s) for s in summaries if s).strip()
        return ""

    @staticmethod
    def _authors_of(item: Dict[str, Any]) -> list[str]:
        def names(entries: Any) -> list[str]:
            found: list[str] = []
            for a in entries:
                if isinstance(a, str):
                    found.append(a)
                elif isinstance(a, dict):
                    found.extend(a.keys())
            return found

        authors: list[str] = []
        authors_data = item.get("authors", {})
        if isinstance(authors_data, dict):
            for section in ["primary", "secondary"]:
                section_data = authors_data.get(section, {})
                if isinstance(section_data, dict):
                    authors.extend(section_data.keys())
                elif isinstance(section_data, list):
                    authors.extend(names(section_data))
        elif isinstance(authors_data, list):
            authors.extend(names(authors_data))
        return authors

    @staticmethod
    def _first_listed(value: Any) -> Optional[str]:
        """The first entry of a list field as text, when there is one."""
        if value and isinstance(value, list) and value[0]:
            return str(value[0])
        return None

    @staticmethod
    def _first_url(urls_data: Any) -> Optional[str]:
        if not urls_data:
            return None
        first_url = urls_data[0]
        if isinstance(first_url, dict):
            return cast(Optional[str], first_url.get("url"))
        return str(first_url)

    @staticmethod
    def _extra_of(item: Dict[str, Any]) -> Optional[str]:
        """The repository-specific fields (degree level, languages, subjects), packed as text."""
        extra_parts = []
        formats = item.get("formats")
        if formats and isinstance(formats, list) and formats[0]:
            extra_parts.append(f"Degree Level: {formats[0]}")

        langs = item.get("languages")
        if langs and isinstance(langs, list) and langs:
            extra_parts.append(f"Languages: {', '.join(langs)}")

        subjects_list = []
        subs = item.get("subjects")
        if subs and isinstance(subs, list):
            for s in subs:
                if isinstance(s, list) and s:
                    subjects_list.append(s[0])
                elif isinstance(s, str):
                    subjects_list.append(s)
        if subjects_list:
            extra_parts.append(f"Subjects: {', '.join(subjects_list)}")

        return "\n".join(extra_parts) if extra_parts else None

    @staticmethod
    def _doi_of(url: Optional[str], urls_data: Any) -> Optional[str]:
        """The DOI in the main URL, else in any of the listed URLs."""
        if url and DOI_ORG in url:
            return url.split(DOI_ORG, 1)[1].strip()
        for url_entry in urls_data:
            entry_url = url_entry.get("url", "") if isinstance(url_entry, dict) else str(url_entry)
            if DOI_ORG in entry_url:
                return entry_url.split(DOI_ORG, 1)[1].strip()
        return None
