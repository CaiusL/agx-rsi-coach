"""Replay-verified migration of the selected policy's data encoding only."""
import copy
from datetime import datetime,timezone
import hashlib


def refresh(state):
    from coach import continuous,fps_peek_zones,fps_evaluation,training,validate,series,release
    from coach.loop import draft_id
    from coach.round_control import reservation
    if reservation(state):return False
    selected=continuous.working(state) or {}
    if not selected.get('ready') or not selected.get('code'):return False
    code=fps_peek_zones.migrate_source(selected['code'])
    if code==selected['code']:return False
    if selected.get('id')!=draft_id(selected):raise ValueError('Selected FPS source/book changed before asset migration')
    attempt=state.get('release_attempt') or {}
    if attempt.get('outcome') not in (None,'complete','failed'):return False
    focus=(state.get('B' if state.get('phase')=='play_B' else 'A') or {}).get('last') or {}
    if (focus.get('training') or {}).get('status')!='verified':return False
    ok,report=validate.check('fps',code,selected['strategy'])
    if not ok:raise ValueError('FPS asset migration functional validation failed: '+report)
    ok,replay=training.check_replay('fps',code,selected['strategy'],focus)
    if not ok:raise ValueError('FPS asset migration replay failed: '+replay)
    parity=fps_evaluation.assess(code,selected['strategy'],selected['code'],selected['strategy'],focus)
    if not parity.get('calls') or parity.get('changed_actions') or any(parity.get('runtime_errors') or [1]) or parity.get('regressions'):
        raise ValueError('FPS asset migration did not establish recorded-action parity')
    baseline=state.get('B' if state.get('phase')=='play_B' else 'A') or {}
    assessment=fps_evaluation.assess(code,selected['strategy'],baseline['code'],baseline['strategy'],focus)
    if not assessment.get('ok'):raise ValueError('FPS asset migration release comparison failed: '+str(assessment.get('reasons')))
    updated=copy.deepcopy(selected)
    updated.update(code=code,revision=int(selected.get('revision') or 0)+1,at=datetime.now(timezone.utc).isoformat(),
        ready=True,upload_requested=False,behavior_assessment=assessment,
        report=report+'\n'+replay+'\n'+fps_evaluation.report(assessment),
        validation_stage='offline_experiment',match_validated=False,
        harness_revision={'parent_draft_id':selected['id'],'kind':'numeric_asset_transport',
            'basis_match_id':focus['match_id'],'recorded_action_parity_calls':parity['calls'],
            'previous_code_sha256':hashlib.sha256(selected['code'].encode()).hexdigest(),
            'code_sha256':hashlib.sha256(code.encode()).hexdigest()})
    for key in ('uploaded_id','active_from','release_files','series_version','series_id'):updated.pop(key,None)
    updated['id']=draft_id(updated);series.stamp(state,updated)
    if state.get('counted_series'):updated['release_files']=release.prepare('fps',state,updated)
    # The failed/frozen round remains immutable. Carry the repaired package forward.
    if (state.get('session') or {}).get('status') in ('uploaded','upload_failed','settling','ready','missed_window'):
        state['next_draft']=updated
    else:state['draft']=updated
    return True
