import argparse
from unittest.mock import MagicMock, mock_open, patch

import pytest

from zotero_cli.cli.commands.import_cmd import ImportCommand
from zotero_cli.core.exceptions import UsageError, ZoteroCliError


@pytest.fixture
def mock_import_service():
    with patch("zotero_cli.infra.factory.GatewayFactory.get_import_service") as mock_get:
        service = MagicMock()
        mock_get.return_value = service
        yield service


def test_import_register_args():
    parser = argparse.ArgumentParser()
    ImportCommand().register_args(parser)
    actions = parser._actions
    assert len(actions) > 0


@patch("os.path.splitext", return_value=("file", ".bib"))
def test_import_file_bib(mock_splitext, mock_import_service, capsys):
    args = argparse.Namespace(
        verb="import",
        import_type="file",
        file="references.bib",
        collection="COL123",
        details=True,
        user=False,
    )
    mock_import_service.import_papers.return_value = 2

    with patch("zotero_cli.infra.factory.GatewayFactory.get_bibtex_gateway"):
        strategy_mock = MagicMock()
        strategy_mock.fetch_papers.return_value = []
        with patch("zotero_cli.core.strategies.BibtexImportStrategy", return_value=strategy_mock):
            ImportCommand().execute(args)

    out = capsys.readouterr().out
    assert "Imported 2 items." in out


@patch("os.path.splitext", return_value=("file", ".ris"))
def test_import_file_ris(mock_splitext, mock_import_service, capsys):
    args = argparse.Namespace(
        verb="import",
        import_type="file",
        file="references.ris",
        collection="COL123",
        details=True,
        user=False,
    )
    mock_import_service.import_papers.return_value = 1

    with patch("zotero_cli.infra.factory.GatewayFactory.get_ris_gateway"):
        strategy_mock = MagicMock()
        strategy_mock.fetch_papers.return_value = []
        with patch("zotero_cli.core.strategies.RisImportStrategy", return_value=strategy_mock):
            ImportCommand().execute(args)

    out = capsys.readouterr().out
    assert "Imported 1 items." in out


@patch("os.path.splitext", return_value=("file", ".csv"))
@patch("builtins.open", new_callable=mock_open, read_data="item title,authors\n")
def test_import_file_springer_csv(mock_file, mock_splitext, mock_import_service, capsys):
    args = argparse.Namespace(
        verb="import",
        import_type="file",
        file="springer.csv",
        collection="COL123",
        details=True,
        user=False,
    )
    mock_import_service.import_papers.return_value = 5

    with patch("zotero_cli.infra.factory.GatewayFactory.get_springer_csv_gateway"):
        strategy_mock = MagicMock()
        strategy_mock.fetch_papers.return_value = []
        with patch(
            "zotero_cli.core.strategies.SpringerCsvImportStrategy", return_value=strategy_mock
        ):
            ImportCommand().execute(args)

    out = capsys.readouterr().out
    assert "Imported 5 items." in out


@patch("os.path.splitext", return_value=("file", ".csv"))
@patch("builtins.open", new_callable=mock_open, read_data="title,doi\n")
def test_import_file_canonical_csv(mock_file, mock_splitext, mock_import_service, capsys):
    args = argparse.Namespace(
        verb="import",
        import_type="file",
        file="canonical.csv",
        collection="COL123",
        details=True,
        user=False,
    )
    mock_import_service.import_papers.return_value = 3

    with patch("zotero_cli.infra.factory.GatewayFactory.get_canonical_csv_gateway"):
        strategy_mock = MagicMock()
        strategy_mock.fetch_papers.return_value = []
        with patch(
            "zotero_cli.core.strategies.CanonicalCsvImportStrategy", return_value=strategy_mock
        ):
            ImportCommand().execute(args)

    out = capsys.readouterr().out
    assert "Imported 3 items." in out


