import json

import pytest

from agent_rocko.reviewer_contract import parse_strict_reviewer_verdict


DIGEST = 'a' * 64


def review(**updates):
    result = {'verdict': 'approved', 'summary': 'Verified the supplied output.',
              'evidence_sha256': [DIGEST], 'blocking_findings': []}
    result.update(updates)
    return result


def parse(value):
    return parse_strict_reviewer_verdict(json.dumps(value), (DIGEST,))


@pytest.mark.parametrize('value', [
    review(verdict='approved', blocking_findings=['Focus race still needs repair.']),
    review(verdict='rejected'),
    review(verdict=[]),
    review(summary=' \n '),
    review(summary='é' * 8193),
    review(evidence_sha256=[]),
    review(evidence_sha256=['b' * 64]),
    review(evidence_sha256=['A' * 64]),
    review(blocking_findings=None),
    review(verdict='rejected', blocking_findings=['']),
    review(verdict='rejected', blocking_findings=[' \n']),
    review(verdict='rejected', blocking_findings=[False]),
    review(verdict='rejected', blocking_findings=['é' * 513]),
    review(verdict='rejected', blocking_findings=['failure'] * 33),
    review(extra='field'),
    {'verdict': 'approved', 'summary': 'Legacy reply.'},
    {'verdict': 'approved', 'summary': 'Race remains.', 'evidence_sha256': [DIGEST]},
])
def test_invalid_or_contradictory_review_is_refused(value):
    with pytest.raises(ValueError):
        parse(value)


def test_exact_evidence_and_explicit_findings_are_preserved():
    assert parse(review()) == review()
    assert parse(review(evidence_sha256=[DIGEST, DIGEST])) == review()
    rejected = review(verdict='rejected', blocking_findings=['Fix the focus race.'])
    assert parse(rejected) == rejected


@pytest.mark.parametrize('content', [
    '{"verdict":"approved","verdict":"rejected"}',
    '{"verdict":NaN}',
    ' ' * (64 * 1024 + 1),
    '[]',
    'null',
], ids=['duplicate', 'nonfinite', 'oversized', 'array', 'null'])
def test_ambiguous_or_oversized_json_is_refused(content):
    with pytest.raises(ValueError):
        parse_strict_reviewer_verdict(content, (DIGEST,))


def test_parser_does_not_pretend_to_understand_prose():
    value = review(summary='A race remains despite this approval claim.')
    assert parse(value) == value


def test_excessive_json_nesting_is_a_normal_validation_failure():
    # Well below the byte limit but beyond CPython's JSON recursion capacity.
    content = '[' * 10000 + '0' + ']' * 10000
    with pytest.raises(ValueError):
        parse_strict_reviewer_verdict(content, (DIGEST,))
