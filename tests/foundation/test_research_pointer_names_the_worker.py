"""Source256: a research request's context says who does the web reads; older grants keep their exact text."""
from agent_rocko import task_execution_authorization as policy
from agent_rocko.task_execution_authorization import _POLICY_VERSION, _context_text


def test_the_current_policy_says_a_research_worker_does_the_reads():
    assert _POLICY_VERSION >= 78
    text = _context_text(2, _POLICY_VERSION, public_research=True)
    assert 'a public-research worker does the reads' in text and '"public-research" guide' in text
    assert '(you have no web tools)' not in text


def test_grants_saved_under_policy_75_to_77_keep_their_exact_pointer():
    for version in (75, 76, 77):
        text = _context_text(2, version, public_research=True)
        assert policy._GUIDES_POINTER_V75 in text and policy._GUIDES_POINTER_V78 not in text


def test_without_research_the_pointer_is_not_added():
    text = _context_text(2, _POLICY_VERSION, public_research=False)
    assert 'public-research' not in text and policy._MEDIA_GUIDE_POINTER_V70 in text


def test_the_named_guide_exists_and_names_the_worker_phase():
    assert 'operation.public-research.worker' in policy.GUIDES[policy.PUBLIC_RESEARCH_GUIDE_ID]()
