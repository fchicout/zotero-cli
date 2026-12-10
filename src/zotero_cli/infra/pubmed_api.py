import logging
import re
from typing import Any, Dict, Iterator, List, Optional, Tuple

import requests

from zotero_cli.core.exceptions import Unavailable
from zotero_cli.core.interfaces import (
    CountableMetadataProvider,
    CountedSearchProvider,
    MetadataProvider,
    SearchableMetadataProvider,
)
from zotero_cli.core.models import ResearchPaper
from zotero_cli.core.query_spec import (
    FIELDS_ANYWHERE,
    FIELDS_TITLE_ABSTRACT,
    LIMIT_LANGUAGES,
    LIMIT_YEARS,
    QuerySpec,
    combine,
    quote,
    with_limits,
)
from zotero_cli.core.utils.languages import LOWER_NAME
from zotero_cli.core.utils.normalization import is_valid_doi, normalize_doi
from zotero_cli.infra.base_api_client import REQUEST_ERRORS, BaseAPIClient, is_not_found

logger = logging.getLogger(__name__)

_PMID_RE = re.compile(r"^\d{1,9}$")
_PMCID_RE = re.compile(r"^pmc\d+$", re.IGNORECASE)


# PubMed lists this many records in one search request and fetches them in one more.
_PAGE_SIZE = 100


# `[dp]` has no open range, so an open end is a year far outside any record.
_OPEN_FROM, _OPEN_TO = 1000, 3000