@patch("os.path.splitext", return_value=("file", ".csv"))
@patch("builtins.open", new_callable=mock_open, read_data="unknown header\n")
def test_import_file_unknown_csv(mock_file, mock_splitext, mock_import_service, capsys):
    args = argparse.Namespace(
        verb="import",
        import_type="file",
        file="unknown.csv",
        collection="COL123",
        details=True,
        user=False,
    )

    command = ImportCommand()
    with pytest.raises(ZoteroCliError) as raised:
        command.execute(args)
    out = str(raised.value)
    assert "Unknown CSV format" in out


@patch("builtins.open", new_callable=mock_open, read_data="arxiv query string\n")
def test_import_arxiv_file(mock_file, mock_import_service, capsys):
    args = argparse.Namespace(
        verb="import",
        import_type="arxiv",
        query=None,
        file="query.txt",
        limit=10,
        collection="COL123",
        details=True,
        user=False,
    )
    mock_import_service.import_papers.return_value = 10

    with patch("zotero_cli.infra.factory.GatewayFactory.get_arxiv_gateway"):
        strategy_mock = MagicMock()
        strategy_mock.fetch_papers.return_value = []
        with patch("zotero_cli.core.strategies.ArxivImportStrategy", return_value=strategy_mock):
            ImportCommand().execute(args)

    out = capsys.readouterr().out
    assert "Imported 10 items." in out


def test_import_arxiv_parsed(mock_import_service, capsys):
    # test query parser DSL (contains ';')
    args = argparse.Namespace(
        verb="import",
        import_type="arxiv",
        query="ti:machine learning; max_results: 5",
        file=None,
        limit=10,
        collection="COL123",
        details=True,
        user=False,
    )
    mock_import_service.import_papers.return_value = 5

    with patch("zotero_cli.infra.factory.GatewayFactory.get_arxiv_gateway"):
        strategy_mock = MagicMock()
        strategy_mock.fetch_papers.return_value = []
        with patch("zotero_cli.core.strategies.ArxivImportStrategy", return_value=strategy_mock):
            ImportCommand().execute(args)

    out = capsys.readouterr().out
    assert "Imported 5 items." in out


def test_import_bdtd(mock_import_service, capsys):
    args = argparse.Namespace(
        verb="import",
        import_type="bdtd",
        identifier="12345",
        query=None,
        limit=20,
        collection="COL123",
        details=True,
        user=False,
    )
    mock_import_service.import_papers.return_value = 1

    mock_client = MagicMock()
    mock_paper = MagicMock()
    mock_paper.title = "Thesis Title"
    mock_paper.authors = ["Author One"]
    mock_paper.publication = "Uni"
    mock_paper.year = "2025"
    mock_paper.extra = "Extra info"
    mock_paper.pdf_url = "http://uni.edu/thesis.pdf"
    mock_client.get_paper_metadata.return_value = mock_paper

    with patch("zotero_cli.infra.factory.GatewayFactory.get_bdtd_client", return_value=mock_client):
        ImportCommand().execute(args)

    out = capsys.readouterr().out
    assert "Title: Thesis Title" in out
    assert "University: Uni" in out
    assert "Imported 1 thesis item(s)." in out


def test_import_bdtd_query_bulk(mock_import_service, capsys):
    args = argparse.Namespace(
        verb="import",
        import_type="bdtd",
        identifier=None,
        query="aprendizado de maquina",
        limit=5,
        collection="COL123",
        details=False,
        user=False,
    )
    mock_import_service.import_papers.return_value = 3

    mock_client = MagicMock()
    mock_papers = [MagicMock(), MagicMock(), MagicMock()]
    mock_client.search.return_value = iter(mock_papers)

    with patch("zotero_cli.infra.factory.GatewayFactory.get_bdtd_client", return_value=mock_client):
        ImportCommand().execute(args)

    mock_client.search.assert_called_once_with("aprendizado de maquina", max_results=5)
    out = capsys.readouterr().out
    assert "Imported 3 thesis item(s)." in out


