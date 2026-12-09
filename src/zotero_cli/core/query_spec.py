"""A provider-neutral question: "which works have any (or all) of these words in the title or
abstract?" (Issue #751).

Every source has its own query dialect (`agile[tiab] OR scrum[tiab]` at PubMed, `ti:agile | ab:agile`
at zbMATH, `t agile or ab agile` at INSPIRE-HEP), and `search`/`count` take that dialect's string.
A `QuerySpec` says what is asked; each searchable provider's `build_query(spec)` writes it in its
own dialect, or raises `Unsupported` when the source cannot express it, so a caller can offer "all
the open sources" without knowing a dialect, and learns where a source can only search everywhere."""

import re
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from zotero_cli.core.exceptions import UsageError

MATCH_ANY = "any"
MATCH_ALL = "all"
FIELDS_TITLE_ABSTRACT = "title_and_abstract"
FIELDS_ANYWHERE = "anywhere"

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
    terms: Tuple[str, ...]
    match: str = MATCH_ANY
    fields: str = FIELDS_TITLE_ABSTRACT

    def __post_init__(self) -> None:
        terms = tuple(" ".join(term.split()) for term in self.terms)
        if not terms or not all(terms):
            raise UsageError("A query needs at least one non-empty term.")
        for term in terms:
            if _FORBIDDEN.search(term):
                raise UsageError(
                    f"The term {term!r} has characters that are query syntax. Give plain words "
                    "(several words in one term are searched as a phrase)."
                )
        if self.match not in (MATCH_ANY, MATCH_ALL):
            raise UsageError(f"match must be '{MATCH_ANY}' or '{MATCH_ALL}', not {self.match!r}.")
        if self.fields not in (FIELDS_TITLE_ABSTRACT, FIELDS_ANYWHERE):
            raise UsageError(
                f"fields must be '{FIELDS_TITLE_ABSTRACT}' or '{FIELDS_ANYWHERE}', "
                f"not {self.fields!r}."
            )
        object.__setattr__(self, "terms", terms)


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
    """Joins the expression of each term with the operator for `spec.match`. With several terms
    each one that is itself an OR of fields is grouped (in parentheses by default) so that it keeps
    its meaning."""
    wrap = group or (lambda expression: f"({expression})")
    expressions = [term_expression(term) for term in spec.terms]
    if len(expressions) == 1:
        return expressions[0]
    operator = any_operator if spec.match == MATCH_ANY else all_operator
    return f" {operator} ".join(
        wrap(expression) if _COMPOUND.search(expression) else expression
        for expression in expressions
    )