class PubMedAPIClient(
    BaseAPIClient,
    MetadataProvider,
    SearchableMetadataProvider,
    CountableMetadataProvider,
    CountedSearchProvider,
):
    query_scopes = frozenset({FIELDS_TITLE_ABSTRACT, FIELDS_ANYWHERE})
    supported_limits = frozenset({LIMIT_YEARS, LIMIT_LANGUAGES})
    language_codes = LOWER_NAME  # `[la]` takes PubMed's names: english, portuguese, spanish

    def __init__(self, api_key: Optional[str] = None, contact_email: Optional[str] = None):
        # NCBI E-utils base URL
        base_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
        self.api_key = api_key
        self.contact_email = contact_email
        # NCBI allows 3 requests/sec without an API key, 10 with it (see rate_policies); the
        # base client paces every request through the process-wide host throttle (Issue #715).
        super().__init__(base_url=base_url)

    def _ncbi_params(self) -> Dict[str, str]:
        """NCBI asks tools to identify themselves; the contact email is the
        user's own configured one, sent only if set (Issue #337)."""
        params = {"tool": "zotero-cli"}
        if self.contact_email:
            params["email"] = self.contact_email
        if self.api_key:
            params["api_key"] = self.api_key
        return params

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        """
        Retrieves paper metadata for a PMID, a PMCID, or a DOI.

        efetch only understands PMIDs, and NCBI reads anything else loosely:
        sent a DOI like "10.1145/...", it returns PMID 10, an unrelated
        paper (Issue #340). So DOIs are first looked up with esearch's
        [doi] field, the fetched record's DOI must match, and any other
        identifier is ignored.
        """
        identifier = identifier.strip()
        queried_doi: Optional[str] = None
        pmid: Optional[str]
        if _PMID_RE.match(identifier):
            pmid = identifier
        elif _PMCID_RE.match(identifier):
            pmid = self._resolve_pmcid_to_pmid(identifier)
        elif is_valid_doi(normalize_doi(identifier)):
            queried_doi = normalize_doi(identifier)
            pmid = self._resolve_doi_to_pmid(queried_doi)
        else:
            return None

        if not pmid:
            return None

        try:
            params = {"db": "pubmed", "id": pmid, "retmode": "xml", **self._ncbi_params()}
            response = self._get(endpoint="efetch.fcgi", params=params)
            paper = self._parse_pubmed_xml(response.text)
            if (
                paper is not None
                and queried_doi is not None
                and (not paper.doi or normalize_doi(paper.doi).lower() != queried_doi.lower())
            ):
                logger.info(f"PubMedAPIClient: PMID {pmid} is not the record for DOI {queried_doi}")
                return None
            return paper

        except requests.exceptions.HTTPError as e:
            if is_not_found(e):
                return None
            logger.exception(f"PubMedAPIClient: Error fetching metadata for {pmid}")
            return None
        except Exception:
            logger.exception(f"PubMedAPIClient: Error parsing XML for {pmid}")
            return None

    def _resolve_doi_to_pmid(self, doi: str) -> Optional[str]:
        """Finds the PMID indexed under `doi`, if exactly one."""
        try:
            params = {
                "db": "pubmed",
                "term": f'"{doi}"[doi]',
                "retmode": "json",
                **self._ncbi_params(),
            }
            response = self._get(endpoint="esearch.fcgi", params=params)
            ids = response.json().get("esearchresult", {}).get("idlist", [])
            return str(ids[0]) if len(ids) == 1 else None
        except Exception:
            logger.exception(f"PubMedAPIClient: Error looking up DOI {doi}")
            return None

    def _resolve_pmcid_to_pmid(self, pmcid: str) -> Optional[str]:
        """Uses idconv to map PMCID to PMID."""
        try:
            url = "https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/"
            params = {"ids": pmcid, "format": "json", **self._ncbi_params()}
            params.pop("api_key", None)  # idconv doesn't take an API key
            data = self._get_url(url, params).json()

            records = data.get("records", [])
            if records and "pmid" in records[0]:
                return str(records[0]["pmid"])
            return None
        except Exception:
            logger.exception(f"PubMedAPIClient: Error converting PMCID {pmcid} to PMID")
            return None

    def build_query(self, spec: QuerySpec) -> str:
        """PubMed's dialect: `term[tiab]` limits a term to the title and abstract (Issue #742).
        The limits are field tags ANDed to the question (Issue #801): `2020:2024[dp]` is the
        publication date by year (`3000` and `1000` stand for an open end) and `english[la]` the
        language, written as PubMed's name for it; several are `(english[la] OR portuguese[la])`."""
        self.enforce_limits(spec)

        def term_expression(term: str) -> str:
            word = quote(term)
            return f"{word}[tiab]" if spec.fields == FIELDS_TITLE_ABSTRACT else word

        applied = self.applied_limits(spec)
        clauses = []
        if LIMIT_YEARS in applied:
            low = _OPEN_FROM if spec.year_from is None else spec.year_from
            high = _OPEN_TO if spec.year_to is None else spec.year_to
            clauses.append(f"{low}:{high}[dp]")
        if LIMIT_LANGUAGES in applied:
            tags = [f"{name}[la]" for name in self.language_values(spec)]
            clauses.append(tags[0] if len(tags) == 1 else f"({' OR '.join(tags)})")
        return with_limits(combine(spec, term_expression), clauses)

    def count(self, query: str) -> int:
        """The number of matching records, from a search that asks for none of them."""
        return self._esearch(query, retmax=0, retstart=0, doing="counting results for")[0]

    def search_page(self, query: str, max_results: int = 10) -> Tuple[int, List[ResearchPaper]]:
        """The total and the first records: one search that returns the count and the PMIDs,
        then one fetch of those PMIDs."""
        total, pmids = self._esearch(
            query, retmax=min(max(max_results, 0), _PAGE_SIZE), retstart=0, doing="searching for"
        )
        return total, self._fetch_records(pmids[:max_results], query)

    def search(
        self,
        query: str,
        max_results: int = 100,
        sort_by: str = "relevance",
        sort_order: str = "descending",
    ) -> Iterator[ResearchPaper]:
        """Pages through the matches, a search and a fetch per page. `sort_by` and `sort_order`
        are not honoured: PubMed's own order is used."""
        offset = fetched = 0
        while fetched < max_results:
            total, pmids = self._esearch(
                query,
                retmax=min(_PAGE_SIZE, max_results - fetched),
                retstart=offset,
                doing="searching for",
            )
            if not pmids:
                return
            for paper in self._fetch_records(pmids, query):
                yield paper
                fetched += 1
            offset += len(pmids)
            if offset >= total:
                return

    def _esearch(self, query: str, retmax: int, retstart: int, doing: str) -> Tuple[int, List[str]]:
        """(total matches, the PMIDs asked for). A refused or unreadable request, or a query
        PubMed rejects, raises: it is never a count of 0."""
        params = {
            "db": "pubmed",
            "term": query,
            "retmax": retmax,
            "retstart": retstart,
            "retmode": "json",
            **self._ncbi_params(),
        }
        try:
            result = self._get(endpoint="esearch.fcgi", params=params).json()["esearchresult"]
            if "ERROR" in result:
                raise Unavailable(f"PubMed could not run {query!r}: {result['ERROR']}")
            return int(result["count"]), [str(pmid) for pmid in result.get("idlist", [])]
        except REQUEST_ERRORS + (KeyError, TypeError) as error:
            raise self._failure(error, f"{doing} {query!r}") from error

    def _fetch_records(self, pmids: List[str], query: str) -> List[ResearchPaper]:
        """The records of `pmids` in one fetch, in the order given."""
        if not pmids:
            return []
        params = {"db": "pubmed", "id": ",".join(pmids), "retmode": "xml", **self._ncbi_params()}
        try:
            text = self._get(endpoint="efetch.fcgi", params=params).text
            by_pmid = self._parse_pubmed_articles(text)
        except REQUEST_ERRORS + (ValueError, ImportError) as error:
            raise self._failure(error, f"fetching the records for {query!r}") from error
        return [by_pmid[pmid] for pmid in pmids if pmid in by_pmid]

    def _parse_pubmed_articles(self, xml_content: str) -> Dict[str, ResearchPaper]:
        import defusedxml.ElementTree as DET

        try:
            root = DET.fromstring(xml_content)
        except DET.ParseError as error:
            raise ValueError("PubMed's answer is not valid XML") from error
        papers: Dict[str, ResearchPaper] = {}
        for article in root.findall(".//PubmedArticle"):
            pmid = article.findtext(".//PMID")
            if pmid:
                papers[pmid] = self._paper_from_article(article)
        return papers

    def _parse_pubmed_xml(self, xml_content: str) -> Optional[ResearchPaper]:
        import defusedxml.ElementTree as DET

        root = DET.fromstring(xml_content)
        article = root.find(".//PubmedArticle")
        if article is None:
            return None
        return self._paper_from_article(article)

    def _paper_from_article(self, article: Any) -> ResearchPaper:
        # Title
        title_node = article.find(".//ArticleTitle")
        title = "".join(title_node.itertext()) if title_node is not None else ""

        # Abstract
        abstract_parts = []
        for abs_text in article.findall(".//AbstractText"):
            label = abs_text.get("Label")
            text = "".join(abs_text.itertext())
            if label:
                abstract_parts.append(f"{label}: {text}")
            else:
                abstract_parts.append(text)
        abstract = "\n\n".join(abstract_parts)

        # Authors
        authors = []
        for author in article.findall(".//Author"):
            last_name = author.findtext("LastName")
            fore_name = author.findtext("ForeName")
            initials = author.findtext("Initials")

            if last_name and (fore_name or initials):
                name = f"{fore_name or initials} {last_name}"
                authors.append(name)
            else:
                collective = author.findtext("CollectiveName")
                if collective:
                    authors.append(collective)

        # DOI
        doi = None
        for id_node in article.findall(".//ArticleId"):
            if id_node.get("IdType") == "doi":
                doi = id_node.text
                break

        # Publication
        journal = article.findtext(".//Title") or article.findtext(".//ISOAbbreviation") or ""

        # Year
        year = article.findtext(".//PubDate/Year") or article.findtext(".//PubDate/MedlineDate")
        if year and len(year) > 4:
            year = year[:4]  # Extract year from MedlineDate like "2023 Oct-Dec"

        return ResearchPaper(
            title=title,
            abstract=abstract,
            authors=authors,
            publication=journal,
            year=year,
            doi=doi,
            url=f"https://pubmed.ncbi.nlm.nih.gov/{article.findtext('.//PMID')}/",
        )
