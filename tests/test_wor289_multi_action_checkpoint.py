from __future__ import annotations

from osia.computer_use_v4_integration import (
    computer_use_v4_test_scope,
    computer_use_v4_turn_scope,
)
from osia.execution_strategy import (
    StrategyLayer,
    build_execution_strategy,
    tool_preflight,
)


REQUEST = (
    "Dans AppX, clique sur LIBRARY, clique dans la barre de recherche de la "
    "bibliothèque et tape Subnautica. Vérifie ensuite visuellement que "
    "Subnautica est présent dans le champ de recherche."
)
CONDITIONAL_REQUEST = (
    "clique sur library, apres clique sur la barre de recherche, "
    "écris the forest, et clique sur le jeu the forest dans la "
    "bibliothèque, et clique sur play si il y'a sinon clique sur install"
)
TOOLS = {
    "computer_screenshot",
    "computer_observation",
    "computer_click",
    "computer_type",
    "computer_actions",
}


def _frozen_strategy():
    strategy = build_execution_strategy(REQUEST, TOOLS)
    first = strategy.goal
    mechanism = strategy.mechanism_for_layer(
        StrategyLayer.DIRECT_CAPABILITY,
        node_id=first.node_id,
    )
    assert mechanism is not None
    decision = strategy.select(mechanism, {"target": "LIBRARY"})
    assert decision.allowed is True
    strategy.record(
        decision,
        "ambiguous",
        failure_reason="desktop_primitive_requires_exact_reconciliation",
    )
    return strategy, first, decision


def test_navigation_and_stable_field_input_have_two_semantic_checkpoints() -> None:
    strategy = build_execution_strategy(REQUEST, TOOLS)
    nodes = strategy.mission.action_nodes

    assert len(nodes) == 2
    assert [node.required_application for node in nodes] == [
        "appx", "appx",
    ]
    assert [node.required_surface for node in nodes] == [
        "library", "library",
    ]
    assert [node.requested_action for node in nodes] == [
        "activate", "type",
    ]
    assert all(node.requires_execution for node in nodes)
    assert "subnautica" not in nodes[0].observable_success_postcondition.lower()
    assert "focused" not in nodes[1].observable_success_postcondition.lower()
    assert "clique dans la barre de recherche" in nodes[1].source_clause.lower()
    assert "tape subnautica" in nodes[1].source_clause.lower()
    assert "subnautica" in nodes[1].observable_success_postcondition.lower()
    assert "champ de recherche" in nodes[1].observable_success_postcondition.lower()


def test_verified_library_checkpoint_advances_to_search_input_node() -> None:
    strategy, first, _decision = _frozen_strategy()

    assert strategy.reconcile(
        succeeded=True,
        evidence="fresh_library_selected_frame",
    ) is True
    assert first.status == "succeeded"
    assert strategy.frozen_reason == ""
    assert strategy.goal.node_id != first.node_id
    assert strategy.goal.requested_action == "type"
    assert strategy.goal.required_application == "appx"


def test_visible_library_failure_does_not_advance_or_replay() -> None:
    strategy, first, _decision = _frozen_strategy()

    assert strategy.reconcile(
        succeeded=False,
        evidence="fresh_store_still_selected_frame",
    ) is True
    assert first.status == "pending"
    assert strategy.goal.node_id == first.node_id
    assert strategy.succeeded is False


def test_inconclusive_library_result_keeps_effect_frozen() -> None:
    strategy, first, _decision = _frozen_strategy()

    next_mechanism = strategy.mechanism_for_layer(
        StrategyLayer.DIRECT_CAPABILITY,
        node_id=strategy.mission.action_nodes[1].node_id,
    )
    assert next_mechanism is not None
    blocked = strategy.select(next_mechanism, {"target": "search field"})

    assert strategy.frozen_reason == "desktop_primitive_requires_exact_reconciliation"
    assert strategy.goal.node_id == first.node_id
    assert blocked.allowed is False
    assert blocked.reason_code in {
        "earlier_action_node_pending",
        "ambiguous_effect_requires_reconciliation",
    }


def test_provider_visual_prose_cannot_complete_pending_input_node() -> None:
    strategy, _first, _decision = _frozen_strategy()
    assert strategy.reconcile(
        succeeded=True,
        evidence="fresh_library_selected_frame",
    ) is True
    assert strategy.goal.requested_action == "type"

    proven = strategy.mark_visual_answer_ready(
        evidence="provider_answer_without_typed_input_receipt",
        provider="chatgpt_account",
        model="gpt-5.6-terra",
    )

    assert proven == ()
    assert strategy.goal.status == "pending"
    assert strategy.succeeded is False


