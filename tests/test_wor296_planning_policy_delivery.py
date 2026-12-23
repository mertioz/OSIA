"""V2 task rules must survive the real planning-only provider boundary."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from osia.chatgpt_account.provider import ChatGPTAccountProvider
from osia.semantic_v2_model import SelectedModelV2, _SYSTEM, _PRODUCTION_CLAIMS
from osia.visual_entailment_v2 import EntailmentQuery, EntailmentRequest
from test_wor296_visual_entailment import CASES, setup_case


class CapturedBeforeModelCall(Exception):
    pass


@pytest.mark.parametrize("mode", ["evaluation_observer", "production_observer", "verifier"])
def test_rules_reach_native_planning_input_without_enabling_tools(tmp_path, monkeypatch, mode):
    from osia import image_inputs
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[1])
    binding.update(provider_id="chatgpt_account", model_id="gpt-5.6-terra", effective_reasoning="auto")
    frame = replace(frame, provider=binding["provider_id"], model=binding["model_id"])
    ctx = replace(ctx, provider_id=binding["provider_id"], model_id=binding["model_id"])
    monkeypatch.setattr(type(frame), "to_image_artifact", lambda f: SimpleNamespace(image_id=f.image_sha256))
    monkeypatch.setattr(image_inputs, "content_with_images", lambda text, *a, **kw: text)
    monkeypatch.setattr(image_inputs, "adapt_messages_for_provider", lambda messages, *a, **kw: messages)
    monkeypatch.setattr(image_inputs, "release_media_owner", lambda *a: None)

    class NativeClient:
        generation = 1
        def start_or_resume_conversation(self, **kwargs):
            self.start = kwargs
            return "offline-native-thread"
    client = NativeClient()
    real_adapter = ChatGPTAccountProvider(client=client)
    captured = {}
    def complete(**kwargs):
        assert kwargs["planning_only"] is True
        _, delta = real_adapter._prepare(kwargs["conversation_id"], kwargs["model"], kwargs["messages"], planning_only=True)
        captured["input"] = str(delta)
        raise CapturedBeforeModelCall()
    provider = SimpleNamespace(complete=complete, client=client, release_ephemeral_conversation=lambda *a: None)
    model = SelectedModelV2(provider, binding, production=mode != "evaluation_observer")
    packet = {"boundary": "goal_done" if mode == "production_observer" else "", "active_goal": goal.to_dict(), "unresolved_effect_refs": {},
              "state": {"claim_contexts": [ctx.model_dict()], "controls": [], "coverage": "partial", "frame_geometry": frame.safe_dict()}}
    with pytest.raises(CapturedBeforeModelCall):
        if mode == "verifier":
            query = EntailmentQuery("query", "surface_active", "goal_completion", "Records", "Classify current state",
                                   (("known", True, "Active"), ("unknown", "inconclusive", "Unknown")), (0, 0, 900, 500))
            model.verify_entailment(EntailmentRequest("request", binding, frame, (query,)))
        else:
            model(packet, frame)
    assert client.start["dynamic_tools"] == ()
    assert "[CURRENT" not in client.start["base_instructions"]
    if mode == "verifier":
        assert "Distinguish unavailable INFORMATION" in captured["input"]
        assert "surface_active" in captured["input"]
    else:
        # Compare normalized whitespace because native history serializes text.
        assert "Invent the necessary" in captured["input"]
        assert "The user objective and constraints" in captured["input"]
        if mode == "production_observer":
            assert _PRODUCTION_CLAIMS.strip().splitlines()[0] in captured["input"]
    computer.close()
