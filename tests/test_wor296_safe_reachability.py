"""Bounded different evidence and independent scope repair; no PC input."""
from copy import deepcopy
from dataclasses import replace
import time

import pytest

from osia.evidence_acquisition_v2 import acquire
from osia.evidence_arbitration import ClaimStatus, EvidenceCoverage
from osia.visual_entailment_v2 import VisualEntailmentGate, UNKNOWN, choices_for
from test_wor296_visual_entailment import CASES, setup_case, entry
from test_wor292_visual_continuation import fixture_verification, harness


@pytest.mark.parametrize("page,visible,target_matches,expected", [
    ("library", True, True, True), ("details", False, True, True),
    ("library", False, True, False), ("details", False, False, False),
])
def test_probe_read_only_location_does_not_require_opening(page, visible, target_matches, expected):
    from types import SimpleNamespace
    from osia.wor292_semantic_loop_probe import LibraryFixture, fixture_contract
    fixture = LibraryFixture("Independent-target", "BASELINE")
    contract = fixture_contract(fixture.entity)
    goal = replace(contract.goals[0], intent_family="observe_state", side_effect_class="read_only",
        semantic_target=fixture.entity if target_matches else "Different-target", completion_mode="state_result")
    fixture.contract = contract
    fixture.page = page
    fixture.query = fixture.entity if visible else ""
    frame = SimpleNamespace(frame_id="probe-location", window_token="fixture", captured_at=time.time())
    proof = fixture.ground(goal, goal.observable_postcondition, None, frame)
    assert (proof.status is ClaimStatus.PRESENT) is expected
    assert proof.value["satisfied"] is expected
    if page == "library" and visible and target_matches:
        details = replace(goal, intent_family="open_target_details")
        assert fixture.ground(details, details.observable_postcondition, None, frame).status is not ClaimStatus.PRESENT


def test_one_material_refinement_can_resolve_insufficient_evidence(tmp_path):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[1])
    calls = []
    def verifier(request):
        calls.append(request)
        return fixture_verification(request, lambda _: UNKNOWN if len(calls) == 1 else True)
    gate = VisualEntailmentGate(binding, verifier)
    assert gate.resolve([entry(ctx,frame,True)],goal=goal,frame=frame,native={},epoch=0)[ctx.reference].status is ClaimStatus.UNKNOWN
    plan = acquire(frame,goal,0,{ctx.purpose})
    assert plan.view.image_sha256 != frame.image_sha256 and plan.view.image_width > frame.image_width
    for _ in range(3):
        assert gate.resolve([entry(ctx,frame,True)],goal=goal,frame=frame,native={},epoch=0,strategy=plan)[ctx.reference].status is ClaimStatus.PRESENT
    assert len(calls) == 2
    assert calls[1].frame.image_sha256 == plan.view.image_sha256
    assert computer.latest_frame_id == frame.frame_id
    computer.close()


def test_visual_contradiction_cannot_be_outvoted_on_an_alternate(tmp_path):
    computer, frame, goal, ctx, binding = setup_case(tmp_path, CASES[0])
    calls = []
    def verifier(request):
        calls.append(request)
        return fixture_verification(request, lambda _: False if len(calls) == 1 else True)
    gate = VisualEntailmentGate(binding, verifier)
    gate.resolve([entry(ctx,frame,True)],goal=goal,frame=frame,native={},epoch=0)
    plan = acquire(frame,goal,0,{ctx.purpose})
    proof = gate.resolve([entry(ctx,frame,True)],goal=goal,frame=frame,native={},epoch=0,strategy=plan)[ctx.reference]
    assert proof.status is ClaimStatus.UNKNOWN and len(calls) == 1
    computer.close()


