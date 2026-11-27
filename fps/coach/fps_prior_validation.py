"""Verify earlier measured gains without treating archived summaries as replay."""
import hashlib
import json
from coach import training, match_retention
from coach.fps_evaluation import VERSION
from coach.validation_inputs import evaluator_fingerprint


def retained_gain(result,draft,baseline_id,baseline_code,baseline_book):
    """Keep an exact prior measured gain when a new trace is neutral and safe.

    Raw retention need not erase a completed evaluation. Reconstruct its cache
    identity from archived checksums; a summary alone cannot approve anything.
    """
    reasons=result.get('reasons') or []
    neutral=('No demonstrated behavior change:', 'No measured gain in ', 'Combat-focused revision needs ')
    prior=(draft.get('comparisons') or {}).get('baseline') or {}
    if (result.get('ok') or result.get('calls',0)<=0 or result.get('regressions') or
            any(result.get('runtime_errors') or []) or not reasons or
            any(not r.startswith(neutral) for r in reasons) or
            draft.get('validation_stage')!='offline_experiment' or
            prior.get('baseline_id')!=baseline_id or not prior.get('ok') or
            prior.get('evaluation_version')!=VERSION or not prior.get('gains') or
            prior.get('regressions') or not match_retention.latest_only(training.STORE)):
        return result
    key=prior.get('corpus_hash') or ''
    if len(key)!=64 or any(c not in '0123456789abcdef' for c in key):return result
    try:
        saved=json.loads((training.STORE/'behavior'/f'{key}.json').read_text())
        traces=saved.get('traces') or []
        if (not saved.get('ok') or saved.get('regressions') or not saved.get('gains') or
                saved.get('evaluation_version')!=VERSION or len(traces)!=1 or
                saved.get('corpus_hash')!=key):return result
        name=traces[0]['trace']
        mid,seat_suffix=name.rsplit('-seat',1);seat=int(seat_suffix.removesuffix('.jsonl'))
        archived=match_retention.archived('fps',mid,training.STORE)
        if not archived:return result
        metadata=match_retention._read_markdown(archived)
        summary=next(r for r in metadata.get('training_summaries',[]) if r.get('match_id')==mid and r.get('seat')==seat)
        raw,_=training.paths('fps',mid,seat)
        payload=json.dumps([VERSION,draft.get('optimization_goal','balanced'),True,[],
            draft['code'],draft['strategy'],baseline_code,baseline_book,[(str(raw),summary['sha256'])]],sort_keys=True)
        expected=hashlib.sha256(payload.encode()+evaluator_fingerprint().encode()).hexdigest()
        if expected!=key:return result
    except (OSError,ValueError,KeyError,TypeError,StopIteration):return result
    return {**result,'ok':True,'status':'offline_retained_gain','reasons':[],
        'gains':saved['gains'],'latest_trace_gains':result.get('gains') or [],
        'prior_validation':{'match_id':mid,'calls':saved.get('calls'),'corpus_hash':key,
                            'gains':saved['gains'],'identity_verified':True},
        'warning':'Latest trace shows no regression but no new measured gain. The gain belongs to an exact cached '
                  'prior source/baseline/evaluator pair, verified using archived trace checksums. '
                  'Historical raw inputs were removed; this is not a historical rerun or a predicted match improvement.'}


