"""Stateless Responses replay through the actual SDK, without an external API."""
import json
from copy import deepcopy
from types import SimpleNamespace

import httpx
import pytest
from openai import OpenAI

from osia import agent, config, conversation_context, conversations, responses_api, tool_attempts
from osia.claude_messages import tool_feedback
from osia.gui.chat_status_view import status_lines
from osia.chat_status import build_chat_status
from osia.response_usage import add_usage, request_usage, usage_receipt
from osia.turn_terminality import TurnTerminalityController


MODEL = "gpt-6.3-astra"
DEADLINE = {"type": "reasoning_deadline", "id": "rd_1", "reason": "activated",
            "deadline": "2026-12-16T14:00:00Z"}
REMINDER = {"type": "current_time_reminder", "id": "ctr_1", "current_time": "2026-12-15T14:00:00Z"}


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setattr(conversations, "CONVERSATIONS_DIR", tmp_path / "chats")
    monkeypatch.setattr("osia.turn_terminality.CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(tool_attempts, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(tool_attempts, "_DEFAULT_STORE", None)
    monkeypatch.setattr(tool_attempts, "_DEFAULT_COORDINATOR", None)
    monkeypatch.setattr(config, "get_setting", lambda name, default=None: default)
    monkeypatch.setattr("osia.memory_runtime.build_memory_context", lambda *a, **k: "")
    monkeypatch.setattr("osia.personality.load_personality", lambda: "")
    monkeypatch.setattr("osia.personality.load_enabled_skills_text", lambda *a: "")
    conv = conversations.create_conversation()
    binding = dict(conversation_id=conv["id"], request_id="request001", turn_id="turn001",
                   run_id="run001", provider_id="openai", model_id=MODEL, effective_reasoning="persistent")
    objective = "Read the fixture. PRESERVE_USER_OBJECTIVE_123."
    conversations.commit_message(conv["id"], "user", objective, metadata={
        **{"_" + key: value for key, value in binding.items()},
        "_assistant_message_id": "answer001", "_terminality_objective": objective,
    })
    return binding, objective


def _client(binding, handler, monkeypatch):
    def factory(**kwargs):
        return OpenAI(**kwargs, max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler)))

    monkeypatch.setattr(agent, "OpenAI", factory)
    runtime = agent.OSIAAgent(lang="en")
    monkeypatch.setattr(runtime, "_provider_key_chain", lambda _: ["fixture-key"])
    runtime.set_model(MODEL, provider="openai")
    runtime.configure_execution_trace(**binding)
    return runtime


def _usage(inputs=10000, cached=7000, written=2800, outputs=120):
    return {"input_tokens": inputs, "input_tokens_details": {
        "cached_tokens": cached, "cache_write_tokens": written,
    }, "output_tokens": outputs, "output_tokens_details": {"reasoning_tokens": 40},
        "total_tokens": inputs + outputs}


def _answer(output, n, streaming):
    payload = {"id": f"resp_{n}", "object": "response", "model": MODEL, "status": "completed",
               "output": output, "usage": _usage()}
    if not streaming:
        return httpx.Response(200, json=payload)
    events = [{"type": "response.output_text.delta", "delta": part["text"]}
              for item in output if item["type"] == "message" for part in item["content"]]
    events.append({"type": "response.completed", "response": payload})
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content="".join(
        "event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n" for event in events
    ))


def _text(value, phase="final_answer"):
    return {"type": "message", "id": "msg_" + phase, "status": "completed", "role": "assistant",
            "phase": phase, "content": [{"type": "output_text", "text": value, "annotations": []}]}


def _call(n, path):
    return {"type": "function_call", "name": "read_file", "id": f"fc_{n}", "call_id": f"call_{n}",
            "arguments": json.dumps({"path": str(path)})}


