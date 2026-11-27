"""Separate executable compatibility from uncertain strategy measurements.

Strict remains available for other installations. The local operator may opt
each game into experimental admission; this never changes measured outcomes.
"""
from functools import wraps
import json
from pathlib import Path

from coach.config import ROOT

VERSION=3
HARD_FPS=frozenset(('syntax','import','init','strategy','runtime','action_keys','package_integrity','fps_peek_preservation',
                   'fps_mirage_seat2_obstruction','moving_contact_cadence','fps_ct_hold_baseline','fps_peek_preaim_baseline'))


def mode(game):
    try:value=json.loads((ROOT/'state/validation-policy.json').read_text())
    except (OSError,ValueError):return 'strict'
    games=value.get('games') if isinstance(value,dict) else None
    return 'experimental' if isinstance(games,dict) and games.get(game)=='experimental' else 'strict'


def experimental(game):return mode(game)=='experimental'


def view(game):
    selected=mode(game)
    requirements=['source/package integrity','import/init/API contract','legal finite actions',
                  'runtime compatibility on available verified inputs','platform/round authorization']
    if game=='fps':requirements.extend(('peek preservation on model-written candidates',
                                        'Mirage Seat 2 obstruction replay on packaged candidates',
                                        'approved CT hold replay on map-plan candidates'))
    return {'version':VERSION,'mode':selected,'behavioral_checks_blocking':selected!='experimental',
            'hard_requirements':requirements,
            'advisory':['fixture tactics and numeric thresholds','simulated regressions','no measured gain',
                        'incumbent simulation ranking','unavailable behavioral evidence'],
            'note':'Experimental eligibility does not establish an improvement. Keep raw warnings and validate the hypothesis in official matches.'}


def allows_behavior(game,result):
    return experimental(game) or bool(result.get('ok'))


def annotated(game,result):
    return {**result,'admission':{'allowed':allows_behavior(game,result),'policy':mode(game),
            'measurements_passed':bool(result.get('ok')),'performance_verified':False}}


def functional(payload,game):
    if not experimental(game):return bool(payload.get('ok')),str(payload.get('report') or '')
    checks=payload.get('checks') or [];hard=[];warnings=[]
    headline=('API/runtime checks, Mirage Seat 2 replay and selected FPS peek preservation block'
              if game=='fps' else 'API/runtime checks block')
    lines=['EXPERIMENTAL ADMISSION: '+headline+'. Other tactical fixtures are advisory.']
    for row in checks:
        required=(row['name'] in HARD_FPS or row['name'].startswith('action_contract_') if game=='fps' else
                  row['name'] in ('driver_api','driver_runtime','driver_action_contract') or row['name'].startswith('driver_bind_'))
        if required:
            hard.append(row);prefix='PASS' if row['ok'] else 'FAIL'
        else:
            if not row['ok']:warnings.append(row)
            prefix='NOTE' if row['ok'] else 'WARN'
        lines.append(f"{prefix} {row['name']}: {row.get('detail','')}")
    if not hard:return False,'FAIL contract_validation: No API/runtime checks returned'
    lines.append(f"Contract checks: {sum(bool(r['ok']) for r in hard)}/{len(hard)}; advisory warnings: {len(warnings)}. Performance remains unverified.")
    return all(r['ok'] for r in hard),'\n'.join(lines)


def replay(game,code,book,focus):
    from coach import training
    try:
        ok,report=training.check_replay(game,code,book,focus)
        if not ok and experimental(game):
            try:facts=json.JSONDecoder().raw_decode(report.split('recorded_inputs:',1)[1].lstrip())[0]
            except (IndexError,ValueError,TypeError):facts={}
            # A caught exception followed by a legal fallback action does not
            # violate the engine API. Preserve it as a diagnostic, not a crash.
            if (facts.get('calls',0)>0 and facts.get('swallowed_errors',0)>0 and
                    facts.get('exceptions')==0 and facts.get('invalid_returns')==0 and
                    not any(facts.get(k) for k in ('error','wrong_track_calls','unbound_active_calls'))):
                return True,'WARN recorded_inputs: '+json.dumps(facts)+'\nLegal fallback actions returned; caught exceptions remain advisory diagnostics.'
        return ok,report
    except training.EvidenceUnavailable as exc:
        if not experimental(game):raise
        return True,'WARN recorded_inputs_unavailable: '+str(exc)+' Real-input compatibility is UNKNOWN; this is an experimental trial.'


def driver_allowed(result):
    if not experimental('racing'):return bool(result.get('ok'))
    facts=result.get('facts') or {}
    return not any(facts.get(k,0) for k in ('exceptions','invalid_returns','unbound_active_calls','wrong_track_calls'))


def assess_driver(*args):
    from coach import racing_driver,training
    try:return racing_driver.assess(*args)
    except training.EvidenceUnavailable as exc:
        if not experimental('racing'):raise
        return {'ok':False,'status':'evidence_unavailable','reasons':[str(exc)],'facts':{},'compatibility':'unknown'}


def selection(game,result):
    if not experimental(game):return result
    return {'ok':True,'status':'experimental_trial','match_validated':False,'improvement_verified':False,
            'reasons':[],'advisory_decision':result,'warnings':result.get('reasons') or [],'admission_policy':mode(game)}


def instruction(game):
    if not experimental(game):return ''
    protected=(' The Mirage Seat 2 obstruction replay and FPS peek-preservation checks are required on '
               'model-written drafts.' if game=='fps' else
               ' For racing, protect the car first. Reject a candidate that still leaves the road in the damage incident '
               'or makes contact with a car or wall. Count pace gains only after clearing the incident.')
    return ('CURRENT OPERATOR-SELECTED EXPERIMENTAL ADMISSION POLICY. This supersedes older instructions '
            'that require a local numeric gain, fixture threshold, per-case non-regression, or incumbent simulator victory before trying a strategy. '
            'Treat behavioral tests as fallible diagnostics: explain warnings, do not optimize merely to satisfy them. '
            'A new mechanism outside the supplied measurements is allowed; give a source-grounded hypothesis, why it addresses '
            'the real match, and a falsifier observable in the next match. Numeric predictions and selecting an existing measurement '
            'are optional; never invent a measured baseline. Preserve executable API/package integrity and valid finite actions. '
            'A valid trial is not a proven improvement. Follow the current user objective and persisted plan; do not cycle unrelated '
            'tactics merely because the last simulator score was neutral. Retain warnings for the next diagnosis.'+protected)


def prompt(game=None):
    def decorate(function):
        @wraps(function)
        def wrapped(*args,**kwargs):
            selected=game or kwargs.get('game') or (args[0] if args else None)
            messages=function(*args,**kwargs);text=instruction(selected)
            if text:
                messages=[dict(m) for m in messages]
                if messages and messages[0].get('role')=='system':messages[0]['content']+='\n\n'+text
                else:messages.insert(0,{'role':'system','content':text})
            return messages
        return wrapped
    return decorate