def test_import_bdtd_requires_exactly_one_of_identifier_or_query(mock_import_service, capsys):
    args = argparse.Namespace(
        verb="import",
        import_type="bdtd",
        identifier=None,
        query=None,
        limit=20,
        collection="COL123",
        details=False,
        user=False,
    )

    command = ImportCommand()
    with pytest.raises(ZoteroCliError) as raised:
        command.execute(args)

    out = str(raised.value)
    assert "exactly one" in out.lower()
    mock_import_service.import_papers.assert_not_called()


def test_import_bdtd_rejects_both_identifier_and_query(mock_import_service, capsys):
    args = argparse.Namespace(
        verb="import",
        import_type="bdtd",
        identifier="12345",
        query="topic",
        limit=20,
        collection="COL123",
        details=False,
        user=False,
    )

    command = ImportCommand()
    with pytest.raises(ZoteroCliError) as raised:
        command.execute(args)

    out = str(raised.value)
    assert "exactly one" in out.lower()
    mock_import_service.import_papers.assert_not_called()


class _FakeSemanticScholar:
    """Stands in for the Semantic Scholar client: records the search and yields papers."""

    def __init__(self, papers=(), failure=None):
        self.papers, self.failure, self.searches = list(papers), failure, []

    def search(self, query, max_results=100, **kwargs):
        self.searches.append((query, max_results))
        if self.failure:
            raise self.failure
        yield from self.papers


def _s2_args(**overrides):
    values = dict(
        verb="import",
        import_type="semanticscholar",
        query="agile scrum",
        limit=5,
        collection="COL123",
        details=False,
        user=False,
    )
    values.update(overrides)
    return argparse.Namespace(**values)


def test_import_semanticscholar_imports_the_search_results(mock_import_service, capsys):
    from zotero_cli.core.models import ResearchPaper

    fake = _FakeSemanticScholar(
        [ResearchPaper(title="A", abstract=""), ResearchPaper(title="B", abstract="")]
    )
    mock_import_service.import_papers.side_effect = lambda papers, collection, details: len(
        list(papers)
    )

    with patch(
        "zotero_cli.infra.factory.GatewayFactory.get_semantic_scholar_client", return_value=fake
    ):
        ImportCommand().execute(_s2_args())

    assert fake.searches == [("agile scrum", 5)]
    assert mock_import_service.import_papers.call_args.args[1:] == ("COL123", False)
    assert "Imported 2 items." in capsys.readouterr().out


def test_import_semanticscholar_a_refused_key_imports_nothing_and_says_so(mock_import_service):
    from zotero_cli.core.exceptions import Unavailable

    failure = Unavailable("Semantic Scholar refused the request (HTTP 403) while searching.")
    fake = _FakeSemanticScholar(failure=failure)
    mock_import_service.import_papers.side_effect = lambda papers, collection, details: len(
        list(papers)
    )

    command, args = ImportCommand(), _s2_args()

    with patch(
        "zotero_cli.infra.factory.GatewayFactory.get_semantic_scholar_client", return_value=fake
    ):
        with pytest.raises(Unavailable, match="refused the request") as raised:
            command.execute(args)

    assert raised.value.exit_code == 5


def test_import_semanticscholar_limit_must_be_positive(mock_import_service):
    command, args = ImportCommand(), _s2_args(limit=0)

    with pytest.raises(UsageError, match="at least 1"):
        command.execute(args)


def test_import_semanticscholar_requires_a_query_and_a_collection():
    from zotero_cli.cli.main import build_parser

    parser = build_parser()

    with pytest.raises(SystemExit) as raised:
        parser.parse_args(["import", "semanticscholar", "--collection", "C"])
    assert raised.value.code == 2
    args = parser.parse_args(["import", "semanticscholar", "--query", "q", "--collection", "C"])
    assert (args.query, args.limit) == ("q", 20)