@pytest.mark.parametrize("streaming", [False, True])
def test_persistent_replay_retains_complete_prefix_and_counts_each_response_once(
    chat, tmp_path, monkeypatch, capsys, streaming,
):
    binding, objective = chat
    path = tmp_path / "fixture.txt"
    path.write_text("FIRST_PRIVATE_VALUE" + " data" * 430)
    timing = [DEADLINE, REMINDER, {"type": "clock_call", "id": "cc_1", "call_id": "time_1"},
              {"type": "clock_call_output", "id": "cco_1", "call_id": "time_1",
               "output": "2026-12-15T14:00:00Z"}]
    outputs = [
        [*timing, {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "PRIVATE_CIPHER"},
         _text("I will read the file.", "commentary"), _call(1, path)],
        [_call(2, path)], [_call(3, path)], [_text("I checked all three reads.")],
    ]
    bodies = []

    def handler(request):
        n = len(bodies)
        if n >= len(outputs):
            pytest.fail("A valid native exchange must not restart the objective")
        bodies.append(json.loads(request.content))
        if n == 2:
            path.write_text("DIFFERENT_PRIVATE_VALUE" + " data" * 430)
        return _answer(outputs[n], n, streaming)

    runtime = _client(binding, handler, monkeypatch)
    if not streaming:
        # Exercise the actual blocking path with the same accepted trace binding.
        monkeypatch.setattr(runtime, "execution_trace_binding", lambda *args: binding)
        runtime._execution_trace_ledger = None
    try:
        result = runtime.run_terminal_turn(objective, turn_id=binding["turn_id"],
                                           current_conversation_id=binding["conversation_id"], history=[])
    finally:
        runtime.client.close()
    assert result == "I checked all three reads."
    assert len(bodies) == 4 and all(body["stream"] is streaming for body in bodies)
    for i, body in enumerate(bodies):
        assert body["model"] == MODEL and body["store"] is False
        assert body["tools"] == bodies[0]["tools"]
        assert body["context_management"] == [{"type": "compaction", "compact_threshold": 200000}]
        assert body["reasoning"]["experimental"]["persistent"] == {"deadline": "24h"}
        items = body["input"]
        assert items[0]["role"] == "developer"
        assert items[0]["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit"}
        assert "input_schema=" not in items[0]["content"][0]["text"]
        assert str(items).count("PRESERVE_USER_OBJECTIVE_123") == 1
        if i:
            expected = bodies[i - 1]["input"] + outputs[i - 1]
            assert items[:-1] == expected
            assert items[-1]["type"] == "function_call_output"
            assert items[-1]["call_id"] == f"call_{i}"
            assert str(items).count("FIRST_PRIVATE_VALUE") == 1
    assert "identical" in bodies[2]["input"][-1]["output"]
    assert "DIFFERENT_PRIVATE_VALUE" in bodies[3]["input"][-1]["output"]
    assert all(value not in str(runtime.exported_history()) for value in ("PRIVATE", "function_call", "reasoning_deadline"))
    conv = conversations.get_conversation(binding["conversation_id"])
    summary = build_chat_status(conv["id"], "openai", MODEL, conversation=conv)
    assert summary["usage"]["observed"]["reported_requests"] == 4
    assert summary["usage"]["total_tokens"] == 40480
    assert summary["usage"]["observed"]["cache_write_tokens"] == 11200
    assert summary["usage"]["observed"]["uncached_tokens"] == 800
    assert summary["usage"]["cost_usd"] == pytest.approx(4 * (200 * 8 + 7000 * .4 + 2800 * 10 + 120 * 40) / 1e6)
    assert summary["context"]["used"] == 10000 and not summary["context"]["estimated"]
    assert "écritures du cache" in "\n".join(status_lines(summary, "fr"))
    assert "PRIVATE" not in str(summary)
    log = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[OSIA API usage]")]
    assert len(log) == 4 and "PRIVATE" not in str(log)


