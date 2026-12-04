"""The merge must not depend on which provider answers first, and a DOI is stored bare
(Issue #731)."""

import itertools
import time
from typing import List, Optional

import pytest

from zotero_cli.core.interfaces import MetadataProvider
from zotero_cli.core.models import ResearchPaper
from zotero_cli.core.services.metadata_aggregator import MetadataAggregatorService
from zotero_cli.core.utils.normalization import normalize_doi, strip_doi_prefix

DOI = "10.1145/3600006.3613165"


class _Provider(MetadataProvider):
    def __init__(self, paper: ResearchPaper, delay: float) -> None:
        self.paper, self.delay = paper, delay

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        time.sleep(self.delay)
        return self.paper


def _papers() -> List[ResearchPaper]:
    def paper(doi: str, name: str) -> ResearchPaper:
        return ResearchPaper(
            title="A title",
            abstract="",
            doi=doi,
            url=f"https://{name}.example/record",
            pdf_url=f"https://{name}.example/paper.pdf",
            arxiv_id=f"2301.0000{len(name)}",
            references=[f"10.1/{name}", "10.1/shared"],
        )

    return [
        paper(DOI, "first"),
        paper(f"https://doi.org/{DOI}", "second"),
        paper(f"doi:{DOI}", "thirdd1"),
    ]


@pytest.mark.parametrize("delays", list(itertools.permutations([0.0, 0.02, 0.04])))
def test_the_result_is_the_same_whatever_order_the_providers_answer_in(delays) -> None:
    providers: List[MetadataProvider] = [
        _Provider(paper, delay) for paper, delay in zip(_papers(), delays)
    ]

    merged = MetadataAggregatorService(providers).get_enriched_metadata(DOI)

    assert merged is not None
    assert merged.doi == DOI
    assert merged.url == "https://first.example/record"  # the first registered provider
    assert merged.pdf_url == "https://first.example/paper.pdf"
    assert merged.arxiv_id == "2301.00005"
    assert merged.references == ["10.1/first", "10.1/second", "10.1/shared", "10.1/thirdd1"]


def test_a_later_provider_fills_what_the_first_one_lacks() -> None:
    first = ResearchPaper(title="A title", abstract="")
    second = ResearchPaper(title="A title", abstract="", doi=DOI, url="https://x.example")

    merged = MetadataAggregatorService([])._merge_metadata([first, second])

    assert (merged.doi, merged.url) == (DOI, "https://x.example")


def test_a_url_form_doi_alone_is_merged_bare_with_its_case_kept() -> None:
    only = ResearchPaper(title="T", abstract="", doi="https://doi.org/10.1000/AbC.5")

    merged = MetadataAggregatorService([])._merge_metadata([only])

    assert merged.doi == "10.1000/AbC.5"


@pytest.mark.parametrize(
    "written",
    [
        "10.1000/AbC",
        "https://doi.org/10.1000/AbC",
        "HTTP://DX.DOI.ORG/10.1000/AbC",
        "DOI: 10.1000/AbC",
    ],
)
def test_strip_keeps_case_and_normalize_lowers_it(written: str) -> None:
    assert strip_doi_prefix(written) == "10.1000/AbC"
    assert normalize_doi(written) == "10.1000/abc"
