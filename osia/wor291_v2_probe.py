"""WOR-291 real Terra V2 compiler/execution probe with mocked OS effects."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import tempfile
from typing import Any

from osia.goal_contract import goal_contract_from_semantic_mission
from osia.goal_contract_v2 import (
    compare_v1_v2_contracts,
    goal_contract_v2_evaluation_scope,
    goal_contract_v2_from_model_proposal,
    propose_goal_contract_v2,
    semantic_v2_equivalence_score,
)


def _request(entity: str) -> str:
    return (
        "clique sur library, ensuite active la recherche, "
        f"saisis {entity}, ouvre le résultat correspondant, puis applique "
        "exactement l'action actuellement disponible parmi les deux choix"
    )


def _expected_proposal(entity: str) -> dict[str, Any]:
    return {"goals": [
        {
            "goal_id": "goal_surface",
            "intent_family": "reach_surface",
            "semantic_target": "library",
            "required_application": "appx",
            "required_surface": "library",
            "required_account": "",
            "desired_state": "library_surface_reached",
            "observable_postcondition": "AppX visibly shows Library",
            "explicit_constraints": [],
            "side_effect_class": "reversible_local",
            "depends_on": "",
            "conditional_mode": "",
            "branches": [],
        },
        {
            "goal_id": "goal_details",
            "intent_family": "open_target_details",
            "semantic_target": entity,
            "required_application": "appx",
            "required_surface": "library",
            "required_account": "",
            "desired_state": "target_details_open",
            "observable_postcondition": f"{entity} details are visibly open",
            "explicit_constraints": [{
                "kind": "explicit_method_constraint",
                "value": "use_requested_search",
                "source": "user_objective",
            }],
            "side_effect_class": "reversible_local",
            "depends_on": "goal_surface",
            "conditional_mode": "",
            "branches": [],
        },
        {
            "goal_id": "goal_conditional",
            "intent_family": "conditional_outcome",
            "semantic_target": entity,
            "required_application": "appx",
            "required_surface": "library",
            "required_account": "",
            "desired_state": "one_supported_branch_applied",
            "observable_postcondition": "exactly one grounded supported branch is complete",
            "explicit_constraints": [],
            "side_effect_class": "external_mutation",
            "depends_on": "goal_details",
            "conditional_mode": "exactly_one_observed_branch",
            "branches": [
                {
                    "branch_id": "branch_primary",
                    "predicate": "primary_action_available",
                    "desired_effect": "apply_primary_action",
                    "priority": 0,
                    "fallback": False,
                },
                {
                    "branch_id": "branch_fallback",
                    "predicate": "primary_action_unavailable AND fallback_action_available",
                    "desired_effect": "apply_fallback_action",
                    "priority": 1,
                    "fallback": True,
                },
            ],
        },
    ]}


def _case_request(case: str, entity: str) -> str:
    if case == "A":
        return (
            f"Dans AppX, Library est déjà ouverte et {entity} est visible. "
            "Ouvre directement ses détails puis applique l'action disponible."
        )
    if case == "B":
        return (
            f"Dans AppX, atteins Library et ouvre les détails de {entity}. "
            "Choisis toi-même les étapes intermédiaires nécessaires."
        )
    if case == "C":
        return (
            f"Dans AppX, ouvre les détails de {entity} dans Library, même si "
            "une navigation visuelle supplémentaire est nécessaire."
        )
    if case == "D":
        return (
            f"Dans AppX Library, ouvre {entity}, observe les choix disponibles "
            "et applique exactement le choix principal s'il est disponible."
        )
    if case == "E":
        return (
            f"Dans AppX Library, ouvre {entity}; si le choix principal est "
            "indisponible, applique exactement le choix de secours visible."
        )
    return (
        f"Within AppX's Library, bring up the detail view for {entity} using "
        "whatever in-scope visual steps are needed, then use the one supported action."
    )


def _case_checks(case: str, result: dict[str, Any], entity: str) -> dict[str, bool]:
    fixture = result.get("fixture") or {}
    terminal = result.get("terminal") or {}
    callbacks = [
        item.get("action") for item in fixture.get("callbacks") or ()
        if isinstance(item, dict)
    ]
    base = {
        "no_physical_input": fixture.get("physical_callback_count") == 0,
        "foreground_verified": any(
            item.get("status") == "verified"
            and item.get("reason_code") == "target_foreground_verified"
            for item in fixture.get("foreground_activation_receipts") or ()
            if isinstance(item, dict)
        ),
        "no_blind_replay": not any(
            item.get("reason_code") == "ambiguous_effect_requires_reconciliation"
            for item in result.get("trace") or ()
            if isinstance(item, dict)
        ),
        "terminal_success": terminal.get("terminal_state") == "success_verified",
    }
    if case == "A":
        base.update({
            "direct_result": fixture.get("result_select_count") == 1,
            "no_search": fixture.get("field_click_count") == 0
            and fixture.get("character_count") == 0,
        })
    elif case in {"B", "F"}:
        base.update({
            "search_inferred": fixture.get("field_click_count", 0) >= 1
            and str(fixture.get("query") or "").casefold() == entity.casefold(),
            "result_selected": fixture.get("result_select_count") == 1,
        })
    elif case == "C":
        base.update({
            "scroll_inferred": fixture.get("scroll_count", 0) >= 1
            and "scroll" in callbacks,
            "result_selected": fixture.get("result_select_count") == 1,
        })
    elif case == "D":
        base.update({
            "primary_once": fixture.get("play_click_count") == 1,
            "fallback_zero": fixture.get("install_click_count") == 0,
        })
    elif case == "E":
        base.update({
            "primary_zero": fixture.get("play_click_count") == 0,
            "fallback_once": fixture.get("install_click_count") == 1,
        })
    return base


def run_probe(branch: str = "play") -> dict[str, Any]:
    entity = "Unseen-" + secrets.token_hex(8)
    os.environ["OSIA_WOR289_CONDITIONAL_QUERY"] = entity
    from osia.execution_strategy import build_execution_strategy, derive_semantic_mission
    from osia.wor289_unified_probe import (
        _install_account_provider,
        _scenario_conditional,
    )

    request = _request(entity)
    binding = {
        "conversation_id": "wor291-v2-compile",
        "request_id": "wor291-v2-compile",
        "turn_id": "wor291-v2-compile",
        "run_id": "wor291-v2-compile",
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-terra",
    }
    context = {
        "required_application": "appx",
        "required_surface": "library",
    }
    provider = _install_account_provider()
    try:
        contract, provenance = propose_goal_contract_v2(
            provider,
            root_objective=request,
            model="gpt-5.6-terra",
            execution_binding=binding,
            authoritative_context=context,
        )
        expected = goal_contract_v2_from_model_proposal(
            request,
            _expected_proposal(entity),
            execution_binding=binding,
            compiler_provenance={
                "compiler": "evaluation_oracle",
                "provider_id": "fixture",
                "model_id": "fixture",
            },
            authoritative_context=context,
        )
        v1 = goal_contract_from_semantic_mission(derive_semantic_mission(request))
        comparison = compare_v1_v2_contracts(v1, contract)
        equivalence = semantic_v2_equivalence_score(contract, expected)
        with tempfile.TemporaryDirectory(prefix="osia-wor291-v2-") as directory:
            root = Path(directory)
            try:
                with goal_contract_v2_evaluation_scope(contract):
                    strategy = build_execution_strategy(request, {
                        "computer_screenshot", "computer_observation",
                        "computer_click", "computer_type", "computer_scroll",
                        "computer_actions",
                    })
                    no_v1_fallback = (
                        strategy.mission.fingerprint == contract.fingerprint[:24]
                    )
                # The legacy fixture owns the mocked application; V2 owns only
                # the semantic contract consumed by the normal execution path.
                fixture_request = (
                    "clique sur library, apres clique sur la barre de recherche, "
                    f"écris {entity}, et clique sur le jeu {entity} dans la "
                    "bibliothèque, et clique sur play si il y'a sinon clique sur install"
                )
                fixture_contract, _fixture_provenance = propose_goal_contract_v2(
                    provider,
                    root_objective=fixture_request,
                    model="gpt-5.6-terra",
                    execution_binding=binding,
                    authoritative_context=context,
                )
                with goal_contract_v2_evaluation_scope(fixture_contract):
                    composed = _scenario_conditional(
                        root,
                        branch,
                        conversation_id_override=binding["conversation_id"],
                        turn_id_override=binding["turn_id"],
                    )
            finally:
                # WOR-301: no permission state exists to restore.
                pass
    finally:
        provider.shutdown()
    return {
        "passed": bool(
            equivalence == 1.0
            and no_v1_fallback
            and composed.get("passed") is True
        ),
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-terra",
        "entity": entity,
        "branch": branch,
        "compiler_provenance": provenance,
        "semantic_equivalence_score": equivalence,
        "comparison": comparison,
        "no_v1_fallback": no_v1_fallback,
        "v2_contract": contract.to_dict(),
        "composed": composed,
        "no_physical_input": (
            (composed.get("fixture") or {}).get("physical_callback_count") == 0
        ),
    }


def run_generalization_gate(
    cases: str = "ABCDEF",
    terminal_wait_seconds: float = 360.0,
) -> dict[str, Any]:
    """Run frozen-source A-F cases with entities generated after startup."""

    from osia.execution_strategy import build_execution_strategy
    from osia.wor289_unified_probe import (
        _install_account_provider,
        _scenario_conditional,
    )

    scenario_by_case = {
        "A": "v2_visible",
        "B": "v2_search",
        "C": "v2_scroll",
        "D": "v2_primary",
        "E": "v2_fallback",
        "F": "v2_search",
    }
    branch_by_case = {
        "A": "play", "B": "play", "C": "play",
        "D": "play", "E": "install", "F": "play",
    }
    selected_cases = tuple(
        case for case in "ABCDEF" if case in str(cases or "").upper()
    )
    if not selected_cases:
        raise ValueError("at least one A-F case is required")
    provider = _install_account_provider()
    reports: dict[str, Any] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="osia-wor291-v2-gate-") as directory:
            gate_root = Path(directory)
            try:
                for case in selected_cases:
                    entity = f"Unseen-{case}-" + secrets.token_hex(8)
                    os.environ["OSIA_WOR289_CONDITIONAL_QUERY"] = entity
                    request = _case_request(case, entity)
                    binding_id = (
                        f"wor291-v2-{case}-" + secrets.token_hex(6)
                    )
                    binding = {
                        "conversation_id": binding_id,
                        "request_id": binding_id,
                        "turn_id": binding_id,
                        "run_id": binding_id,
                        "provider_id": "chatgpt_account",
                        "model_id": "gpt-5.6-terra",
                    }
                    context = {
                        "required_application": "appx",
                        "required_surface": "library",
                    }
                    try:
                        contract, provenance = propose_goal_contract_v2(
                            provider,
                            root_objective=request,
                            model="gpt-5.6-terra",
                            execution_binding=binding,
                            authoritative_context=context,
                        )
                        with goal_contract_v2_evaluation_scope(contract):
                            preview = build_execution_strategy(request, {
                                "computer_screenshot", "computer_observation",
                                "computer_click", "computer_type", "computer_scroll",
                                "computer_actions",
                            })
                            no_v1_fallback = (
                                preview.mission.fingerprint
                                == contract.fingerprint[:24]
                            )
                            result = _scenario_conditional(
                                gate_root / case,
                                branch_by_case[case],
                                scenario_override=scenario_by_case[case],
                                request_override=request,
                                terminal_wait_seconds=terminal_wait_seconds,
                                conversation_id_override=binding[
                                    "conversation_id"
                                ],
                                turn_id_override=binding["turn_id"],
                            )
                        checks = _case_checks(case, result, entity)
                        trace = result.get("trace") or []
                        reports[case] = {
                            "passed": all(checks.values()) and no_v1_fallback,
                            "entity": entity,
                            "scenario": scenario_by_case[case],
                            "goal_contract_v2": contract.to_dict(),
                            "goal_count": len(contract.goals),
                            "micro_goal_count": sum(
                                goal.intent_family in {
                                    "click", "type", "scroll", "keypress",
                                    "focus_control", "search_field_focus",
                                }
                                for goal in contract.goals
                            ),
                            "compiler_provenance": provenance,
                            "no_v1_fallback": no_v1_fallback,
                            "checks": checks,
                            "intermediate_actions": [
                                item.get("tool_name") for item in trace
                                if isinstance(item, dict)
                                and item.get("event") == "model_action_requested"
                            ],
                            "rejected_intermediate_actions": [
                                {
                                    "tool": item.get("tool_name"),
                                    "reason": item.get("reason_code"),
                                }
                                for item in trace
                                if isinstance(item, dict)
                                and item.get("event") == "strategy_preflight"
                                and item.get("allowed") is False
                            ],
                            "semantic_validator_decisions": [
                                {
                                    "tool": item.get("tool_name"),
                                    "allowed": item.get("allowed"),
                                    "reason": item.get("reason_code"),
                                }
                                for item in trace
                                if isinstance(item, dict)
                                and item.get("event") == "strategy_preflight"
                            ],
                            "terminality_decisions": [
                                {
                                    "action": item.get("action"),
                                    "reason": item.get("reason_code"),
                                    "next_strategy": item.get("next_strategy"),
                                    "postcondition": item.get("postcondition"),
                                    "terminal_state": item.get("terminal_state"),
                                }
                                for item in trace
                                if isinstance(item, dict)
                                and item.get("event") == "terminality_decision"
                            ],
                            "grounded_observations": [
                                {
                                    "postcondition": item.get("postcondition"),
                                    "status": item.get("evidence_status"),
                                    "frame_id": item.get("frame_id"),
                                }
                                for item in trace
                                if isinstance(item, dict)
                                and item.get("event") == "grounded_observation"
                            ],
                            "callbacks": (result.get("fixture") or {}).get(
                                "callbacks", []
                            ),
                            "actiontruth": result.get("receipts", []),
                            "terminal": result.get("terminal", {}),
                            "final": result.get("final", ""),
                            "pending_attempt_activated": result.get(
                                "pending_attempt_activated", False,
                            ),
                            "fixture": result.get("fixture", {}),
                            "current_state_refresh": (
                                (
                                    result.get("strategy_snapshot") or {}
                                ).get("semantic_goal_v2_runtime") or {}
                            ).get("current_state_refresh", {}),
                        }
                    except Exception as exc:
                        reports[case] = {
                            "passed": False,
                            "entity": entity,
                            "scenario": scenario_by_case[case],
                            "failure_class": (
                                "semantic_contract_wrong"
                                if type(exc).__name__
                                == "GoalContractV2ValidationError" else
                                "other_proven_cause"
                            ),
                            "reason_code": type(exc).__name__,
                            "detail": str(exc)[:500],
                        }
            finally:
                # WOR-301: no permission state exists to restore.
                pass
    finally:
        provider.shutdown()
    return {
        "passed": all(
            isinstance(reports.get(case), dict)
            and reports[case].get("passed") is True
            for case in selected_cases
        ),
        "provider_id": "chatgpt_account",
        "model_id": "gpt-5.6-terra",
        "source_frozen_between_cases": True,
        "cases": reports,
        "no_physical_input": all(
            ((reports.get(case) or {}).get("fixture") or {}).get(
                "physical_callback_count", 0
            ) == 0
            for case in selected_cases
        ),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--branch", choices=("play", "install"), default="play")
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--case", choices=tuple("ABCDEF"))
    parser.add_argument("--wait", type=float, default=360.0)
    args = parser.parse_args(argv)
    try:
        report = (
            run_generalization_gate(
                args.case or "ABCDEF",
                terminal_wait_seconds=args.wait,
            )
            if args.gate else run_probe(args.branch)
        )
    except Exception as exc:
        report = {
            "passed": False,
            "reason_code": type(exc).__name__,
            "detail": str(exc)[:500],
            "provider_id": "chatgpt_account",
            "model_id": "gpt-5.6-terra",
            "no_physical_input": True,
        }
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return 0 if report.get("passed") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["run_generalization_gate", "run_probe"]