@pytest.mark.parametrize("fault",["same_pixels","foreign_goal","foreign_epoch","extended_ttl"])
def test_alternate_requires_material_change_and_owner_binding(tmp_path,fault):
    computer, frame, goal, ctx, binding = setup_case(tmp_path,CASES[1])
    plan = acquire(frame,goal,0,{ctx.purpose})
    if fault == "same_pixels": plan = replace(plan,view=frame)
    elif fault == "foreign_goal": plan = replace(plan,goal_id="foreign")
    elif fault == "foreign_epoch": plan = replace(plan,epoch=1)
    else: plan = replace(plan,view=replace(plan.view,expires_at=frame.expires_at+100))
    calls=[]
    gate=VisualEntailmentGate(binding,lambda r:calls.append(r))
    assert gate.resolve([entry(ctx,frame,True)],goal=goal,frame=frame,native={},epoch=0,strategy=plan)[ctx.reference].status is ClaimStatus.UNKNOWN
    assert not calls
    computer.close()


def test_native_contradiction_still_wins_after_refinement(tmp_path):
    computer,frame,goal,ctx,binding=setup_case(tmp_path,CASES[1])
    plan=acquire(frame,goal,0,{ctx.purpose})
    native={"semantic_witnesses":[{"frame_id":frame.frame_id,"window_generation":frame.window_token,"hwnd":frame.hwnd,
        "property_id":ctx.state_identity,"target":ctx.semantic_target,"coverage":"complete","value":False,"witness_ref":"native"}]}
    calls=[]
    gate=VisualEntailmentGate(binding,lambda r:calls.append(r))
    assert gate.resolve([entry(ctx,frame,True)],goal=goal,frame=frame,native=native,epoch=0,strategy=plan)[ctx.reference].status is ClaimStatus.UNKNOWN
    assert not calls
    computer.close()


def test_partial_uia_never_becomes_negative_without_a_complete_visual_read(tmp_path):
    computer,frame,goal,ctx,binding=setup_case(tmp_path,CASES[5])
    initial=entry(ctx,frame,"otherwise")
    partial=(ctx,{**initial[1],"basis":"uia"},replace(initial[2],coverage=EvidenceCoverage.PARTIAL))
    gate=VisualEntailmentGate(binding,lambda r:fixture_verification(r,lambda _:"otherwise"))
    assert gate.resolve([partial],goal=goal,frame=frame,native={},epoch=0)[ctx.reference].status is ClaimStatus.UNKNOWN
    plan=acquire(frame,goal,0,{ctx.purpose})
    assert gate.resolve([partial],goal=goal,frame=frame,native={},epoch=0,strategy=plan)[ctx.reference].status is ClaimStatus.UNKNOWN
    # The same alternate cannot later be re-voted by editing its declaration.
    assert gate.resolve([initial],goal=goal,frame=frame,native={},epoch=0,strategy=plan)[ctx.reference].status is ClaimStatus.UNKNOWN
    computer.close()


def test_historical_frame_is_bounded_and_never_refreshed(tmp_path):
    computer,frame,goal,ctx,binding=setup_case(tmp_path,CASES[1])
    old=replace(frame,frame_id="old",captured_at=frame.captured_at-5,expires_at=frame.expires_at-5)
    plan=acquire(frame,goal,0,{"method_use"},before=old,attempt_ref="bound-input")
    assert plan.before is old and plan.view.captured_at==frame.captured_at and plan.view.expires_at==frame.expires_at
    assert acquire(frame,goal,0,{"method_use"},before=old,attempt_ref="bound-input",now=old.expires_at+1).before is None
    assert acquire(frame,goal,0,{"method_use"},before=old).before is None
    computer.close()


def test_observation_can_precede_surface_proof_without_authorizing_a_method(tmp_path,monkeypatch):
    world,loop,authority,store=harness(tmp_path,monkeypatch,"visual","first_setup")
    original=loop.selected_model
    loop.selected_model=lambda *args: replace(original(*args),payload={**original(*args).payload,"kind":"computer_screenshot","actions":None})
    frame=loop.observe(402)
    assert loop._ask(frame).payload["kind"]=="computer_screenshot"
    assert not world.dispatches and not loop.state.completion_evidence
    assert authority.request_evidence("model_observation_request",frame)
    assert not authority.request_evidence("model_observation_request",frame)
    loop.computer.close()


