from __future__ import annotations

from osia.execution_guidance import (
    build_execution_guidance,
    execution_guidance_scope,
    guidance_registry_ids,
    insert_execution_guidance_message,
)
from osia.execution_strategy import build_execution_strategy


V4_TOOLS = {
    "inspect_desktop_surfaces",
    "activate_desktop_surface",
    "computer_screenshot",
    "computer_observation",
    "computer_click",
    "computer_type",
    "computer_actions",
    "navigate_browser",
    "search_web",
    "inspect_browser_page",
}


def _bundle(request: str, *, vision=True, tools=V4_TOOLS, enabled=True):
    strategy = build_execution_strategy(request, tools)
    return strategy, build_execution_guidance(
        strategy,
        provider_id="chatgpt_account",
        model_id="gpt-5.6-terra",
        available_capabilities=tools,
        vision_supported=vision,
        permission_mode="ask",
        enabled=enabled,
    )


def test_registry_is_small_stable_and_provider_neutral():
    assert guidance_registry_ids() == (
        "application_scope",
        "conditional_state",
        "grounded_completion",
        "implicit_steps",
        "navigation_checkpoint",
        "safe_batch",
        "sensitive_boundary",
        "structured_capability",
        "visual_capability",
    )


def test_high_level_desktop_outcome_gets_implicit_steps_without_recipe():
    _strategy, bundle = _bundle("Open AppX and make DocumentY available.")
    assert "implicit_steps" in bundle.hint_ids
    assert "application_scope" in bundle.hint_ids
    assert "steam" not in bundle.rendered_text.casefold()


def test_in_app_search_does_not_suggest_browser_escape():
    _strategy, bundle = _bundle("In AppX, search for ItemY.")
    assert "application_scope" in bundle.hint_ids
    assert "visual_capability" in bundle.hint_ids
    assert "browser" not in bundle.rendered_text.casefold()


def test_explicit_web_search_keeps_web_semantics():
    _strategy, bundle = _bundle("Search the web for ItemY.")
    assert "application_scope" not in bundle.hint_ids
    assert "visual_capability" not in bundle.hint_ids
    assert "structured_capability" in bundle.hint_ids


def test_mixed_desktop_to_web_guidance_changes_with_active_node():
    strategy = build_execution_strategy(
        "Read the version in AppX, then search that version on the web.",
        V4_TOOLS,
    )
    first = build_execution_guidance(
        strategy,
        provider_id="chatgpt_account",
        model_id="gpt-5.6-terra",
        available_capabilities=V4_TOOLS,
        vision_supported=True,
    )
    first_node = strategy.goal
    strategy.verify_postcondition(
        "fresh_version_evidence",
        postcondition=first_node.observable_success_postcondition,
    )
    second = build_execution_guidance(
        strategy,
        provider_id="chatgpt_account",
        model_id="gpt-5.6-terra",
        available_capabilities=V4_TOOLS,
        vision_supported=True,
    )
    assert "application_scope" in first.hint_ids
    assert "application_scope" not in second.hint_ids
    assert first.fingerprint != second.fingerprint


def test_conditional_state_requires_exactly_one_observed_branch_hint():
    request = (
        "In AppX, click Play if available, otherwise click Install"
    )
    strategy = build_execution_strategy(request, V4_TOOLS)
    bundle = build_execution_guidance(
        strategy,
        provider_id="chatgpt_account",
        model_id="gpt-5.6-terra",
        available_capabilities=V4_TOOLS,
        vision_supported=True,
    )
    assert bundle.hint_ids[0] == "conditional_state"
    assert "exactly the supported branch" in bundle.rendered_text
    assert "grounded_completion" in bundle.hint_ids


def test_already_satisfied_state_omits_guidance_without_new_authority():
    strategy = build_execution_strategy("Open AppX.", V4_TOOLS)
    node = strategy.goal
    strategy.verify_postcondition(
        "current_grounded_proof",
        postcondition=node.observable_success_postcondition,
    )
    before = strategy.snapshot()
    bundle = build_execution_guidance(
        strategy,
        provider_id="chatgpt_account",
        model_id="gpt-5.6-terra",
        available_capabilities=V4_TOOLS,
        vision_supported=True,
    )
    assert bundle.useful is False
    assert strategy.snapshot() == before


def test_safe_click_type_batch_gets_no_focus_checkpoint_advice():
    _strategy, bundle = _bundle(
        "In AppX, click the search field and type ItemY."
    )
    assert "safe_batch" in bundle.hint_ids
    assert "focused" not in bundle.rendered_text.casefold()


def test_nonvision_model_never_receives_visual_capability_hint():
    _strategy, bundle = _bundle(
        "In AppX, search for ItemY.", vision=False,
    )
    assert "visual_capability" not in bundle.hint_ids
    assert "screenshot" not in bundle.rendered_text.casefold()
    assert "computer use v4" not in bundle.rendered_text.casefold()


def test_sensitive_branch_keeps_effect_integrity_advisory():
    _strategy, bundle = _bundle("In AppX, buy ItemY and submit payment.")
    assert bundle.hint_ids[0] == "sensitive_boundary"
    assert "consequential effect" in bundle.rendered_text
    assert "never duplicate it without reconciliation" in bundle.rendered_text


def test_simple_read_has_no_unnecessary_guidance_section():
    _strategy, bundle = _bundle("Read the local status.")
    assert bundle.useful is False
    assert bundle.rendered_text == ""


def test_guidance_switch_and_message_insertion_are_turn_scoped():
    strategy, enabled = _bundle(
        "In AppX, click the search field and type ItemY."
    )
    with execution_guidance_scope(False):
        disabled = build_execution_guidance(
            strategy,
            provider_id="chatgpt_account",
            model_id="gpt-5.6-terra",
            available_capabilities=V4_TOOLS,
            vision_supported=True,
        )
    assert enabled.useful is True
    assert disabled.useful is False
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "actual request"},
    ]
    injected = insert_execution_guidance_message(messages, enabled)
    assert injected[-1]["content"] == "actual request"
    assert injected[-2]["_execution_guidance"] is True
    removed = insert_execution_guidance_message(injected, disabled)
    assert all(not item.get("_execution_guidance") for item in removed)


def test_guidance_is_bounded_and_does_not_mutate_strategy():
    strategy, bundle = _bundle(
        "In AppX, click Play if available, otherwise click Install"
    )
    before = strategy.snapshot()
    again = build_execution_guidance(
        strategy,
        provider_id="openai",
        model_id="vision-model",
        available_capabilities=V4_TOOLS,
        vision_supported=True,
        permission_mode="full_access",
    )
    assert 1 <= len(bundle.hint_ids) <= 5
    assert bundle.approximate_tokens <= 180
    assert bundle.hint_ids == again.hint_ids
    assert bundle.fingerprint != again.fingerprint
    assert strategy.snapshot() == before
