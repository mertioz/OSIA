from __future__ import annotations

import itertools
import unicodedata

import pytest

from osia.computer_use_v4_integration import (
    computer_use_v4_test_scope,
    computer_use_v4_turn_scope,
)
from osia.execution_strategy import (
    StrategyLayer,
    build_execution_strategy,
    derive_semantic_mission,
    tool_preflight,
)
from osia.goal_contract import (
    goal_contract_errors,
    goal_contract_from_semantic_mission,
)


ENTITIES = (
    "Game Alpha",
    "Portal 2",
    "Castle Crashers",
    "The Forest",
    "Subnautica",
    "Xylophone Adventure 99",
)

TEMPLATES = {
    "en_search": (
        "Inside AppX, reach Library, search for '{g}', open {g}'s page, "
        "then click Play if available, otherwise click Install"
    ),
    "en_find": (
        "Inside AppX, reach Library, find '{g}', open {g}'s page, then "
        "click Play if available, otherwise click Install"
    ),
    "en_look_for": (
        "Inside AppX, reach Library, look for '{g}', open {g}'s page, "
        "then click Play if available, otherwise click Install"
    ),
    "en_go_to": (
        "Inside AppX, reach Library, go to '{g}', open {g}'s page, then "
        "click Play if available, otherwise click Install"
    ),
    "en_open_page": (
        "Inside AppX, reach Library, open {g}'s page, then click Play if "
        "available, otherwise click Install"
    ),
    "en_launch_if_needed": (
        "Inside AppX, reach Library, launch '{g}', install it if needed"
    ),
    "fr_cherche": (
        "Dans AppX, va dans Library, cherche '{g}', ouvre la page de {g}, "
        "puis clique sur Play si disponible, sinon clique sur Install"
    ),
    "fr_recherche": (
        "Dans AppX, va dans Library, recherche '{g}', ouvre la page de {g}, "
        "puis clique sur Play si disponible, sinon clique sur Install"
    ),
    "fr_trouve": (
        "Dans AppX, va dans Library, trouve '{g}', ouvre la page de {g}, "
        "puis clique sur Play si disponible, sinon clique sur Install"
    ),
    "fr_ouvre_page": (
        "Dans AppX, va dans Library, ouvre la page de {g}, puis clique sur "
        "Play si disponible, sinon clique sur Install"
    ),
    "fr_va_sur": (
        "Dans AppX, va dans Library, va sur '{g}', ouvre sa page, puis "
        "clique sur Play si disponible, sinon clique sur Install"
    ),
    "fr_lance_if_needed": (
        "Dans AppX, va dans Library, lance '{g}', installe-le si nécessaire"
    ),
    "fr_condition_reversed": (
        "Dans AppX, va dans Library, trouve '{g}', ouvre sa page; s'il "
        "n'est pas installé installe-le, sinon lance-le"
    ),
    "accented": (
        "Dans AppX, ouvre la bibliothèque; cherche '{g}'; ouvre sa page; "
        "clique sur Play si disponible, sinon clique sur Install"
    ),
    "unaccented": (
        "Dans AppX, ouvre la bibliotheque; cherche '{g}'; ouvre sa page; "
        "clique sur Play si disponible, sinon clique sur Install"
    ),
    "quoted": (
        'Inside AppX: open Library, search for "{g}", open its page, click '
        "Play if available otherwise click Install"
    ),
    "punctuation": (
        "Inside AppX; open Library. Find '{g}'! Open its page; click Play "
        "if available, otherwise click Install."
    ),
    "singular": (
        "Inside AppX, open the game Library, locate '{g}', open the game "
        "page, click Play if available otherwise click Install"
    ),
    "plural": (
        "Inside AppX, open the games Library, locate '{g}', open the games "
        "page, click Play if available otherwise click Install"
    ),
    "explicit_field": (
        "Inside AppX, open Library, click the Library search field, type "
        "'{g}', click {g}, then click Play if available, otherwise click Install"
    ),
    "implicit_field": (
        "Inside AppX, open Library, search for '{g}', open its details, "
        "then click Play if available, otherwise click Install"
    ),
    "explicit_typing": (
        "Inside AppX, open Library, select the search box and type '{g}', "
        "open its details, then click Play if available, otherwise click Install"
    ),
    "reversed_en": (
        "Inside AppX, open Library, find '{g}', open its details; if it is "
        "not installed click Install, otherwise click Play"
    ),
    "extra_wording": (
        "Inside AppX, please first reach my Library, and when you are there "
        "naturally locate '{g}', then open the matching game details page, "
        "and finally click Play if it can be played; otherwise click Install "
        "if that is what the page offers"
    ),
}