def test_scope_account_repair_is_independent_and_cannot_change_other_fields():
    from test_wor295_semantic_completion import proposal,review
    from osia.semantic_completion_v2 import completion_review_errors
    from osia.goal_contract_v2_repair import repair_preservation_errors
    raw=proposal();raw["goals"][0]["required_account"]="generic"
    checked=review(raw)
    checked["goals"][0]["account_binding"]={"required_account":"","source":"unspecified","excerpt":""}
    assert completion_review_errors(raw,checked)==("account_scope_mismatch",)
    fixed=deepcopy(raw);fixed["goals"][0]["required_account"]=""
    assert not repair_preservation_errors(raw,fixed,("account_scope_mismatch",),completion_review=checked)
    fixed["goals"][0]["semantic_target"]="different"
    assert "repair_changed_semantic_intent" in repair_preservation_errors(raw,fixed,("account_scope_mismatch",),completion_review=checked)


def test_real_account_restriction_and_context_cannot_be_removed():
    from test_wor295_semantic_completion import proposal,review
    from osia.semantic_completion_v2 import completion_review_errors
    raw=proposal();raw["root_objective"]+=" using account Alice";raw["goals"][0]["required_account"]="Alice"
    checked=review(raw)
    checked["goals"][0]["account_binding"]={"required_account":"Alice","source":"user_objective","excerpt":"using account Alice"}
    assert not completion_review_errors(raw,checked)
    checked["goals"][0]["account_binding"]={"required_account":"","source":"unspecified","excerpt":""}
    assert "invalid_account_scope_review" in completion_review_errors(raw,checked,authoritative_context={"required_account":"Alice"})


def test_search_unknown_is_not_encoded_as_a_proven_negative(tmp_path):
    computer,frame,goal,ctx,_=setup_case(tmp_path,CASES[1])
    ctx=replace(ctx,purpose="method_use",state_identity="search_executed")
    choices=choices_for(ctx,goal)
    negative=next(description for state,description in choices if state is False)
    unknown=next(description for state,description in choices if state==UNKNOWN)
    assert "without establishing" not in negative and "explicitly" in negative
    assert "Only entered text" in unknown
    computer.close()


def test_historical_evidence_cannot_cross_provider_or_property(tmp_path):
    computer,frame,goal,ctx,binding=setup_case(tmp_path,CASES[1])
    old=replace(frame,frame_id="old",captured_at=frame.captured_at-1,expires_at=frame.expires_at-1)
    assert acquire(frame,goal,0,{"surface_scope"},before=old,attempt_ref="input").before is None
    foreign=replace(old,provider="foreign")
    assert acquire(frame,goal,0,{"method_use"},before=foreign,attempt_ref="input").before is None
    computer.close()


def test_different_before_state_is_usable_at_image_size_ceiling(tmp_path,monkeypatch):
    import osia.evidence_acquisition_v2 as acquisition
    computer,frame,goal,ctx,binding=setup_case(tmp_path,CASES[1])
    other,old,*_=setup_case(tmp_path/"other",CASES[0])
    old=replace(old,turn_id=frame.turn_id,window_token=frame.window_token,captured_at=frame.captured_at-1,
        expires_at=frame.expires_at-1)
    monkeypatch.setattr(acquisition,"refine_frame",lambda _:None)
    plan=acquire(frame,goal,0,{"method_use"},before=old,attempt_ref="input")
    assert plan and plan.view is frame and plan.before is old
    assert acquire(frame,goal,0,{"method_use"},before=frame,attempt_ref="input") is None
    computer.close();other.close()


def test_read_exhaustion_identity_includes_actions_and_native_changes(tmp_path,monkeypatch):
    world,loop,authority,_=harness(tmp_path,monkeypatch,"rich","visible")
    frame=loop.observe(402)
    loop._ask(frame)
    first=authority.observation_key(frame)
    authority._native["controls"][0]["focused"]=not authority._native["controls"][0]["focused"]
    second=authority.observation_key(frame)
    assert first != second
    authority._method_sequence+=1
    assert authority.observation_key(frame) != second
    loop.computer.close()


