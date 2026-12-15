from __future__ import annotations

import re

from benchmarks.wor260.phase5a import run_phase5a_benchmark
from osia.capability_federation import federated_capabilities
from osia.responses_api import native_tools
from osia.tool_contracts import dynamic_tool_specs, effective_static_tool_specs, static_tool_prompt_block


def test_all_request_differences_are_reasoning_fields_only():
    report = run_phase5a_benchmark(timing_iterations=1)

    assert report.metrics.reasoning_policy.payload_containment_rate == 1.0
    assert all(item.payload_diff_contained for item in report.outcomes)
    assert all(
        not item.payload_diff_paths
        for item in report.outcomes
        if not item.reasoning_enabled or item.group == "isolation"
    )


def test_non_configurable_and_unknown_payloads_are_byte_equivalent():
    report = run_phase5a_benchmark(timing_iterations=1)
    selected = {
        item.scenario_id: item
        for item in report.outcomes
        if item.scenario_id in {
            "capability_non_configurable", "capability_unknown_pair",
        }
    }

    assert set(selected) == {
        "capability_non_configurable", "capability_unknown_pair",
    }
    assert all(item.payload_diff_paths == () for item in selected.values())


def test_provider_prompt_and_tool_inventory_identity_are_unchanged():
    # WOR-300: the reference is the live registry. A frozen prompt hash
    # would require hiding capabilities added since this benchmark.
    static = effective_static_tool_specs()
    specs = (*static, *dynamic_tool_specs())
    prompt = static_tool_prompt_block()
    assert re.findall(r"^- (\w+)\(", prompt, re.MULTILINE) == [s.name for s in static]
    assert [(t["name"], t["parameters"]) for t in native_tools()] == [
        (s.name, s.input_schema) for s in specs
    ]
    for provider in ("openai", "chatgpt_account"):
        inventory = federated_capabilities(provider)
        assert {item.identity for item in inventory if item.source in {"osia", "mcp"}} == {
            spec.name for spec in specs if not spec.providers or provider in spec.providers
        }
    assert {item.identity for item in inventory if item.source.startswith("provider_")} == {
        "webSearch", "commandExecution", "fileChange",
    }


def test_invariant_payload_fields_never_appear_in_diff_paths():
    report = run_phase5a_benchmark(timing_iterations=1)
    forbidden = {"model", "messages", "tools", "temperature"}

    assert all(
        forbidden.isdisjoint(item.payload_diff_paths) for item in report.outcomes
    )


def test_chatgpt_account_exact_metadata_reuses_effort_payload_path():
    report = run_phase5a_benchmark(timing_iterations=1)
    outcome = next(
        item for item in report.outcomes
        if item.scenario_id == "capability_chatgpt_metadata"
    )

    assert outcome.applied is True
    assert outcome.payload_diff_paths == ("effort",)
    assert outcome.payload_diff_contained is True
