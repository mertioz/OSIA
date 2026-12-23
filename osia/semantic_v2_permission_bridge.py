"""V2 lifecycle adapter binding one planned action to its exact frame and attempt.

WOR-301: this module no longer performs user permission, grants or permits.
It is the execution-integrity seam for the semantic V2 loop: it binds a
planned action to an exact frame/provider/model, creates the correlated common
tool attempt for each request, exposes the attempt scope used by the guarded V4 executor, and claims the
single owner dispatch boundary exactly once.  Name and method labels are kept
for the existing call sites (``semantic_v2_chat``, probes, tests); they carry
no authority semantics.
"""
from __future__ import annotations
from contextlib import contextmanager
import secrets

from osia.action_truth import action_identity
from osia.semantic_execution_loop_v2 import SemanticLoopError
from osia.tool_attempts import ToolAttemptStatus, tool_attempt_scope


class SemanticV2PermissionBridge:
    """Frame/attempt binding and dispatch claiming; no permission authority."""

    def __init__(self, binding, contract, store, *, cancelled, event=None):
        self.binding = dict(binding)
        self.contract = contract
        self.store = store
        self.cancelled = cancelled
        self.event = event or (lambda *_args, **_kwargs: None)
        self.pending = None
        self.ready_check = lambda *_: True

    def prepare(self, action, decision, effect_id, target, frame):
        from osia.semantic_completion_v2 import completion_property
        if self.cancelled() or self.pending:
            raise SemanticLoopError("dispatch_owner_cancelled_or_busy")
        b = self.binding
        goal = next(g for g in self.contract.goals if g.goal_id == decision.goal_id)
        if (frame.turn_id, frame.provider, frame.model) != (b["turn_id"], b["provider_id"], b["model_id"]):
            raise SemanticLoopError("dispatch_execution_binding_mismatch")
        tool = "computer_" + action.kind
        arguments = {"frame_id": frame.frame_id, "intent": self.contract.root_objective}
        if action.kind in {"click", "double_click"}:
            arguments.update(x=action.x, y=action.y)
        elif action.kind == "type":
            arguments["text"] = action.text
        elif action.kind == "keypress":
            arguments["key"] = action.key
        else:
            arguments.update(direction=action.direction, amount=action.amount)
        action_id = action_identity(run_id=b.get("run_id") or b["turn_id"], turn_id=b["turn_id"], semantic_effect_id=effect_id)
        attempt = self.store.create_attempt(
            conversation_id=b["conversation_id"], request_id=b["request_id"], turn_id=b["turn_id"],
            tool_call_id="v2call_" + secrets.token_hex(12), tool_name=tool,
            provider_id=b["provider_id"], model_id=b["model_id"], turn_context={"execution_runtime": "semantic_execution_loop_v2"},
            argument_fingerprint=self.store.fingerprint_arguments(arguments),
            side_effect=(goal.side_effect_class if decision.completion_effect else
                         "external_mutation" if decision.branch_id else "reversible_local"),
            idempotence="non_idempotent", retry_policy="never_after_dispatch",
            action_binding={"action_id": action_id, "semantic_effect_id": effect_id, "semantic_node_id": decision.goal_id,
                            "goal_contract_ref": self.contract.fingerprint, "operation": tool,
                            "attempted_effect": ("branch:" + decision.branch_id if decision.branch_id else
                                "goal_effect:" + completion_property(goal) if decision.completion_effect else effect_id),
                            "target": target, "conflict_scope": target["conflict_scope"]},
        )
        ref = attempt["tool_attempt_id"]
        self.pending = {"ref": ref, "action": action, "frame": frame, "tool": tool,
                        "arguments": arguments, "allowed": False, "claimed": False}
        self.store.mark_accepted(ref)
        self.event("method_prepared", ref)
        if self.cancelled():
            raise SemanticLoopError("dispatch_owner_cancelled")
        self.pending["allowed"] = True
        # Event label retained for existing lifecycle consumers/probes.
        self.event("permission_allowed", ref)

    def permission(self, action, frame):
        p = self.pending
        allowed = bool(p and p["allowed"] and not self.cancelled() and p["action"] == action
                       and p["frame"] is frame and self.ready_check(action, frame))
        return allowed, "dispatch_bound" if allowed else "dispatch_unavailable"

    @contextmanager
    def execution_scope(self):
        if not self.pending:
            raise SemanticLoopError("chat_attempt_scope_missing")
        with tool_attempt_scope(self.pending["ref"], store=self.store):
            yield

    def claim(self, action, frame):
        p = self.pending
        if not self.permission(action, frame)[0] or p["claimed"]:
            return None, "dispatch_unavailable"
        if self.cancelled():
            return None, "dispatch_cancelled"
        ref = p["ref"]
        self.store.arm_owner_dispatch_boundary(ref)
        self.store.mark_running(ref)
        started, claimed = self.store.claim_owner_dispatch(ref)
        if not claimed:
            return None, "chat_dispatch_claim_rejected"
        p["claimed"] = True
        self.event("dispatch_claimed", ref)
        return started, "chat_v2_dispatch_claimed"

    def finish(self, _result):
        p, self.pending = self.pending, None
        if p and not p["claimed"]:
            self.store.record_terminal_result(p["ref"], status=ToolAttemptStatus.FAILED_BEFORE_EFFECT,
                                             terminal_outcome="failed_before_effect", dispatch_state="not_dispatched",
                                             reason_code="v2_binding_or_preflight_rejected")
        if p:
            self.event("method_finished", p["ref"])