def test_trusted_structured_evaluation_does_not_use_pixel_only_exhaustion(tmp_path):
    from test_wor294_conditional_no_effect import harness as trusted_harness
    world,loop,_=trusted_harness(tmp_path,False)
    original=world.model
    calls=[]
    def model(packet,frame):
        calls.append(frame.image_sha256)
        reply=original(packet,frame)
        return replace(reply,payload={**reply.payload,"kind":"desktop_inspect"}) if len(calls)<3 else reply
    loop.selected_model=model
    assert loop.run(294)["terminal_state"]=="success_verified"
    assert calls[0]==calls[1] and not world.count


def test_rejected_completion_returns_to_safe_method_choice(tmp_path,monkeypatch):
    world,loop,authority,_=harness(tmp_path,monkeypatch,"visual","first_setup")
    original=loop.selected_model
    modes=[]
    def model(packet,frame):
        reply=original(packet,frame)
        if packet.get("method_selection_required"): modes.append(world.stage)
        if world.stage != "details" and not packet["boundary"] and not packet.get("method_selection_required"):
            return replace(reply,payload={**reply.payload,"kind":"goal_done","actions":None})
        return reply
    loop.selected_model=model
    result=loop.run(402)
    assert result["terminal_state"]=="success_verified",result
    assert "home" in modes and "records" in modes
    assert [d["target"] for d in world.dispatches]==["nav","result"]


def test_safe_method_schema_does_not_offer_another_completion_vote():
    from osia.semantic_v2_model import production_decision_schema
    schema=production_decision_schema(method_selection_required=True)
    assert schema["properties"]["kind"]["enum"]==["method","block"]


def test_required_method_scope_repair_preserves_constraint_and_goals():
    from test_wor295_semantic_completion import proposal,review
    from osia.semantic_completion_v2 import completion_review_errors
    from osia.goal_contract_v2_repair import repair_preservation_errors
    raw=proposal();first=raw["goals"][0]
    first.update(goal_id="locate",intent_family="observe_state",side_effect_class="read_only",desired_state="located",observable_postcondition="record located")
    second=deepcopy(first);second.update(goal_id="details",intent_family="open_target_details",side_effect_class="reversible_local",depends_on="locate",
        desired_state="details open",observable_postcondition="details open",explicit_constraints=[{
            "kind":"METHOD_REQUIRED","source":"user_objective","value":"use search","operator":"method","operand":"search","scope_goal_id":"details"}])
    raw["goals"].append(second);raw["root_objective"]="use search to locate the record and open its details"
    checked=review(raw);checked["method_scopes"]=["locate"]
    assert completion_review_errors(raw,checked)==("required_method_scope_mismatch",)
    fixed=deepcopy(raw);fixed["goals"][1]["explicit_constraints"][0]["scope_goal_id"]="locate"
    assert not repair_preservation_errors(raw,fixed,("required_method_scope_mismatch",),completion_review=checked)
    fixed["goals"][1]["explicit_constraints"][0]["operand"]="browser"
    assert "repair_changed_constraint" in repair_preservation_errors(raw,fixed,("required_method_scope_mismatch",),completion_review=checked)


def test_focused_native_assignment_and_submit_keep_three_distinct_primitives(tmp_path,monkeypatch):
    world,loop,authority,store=harness(tmp_path,monkeypatch,"rich","required")
    world.focus="input";world.query="Old query"
    world.script=[("input",["keypress","type","keypress"])]
    frame=loop.observe(402)
    assert loop.method(loop._ask(frame),frame)=="method_progress"
    assert [d["kind"] for d in world.dispatches]==["keypress","type","keypress"]
    assert world.query==world.entity
    assert len(loop.state.unresolved_effects)==3 and not authority.constraints.used_methods
    loop.computer.close()


def test_production_scope_is_required_and_can_still_be_inconclusive():
    import jsonschema
    from osia.semantic_v2_model import production_decision_schema
    contexts=[{"context_ref":"scope","purpose":"surface_scope"},{"context_ref":"surface","purpose":"surface"}]
    schema=production_decision_schema(boundary=True,claim_contexts=contexts,structured_scopes=True,
        frame_geometry={"frame_id":"frame","image_dimensions":[700,460]})
    payload={"kind":"computer_observation","goal_id":"goal","status":"inconclusive","observed_state":"Unknown",
        "claims":[],"scope_claims":{"surface_scope":{"context_ref":"scope","status":"inconclusive","value":None,
            "basis":"visual","coverage":"unknown","observed_state":"Insufficient", "support":{
            "frame_id":"frame","target_ref":"visual","bbox":{"left":0,"top":0,"right":700,"bottom":460}}}}}
    validator=jsonschema.Draft202012Validator(schema)
    assert validator.is_valid(payload)
    payload.pop("scope_claims")
    assert not validator.is_valid(payload)


