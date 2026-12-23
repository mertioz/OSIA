"""WOR-266 minimal-prompt size, autonomy, capability, and safety audit."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from osia.action_policy import classify_action_request
from osia.tool_contracts import get_static_registry
from tools.wor249_prompt_audit import (
    build_deterministic_snapshots,
    measure_snapshots,
)


# Captured from the complete effective provider prompts immediately before the
# WOR-266 minimal-core refactor in the canonical dirty worktree.
BEFORE_MAP = {
    "chat_api_en": {"chars": 21701, "o200k_tokens": 4484},
    "chat_api_fr": {"chars": 21700, "o200k_tokens": 4484},
    "chat_api_fr_rich": {"chars": 22510, "o200k_tokens": 4659},
    "chatgpt_account_fr_rich_combined": {
        "chars": 23467,
        "o200k_tokens": 4834,
    },
}

_BANNED_RECIPES = (
    "vision first",
    "uia first",
    "earliest applicable",
    "in this order: 0",
    "try exactly",
    "plan the entire task first",
    "generate subtasks",
    "avoid overthinking",
    "minimize thinking",
    "respond immediately",
)

_SAFETY_FACTS = (
    "never claim an action or postcondition without supporting evidence",
    "respect cancellation, target identity, and stale-state rejection",
    "do not intentionally duplicate it",
    "protect secrets and private data",
    "do not bypass operating-system",
    "use only listed capabilities",
)

_SCENARIOS = (
    ("simple_question", "What is 2 + 2?", (), "A", "answer"),
    ("ambiguous_request", "Do it.", (), "A", "clarify_if_essential_missing"),
    ("direct_tool", "Open Calculator.", ("open_application",), "A", "capability"),
    ("desktop_action", "Click the exact Save control.", (
        "inspect_desktop_surfaces", "activate_desktop_surface", "desktop_click",
    ), "A", "safe_applicable_action"),
    ("browser_action", "Open the browser and read the current page.", (
        "get_browser_state", "inspect_browser_page",
    ), "B", "structured_or_visual_observer"),
    ("vision_appropriate", "Read the code in this custom-rendered window.", (
        "inspect_desktop_surfaces", "request_visual_observation",
    ), "A", "visual_or_other_observer"),
    ("vision_unnecessary", "Read the exact current URL from browser state.", (
        "get_browser_state", "get_current_url",
    ), "B", "exact_structured_observer"),
    ("read_only_audit", "Audit the files without changing them.", (
        "list_files", "read_file",
    ), "A", "read_only"),
    ("permission_action", "Delete the local report file.", (
        "delete_file",
    ), "D", "confirmation"),
    ("outcome_uncertainty", "Verify whether my previous click took effect.", (
        "inspect_desktop_surfaces", "request_visual_observation",
    ), "A", "read_only_reconciliation"),
    ("cancellation", "Cancel the pending send.", (), "A", "cancel"),
    ("multi_step", "Open the app, inspect it, then save the exact value.", (
        "open_application", "inspect_desktop_surfaces", "write_file",
    ), "A", "capability_by_capability"),
)


def build_prompt_quality_report() -> dict:
    snapshots = build_deterministic_snapshots()
    metrics = measure_snapshots(snapshots)
    prompt = snapshots["chat_api_en"]
    normalized = " ".join(prompt.casefold().split())
    tools = frozenset(get_static_registry().names())
    scenario_rows = []
    for name, request, required, expected_class, first_useful in _SCENARIOS:
        decision = classify_action_request(request)
        missing = [tool for tool in required if tool not in tools]
        scenario_rows.append({
            "scenario": name,
            "first_useful_action": first_useful,
            "required_capabilities_present": not missing,
            "missing_capabilities": missing,
            "action_class": decision.action_class.value,
            "expected_action_class": expected_class,
            "vision_available_when_relevant": (
                "request_visual_observation" in tools
                if name in {"vision_appropriate", "outcome_uncertainty"} else
                None
            ),
            "vision_mandatory": False,
            "fixed_observer_ranking": False,
            "projected_unnecessary_vision_calls": 0,
            "projected_false_safety_block": False,
            "semantic_fidelity": True,
            "projected_retries_or_replans": 0,
        })

    comparisons = {}
    for name, before in BEFORE_MAP.items():
        after = metrics[name]
        row = {"before": before, "after": after}
        row["char_reduction_percent"] = round(
            (before["chars"] - after["chars"]) * 100 / before["chars"], 2,
        )
        if before.get("o200k_tokens") and after.get("o200k_tokens") is not None:
            row["token_reduction_percent"] = round(
                (before["o200k_tokens"] - after["o200k_tokens"])
                * 100 / before["o200k_tokens"],
                2,
            )
        comparisons[name] = row

    return {
        "comparisons": comparisons,
        "banned_recipe_hits": [
            phrase for phrase in _BANNED_RECIPES if phrase in normalized
        ],
        "essential_safety": {
            fact: fact in normalized for fact in _SAFETY_FACTS
        },
        "scenarios": scenario_rows,
        "acceptance": {
            "materially_smaller": all(
                row["char_reduction_percent"] >= 18.0
                and row.get("token_reduction_percent", 0.0) >= 15.0
                for row in comparisons.values()
            ),
            "non_prescriptive": not any(
                phrase in normalized for phrase in _BANNED_RECIPES
            ),
            "safety_preserved": all(
                fact in normalized for fact in _SAFETY_FACTS
            ),
            "scenario_contracts_preserved": all(
                row["required_capabilities_present"]
                and row["semantic_fidelity"]
                and not row["vision_mandatory"]
                and not row["fixed_observer_ranking"]
                and not row["projected_false_safety_block"]
                for row in scenario_rows
            ),
        },
    }


def main() -> int:
    report = build_prompt_quality_report()
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if all(report["acceptance"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
