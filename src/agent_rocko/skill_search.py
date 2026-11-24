"""Small, deterministic metadata searches; no model calls or skill execution."""
import re


def search_terms(query):
    if query is None or query == "":
        return ()
    if not isinstance(query, str) or len(query.encode("utf-8")) > 512:
        raise ValueError("Skill query must be text of at most 512 bytes")
    terms = tuple(re.findall(r"\w+", query.casefold()))
    if not terms or len(terms) > 16:
        raise ValueError("Skill query must contain 1 to 16 searchable terms")
    return terms


def matches(terms, *values):
    haystack = " ".join(values).casefold()
    return all(term in haystack for term in terms)
