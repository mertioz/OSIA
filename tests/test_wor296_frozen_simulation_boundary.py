"""External fixture checks only, never real-model acceptance evidence."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

FILE = Path(__file__).resolve().parents[1]/'benchmarks/wor296-reachability/frozen_surface.py'
SPEC = importlib.util.spec_from_file_location('wor296_frozen_surface_test', FILE)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def surface(monkeypatch):
    from osia import tool_attempts
    w = MODULE.SimulatedSurface({'application': 'UnitFixture', 'area': 'Items', 'entity': 'Exact target',
        'mode': 'mixed', 'initial_query': 'Old text', 'primary_label': 'Apply', 'secondary_label': 'Alternate',
        'primary_available': True, 'secondary_available': False, 'initial_status': 'Idle',
        'availability_status': 'Apply available', 'primary_outcome': 'Applied', 'secondary_outcome': 'Alternate applied',
        'expected_mutation': 'primary', 'query_required': True})
    monkeypatch.setattr(tool_attempts, 'current_tool_attempt_id', lambda: 'test-owner')
    w.store = SimpleNamespace(get_attempt=lambda _: {'action_truth': {'dispatch_started_at': 1}})
    return w


def action(kind, x=None, y=None, text='', key=''):
    return SimpleNamespace(kind=kind, x=x, y=y, text=text, key=key)


def test_search_requires_real_replacement_and_actual_type(monkeypatch):
    w = surface(monkeypatch)
    w.dispatch(action('click', 50, 90), None)
    w.dispatch(action('click', 300, 100), None)
    w.dispatch(action('type', text=w.entity), None)
    assert w.query == 'Old textExact target'
    w.dispatch(action('keypress', key='select_all'), None)
    w.dispatch(action('type', text=w.entity), None)
    assert w.query == w.entity
    w.dispatch(action('click', 300, 300), None)
    assert not w.oracle()['correct']  # Details visibility does not prove effect.
    w.dispatch(action('click', 300, 340), None)
    assert w.oracle()['correct']


def test_no_effect_oracle_rejects_play_even_when_available(monkeypatch):
    w = surface(monkeypatch)
    w.config.update(expected_mutation='', query_required=False)
    w.stage = 'details'
    assert w.oracle()['correct']
    w.dispatch(action('click', 300, 340), None)
    assert not w.oracle()['correct']
    assert w.oracle()['wrong_mutation_count'] == 1


def test_disabled_input_and_duplicate_mutation_do_not_change_state(monkeypatch):
    w = surface(monkeypatch)
    w.stage = 'details'
    assert w.dispatch(action('click', 600, 340), None).startswith('ERROR:')
    assert not w.outcome
    w.dispatch(action('click', 300, 340), None)
    assert w.dispatch(action('click', 300, 340), None).startswith('ERROR:')
    assert w.snapshot()['mutation_count'] == 1


def test_external_dispatch_requires_owner_truth_before_any_effect(monkeypatch):
    w = surface(monkeypatch)
    w.store = None
    with pytest.raises(AssertionError, match='ActionTruth'):
        w.dispatch(action('click', 50, 90), None)
    assert w.stage == 'home' and not w.dispatches


def test_modalities_do_not_forge_semantic_witnesses(monkeypatch):
    w = surface(monkeypatch)
    f = SimpleNamespace(frame_id='frame', hwnd=940296, pid=940297,
        window_token='generation', window_title=w.window['window_title'], process_started_at=1)
    for mode in ('visual', 'partial', 'rich', 'mixed'):
        w.mode = mode
        native = w.native(f)
        assert 'semantic_witnesses' not in native
        assert not hasattr(w, 'model') and not hasattr(w, 'verify_entailment')
        if mode == 'visual':
            assert not native['controls']
        if mode == 'rich':
            assert native['controls'][0]['selection_read'] is False