def test_stable_field_input_allows_model_selected_intermediate_click() -> None:
    strategy, _first, _decision = _frozen_strategy()
    assert strategy.reconcile(
        succeeded=True,
        evidence="fresh_library_selected_frame",
    ) is True

    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="test-conversation", turn_id="test-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        partial = tool_preflight(
            "computer_click",
            {"frame_id": "frame_current", "x": 120, "y": 220},
            strategy=strategy,
        )

    assert partial is not None
    assert partial.allowed is True
    assert partial.node_id == strategy.goal.node_id
    assert strategy.frozen_reason == ""


def test_stable_field_input_accepts_exact_click_type_batch() -> None:
    strategy, _first, _decision = _frozen_strategy()
    assert strategy.reconcile(
        succeeded=True,
        evidence="fresh_library_selected_frame",
    ) is True
    actions = [
        {
            "kind": "click",
            "frame_id": "frame_current",
            "x": 120,
            "y": 220,
            "observe_after": False,
        },
        {
            "kind": "type",
            "frame_id": "frame_current",
            "text": "Subnautica",
            "observe_after": True,
        },
    ]

    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="test-conversation", turn_id="test-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        complete = tool_preflight(
            "computer_actions",
            {"actions": actions},
            strategy=strategy,
        )

    assert complete is not None
    assert complete.allowed is True
    assert complete.node_id == strategy.goal.node_id


def test_strategy_does_not_derive_batch_barriers_from_prompt_wording() -> None:
    strategy, _first, _decision = _frozen_strategy()
    assert strategy.reconcile(
        succeeded=True,
        evidence="fresh_library_selected_frame",
    ) is True
    actions = [
        {
            "kind": "click",
            "frame_id": "frame_current",
            "x": 120,
            "y": 220,
            "observe_after": True,
        },
        {
            "kind": "type",
            "frame_id": "frame_current",
            "text": "Subnautica",
        },
    ]

    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="test-conversation", turn_id="test-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        incomplete = tool_preflight(
            "computer_actions",
            {"actions": actions},
            strategy=strategy,
        )

    assert incomplete is not None
    assert incomplete.allowed is True
    assert incomplete.node_id == strategy.goal.node_id


def test_conditional_workflow_has_three_semantic_state_checkpoints() -> None:
    strategy = build_execution_strategy(CONDITIONAL_REQUEST, TOOLS)
    nodes = strategy.mission.action_nodes

    assert len(nodes) == 3
    assert [node.requested_action for node in nodes] == [
        "activate", "open", "activate",
    ]
    assert [node.required_surface for node in nodes] == [
        "library", "library", "library",
    ]
    assert nodes[1].requested_content == "the forest"
    assert "the forest details are visibly open" in (
        nodes[1].observable_success_postcondition
    )
    assert "barre de recherche" in nodes[1].source_clause
    conditional = nodes[2]
    assert conditional.conditional_mode == "exactly_one_observed_branch"
    assert conditional.requires_observation_before_execution is True
    assert [
        branch["target"] for branch in conditional.conditional_branches
    ] == ["play", "install"]
    assert conditional.required_postconditions == (
        "the visibly available conditional branch (play or install) "
        "is observably activated",
    )


def test_conditional_search_batch_binds_to_current_input_node() -> None:
    strategy = build_execution_strategy(CONDITIONAL_REQUEST, TOOLS)
    first = strategy.goal
    mechanism = strategy.mechanism_for_layer(
        StrategyLayer.DIRECT_CAPABILITY, node_id=first.node_id,
    )
    assert mechanism is not None
    selected = strategy.select(mechanism, {"target": "LIBRARY"})
    assert selected.allowed is True
    strategy.record(
        selected, "ambiguous",
        failure_reason="desktop_primitive_requires_exact_reconciliation",
    )
    assert strategy.reconcile(
        succeeded=True, evidence="fresh_library_selected_frame",
    ) is True
    current = strategy.goal
    assert current.requested_action == "open"
    assert "écris the forest" in current.source_clause
    assert "clique sur le jeu the forest" in current.source_clause
    actions = [
        {
            "kind": "click", "frame_id": "frame_current",
            "x": 120, "y": 220,
        },
        {
            "kind": "type", "frame_id": "frame_current",
            "text": "the forest", "observe_after": True,
        },
    ]

    with computer_use_v4_turn_scope(
        "chatgpt_account", "gpt-5.6-terra",
        conversation_id="test-conversation", turn_id="test-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        decision = tool_preflight(
            "computer_actions", {"actions": actions}, strategy=strategy,
        )

    assert decision is not None and decision.allowed is True
    assert decision.node_id == current.node_id