V4_TOOLS = {
    "computer_screenshot",
    "computer_observation",
    "computer_click",
    "computer_type",
    "computer_actions",
}


def _normal(value: object) -> str:
    text = " ".join(str(value or "").casefold().split())
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(character)
    )


def _semantic_projection(request: str, entity: str) -> tuple:
    mission = derive_semantic_mission(request)
    contract = goal_contract_from_semantic_mission(mission)
    assert goal_contract_errors(contract) == ()
    nodes = mission.action_nodes
    assert len(nodes) == 3
    library, details, conditional = nodes
    assert library.requested_action in {"open", "navigate", "activate"}
    assert "library" in _normal(library.target_object)
    assert details.requested_action == "open"
    assert _normal(details.target_object) == _normal(entity)
    assert conditional.conditional_mode == "exactly_one_observed_branch"
    assert conditional.requires_observation_before_execution is True
    assert {
        _normal(item["target"]) for item in conditional.conditional_branches
    } == {"play", "install"}
    assert all(
        _normal(node.required_application) == "appx"
        and node.required_surface == "library"
        and node.requires_execution
        for node in nodes
    )
    return (
        "library_reached",
        "target_details_open",
        "exactly_one_observed_play_or_install_branch",
    )


@pytest.mark.parametrize(
    ("template_name", "entity"),
    itertools.product(TEMPLATES, ENTITIES),
)
def test_wording_and_entity_matrix_has_one_semantic_contract(
    template_name: str,
    entity: str,
) -> None:
    request = TEMPLATES[template_name].format(g=entity)
    assert _semantic_projection(request, entity) == (
        "library_reached",
        "target_details_open",
        "exactly_one_observed_play_or_install_branch",
    )


def test_explicit_search_constraints_remain_authoritative_without_micro_nodes() -> None:
    mission = derive_semantic_mission(
        TEMPLATES["explicit_field"].format(g="Game Alpha")
    )
    assert len(mission.action_nodes) == 3
    details = mission.action_nodes[1]
    assert "search field" in details.source_clause
    assert "type 'Game Alpha'" in details.source_clause
    assert details.target_object == "Game Alpha"


def test_implicit_search_allows_model_inferred_click_then_type() -> None:
    strategy = build_execution_strategy(
        TEMPLATES["implicit_field"].format(g="Game Alpha"), V4_TOOLS,
    )
    library = strategy.goal
    mechanism = strategy.mechanism_for_layer(
        StrategyLayer.DIRECT_CAPABILITY, node_id=library.node_id,
    )
    assert mechanism is not None
    selected = strategy.select(mechanism, {"target": "Library"})
    strategy.record(selected, "ambiguous", failure_reason="mock_checkpoint")
    assert strategy.reconcile(succeeded=True, evidence="mock_library_visible")
    assert strategy.goal.requested_action == "open"

    with computer_use_v4_turn_scope(
        "chatgpt_account",
        "gpt-5.6-terra",
        conversation_id="generalization-test",
        turn_id="generalization-turn",
    ), computer_use_v4_test_scope(vision_capable=True):
        click = tool_preflight(
            "computer_click",
            {"frame_id": "frame-current", "x": 120, "y": 80},
            strategy=strategy,
        )
        typed = tool_preflight(
            "computer_type",
            {"frame_id": "frame-current", "text": "Game Alpha"},
            strategy=strategy,
        )

    assert click is not None and click.allowed is True
    assert typed is not None and typed.allowed is True
    assert click.node_id == typed.node_id == strategy.goal.node_id
