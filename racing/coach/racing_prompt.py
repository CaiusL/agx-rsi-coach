"""Small, source-bound evidence packets for Racing model calls."""

import json


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def fields(row, *keys):
    return {key: row[key] for key in keys if key in row}


def optional(rows, byte_budget):
    """Keep complete evidence sections, in priority order, within the budget."""
    selected = {}
    for name, value in rows:
        if value:
            packet = {**selected, name:value}
            if len(compact_json(packet).encode()) <= byte_budget:
                selected = packet
    return selected


def evidence(state, focus, store):
    from coach import racing_catalog, racing_execution, racing_pace, racing_reference, racing_rules

    public = racing_reference._public(focus)
    trace = focus.get('training') or {}
    facts = racing_rules.facts_for(focus)
    pace = public.get('pace_comparison') or {}
    references = (pace.get('references') or [])[:2]
    seats = {focus.get('seat'), public.get('winner_seat'), *(r.get('seat') for r in references)}
    own_seat = str(focus.get('seat'))
    audit = racing_execution.current(focus, store)
    compact_audit = racing_execution.compact(audit, focus) if audit else {}
    catalog = racing_catalog.evidence(focus, audit)
    eligible = catalog.get('eligible') or []
    matrix = state.get('racing_sim_baseline') or {}
    cases = matrix.get('distance_cases') or []
    failures = [fields(r, 'track', 'profile', 'completed_laps', 'end', 'first_event', 'min_road_m')
                for r in cases if not r.get('clean') or (r.get('completed_laps') or 0) < 4]
    last_screen = state.get('racing_mac_result') or {}
    verdict = fields(last_screen, 'change', 'status', 'reason', 'scope', 'test_target') if last_screen.get('match_id') == focus.get('match_id') else {}
    if verdict and (sector := last_screen.get('sector_screen')):
        verdict['exercised'] = sector['exercised']
        verdict['passages'] = [fields(r,'profile','lap','changed_calls','gain_s') for r in sector['passages'][:4]]
    coverage = last_screen.get('coverage') or {}
    if verdict and coverage:
        verdict['matrix'] = {'cases':coverage.get('cases'), 'failures':(coverage.get('failures') or [])[:3]}
    core = {
        'match':fields(focus, 'match_id', 'seat', 'status', 'rank'),
        'played_AGX':fields(trace, 'status', 'version_id', 'source_hash'),
        'result':fields(facts, 'track_id', 'race_status', 'classified', 'classification_reason', 'final_position',
                        'completed_laps', 'winner_completed_laps', 'classification_required_laps', 'finish_time_s',
                        'qualifying_s', 'dry_compound_rule', 'wet_race'),
        'weather':(public.get('weather_by_phase') or {}).get('race'),
        'incidents':(public.get('our_incidents') or [])[:2],
        'retirements':[fields(r, 'phase', 'reason', 'tick') for r in (facts.get('retirements') or [])[:2]],
        'winner_flag':racing_pace.winner_flag(focus),
        'local_matrix':{'measured':len(cases), 'finish_or_damage_failures':len(failures), 'examples':failures[:3]},
    }
    rejected = [fields(r,'change','status','reason','hypothesis','test_target','sector_failures')
                for r in (state.get('racing_sim_attempts') or [])
                if r.get('test_target') and r.get('baseline_sha256') == trace.get('source_hash')
                and (r.get('scope') or '').split(':')[0] == (facts.get('track_id') or racing_reference._track(focus))
                and r.get('status') in ('sector_regression','coverage_failed','target_untested',
                                        'sector_not_improved','repeated_failed_edit')]
    extra = optional([
        ('latest_race_damage',matrix.get('latest_official_damage')),
        ('skip_failed_sector_ideas', rejected[-3:]),
        ('same_distance_pace', [fields(r, 'position', 'seat', 'same_public_design', 'pit_entries',
                                      'same_lap_crossings', 'largest_section_deficits') for r in references]),
        ('execution', {'status':audit.get('status'), 'action_mismatches':audit.get('action_mismatches'),
                       'sectors':[fields(r, 'station_m', 'regime', 'context', 'speed_mean_mps', 'target_mean_mps',
                                          'limiter_calls') for r in (compact_audit.get('sectors') or [])[:5]],
                       'sector_wetness_by_zero_based_lap':[
                           {**r,'wetness':[round(w,4) for w in r['wetness']]}
                           for r in compact_audit.get('sector_weather', [])[:9]]} if audit else {}),
        ('pit', {own_seat:(public.get('pit_timeline_by_seat') or {}).get(own_seat, [])[:3]}),
        ('eligible_catalog', {name:catalog['entries'][name] for name in eligible[:2]}),
        ('public_builds', [r for r in public.get('public_designs', []) if r.get('seat') in seats]),
        ('previous_test',verdict),
        ('recent_official_results',[fields(r, 'match_id','scope','position','laps','damage_retirement',
                                          'trial_exercised') for r in (state.get('racing_official_feedback') or [])[-3:]]),
        ('recent_local_attempts',[fields(r, 'change','status','reason','hypothesis','exercised','test_target')
                                  for r in (state.get('racing_sim_attempts') or [])[-3:]]),
    ], 5_200)
    return ('RACING EVIDENCE. Paired controls and Mac trials measure local effects. Official results measure race outcomes. '
            'Damage needs a reproduced cause. The upload still requires 18 clean full-race cases.\n'+compact_json({**core, **extra}))