@pytest.mark.parametrize("wrong",[None,"conversation_id","request_id","turn_id","provider","model","content_hash"])
def test_additional_image_receipt_has_exact_owner_and_verifier_has_no_history(tmp_path,monkeypatch,wrong):
    import json
    from types import SimpleNamespace
    from osia import image_inputs
    from osia.semantic_v2_model import SelectedModelV2
    from osia.semantic_execution_loop_v2 import SemanticLoopError
    from osia.visual_entailment_v2 import EntailmentQuery,EntailmentRequest
    computer,frame,goal,ctx,binding=setup_case(tmp_path,CASES[1])
    other,before,*_=setup_case(tmp_path/"before",CASES[0])
    monkeypatch.setattr(type(frame),"to_image_artifact",lambda f:SimpleNamespace(image_id=f.image_sha256))
    monkeypatch.setattr(image_inputs,"content_with_images",lambda text,images,**kw:[{"text":text,"images":[a.image_id for a in images]}])
    monkeypatch.setattr(image_inputs,"adapt_messages_for_provider",lambda messages,*a,**kw:messages)
    monkeypatch.setattr(image_inputs,"release_media_owner",lambda *a:None)
    monkeypatch.setattr(image_inputs,"_delivery_identity",lambda **kw:kw["image_id"])
    call={}
    def complete(**kwargs):
        call.update(kwargs)
        return SimpleNamespace(status="completed",model_rerouted=False,effective_model_id=frame.model,
            thread_id="thread",turn_id="answer",text=json.dumps({"query":"yes"}))
    def receipt(ref):
        digest=before.image_sha256 if ref=="delivery_"+before.image_sha256[:32] else frame.image_sha256
        values={"state":"ACKNOWLEDGED","conversation_id":call["conversation_id"],"request_id":call["client_request_id"],
            "turn_id":frame.turn_id,"provider":frame.provider,"model":frame.model,"content_hash":digest}
        if digest==before.image_sha256 and wrong: values[wrong]="foreign"
        return SimpleNamespace(**values)
    monkeypatch.setattr(image_inputs,"media_delivery_record",receipt)
    provider=SimpleNamespace(complete=complete,client=SimpleNamespace(generation=1),release_ephemeral_conversation=lambda *a:None)
    selected=SelectedModelV2(provider,binding,production=True)
    selected.messages=[{"role":"assistant","content":"PRIVATE FIRST OBSERVER ANSWER"}]
    query=EntailmentQuery("query","surface_active","goal_completion","Records","Classify current state",
        (("yes",True,"Active"),("unknown",UNKNOWN,"Unknown")),(0,0,900,500))
    request=EntailmentRequest("request",binding,frame,(query,),(before,),{"historical_interaction_attempt":"input"})
    if wrong:
        with pytest.raises(SemanticLoopError,match="entailment_additional_image_unconsumed"):
            selected.verify_entailment(request)
    else:
        assert selected.verify_entailment(request).answers=={"query":"yes"}
    assert call["planning_only"] and call["model"]==frame.model
    assert "PRIVATE FIRST OBSERVER ANSWER" not in str(call["messages"])
    computer.close();other.close()


