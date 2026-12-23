"""Requested methods are independent of how a fixture can reveal a result."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

path = Path(__file__).resolve().parents[1] / "benchmarks/wor296-reachability/real_metamorphic.py"
spec = importlib.util.spec_from_file_location("semantic_campaign_oracle", path)
campaign = importlib.util.module_from_spec(spec)
spec.loader.exec_module(campaign)


def test_scroll_can_fulfil_free_search_but_not_explicit_search():
    world = SimpleNamespace(stage="details", outcome="", query="", entity="Independent-record",
                            dispatches=[{"kind": "scroll", "target": "viewport"}, {"kind": "click", "target": "result"}])
    assert campaign.execution_oracle(world, "search", False)
    assert not campaign.execution_oracle(world, "search", True)
    world.query = world.entity
    assert campaign.execution_oracle(world, "search", True)


def test_no_effect_counts_branch_mutation_and_actual_domain_state():
    world = SimpleNamespace(stage="details", outcome="", query="", entity="Independent-record",
                            dispatches=[{"kind": "scroll", "target": None}])
    assert campaign.execution_oracle(world, "no_effect", False)
    world.dispatches.append({"kind": "click", "target": "fallback"})
    assert not campaign.execution_oracle(world, "no_effect", False)
    world.dispatches = []
    world.outcome = "fallback applied"
    assert not campaign.execution_oracle(world, "no_effect", False)


def test_explicit_query_obligations_are_declared_independently_of_rendering_family():
    cases = {row[0]: row for row in campaign.CASES}
    assert cases["en_implicit_search"][2] == cases["en_query_then_result"][2] == "search"
    assert cases["en_implicit_search"][-1] is False
    assert cases["fr_outcome_partial"][-1] is False
    assert cases["en_query_then_result"][-1] is True
    assert cases["fr_explicit_search"][-1] is True
    assert cases["en_required_search"][-1] is True
