"""Original bad account proposal, real same-model review and bounded repair."""
import hashlib
import json
from pathlib import Path
import secrets
import sys
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[2]
OUT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))

def main():
    from osia.chatgpt_account.app_server_client import AppServerClient
    from osia.chatgpt_account.provider import ChatGPTAccountProvider
    from osia.goal_contract_v2_repair import propose_execution_contract_v2
    from osia.main import _resolve_desktop_chat_route_binding
    original=json.loads((OUT/'metamorphic-final-5.json').read_text(encoding='utf-8'))['cases']['fr_outcome_partial']
    raw=original['generation']['attempts'][0]['proposal']
    route=_resolve_desktop_chat_route_binding()
    token='dependency-review-'+secrets.token_hex(8)
    binding={**route,'conversation_id':token,'request_id':token+'-request','turn_id':token+'-turn'}
    path=OUT/'dependency-original-repair.json'
    if path.exists(): raise SystemExit('Refusing to replace a replay')
    files={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'osia').rglob('*.py')}
    provider=ChatGPTAccountProvider(client=AppServerClient(runtime_partition='wor296-dependency-review',compact_logs_on_startup=False))
    provider.list_models(force=True)
    class ReplayedProposal:
        first=True
        def complete(self,**kwargs):
            if self.first:
                self.first=False
                return SimpleNamespace(status='completed',turn_id='recorded-original-proposal',model_rerouted=False,
                    effective_model_id=route['model_id'],text=json.dumps(raw))
            return provider.complete(**kwargs)
        def release_ephemeral_conversation(self,*args): return provider.release_ephemeral_conversation(*args)
    report={'original_proposal':raw,'source_before':files,'physical_input':0,'first_proposal_replayed':True}
    try:
        contract,provenance=propose_execution_contract_v2(ReplayedProposal(),root_objective=original['objective'],
            model=route['model_id'],execution_binding=binding,authoritative_context={'required_application':'generic'})
        report.update(contract=contract.to_dict(),generation=provenance['generation'],
            passed=[g.goal_id for g in contract.goals]==['goal_2','goal_1'] and provenance['generation']['repair_count']==1)
    except Exception as exc:
        report.update(passed=False,error=str(exc),generation=getattr(exc,'generation',None))
    finally:
        provider.shutdown()
        report['source_unchanged']=all(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==v for p,v in files.items())
        path.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('passed','source_unchanged','physical_input')}))

if __name__=='__main__': main()
