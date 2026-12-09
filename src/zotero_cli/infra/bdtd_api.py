import logging
import urllib.parse
from typing import Any, Dict, Optional

from bs4 import BeautifulSoup
from rapidfuzz.distance import Levenshtein

from zotero_cli.core.interfaces import MetadataProvider
from zotero_cli.core.models import ResearchPaper
from zotero_cli.core.utils.url_safety import safe_get_text, safe_head
from zotero_cli.infra.vufind_api import FIELD_PARAM as _FIELD_PARAM
from zotero_cli.infra.vufind_api import RECORD_FIELDS as _RECORD_FIELDS
from zotero_cli.infra.vufind_api import VuFindClient

logger = logging.getLogger(__name__)


class BDTDAPIClient(VuFindClient, MetadataProvider):
    provider_name = "BDTD"

    def __init__(self) -> None:
        base_url = "https://bdtd.ibict.br/vufind/api/v1"
        super().__init__(base_url=base_url)

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        """
        Retrieves paper metadata from BDTD (Biblioteca Digital de Teses e Dissertações).
        Supports:
          - Direct BDTD IDs (e.g. UFMA_4bd0f7827d06b3ce2d77cabaf6f35327)
          - Prefixed IDs (e.g. bdtd:UFMA_4...)
          - Handle URLs (e.g. https://tedebc.ufma.br/jspui/handle/tede/6900)
          - DOIs (e.g. 10.17771/PUCRio.acad.55901)
        """
        clean_id = identifier.strip()
        if clean_id.lower().startswith("bdtd:"):
            clean_id = clean_id[5:].strip()

        # Check if identifier is a URL or DOI
        is_url = clean_id.startswith("http" + "://") or clean_id.startswith("https://")
        is_doi = "/" in clean_id and "." in clean_id and not is_url

        try:
            fields = _RECORD_FIELDS

            if is_url or is_doi:
                logger.info(f"BDTDAPIClient: Searching for identifier: {clean_id}")
                response = self._get("search", params={"lookfor": clean_id, _FIELD_PARAM: fields})
                data = response.json()
                records = data.get("records", [])
                if not records:
                    logger.info(f"BDTDAPIClient: No BDTD records found for {clean_id}")
                    return None
                record = records[0]
            else:
                logger.info(f"BDTDAPIClient: Fetching record ID: {clean_id}")
                response = self._get("record", params={"id": clean_id, _FIELD_PARAM: fields})
                data = response.json()
                records = data.get("records", [])
                if not records:
                    logger.info(f"BDTDAPIClient: BDTD record ID {clean_id} not found")
                    return None
                record = records[0]

            return self._map_to_research_paper(record)

        except Exception:
            logger.exception(f"BDTDAPIClient: Error fetching metadata for {identifier}")
            return None

    def _map_to_research_paper(  # type: ignore[override]
        self, item: Dict[str, Any], resolve_pdf: bool = True
    ) -> ResearchPaper:
        # Resolve PDF URL (synchronously in BDTDAPIClient). Skipped for bulk
        # search() results (Issue #182): scraping+HEAD-probing every
        # landing page for up to max_results records is too slow/expensive
        # for a search preview - PDF resolution there is deferred to the
        # existing async BDTDResolver, run later via the normal PDF-fetch
        # job pipeline once an item is actually imported.
        url = self._first_url(item.get("urls", []))
        pdf_url = None
        if url and resolve_pdf:
            try:
                pdf_url = self._resolve_pdf_url_sync(url)
            except Exception as e:
                logger.warning(f"BDTDAPIClient: Failed to resolve PDF URL for {url}: {e}")
        return self._paper_from_record(item, pdf_url=pdf_url)

    def _resolve_pdf_url_sync(self, repo_url: str) -> Optional[str]:
        if repo_url.lower().endswith(".pdf"):
            return repo_url

        try:
            # repo_url comes from harvested repository metadata (untrusted):
            # fetch it through the SSRF guard, with a capped body.
            response = safe_get_text(repo_url, timeout=10)
            if response.status_code != 200:
                return None

            soup = BeautifulSoup(response.text, "html.parser")
            base_host = urllib.parse.urlparse(response.url).hostname

            # Extract same-domain links
            links = []
            for a_tag in soup.find_all("a", href=True):
                current_link = urllib.parse.urljoin(str(response.url), str(str(a_tag["href"])))
                # Exact host match: a substring test would also accept
                # e.g. repositorio.example.br.attacker.example.
                same_host = urllib.parse.urlparse(current_link).hostname == base_host
                if same_host and current_link != response.url:
                    links.append(str(current_link))

            # Extract embedded PDF object
            if embedded := soup.find("object", {"type": "application/pdf"}):
                embedded_link = urllib.parse.urljoin(
                    response.url,
                    str(embedded["data"]),
                )
                if str(embedded_link) not in links:
                    links.append(str(embedded_link))

            # Filter downloadable candidate files
            pdf_links = set()
            for u_link in links:
                lower_link = u_link.lower()
                if (
                    lower_link.endswith(".pdf")
                    or "/jspui" in lower_link
                    or "/handle" in lower_link
                    or "/bitstream" in lower_link
                ):
                    # Check if downloadable (HEAD request)
                    try:
                        h = safe_head(
                            u_link,
                            timeout=5,
                            headers={"Referer": u_link, "Accept": "*/*;q=0.8"},
                        )
                        ct = h.headers.get("content-type", "").lower()
                        if ct and "text" not in ct and "html" not in ct:
                            pdf_links.add(u_link)
                    # probing one candidate link; others may still resolve
                    except Exception:  # nosec B112
                        continue

            if not pdf_links:
                return None

            # Calculate Levenshtein similarity to repo URL
            levenshtein_ratios = []
            for link in pdf_links:
                base_url_path, _ = link.rsplit("/", 1)
                ratio = Levenshtein.normalized_similarity(response.url, base_url_path)
                levenshtein_ratios.append((ratio, link))

            if not levenshtein_ratios:
                return None

            max_ratio = max(levenshtein_ratios, key=lambda x: x[0])
            return max_ratio[1]

        except Exception as e:
            logger.debug(f"BDTDAPIClient: Error resolving PDF sync: {e}")
            return None
