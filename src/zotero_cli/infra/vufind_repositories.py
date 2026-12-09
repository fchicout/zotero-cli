"""Two more repositories that run VuFind (Issues #747, #748): OASIS.BR and La Referencia."""

from zotero_cli.infra.vufind_api import VuFindClient


class OasisBRAPIClient(VuFindClient):
    """OASIS.BR (IBICT), the Brazilian open-access portal."""

    provider_name = "OASIS.BR"

    def __init__(self) -> None:
        super().__init__(base_url="https://oasisbr.ibict.br/vufind/api/v1")


class LaReferenciaAPIClient(VuFindClient):
    """La Referencia, the Latin-American repository network. www.lareferencia.info answers
    HTTP 301 and the answer comes from the buscador host, so that host is asked directly."""

    provider_name = "La Referencia"

    def __init__(self) -> None:
        super().__init__(base_url="https://buscador.lareferencia.info/api/v1")