def test_closed_protocol_requires_one_method_and_one_role_per_target():
    import jsonschema
    from osia.semantic_v2_model import production_decision_schema,normalize_production_reply,_unique_json_object
    from osia.semantic_execution_loop_v2 import SemanticLoopError
    contexts=[{"context_ref":"role","purpose":"target_role","target_ref":"visual"},
        {"context_ref":"scope","purpose":"surface_scope"},{"context_ref":"result","purpose":"goal_completion"}]
    schema=production_decision_schema(claim_contexts=contexts,goal_id="goal",structured_scopes=True,structured_protocol=True,
        frame_geometry={"frame_id":"frame","image_dimensions":[700,460]})
    role={"status":"satisfied","basis":"visual","coverage":"complete","observed_state":"Chosen navigation control",
        "value":{"role":"navigation","relevant":True,"goal_id":"goal","branch_id":"","destination_surface":"Records",
        "x":100,"y":45,"bounds":{"left":20,"top":20,"right":180,"bottom":70},
        "current_state_sufficient":True,"dependency_attempts":[]}}
    payload={"goal_id":"goal","status":"pending","observed_state":"Navigate",
        "scope_claims":{"surface_scope":{"context_ref":"scope","status":"inconclusive","value":None,
        "basis":"visual","coverage":"unknown","observed_state":"Unknown","support":{"frame_id":"frame","target_ref":"visual",
        "bbox":{"left":0,"top":0,"right":700,"bottom":460}}}},"claims":{"result":{
        "status":"inconclusive","value":None,"basis":"visual","coverage":"unknown","observed_state":"Not established",
        "support":{"frame_id":"frame","target_ref":"visual","bbox":{"left":0,"top":0,"right":700,"bottom":460}}}},
        "decision":{"kind":"method","target_ref":"visual","role_claim":role,"actions":[{
        "kind":"click","x":100,"y":45,"text":"","direction":"down","amount":0,"key":""}]}}
    validator=jsonschema.Draft202012Validator(schema)
    assert validator.is_valid(payload),list(validator.iter_errors(payload))
    normalized=normalize_production_reply(payload,contexts)
    assert normalized["kind"]=="method" and normalized["actions"][0]["target_ref"]=="visual"
    assert [c["context_ref"] for c in normalized["claims"]]==["scope","result","role"]
    broken=deepcopy(payload);broken["decision"]["actions"]=None
    assert not validator.is_valid(broken)
    broken=deepcopy(payload);broken["decision"]["role_claim"]=[role,role]
    assert not validator.is_valid(broken)
    with pytest.raises(SemanticLoopError,match="duplicate_model_json_key"):
        _unique_json_object([("role",role),("role",role)])


def test_dependency_repair_can_only_reorder_a_valid_named_graph():
    from test_wor295_semantic_completion import proposal
    from osia.goal_contract_v2_repair import _dependency_order,repair_preservation_errors
    raw=proposal();details=raw["goals"][0];details["goal_id"]="details";details["depends_on"]="locate"
    locate=deepcopy(details);locate.update(goal_id="locate",depends_on="",intent_family="observe_state",side_effect_class="read_only")
    raw["goals"].append(locate)
    assert _dependency_order(raw["goals"])==["locate","details"]
    fixed=deepcopy(raw);fixed["goals"].reverse()
    errors=("invalid_goal_dependency","root_goal_has_dependency")
    assert not repair_preservation_errors(raw,fixed,errors)
    fixed["goals"][1]["depends_on"]=""
    assert "repair_changed_semantic_intent" in repair_preservation_errors(raw,fixed,errors)
    raw["goals"][1]["depends_on"]="details"
    assert _dependency_order(raw["goals"]) is None


def test_unfulfilled_method_schema_offers_read_only_proof_not_result_selection():
    from osia.semantic_v2_model import production_decision_schema
    contexts=[{"context_ref":"role","purpose":"target_role","target_ref":"visual"}]
    schema=production_decision_schema(claim_contexts=contexts,goal_id="goal",structured_protocol=True,
        required_methods_remaining=["search"],active_goal={"completion_mode":"effect_event"})
    roles={v["properties"]["value"]["properties"]["role"]["enum"][0] for v in schema["$defs"]["chosen_role"]["anyOf"]}
    assert not roles.intersection({"content","goal_effect","branch_effect"})
    decisions=schema["properties"]["decision"]["anyOf"]
    assert any("computer_observation" in v["properties"]["kind"]["enum"] for v in decisions)


