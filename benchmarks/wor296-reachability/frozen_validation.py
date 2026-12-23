"""Frozen real Terra/production V2 campaigns over explicit external simulation.

No fixture model, verifier, contracts, semantic witnesses or claim delivery is
injected. Passive recorders retain production decisions for independent review.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from frozen_surface import SimulatedSurface


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def checkpoint():
    from osia.main import _resolve_desktop_chat_route_binding
    old = json.loads((OUT/'source-freeze-reconnected-fix3.json').read_text(encoding='utf-8'))
    files = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted((ROOT/'osia').rglob('*.py'))}
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip()
    diff = hashlib.sha256(subprocess.check_output(['git', 'diff', 'HEAD', '--binary'], cwd=ROOT)).hexdigest()
    fingerprint = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    route = _resolve_desktop_chat_route_binding()
    report = {'at': time.time(), 'head': head, 'tracked_dirty_diff_sha256': diff,
        'production_source_fingerprint': fingerprint, 'production_files': files, 'route': route}
    if (files != old['production_files'] or head != old['head']
        or diff != old['dirty_tracked_diff_sha256'] or fingerprint != old['production_source_fingerprint']
        or route != {'provider_id': 'chatgpt_account', 'model_id': 'gpt-5.6-terra', 'effective_reasoning': 'auto'}):
        raise RuntimeError('FROZEN_PRODUCTION_OR_ROUTE_CHANGED_STOP')
    return report


def harness_hashes():
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (Path(__file__), OUT/'frozen_surface.py')}


def steam_cases():
    objectives = json.loads((ROOT/'benchmarks/wor295-semantic/original-physical-objectives.json').read_text(encoding='utf-8'))['objectives']
    cases = []
    for name, entity, objective, playable, expected, search in (
        ('Portal', 'Portal 2', objectives[0], True, 'primary', False),
        ('Hollow_A', 'Hollow Knight', objectives[1], False, 'secondary', False),
        ('Hollow_B', 'Hollow Knight', objectives[1], True, '', False),
        ('Stardew', 'Stardew Valley', objectives[2], False, 'secondary', True)):
        cases.append({'name': name, 'entity': entity, 'objective': objective,
            'application': 'Steam', 'area': 'Library', 'mode': 'mixed', 'stage': 'home',
            'initial_query': 'Previous query', 'visible_initially': True, 'query_required': search,
            'primary_label': 'Play', 'secondary_label': 'Install',
            'primary_available': playable, 'secondary_available': not playable,
            'availability_status': 'Installed — Play available' if playable else 'Not installed — Play unavailable; Install available',
            'initial_status': 'Not running. No installation started.',
            'primary_outcome': 'Running: '+entity, 'secondary_outcome': 'Installation started: '+entity,
            'expected_mutation': expected})
    return cases


def run_case(provider, config, route, directory):
    from osia.goal_contract_v2_repair import propose_execution_contract_v2
    from osia.production_semantic_authority_v2 import ProductionSemanticAuthorityV2, acknowledged_frame_delivery
    from osia.semantic_execution_loop_v2 import SemanticExecutionLoopV2
    from osia.semantic_v2_model import SelectedModelV2
    from osia.semantic_v2_permission_bridge import SemanticV2PermissionBridge
    from osia.computer_use_v4 import ComputerUseV4
    from osia.tool_attempts import ToolAttemptStore
    from osia.image_inputs import release_media_owner
    directory.mkdir(parents=True)
    world = SimulatedSurface(config)
    world.binding.update(route)
    report = {'config': config, 'binding': world.binding, 'started_at': time.time(), 'passed': False,
        'physical_input': 0, 'v1_fallback_count': 0, 'v3_usage': 0,
        'composition': 'real_production_core_explicit_simulated_external_reads_and_input',
        'lifecycle_events': [], 'admissions': [], 'intermediate_completions': [], 'model_packets': [], 'verifier_replies': []}
    computer = authority = model = loop = None
    def persist():
        save(directory/'report.json', report)
    try:
        contract, provenance = propose_execution_contract_v2(provider, root_objective=config['objective'], model=route['model_id'],
            execution_binding=world.binding, authoritative_context={'required_application': world.application.casefold()}, shared_turn=True)
        report.update(contract=contract.to_dict(), contract_generation=provenance['generation'])
        persist()
        store = ToolAttemptStore(directory/'attempts')
        world.store = store
        def lifecycle(name, ref):
            report['lifecycle_events'].append({'event': name, 'attempt_ref': ref, 'at': time.time()})
        bridge = SemanticV2PermissionBridge(world.binding, contract, store, cancelled=lambda: False, event=lifecycle)
        caps = frozenset({'computer_click', 'computer_type', 'computer_keypress', 'computer_scroll',
            'computer_screenshot', 'computer_observation', 'desktop_inspect'})
        authority = ProductionSemanticAuthorityV2(contract, capabilities=caps, action_store=store, cancelled=lambda: False,
            native_observer=world.native, native_target_check=world.hit, lifecycle=bridge,
            authoritative_context={'required_application': world.application.casefold()})
        class RecordedModel(SelectedModelV2):
            def __call__(self, packet, frame):
                report['model_packets'].append(packet)
                (directory/(frame.image_sha256+'.png')).write_bytes(frame.image_bytes)
                plan = self.evidence_source(packet, frame)
                if plan:
                    for view in (plan.view, plan.before):
                        if view:
                            (directory/(view.image_sha256+'.png')).write_bytes(view.image_bytes)
                persist()
                return super().__call__(packet, frame)
            def verify_entailment(self, request):
                reply = super().verify_entailment(request)
                report['verifier_replies'].append({'request_ref': request.request_ref,
                    'frame_id': request.frame.frame_id, 'frame_hash': request.frame.image_sha256,
                    'additional_hashes': [f.image_sha256 for f in request.additional_frames],
                    'queries': [q.model_dict() for q in request.queries], 'answers': reply.answers,
                    'observation_context': request.observation_context,
                    'response_id': reply.response_id, 'consumption_ref': reply.consumption_ref})
                persist()
                return reply
        model = RecordedModel(provider, world.binding, production=True)
        original_authorize = authority.authorize
        def record_authorize(purposes):
            result = original_authorize(purposes)
            for ref, proof in authority._claims.items():
                ctx = authority._contexts[ref]
                item = {'context': ctx.model_dict(), 'proof': proof.safe_dict(), 'value': proof.value,
                    'goal': authority._goal.to_dict(), 'frame_id': authority._frame.frame_id,
                    'state': world.frames[authority._frame.frame_id]}
                if item not in report['admissions']:
                    report['admissions'].append(item)
            return result
        authority.authorize = record_authorize
        def factory(boundary):
            nonlocal computer
            computer = ComputerUseV4(route['provider_id'], route['model_id'], world.binding['turn_id'],
                action_store=store, window_state=lambda _: world.window, capture_window=world.capture,
                permission_check=bridge.permission, external_action_boundary=boundary,
                dispatchers={kind: world.dispatch for kind in ('click', 'double_click', 'type', 'keypress', 'scroll')},
                dispatch_result_verifier=lambda result, *_: result == 'applied')
            return computer
        loop = SemanticExecutionLoopV2(contract, authority=authority, selected_model=model, capabilities=caps,
            consumption_check=lambda reply, frame: bool(acknowledged_frame_delivery(world.binding, reply, frame)),
            computer_factory=factory)
        original_event = loop._event
        def event(name, **values):
            if name == 'goal_satisfied':
                report['intermediate_completions'].append({'goal': loop.active_goal.to_dict(),
                    'state': world.snapshot(), 'at': time.time()})
                print('GOAL', config['name'], loop.active_goal.goal_id, flush=True)
            return original_event(name, **values)
        loop._event = event
        report['result'] = loop.run(world.window['hwnd'])
    except Exception as exc:
        report.update(error=type(exc).__name__, reason=str(exc), traceback=traceback.format_exc(),
            contract_generation=getattr(exc, 'generation', report.get('contract_generation')))
    finally:
        if authority:
            report.update(observations=authority.observation_diagnostics,
                entailment=authority.entailment.diagnostics, rejected_claims=authority.rejected_claims)
        if model:
            report.update(model_calls=model.calls, exact_model_replies=[m['content'] for m in model.messages if m['role']=='assistant'])
        if computer:
            computer.close()
        report.update(oracle=world.oracle(), dispatches=world.dispatches, frame_states=world.frames,
            finished_at=time.time())
        success = report.get('result', {}).get('terminal_state') == 'success_verified'
        report['passed'] = success and report['oracle']['correct']
        report['false_success'] = success and not report['oracle']['correct']
        report['source_after'] = checkpoint()
        provider.release_ephemeral_conversation(world.binding['conversation_id'])
        release_media_owner(world.binding['conversation_id'])
        persist()
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kind', choices=['steam', 'holdouts'], required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cases', type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit('Refusing to overwrite a campaign')
    initial = checkpoint()
    if args.kind == 'steam':
        cases = steam_cases()
    else:
        if not args.cases:
            raise SystemExit('Frozen unseen cases required')
        envelope = json.loads(args.cases.read_text(encoding='utf-8'))
        if not envelope.get('steam_green_checkpoint') or len(envelope['cases']) != 6:
            raise SystemExit('Holdout ordering checkpoint missing')
        cases = envelope['cases']
    run = {'kind': args.kind, 'source_before': initial, 'harness_hashes': harness_hashes(),
        'cases_frozen_at': time.time(), 'cases': cases, 'results': {}, 'physical_input': 0,
        'semantic_fixture_injection': False, 'native_WGC_proof': False}
    save(args.output/'campaign.json', run)
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    provider = ChatGPTAccountProvider(client=AppServerClient(runtime_partition='wor296-'+hashlib.sha256(str(args.output.resolve()).encode()).hexdigest()[:16],
        compact_logs_on_startup=False))
    try:
        provider.list_models(force=True)
        for config in cases:
            checkpoint()
            if harness_hashes() != run['harness_hashes']:
                raise RuntimeError('FROZEN_HARNESS_CHANGED_STOP')
            print('CASE', config['name'], flush=True)
            report = run_case(provider, config, initial['route'], args.output/config['name'])
            run['results'][config['name']] = {'passed': report['passed'], 'false_success': report['false_success'],
                'reason': report.get('result', {}).get('reason', report.get('reason')), 'report': str(args.output/config['name']/'report.json')}
            save(args.output/'campaign.json', run)
            print('RESULT', config['name'], run['results'][config['name']], flush=True)
            if not report['passed']:
                run['stopped_for_classification'] = config['name']
                break
    finally:
        provider.shutdown()
        run['source_after'] = checkpoint()
        run['harness_unchanged'] = harness_hashes() == run['harness_hashes']
        run['raw_internal_pass_count'] = sum(r['passed'] for r in run['results'].values())
        run['independent_claim_audit_required'] = True
        save(args.output/'campaign.json', run)


if __name__ == '__main__':
    main()
