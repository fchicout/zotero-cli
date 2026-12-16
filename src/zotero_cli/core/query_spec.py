"""A provider-neutral question: "which works have any (or all) of these words in the title or
abstract?" (Issue #751).

Every source has its own query dialect (`agile[tiab] OR scrum[tiab]` at PubMed, `ti:agile | ab:agile`
at zbMATH, `t agile or ab agile` at INSPIRE-HEP), and `search`/`count` take that dialect's string.
A `QuerySpec` says what is asked; each searchable provider's `build_query(spec)` writes it in its
own dialect, or raises `Unsupported` when the source cannot express it, so a caller can offer "all
the open sources" without knowing a dialect, and learns where a source can only search everywhere.

A question can be an AND of OR-groups, the usual shape of a literature-review query (Issue #823):
`QuerySpec(groups=(("security alert", "anomaly report"), ("alert triage",)))` asks for works that
match one of the first group's terms and one of the second's. One level is enough: a group is an OR
of terms, and the groups are ANDed. `terms` with `match` keeps its meaning (`clauses` shows both as
groups). A source that cannot express it raises `Unsupported` and never sends a looser question.

A spec can also limit the publication years and the languages (Issue #799). Each provider maps them
to its own form (`en` is `eng` at Europe PMC, `english[la]` at PubMed), says which it applied
(`applied_limits`), and with `strict_limits` refuses a question it cannot limit as asked."""

import re
from dataclasses import dataclass
from typing import Callable, Dict, FrozenSet, Iterable, List, Optional, Tuple

from zotero_cli.core.exceptions import UsageError

MATCH_ANY = "any"
MATCH_ALL = "all"
FIELDS_TITLE_ABSTRACT = "title_and_abstract"
FIELDS_ANYWHERE = "anywhere"
LIMIT_YEARS = "years"
LIMIT_LANGUAGES = "languages"
_LANGUAGE = re.compile(r"[a-z]{2}")
_FIRST_YEAR, _LAST_YEAR = 1000, 9999

# A term is plain words: query syntax in one (a quote, a bracket, `field:`) would change the
# question or reach into the provider's dialect.
# An expression that is itself an OR/AND of fields, which needs grouping when combined.
_COMPOUND = re.compile(r"\s(?:OR|AND|or|and|\||&)\s")
_FORBIDDEN = re.compile(r'["()\[\]{}:|&!^~*?\\]')


class Unsupported(UsageError):
    """The provider cannot express this question (exit 2): for example it has no OR operator, or
    cannot limit a search to the title and abstract."""


@dataclass(frozen=True)
class QuerySpec:
    terms: Tuple[str, ...] = ()
    match: str = MATCH_ANY
    fields: str = FIELDS_TITLE_ABSTRACT
    year_from: Optional[int] = None  # inclusive; either end may be left open
    year_to: Optional[int] = None
    languages: Tuple[str, ...] = ()  # ISO 639-1 codes, any of them; empty means no limit
    strict_limits: bool = False  # a limit the source cannot apply raises Unsupported
    # An AND of OR-groups (Issue #823), instead of `terms`: each group is alternatives (OR), all
    # the groups must be met (AND).
    groups: Tuple[Tuple[str, ...], ...] = ()

    @property
    def clauses(self) -> Tuple[Tuple[str, ...], ...]:
        """The question as groups: the terms of a group are alternatives, the groups all apply.
        `terms` with match "any" is one group; with "all" it is one group for each term."""
        if self.groups:
            return self.groups
        if self.match == MATCH_ALL:
            return tuple((term,) for term in self.terms)
        return (self.terms,)

    @property
    def term_count(self) -> int:
        """How many terms the question has in all."""
        return sum(len(group) for group in self.clauses)

    @property
    def requested_limits(self) -> FrozenSet[str]:
        """Which of {"years", "languages"} this question asks for."""
        asked = set()
        if self.year_from is not None or self.year_to is not None:
            asked.add(LIMIT_YEARS)
        if self.languages:
            asked.add(LIMIT_LANGUAGES)
        return frozenset(asked)

    def __post_init__(self) -> None:
        if self.groups and (self.terms or self.match != MATCH_ANY):
            raise UsageError(
                "Give either terms (with match) or groups, not both: groups already say that "
                "each group is alternatives and all the groups apply."
            )
        if isinstance(self.groups, str) or any(isinstance(g, str) for g in self.groups):
            raise UsageError("groups is a list of groups, each a list of terms.")
        groups = tuple(tuple(self._clean(term) for term in group) for group in self.groups)
        if any(not group for group in groups):
            raise UsageError("A group needs at least one term.")
        terms = self._clean_terms(self.terms) if not groups else ()
        if not groups and not terms:
            raise UsageError("A query needs at least one non-empty term.")
        object.__setattr__(self, "groups", groups)
        if self.match not in (MATCH_ANY, MATCH_ALL):
            raise UsageError(f"match must be '{MATCH_ANY}' or '{MATCH_ALL}', not {self.match!r}.")
        if self.fields not in (FIELDS_TITLE_ABSTRACT, FIELDS_ANYWHERE):
            raise UsageError(
                f"fields must be '{FIELDS_TITLE_ABSTRACT}' or '{FIELDS_ANYWHERE}', "
                f"not {self.fields!r}."
            )
        object.__setattr__(self, "terms", terms)
        self._validate_limits()

    @staticmethod
    def _clean(term: str) -> str:
        """A term with its spaces tidied; plain words only."""
        cleaned = " ".join(str(term).split())
        if not cleaned:
            raise UsageError("A query needs at least one non-empty term.")
        if _FORBIDDEN.search(cleaned):
            raise UsageError(
                f"The term {cleaned!r} has characters that are query syntax. Give plain words "
                "(several words in one term are searched as a phrase)."
            )
        return cleaned

    @classmethod
    def _clean_terms(cls, terms: Iterable[str]) -> Tuple[str, ...]:
        return tuple(cls._clean(term) for term in terms)

    def _validate_limits(self) -> None:
        for name, year in (("year_from", self.year_from), ("year_to", self.year_to)):
            if year is None:
                continue
            if isinstance(year, bool) or not isinstance(year, int):
                raise UsageError(f"{name} must be a four-digit year, not {year!r}.")
            if not _FIRST_YEAR <= year <= _LAST_YEAR:
                raise UsageError(f"{name} must be a four-digit year, not {year}.")
        if (
            self.year_from is not None
            and self.year_to is not None
            and self.year_from > self.year_to
        ):
            raise UsageError(
                f"year_from ({self.year_from}) is after year_to ({self.year_to}): "
                "the publication window is empty."
            )
        if isinstance(self.languages, str):
            raise UsageError(
                f"languages is a list of two-letter codes such as ('en', 'pt'), not {self.languages!r}."
            )
        codes = tuple(self.languages)
        for code in codes:
            if not isinstance(code, str) or not _LANGUAGE.fullmatch(code):
                raise UsageError(
                    f"The language {code!r} is not a lower-case ISO 639-1 code such as 'en' or 'pt'."
                )
        object.__setattr__(self, "languages", tuple(dict.fromkeys(codes)))
        if not isinstance(self.strict_limits, bool):
            raise UsageError(f"strict_limits is True or False, not {self.strict_limits!r}.")