def test_new_method_proof_is_checked_before_unnecessary_input(tmp_path,monkeypatch):
    world,loop,authority,_=harness(tmp_path,monkeypatch,"visual","required")
    world.stage="details"
    frame=loop.observe(402)
    reply=loop._ask(frame)
    assert not authority.constraints.completion_allowed(loop.active_goal.goal_id)
    real_authorize=authority.authorize
    def authorize(purposes):
        real_authorize(purposes)
        # Independent test witness arriving at this authority boundary.
        authority.constraints.record_observed_method_use(loop.active_goal.goal_id,{"search"})
    authority.authorize=authorize
    proposal=replace(reply,payload={**reply.payload,"kind":"method","actions":[{"kind":"click","x":100,"y":45,"target_ref":"visual"}]})
    assert loop.method(proposal,frame)=="next_goal_boundary"
    assert not world.dispatches and not loop.state.completion_evidence
    loop.computer.close()


def test_owned_interaction_context_is_available_on_first_read(tmp_path):
    from osia.evidence_acquisition_v2 import interaction_context
    computer,frame,goal,ctx,binding=setup_case(tmp_path,CASES[1])
    other,before,*_=setup_case(tmp_path/"before",CASES[0])
    before=replace(before,turn_id=frame.turn_id,window_token=frame.window_token,
        captured_at=frame.captured_at-1,expires_at=frame.expires_at-1)
    plan=interaction_context(frame,goal,0,before,"input")
    assert plan and plan.primary and plan.view is frame and plan.before is before
    ctx=replace(ctx,purpose="method_use",state_identity="search_executed",attempt_ref="input")
    calls=[]
    def verify(request):
        calls.append(request)
        return fixture_verification(request,lambda _:True)
    gate=VisualEntailmentGate(binding,verify)
    proof=gate.resolve([entry(ctx,frame,True)],goal=goal,frame=frame,native={},epoch=0,strategy=plan)[ctx.reference]
    assert proof.status is ClaimStatus.PRESENT and len(calls)==1
    assert calls[0].additional_frames==(before,) and not gate.alternate_materials
    computer.close();other.close()


def test_compiler_schema_closes_existing_family_effect_and_mode_contracts():
    import jsonschema
    from osia.goal_contract_v2_repair import execution_contract_schema
    from test_wor295_semantic_completion import proposal
    raw=proposal()
    schema=execution_contract_schema(root_objective=raw["root_objective"])
    validator=jsonschema.Draft202012Validator(schema)
    assert validator.is_valid(raw)
    raw["goals"][0]["side_effect_class"]="read_only"
    assert not validator.is_valid(raw)
    raw["goals"][0].update(intent_family="observe_state",side_effect_class="read_only")
    assert validator.is_valid(raw)
    raw["goals"][0]["completion_mode"]="effect_event"
    assert not validator.is_valid(raw)


def test_compiler_schema_binds_known_targets_and_authoritative_scope():
    import jsonschema
    from osia.goal_contract_v2_repair import execution_contract_schema
    from test_wor295_semantic_completion import proposal
    raw=proposal()
    schema=execution_contract_schema(root_objective=raw["root_objective"],authoritative_context={
        "required_application":"generic","required_surface":"records","semantic_targets":["record"]})
    validator=jsonschema.Draft202012Validator(schema)
    assert validator.is_valid(raw)
    raw["goals"][0]["semantic_target"]="supported action"
    assert not validator.is_valid(raw)
    raw["goals"][0].update(semantic_target="record",required_application="other")
    assert not validator.is_valid(raw)


def test_semantic_target_review_repairs_only_the_entity_identity():
    from test_wor295_semantic_completion import proposal,review
    from osia.semantic_completion_v2 import completion_review_errors
    from osia.goal_contract_v2_repair import repair_preservation_errors
    raw=proposal();raw["goals"][0]["semantic_target"]="action for record"
    checked=review(raw);checked["goals"][0]["required_semantic_target"]="record"
    assert completion_review_errors(raw,checked)==("semantic_target_mismatch",)
    fixed=deepcopy(raw);fixed["goals"][0]["semantic_target"]="record"
    assert not repair_preservation_errors(raw,fixed,("semantic_target_mismatch",),completion_review=checked)
    fixed["goals"][0]["required_application"]="other"
    assert "repair_changed_semantic_intent" in repair_preservation_errors(raw,fixed,("semantic_target_mismatch",),completion_review=checked)