def awareness_record(store):
    from coach import awareness

    row = awareness.read('racing', store)
    priorities = [fields(p, 'area', 'hypothesis', 'confidence', 'status') for p in (row.get('priorities') or [])[:3]]
    summary = fields(row, 'source_match_id', 'selected_priority', 'phase', 'current_change')
    return ('Prior hypotheses to reassess against the current result.\n' + compact_json(optional([
        ('record',summary), ('priorities',priorities),
        ('validation',fields(row.get('validation') or {}, 'accepted_locally', 'reasons', 'validation_kind')),
    ], 1_300)))


def completion_context(ledger):
    awareness = ledger.get('completion_awareness') or {}
    keys = ('match_id','track','wet','race_status','classified','completed_laps',
            'winner_completed_laps','classification_required_laps','classification_reason','dry_compound_rule')
    failure = ledger.get('latest_failure') or {}
    return {
        **fields(awareness,'objective','consecutive_nonfinishes'),
        'latest_failure':{**fields(failure,*keys),
                          'retirements':[fields(r,'phase','reason','tick') for r in (failure.get('retirements') or [])[:2]]},
        'same_track_weather_finisher':fields(awareness.get('same_track_weather_finisher') or {},*keys),
        'recent_same_track':[fields(r,*keys) for r in (awareness.get('recent_same_track') or [])[:2]],
    }


def setup_messages(book, report, ledger):
    from coach.prompts import RACING_CARD

    instruction = (
        'Test one legal setup field or one coupled tyre and stop schedule. Preserve all other values. '
        'Return one JSON object with strategy (complete book) and experiment. experiment requires '
        'lever, why_this_lever, dry_hypothesis, wet_hypothesis, uncertainty and simulation_effect_s:null. '
        'Use a new name and a thesis tied to the measured result. Keep dry compound obligations and '
        'state a real-match falsifier. A hypothesis needs evidence, with local outcomes still to test. '
        'If no distinct test is supported, return decision need_evidence or no_change and a concrete reason.'
    )
    if ledger.get('car_exploration_due'):
        instruction += ' Choose a setup field from: ' + ', '.join(ledger['eligible_car_fields']) + '.'
    if ledger.get('survival_priority'):
        match = (ledger.get('latest_failure') or {}).get('match_id')
        instruction += (f' For completion recovery on match {match}, add experiment.completion with source_match_id, '
                        'hypothesis, pace_tradeoff, falsifier and cross_track_risk.')
    return [
        {'role':'system','content':RACING_CARD.split('Lower rank is better',1)[0]+instruction},
        {'role':'user','content':'Exact baseline strategy:\n'+compact_json(book)+'\n'+report},
    ]