def test_rejected_stateless_replay_does_not_issue_a_new_paid_initial_request(chat, tmp_path, monkeypatch):
    binding, objective = chat
    requests = []
    path = tmp_path / "fixture.txt"
    path.write_text("observed")

    def handler(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return _answer([DEADLINE, REMINDER, _call(1, path)], 1, True)
        if len(requests) > 2:
            pytest.fail("Rejected protocol input was reissued as a fresh objective")
        return httpx.Response(400, json={"error": {
            "type": "invalid_request_error", "code": "invalid_value",
            "param": "input[2].id", "message": "PRIVATE_REQUEST_DETAIL",
        }})

    runtime = _client(binding, handler, monkeypatch)
    try:
        result = runtime.run_terminal_turn(objective, turn_id=binding["turn_id"],
                                           current_conversation_id=binding["conversation_id"], history=[])
    finally:
        runtime.client.close()
    assert len(requests) == 2
    assert "PRIVATE_REQUEST_DETAIL" not in result
    assert runtime.terminality_result(binding["turn_id"])["terminal_state"] == "blocked_verified"


def test_optional_cache_controls_can_be_explicitly_rejected_without_changing_the_request():
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if len(bodies) > 4:
            pytest.fail("A removed optional parameter must not be sent again")
        if len(bodies) < 3:
            param = "context_management" if len(bodies) == 1 else "input[0].content[0].prompt_cache_breakpoint"
            return httpx.Response(400, json={"error": {
                "type": "invalid_request_error", "code": "unknown_parameter", "param": param,
                "message": "Unsupported option",
            }})
        return _answer([_text("Done.")], len(bodies), False)

    client = responses_api.ResponsesClient(OpenAI(
        api_key="fixture", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    ), "openai")
    try:
        for _ in range(2):
            client.create(model=MODEL, messages=[
                {"role": "system", "content": "instructions"}, {"role": "user", "content": "question"},
            ], reasoning=responses_api.openai_persistent_reasoning())
    finally:
        client.close()
    assert len(bodies) == 4 and bodies[2] == bodies[3]
    assert "context_management" in bodies[0] and "context_management" not in bodies[1]
    assert "prompt_cache_breakpoint" in bodies[1]["input"][0]["content"][0]
    assert "prompt_cache_breakpoint" not in bodies[2]["input"][0]["content"][0]
    for body in bodies:
        assert body["tools"] == bodies[0]["tools"] and body["input"][-1] == bodies[0]["input"][-1]
        assert body["model"] == MODEL and body["reasoning"] == bodies[0]["reasoning"]
        assert body["store"] is False


def test_compaction_replays_latest_checkpoint_and_never_orphans_a_tool_or_edits_history():
    def frame(*parts):
        return {"role": "assistant", "content": list(parts), "_response_route": ["openai", MODEL],
                "_provisional": True}
    old = {"type": "compaction", "encrypted_content": "old"}
    latest = {"type": "compaction", "encrypted_content": "latest"}
    update = {"type": "configuration_update", "reasoning": {"effort": "high"}}
    receipt = {"type": "function_call_output", "call_id": "call_1", "output": "old data"}
    messages = [
        {"role": "system", "content": "policy"},
        {"role": "user", "_visual_history": True, "content": "prior history"},
        {"role": "user", "content": "full original objective"},
        frame(DEADLINE, old, _call(1, "doc")),
        {"role": "user", "content": [receipt], "_response_route": ["openai", MODEL]},
        frame(REMINDER, latest, update, _call(2, "doc2")),
        {"role": "user", "content": [{**receipt, "call_id": "call_2", "output": "new data"}],
         "_response_route": ["openai", MODEL]},
    ]
    original = deepcopy(messages)
    window = responses_api.project_compacted_window(messages, "openai", MODEL)
    assert window[:2] == [messages[0], messages[2]]
    assert window[2]["content"] == [DEADLINE, latest, update, _call(2, "doc2")]
    assert window[3] == messages[-1]
    assert responses_api.project_compacted_window(messages, "xai", MODEL) is messages
    assert responses_api.project_compacted_window(messages, "openai", "other") is messages
    assert messages == original


def test_native_tool_history_never_becomes_a_new_user_objective_or_an_orphan():
    messages = [{"role": "system", "content": "policy"}, {"role": "user", "content": "USER_GOAL"}]
    for index in range(12):
        messages.extend([
            {"role": "assistant", "content": [_call(index, "fixture")]},
            {"role": "user", "content": [{"type": "function_call_output",
             "call_id": f"call_{index}", "output": "document " * 148 + f"MARKER_{index}"}]},
        ])
    before = deepcopy(messages)
    result = conversation_context.build_context(messages, provider="openai", model=MODEL, context_limit=8192)
    assert result.receipt["estimated_tokens_before"] > 8000
    assert result.receipt["included_tool_result_reference_count"] > 0
    assert messages == before
    assert result.messages[1] == messages[1]
    assert result.messages[-2:] == messages[-2:]
    items = responses_api.input_items(result.messages)
    assert [i["call_id"] for i in items if i.get("type") == "function_call"] == [
        i["call_id"] for i in items if i.get("type") == "function_call_output"]


def test_repeated_invocation_metadata_is_not_the_action_ledger(tmp_path):
    controller = TurnTerminalityController(turn_id="probe", objective="FULL_GOAL", execution_required=True,
                                          storage_dir=tmp_path)
    controller.bind_outcome_contract()
    for index in range(64):
        controller.record_typed_evidence(outcome="failed_before_effect", evidence={"error": index},
                                         reason_code="provider_invocation_failed_before_effect")
    controller.record_typed_evidence(outcome="outcome_unknown", evidence="unconfirmed", attempt_id="exact-unknown")
    decision = controller.evaluate()
    context = controller.continuation_context(decision)
    assert context.count("FULL_GOAL") == 1 and len(context) < 2000
    assert '"provider_invocation_failed_before_effect":64' in context
    assert "exact-unknown" in controller.continuation_context(decision, live_history=True)
    assert len(controller.snapshot()["typed_evidence"]) == 65
    assert decision.action == "continue"


def test_cold_restart_collapses_only_metadata_and_redundant_process_streams(tmp_path):
    controller = TurnTerminalityController(turn_id="cold-start", objective="GOAL", execution_required=True,
                                          storage_dir=tmp_path)
    controller.bind_outcome_contract()
    for index in range(3):
        for reason in ("", "tool_receipt"):
            controller.record_typed_evidence(outcome="success_verified", evidence=f"evidence-{index}-{reason}",
                                             attempt_id=f"one-{index}", reason_code=reason)
    controller.record_typed_evidence(
        outcome="command_completed", evidence="command-result", reason_code="process_nonzero_exit",
        attempt_id="cmd", facts=[{"kind": "process", "target": {"command": "build"},
            "properties": {"stdout": "observed-one", "stderr": "observed-two", "exit_code": 13,
                           "output": "observed-one\nobserved-two"}}],
    )
    controller.record_typed_evidence(outcome="outcome_unknown", evidence="uncertain", attempt_id="unknown")
    decision = controller.evaluate()
    before = controller.snapshot()
    context = controller.continuation_context(decision)
    assert '"successful_attempts_without_result_details":3' in context
    assert context.count("observed-one") == context.count("observed-two") == 1
    assert '"exit_code":13' in context and "unknown" in context
    assert controller.snapshot() == before and len(before["typed_evidence"]) == 8


def test_live_mcp_schema_description_and_capability_are_still_present():
    from osia.mcp_client import registry
    from osia.tool_contracts import dynamic_tool_specs, effective_static_tool_specs
    server = "context_fixture"
    registered = registry.register_server_tools(SimpleNamespace(), server, [{
        "name": "search", "description": "Look up a test record",
        "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]},
    }])
    try:
        tools = responses_api.native_tools()
        specs = (*effective_static_tool_specs(), *dynamic_tool_specs())
        assert [(t["name"], t["parameters"]) for t in tools] == [(s.name, s.input_schema) for s in specs]
        assert registered and "Look up a test record" in next(
            t["description"] for t in tools if t["name"] == registered[0])
        assert registered[0] in agent.get_system_prompt("en", "deepseek-flash", "deepseek")
        assert registered[0] not in agent.get_system_prompt("en", MODEL, "openai")
    finally:
        registry.unregister_server_tools(server)
    assert not set(registered).intersection(t["name"] for t in responses_api.native_tools())


def test_mixed_and_malformed_native_feedback_never_loses_textual_results():
    message = responses_api.response_message({"output": [
        _call(1, "fixture"), {**_call(2, "fixture"), "arguments": "["},
    ]})
    parts = tool_feedback(message, [{"tool": "read_file", "path": "fixture"}, {"tool": "other"}],
                          ["OBSERVED", "UNMATCHED"], "OBSERVED UNMATCHED")
    assert parts[0]["output"] == "OBSERVED" and "No canonical" in parts[1]["output"]
    assert "UNMATCHED" in parts[2]["text"] and "OBSERVED" not in parts[2]["text"]
    assert tool_feedback(responses_api.response_message({"output": [_text("text only")]}), [], [], "") == []


def test_large_repeat_references_are_budgeted_before_compaction_and_keep_distinct_receipts():
    messages = [{"role": "system", "content": "policy"}, {"role": "user", "content": "Read both."}]
    body = "VERBATIM_PAYLOAD" + " identical" * 290
    for index in range(5):
        messages.extend([
            {"role": "assistant", "content": [_call(index, "fixture")]},
            {"role": "user", "content": [{"type": "function_call_output", "call_id": f"call_{index}",
                "output": body + f"\n[OSIA receipt: {index:024x}]"}]},
        ])
    before = deepcopy(messages)
    result = conversation_context.build_context(messages, provider="openai", model=MODEL, context_limit=8192)
    assert result.receipt["compaction_strategy"] == "full_history"
    assert result.receipt["referenced_tool_outputs"] == 4
    assert result.receipt["estimated_tokens_after"] < result.receipt["input_budget"] < result.receipt["estimated_tokens_before"]
    assert result.messages[:4] == messages[:4]
    assert str(result.messages).count("VERBATIM_PAYLOAD") == 1
    assert all(f"[OSIA receipt: {index:024x}]" in str(result.messages) for index in range(5))
    assert messages == before
    # A new projection starting later restores a full first copy.
    shorter = conversation_context.build_context(messages[4:], provider="openai", model=MODEL)
    assert shorter.messages[1] == messages[5]


def test_pricing_distinguishes_writes_from_reads_and_applies_long_rates_per_call():
    first = request_usage(MODEL, usage_receipt({"usage": _usage(272000, 200000, 60000, 1000)}))
    second = request_usage(MODEL, usage_receipt({"usage": _usage(272001, 200000, 60000, 1000)}))
    assert first["cost_usd"] == pytest.approx((12000 * 8 + 200000 * .4 + 60000 * 10 + 1000 * 40) / 1e6)
    assert second["cost_usd"] == pytest.approx((12001 * 16 + 200000 * .8 + 60000 * 20 + 1000 * 60) / 1e6)
    totals = add_usage(first, second)
    assert totals["cost_usd"] == pytest.approx(first["cost_usd"] + second["cost_usd"])
    assert totals["reported_requests"] == 2 and totals["reasoning_tokens"] == 80
    assert request_usage(MODEL, usage_receipt({"usage": _usage(written=None)}))["cost_usd"] is None
    assert request_usage(MODEL, usage_receipt({"usage": _usage(cached=10001)}))["cost_usd"] is None
    assert request_usage(MODEL, usage_receipt({"usage": _usage(), "service_tier": "fast"}))["cost_usd"] is None
    assert request_usage("unknown", usage_receipt({"usage": _usage()}))["cost_usd"] is None
    assert usage_receipt({"usage": _usage(inputs=True)}) == {}
    assert add_usage(first, request_usage(MODEL, {}))["cost_usd"] is None


def test_usage_is_bound_to_the_accepted_turn_and_never_charges_visible_final_twice(chat):
    binding, _ = chat
    conv_id = binding["conversation_id"]
    counts = request_usage(MODEL, usage_receipt({"usage": _usage()}))
    for key in binding:
        assert not conversations.store_response_usage({**binding, key: "foreign"}, counts, context_limit=1000000)
    assert "_responses_usage" not in conversations.get_conversation(conv_id)
    assert conversations.store_response_usage(binding, {**counts, "private": "PRIVATE"}, context_limit=1000000)
    conv = conversations.get_conversation(conv_id)
    assert "PRIVATE" not in str(conv["_responses_usage"])
    conv["messages"].append({
        "role": "assistant", "content": "visible output", "_turn_id": binding["turn_id"],
        "_model_id": MODEL, "_provider_id": "openai",
    })
    usage = build_chat_status(conv_id, "openai", MODEL, conversation=conv)["usage"]
    assert usage["total_tokens"] == 10120 and usage["basis"] == "provider_usage"
    conv["messages"][:0] = [{"role": role, "content": "older", "_turn_id": "earlier", "_model_id": MODEL,
                            "_provider_id": "openai"} for role in ("user", "assistant")]
    mixed = build_chat_status(conv_id, "openai", MODEL, conversation=conv)["usage"]
    assert mixed["basis"] == "mixed" and mixed["total_tokens"] > 10120
    assert mixed["observed"]["reported_requests"] == 1
    assert conversations.store_response_usage(binding, request_usage(MODEL, {}), context_limit=1000000)
    partial = build_chat_status(conv_id, "openai", MODEL)["usage"]
    assert partial["observed"]["unreported_requests"] == 1
    assert partial["total_tokens"] == 10120 and partial["cost_usd"] is None


def test_completion_review_keeps_private_results_and_objective_once(chat, tmp_path, monkeypatch):
    binding, objective = chat
    path = tmp_path / "receipt.txt"
    path.write_text("PRIVATE_REVIEW_EVIDENCE")
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return _answer([DEADLINE, REMINDER, _call(1, path)], 1, True)
        if len(bodies) == 2:
            runtime._terminality_controller.record_typed_evidence(
                outcome="success_verified", evidence="observation", attempt_id="read",
                reason_code="tool_receipt",
            )
            return _answer([{"type": "reasoning", "id": "rs_review", "summary": [],
                             "encrypted_content": "PRIVATE_REVIEW_STATE"},
                            _text("Finished reading.")], 2, True)
        if len(bodies) > 3:
            pytest.fail("unexpected extra review")
        return _answer([_text("The requested check is complete.")], 3, True)

    runtime = _client(binding, handler, monkeypatch)
    try:
        result = runtime.run_terminal_turn(objective, turn_id=binding["turn_id"],
                                           current_conversation_id=binding["conversation_id"], history=[])
    finally:
        runtime.client.close()
    assert result == "The requested check is complete."
    assert len(bodies) == 3
    assert bodies[2]["input"][:len(bodies[1]["input"])] == bodies[1]["input"]
    assert str(bodies[2]["input"]).count("PRESERVE_USER_OBJECTIVE_123") == 1
    assert str(bodies[2]["input"]).count("PRIVATE_REVIEW_EVIDENCE") == 1
    assert bodies[2]["input"][-2] == _text("Finished reading.")
    assert bodies[2]["input"][-3]["encrypted_content"] == "PRIVATE_REVIEW_STATE"
    assert "PRIVATE_REVIEW_STATE" not in str(runtime.exported_history())
    assert "PRIVATE_REVIEW_EVIDENCE" not in str(runtime.exported_history())
    assert "Finished reading." not in str(runtime.exported_history())


def test_retryable_failure_recovers_in_place_without_repeating_tool_or_resetting_prompt(
    chat, tmp_path, monkeypatch,
):
    binding, objective = chat
    path = tmp_path / "source.txt"
    path.write_text("EVIDENCE_FROM_ONE_CALL")
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return _answer([DEADLINE, REMINDER, _call(1, path)], 1, True)
        if len(bodies) == 2:
            return httpx.Response(503, json={"error": {"type": "server_error", "message": "Temporary"}})
        if len(bodies) > 3:
            pytest.fail("A transport retry must not create another turn")
        return _answer([_text("The result is available.")], 2, True)

    runtime = _client(binding, handler, monkeypatch)
    try:
        runtime.run_terminal_turn(objective, turn_id=binding["turn_id"],
                                  current_conversation_id=binding["conversation_id"], history=[])
    finally:
        runtime.client.close()
    assert len(bodies) == 3 and bodies[1] == bodies[2]
    assert str(bodies[2]["input"]).count("EVIDENCE_FROM_ONE_CALL") == 1
    assert build_chat_status(binding["conversation_id"], "openai", MODEL)["usage"]["observed"]["reported_requests"] == 2


def test_same_image_in_history_and_current_request_keeps_current_detail_only():
    from osia.visual_history import project_visual_history

    image = {"type": "image_ref", "image_id": "prior", "source_type": "user_upload",
             "content_hash": "a" * 64, "detail": "high"}
    current = {**image, "image_id": "today"}
    projected = project_visual_history([
        {"role": "user", "_visual_history": True, "content": [{"type": "text", "text": "old"}, image]},
        {"role": "assistant", "_visual_history": True, "content": "previous"},
        {"role": "user", "content": [current]},
    ], provider="openai", model=MODEL, conversation_id="owner", cache={})
    assert projected[0]["content"] == "old"
    assert projected[-1]["content"] == [current]


def test_native_document_remains_queryable_across_a_verified_same_turn_review(chat, tmp_path, monkeypatch):
    """A read_document result must remain usable without reading the source again."""
    import re
    from osia import document_artifacts, document_sources

    binding, objective = chat
    path = tmp_path / "synthetic.txt"
    path.write_text("Ledger A\nFirst item MARKER_ALPHA\nFinal item MARKER_OMEGA\n", encoding="utf-8")
    old_artifacts = document_artifacts.set_store_for_testing(document_artifacts.ArtifactStore(tmp_path / "artifacts"))
    old_sources = document_sources.set_source_store_for_testing(
        document_sources.DocumentSourceStore(tmp_path / "sources"))
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if len(bodies) > 4:
            pytest.fail("Document review must not restart extraction")
        if len(bodies) == 1:
            return _answer([DEADLINE, REMINDER, {**_call(1, path), "name": "read_document"}], 1, True)
        if len(bodies) == 2:
            runtime._terminality_controller.record_typed_evidence(
                outcome="success_verified", evidence="opened", attempt_id="doc",
                reason_code="tool_receipt",
            )
            return _answer([_text("The document is open.")], 2, True)
        if len(bodies) == 3:
            match = re.search(r"doc_[0-9a-f]{32}", str(body["input"]))
            if not match:
                pytest.fail("Lost the document reference after review")
            return _answer([{**_call(2, path), "name": "query_document",
                             "arguments": json.dumps({"document_id": match[0], "operation": "search",
                                                       "query": "MARKER_OMEGA"})}], 3, True)
        return _answer([_text("Both requested items were checked.")], 4, True)

    runtime = _client(binding, handler, monkeypatch)
    try:
        result = runtime.run_terminal_turn(objective, turn_id=binding["turn_id"],
                                           current_conversation_id=binding["conversation_id"], history=[])
    finally:
        runtime.client.close()
        document_artifacts.set_store_for_testing(old_artifacts)
        document_sources.set_source_store_for_testing(old_sources)
    assert result == "Both requested items were checked."
    outputs = [i["output"] for i in bodies[-1]["input"] if i.get("type") == "function_call_output"]
    assert len(outputs) == 2 and "MARKER_OMEGA" in outputs[-1]
    assert len(runtime.last_run_artifacts) == 1
    assert "MARKER_OMEGA" not in str(runtime.exported_history())


def test_metered_status_round_trips_over_the_existing_correlated_socket(chat, monkeypatch):
    from starlette.applications import Starlette
    from starlette.routing import WebSocketRoute
    from starlette.testclient import TestClient
    from osia.server import server
    from test_wor312_conversation_delete_server_integration import _NoDurableTransport, _receive_type

    binding, objective = chat
    conv_id = binding["conversation_id"]
    assert conversations.store_response_usage(
        binding, request_usage(MODEL, usage_receipt({"usage": _usage()})), context_limit=1050000)
    monkeypatch.setattr(server, "MOBILE_TOKEN", "test-token")
    monkeypatch.setattr(server, "_DURABLE_TRANSPORT", _NoDurableTransport())
    monkeypatch.setattr(server, "_WS_CLIENTS", set())
    monkeypatch.setattr(server, "_resolve_chat_route_binding", lambda: binding)
    app = Starlette(routes=[WebSocketRoute("/ws", server.websocket_endpoint)])
    with TestClient(app, client=("127.0.0.1", 54321)) as client:
        with client.websocket_connect("/ws") as socket:
            socket.send_json({"type": "auth", "token": "test-token", "device_id": "meter", "event_cursors": {}})
            _receive_type(socket, "conversations")
            socket.send_json({"type": "get_chat_status", "operation_id": "status_meter", "conversation_id": conv_id})
            reply = _receive_type(socket, "chat_status")
    assert reply["operation_id"] == "status_meter" and reply["conversation_id"] == conv_id
    assert reply["status"]["usage"]["observed"]["cache_write_tokens"] == 2800
    assert objective not in str(reply) and binding["request_id"] not in str(reply)