def quote(term: str) -> str:
    """A phrase (several words) in double quotes; a single word as it is."""
    return f'"{term}"' if " " in term else term


def combine(
    spec: QuerySpec,
    term_expression: Callable[[str], str],
    any_operator: str = "OR",
    all_operator: str = "AND",
    group: Optional[Callable[[str], str]] = None,
) -> str:
    """Joins the expression of each term: the terms of a group with the OR operator, the groups with
    the AND operator (`spec.clauses`; `terms` with match "all" is one group for each term). Whatever
    is itself an OR or AND (a term that is an OR of fields, a group of several terms) is grouped, in
    parentheses by default, when it is combined, so that it keeps its meaning (Issues #751, #823)."""
    wrap = group or (lambda expression: f"({expression})")

    def joined(expressions: List[str], operator: str) -> str:
        if len(expressions) == 1:
            return expressions[0]
        return f" {operator} ".join(
            wrap(expression) if _COMPOUND.search(expression) else expression
            for expression in expressions
        )

    blocks = [
        joined([term_expression(term) for term in alternatives], any_operator)
        for alternatives in spec.clauses
    ]
    return joined(blocks, all_operator)


def with_limits(expression: str, clauses: Iterable[str], operator: str = "AND") -> str:
    """`expression` followed by each limit clause, joined with the source's AND. An expression that
    is itself an OR of fields is grouped first, so the limit applies to all of it (Issue #799)."""
    extra = [clause for clause in clauses if clause]
    if not extra:
        return expression
    base = f"({expression})" if _COMPOUND.search(expression) else expression
    return f" {operator} ".join([base, *extra])


# A source whose search takes the question in one string but the limits as separate request
# parameters (VuFind's `filter[]`, Semantic Scholar's `year=`) has `build_query` append them to the
# string after this mark, and its `search`/`count` split them out again. A person never types it:
# it is a control character, and the words of a term cannot contain one.
_LIMITS_MARK = "\x1e"


def attach_limits(query: str, **limits: str) -> str:
    """`query` with named limit values carried after the mark (none given: unchanged)."""
    pairs = [(name, value) for name, value in limits.items() if value]
    for name, value in pairs:
        if any(c in value + name for c in (_LIMITS_MARK, ";", "=")):
            raise UsageError(f"The limit {name}={value!r} has a character that is reserved.")
    if not pairs:
        return query
    return query + _LIMITS_MARK + ";".join(f"{name}={value}" for name, value in pairs)


def split_limits(query: str) -> Tuple[str, Dict[str, str]]:
    """The inverse of `attach_limits`: the question and the limits that travelled with it."""
    question, mark, carried = query.partition(_LIMITS_MARK)
    if not mark:
        return query, {}
    limits = {
        pair.partition("=")[0]: pair.partition("=")[2] for pair in carried.split(";") if "=" in pair
    }
    return question, limits
