"""One table of what each host's API allows and how the clients behave towards it (Issue #754).

The numbers used to be unrelated constants spread over the clients: a default no one chose per
provider, a few hand-picked intervals, arXiv's in its own module. Here each host has one entry
with the interval between requests (and the one that applies with an API key), the allowance
that runs out over a day or month, the timeout and where the numbers come from, so that a wrong
one is corrected in one place. `render_markdown()` produces the table in docs/DATA_SOURCES.md,
and a test keeps the two equal."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, Optional
from urllib.parse import urlparse

DEFAULT_INTERVAL = 0.34
DEFAULT_TIMEOUT = 10.0
# Seconds every caller leaves a host alone after it refused a request and gave no Retry-After.
DEFAULT_COOLDOWN = 30.0


WINDOW_DAY = "day"
WINDOW_MONTH = "month"


@dataclass(frozen=True)
class Allowance:
    """How many requests a host allows over a day or a month (UTC), so that they can be counted
    and a run stopped before the allowance is spent (Issue #829)."""

    limit: int
    window: str  # WINDOW_DAY or WINDOW_MONTH

    def window_id(self, now: datetime) -> str:
        """Names the window `now` is in; the count starts again when the name changes."""
        return now.strftime("%Y-%m-%d" if self.window == WINDOW_DAY else "%Y-%m")

    def resets_at(self, now: datetime) -> datetime:
        """When the window `now` is in ends and the allowance comes back."""
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if self.window == WINDOW_DAY:
            return start + timedelta(days=1)
        first = start.replace(day=1)
        return (first + timedelta(days=32)).replace(day=1)

    def describe(self) -> str:
        return f"{self.limit:,} requests a {self.window}"


@dataclass(frozen=True)
class RatePolicy:
    host: str
    # Seconds between two requests to the host, and the interval when an API key is configured.
    interval: float = DEFAULT_INTERVAL
    interval_with_key: Optional[float] = None
    # An allowance that runs out over a day or month, in words ("" when none is published).
    quota: str = ""
    # Seconds a request may take to connect and to be answered.
    timeout: float = DEFAULT_TIMEOUT
    # How many requests to the host may be in flight at once (None: no limit is published).
    max_concurrent: Optional[int] = None
    # How long the host is left alone after a refusal that gave no Retry-After (Issue #828).
    cooldown: float = DEFAULT_COOLDOWN
    # The allowance, when it is a number the client can count (Issue #829); `quota` is its words.
    allowance: Optional[Allowance] = None
    # Where the numbers come from: the provider's page, or why the project default is used.
    source: str = ""

    def interval_for(self, has_key: bool) -> float:
        if has_key and self.interval_with_key is not None:
            return self.interval_with_key
        return self.interval


_PROJECT_DEFAULT = "no limit per second found; the project default of about 3 requests/s"

_POLICIES = [
    RatePolicy(
        "export.arxiv.org",
        interval=3.0,
        max_concurrent=1,
        cooldown=300.0,
        source="https://info.arxiv.org/help/api/tou.html (one request every 3 seconds, one "
        "connection at a time; after a 429 the block often lasts much longer than a minute)",
    ),
    RatePolicy(
        "api.semanticscholar.org",
        interval=1.1,
        source="https://api.semanticscholar.org/api-docs/ (1 request/s with a key)",
    ),
    RatePolicy(
        "eutils.ncbi.nlm.nih.gov",
        interval=0.34,
        interval_with_key=0.1,
        source="https://www.ncbi.nlm.nih.gov/books/NBK25497/ (3 requests/s, 10 with a key)",
    ),
    RatePolicy(
        "www.ncbi.nlm.nih.gov",
        interval=0.34,
        interval_with_key=0.1,
        source="https://www.ncbi.nlm.nih.gov/books/NBK25497/ (3 requests/s, 10 with a key)",
    ),
    RatePolicy(
        "api.openalex.org",
        quota="a daily usage allowance (resets at midnight UTC)",
        source="https://docs.openalex.org/ ; " + _PROJECT_DEFAULT,
    ),
    RatePolicy(
        "api.core.ac.uk",
        quota="3,000 requests a month with a free key",
        allowance=Allowance(3000, WINDOW_MONTH),
        source="https://core.ac.uk/services/api ; " + _PROJECT_DEFAULT,
    ),
    RatePolicy(
        "api.unpaywall.org",
        quota="100,000 requests a day",
        allowance=Allowance(100_000, WINDOW_DAY),
        source="https://unpaywall.org/products/api ; " + _PROJECT_DEFAULT,
    ),
    RatePolicy(
        "www.ebi.ac.uk",
        source="https://europepmc.org/RestfulWebService ; no hard limit published; "
        + _PROJECT_DEFAULT,
    ),
    RatePolicy("api.crossref.org", source="https://api.crossref.org/ ; " + _PROJECT_DEFAULT),
    RatePolicy("doaj.org", source="https://doaj.org/api/ ; " + _PROJECT_DEFAULT),
    RatePolicy("dblp.org", source="https://dblp.org/faq/ ; " + _PROJECT_DEFAULT),
    RatePolicy(
        "api.archives-ouvertes.fr",
        source="https://api.archives-ouvertes.fr/docs ; " + _PROJECT_DEFAULT,
    ),
    RatePolicy(
        "inspirehep.net",
        source="https://inspirehep.net/help/knowledge-base/inspire-api-overview ; "
        + _PROJECT_DEFAULT,
    ),
    RatePolicy(
        "api.zbmath.org",
        source="https://zbmath.org/static/api/ ; no limit found; " + _PROJECT_DEFAULT,
    ),
    RatePolicy(
        "api.ies.ed.gov",
        source="https://eric.ed.gov/?api ; no limit found; " + _PROJECT_DEFAULT,
    ),
    RatePolicy("bdtd.ibict.br", source="https://bdtd.ibict.br/ ; " + _PROJECT_DEFAULT),
    RatePolicy("oasisbr.ibict.br", source="https://oasisbr.ibict.br/ ; " + _PROJECT_DEFAULT),
    RatePolicy(
        "buscador.lareferencia.info",
        source="https://www.lareferencia.info/ ; " + _PROJECT_DEFAULT,
    ),
]

POLICIES: Dict[str, RatePolicy] = {policy.host: policy for policy in _POLICIES}


def policy_for(url_or_host: str) -> RatePolicy:
    """The policy of a host (or of a URL's host); the project defaults for one with no entry,
    which a test prevents for the project's own clients."""
    host = (urlparse(url_or_host).netloc or url_or_host).lower()
    return POLICIES.get(host) or RatePolicy(host, source=_PROJECT_DEFAULT)


def render_markdown() -> str:
    """The table for docs/DATA_SOURCES.md."""
    lines = [
        "| Host | Seconds between requests | With an API key | Allowance | Timeout (s) "
        "| In flight | Cool-down (s) | Source |",
        "| :--- | ---: | ---: | :--- | ---: | ---: | ---: | :--- |",
    ]
    for policy in sorted(POLICIES.values(), key=lambda p: p.host):
        with_key = "" if policy.interval_with_key is None else f"{policy.interval_with_key:g}"
        parallel = "" if policy.max_concurrent is None else str(policy.max_concurrent)
        quota = policy.quota + (" (counted here)" if policy.allowance else "")
        lines.append(
            f"| `{policy.host}` | {policy.interval:g} | {with_key} | {quota} "
            f"| {policy.timeout:g} | {parallel} | {policy.cooldown:g} | {policy.source} |"
        )
    return "\n".join(lines)
