"""Small, source-bound evidence packets for Racing model calls."""

import hashlib
import json
import re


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


RETRIEVAL_VERSION = 'racing-context-v2'
RETRIEVAL_RULE = (
    'Need context? Return ONLY {"decision":"inspect","references":["source:NAME"]} (1-4 refs). '
    'List source via index:source:1, find literal symbols via search:source:TERM, read exact lines via '
    'range:NAME:START-END (1-based, up to 60 lines/3000 bytes), or use listed source parts. '
    'Read-only archive, not filesystem tools; only planned names may be edited. '
    'Use index:official:1, index:experiments:1 or champion:strategy for evidence. '
    'current_race_reference identifies the current record; append :fields to list its concrete field references. '
    'Copy evidence references from the catalogs, rather than inventing field names. '
    'Respect context_lookups_remaining; request new detail, not repeats. '
    'At zero lookups return the required final JSON, or need_evidence with a concrete reason.'
)
PACK_FRACTIONS = (.90, .75, .55, 0)


def prompt_usage(cfg, messages, output_tokens):
    from coach import omlx
    payload = omlx.request_payload(cfg, cfg.omlx_model, messages, output_tokens)
    return omlx.racing_usage(cfg, payload, len(omlx.racing_wire(payload)))


def pack(cfg, instructions, required, optional_items, output_tokens, *, fraction=.90):
    """Fit complete evidence records in relevance order after the mandatory packet."""
    from coach import omlx

    def messages(packet):
        return [{'role': 'system', 'content': instructions}, {'role': 'user', 'content': compact_json(packet)}]

    packet = dict(required)
    request = messages(packet)
    usage = prompt_usage(cfg, request, output_tokens)
    if issue := omlx.racing_budget_issue(cfg, usage):
        raise omlx.OmlxPromptBudgetError('Mandatory Racing context cannot fit. ' + issue)
    byte_target = int(getattr(cfg, 'racing_prompt_byte_limit', omlx.RACING_PROMPT_BYTE_LIMIT) * fraction)
    context = usage['context_tokens']
    token_target = (int((context - output_tokens - omlx.RACING_CONTEXT_MARGIN) * fraction)
                    if context is not None else None)
    for section, reference, value in optional_items:
        section_data = packet.get(section, {})
        # Source samples add no information when the full definition is present.
        if section == 'source' and reference.count(':') == 2 and reference.rsplit(':', 1)[0] in section_data:
            continue
        if section == 'source' and reference.count(':') == 1:
            section_data = {key: old for key, old in section_data.items() if not key.startswith(reference + ':')}
        proposed = {**packet, section: {**section_data, reference: value}}
        proposed_request = messages(proposed)
        payload = omlx.request_payload(cfg, cfg.omlx_model, proposed_request, output_tokens)
        wire_bytes = len(omlx.racing_wire(payload))
        if wire_bytes > byte_target:
            continue
        if token_target is not None:
            proposed_usage = omlx.racing_usage(cfg, payload, wire_bytes)
            tokens = proposed_usage['input_tokens']
            if tokens is None:
                tokens = proposed_usage['estimated_input_tokens']
            if tokens > token_target:
                continue
        packet, request = proposed, proposed_request
    return request


def source_records(sources):
    """Keep full definitions retrievable by stable references and numbered source blocks."""
    from coach import racing_validation
    lookup = {}
    indexes = {}
    for name, source in sources.items():
        ref = 'source:' + name
        lines = source.splitlines()
        parts = []
        chunk = []
        size = 0
        for line in lines:
            length = len(line.encode('utf-8')) + 1
            if chunk and size + length > 3_000:
                parts.append('\n'.join(chunk))
                chunk, size = [], 0
            chunk.append(line)
            size += length
        if chunk:
            parts.append('\n'.join(chunk))
        references = [f'{ref}:{number}' for number in range(1, len(parts) + 1)]
        indexes[name] = {'signature': lines[0] if lines else '', 'sha256': racing_validation.sha(source.encode('utf-8')),
                         'lines': len(lines), 'parts': references}
        lookup[ref] = source if len(parts) == 1 else indexes[name]
        lookup.update(zip(references, parts))
    # Compact, paginated discovery is always addressable even if the packer
    # omits the optional method/module indexes. Source identifiers are not paths.
    entries = [(f'source:{name}', {
        'signature': index['signature'][:120], 'lines': index['lines'],
        'parts': len(index['parts']), 'sha256': index['sha256'],
    }) for name, index in sorted(indexes.items())]
    for offset in range(0, max(1, len(entries)), 10):
        page = offset // 10 + 1
        lookup[f'index:source:{page}'] = {
            'entries': dict(entries[offset:offset + 10]),
            'next': f'index:source:{page + 1}' if len(entries) > offset + 10 else None,
        }
    return indexes, lookup


def official_summary(row, *, current=False):
    summary = fields(row, 'match_id', 'date', 'seat', 'track', 'weather', 'rules_version', 'race_status',
                     'field_size', 'classified', 'complete', 'completed_laps', 'winner_laps', 'position', 'qualifying_position',
                     'qualifying_s', 'starting_position', 'field_best_qualifying_s', 'race_time_s',
                     'winner_time_s', 'winner_normalized_deficit', 'incidents', 'damage', 'pit_stops',
                     'traffic_exposure')
    summary['race_weather'] = fields(row.get('race_weather') or {}, 'start', 'end', 'start_wetness', 'end_wetness')
    summary['package'] = fields(row.get('package') or {}, 'bundle_sha256', 'version_id', 'draft_id') or None
    summary['retirements'] = [fields(item, 'reason', 'phase', 'tick') for item in (row.get('retirements') or [])[:2]]
    if current:
        summary.update(fields(row, 'analysis_schema', 'source_sha256', 'trace_sha256'))
    return summary


def champion_summary(parent):
    from coach import racing_validation
    return {'bundle_sha256': parent['bundle_sha256'], 'source_sha256': racing_validation.sha(parent['code'].encode()),
            'draft_id': parent.get('id'),
            'strategy': {key: value for key, value in parent['strategy'].items()
                         if key not in ('thesis', 'map_profiles', 'weather_profiles')}}


def relevance(row, track, weather, parent):
    scope = row.get('scope') or row
    package = row.get('package') or {}
    return (track is not None and scope.get('track') == track,
            weather is not None and scope.get('weather') == weather,
            parent is not None and parent in (row.get('parent_sha256'), package.get('bundle_sha256')),
            str(row.get('date') or row.get('created_at') or ''))


def ranked(records, track, weather, parent):
    """Prefer same-track and same-weather records, then the exact champion branch."""
    return sorted(reversed(list(records)), key=lambda row: relevance(row, track, weather, parent), reverse=True)


def adverse_official(research, track, weather, parent, current):
    prior = ranked(research.get('official', {}).values(), track, weather, parent)
    relevant = (row for row in prior if row['match_id'] != current
                and (relevance(row, track, weather, parent)[0] or relevance(row, track, weather, parent)[2])
                and (row.get('complete') is False or row.get('retirements')))
    return [fields(official_summary(row), 'match_id', 'track', 'weather', 'race_status', 'completed_laps',
                   'winner_laps', 'retirements', 'package') for row in list(relevant)[:2]]


def adverse_summary(performance, track=None, weather=None):
    cases = performance.get('cases') or []
    flagged = [case for case in cases if case.get('warnings') or case.get('simulated_regression')
               or (case.get('confidence') or {}).get('status') == 'evaluator_mismatch']
    relevant = next((case for case in ranked(flagged, track, weather, None)), None)
    if relevant is None:
        if performance.get('status') not in ('functional_failure', 'investigate'):
            return None
        return fields(performance, 'status', 'reason')
    return {'status': performance.get('status'), 'adverse_cases': len(flagged),
            'case': {**fields(relevant, 'track', 'weather', 'warnings', 'simulated_regression'),
                     'confidence': (relevant.get('confidence') or {}).get('status'),
                     'before': fields(relevant.get('before') or {}, 'end', 'completed_laps'),
                     'after': fields(relevant.get('after') or {}, 'end', 'completed_laps')}}


def register_race(lookup, row):
    """Expose fields already present in this authorized record, with bounded catalogs."""
    ref = f"race:{row['match_id']}"
    lookup[ref] = row
    entries = []
    for name, value in sorted(row.items()):
        if not isinstance(name, str) or re.fullmatch(r'[A-Za-z_]\w*', name, re.ASCII) is None:
            continue
        field_ref = f'{ref}:{name}'
        lookup[field_ref] = value
        entries.append((field_ref, {'type': type(value).__name__}))
    for offset in range(0, max(1, len(entries)), 12):
        page = offset // 12 + 1
        catalog_ref = f'{ref}:fields' + (f':{page}' if page > 1 else '')
        lookup[catalog_ref] = {
            'entries': dict(entries[offset:offset + 12]),
            'next': f'{ref}:fields:{page + 1}' if len(entries) > offset + 12 else None,
        }
    return ref


def evidence_records(research, track, weather, parent_sha, *, current=None):
    """Provide compact nearby records plus a lookup for deeper retained evidence."""
    optional_items, lookup, adverse = [], {}, {}
    official = ranked(research.get('official', {}).values(), track, weather, parent_sha)
    trials = ranked(research.get('experiments', {}).values(), track, weather, parent_sha)
    indexes = {'official': {}, 'experiments': {}}

    def add(section, ref, value, row):
        optional_items.append((relevance(row, track, weather, parent_sha), (section, ref, value)))

    for row in official:
        # Use the separately catalogued simulation history rather than duplicating it in each race.
        ref = register_race(lookup, row)
        if row['match_id'] != current:
            add('official_history', ref, official_summary(row), row)
            indexes['official'][ref] = fields(row, 'track', 'weather', 'race_status', 'date')
    for row in trials:
        identifier = row['id']
        ref = 'experiment:' + identifier
        performance = row.get('performance') or {}
        lookup[ref] = {key: value for key, value in row.items()
                       if key not in ('performance', 'artifact', 'functional', 'release_files')}
        if row.get('functional'):
            lookup[f'{ref}:functional'] = row['functional']
        plan = row.get('plan') or {}
        indexes['experiments'][ref] = {**fields(row, 'scope', 'verdict'), **fields(plan, 'objective')}
        add('experiment_history', ref, {
            **fields(row, 'scope', 'verdict', 'changes', 'official_matches', 'parent_sha256', 'rejection_category'),
            **({'lesson': str(row['lesson'])[:350]} if row.get('lesson') else {}),
            **fields(plan, 'objective', 'hypothesis', 'mechanism')}, row)
        if performance:
            sim_ref = 'simulation:' + identifier
            indexes['experiments'][ref]['simulation'] = sim_ref
            case_refs = {f'{sim_ref}:{number}': case for number, case in enumerate(performance.get('cases') or [], 1)}
            lookup[sim_ref] = {**{key: value for key, value in performance.items() if key not in ('cases', 'traffic')},
                               'case_references': {ref: fields(case, 'track', 'weather', 'warnings')
                                                   for ref, case in case_refs.items()}}
            if performance.get('traffic'):
                lookup[sim_ref]['traffic_reference'] = sim_ref + ':traffic'
                lookup[sim_ref + ':traffic'] = performance['traffic']
            lookup.update(case_refs)
            summary = adverse_summary(performance, track, weather)
            if summary and len(adverse) < 3:
                adverse[sim_ref] = summary
            elif summary is None:
                add('simulation', sim_ref, fields(performance, 'status', 'window', 'planned_cases', 'reason'), row)
    for kind, rows in indexes.items():
        entries = list(rows.items())
        for offset in range(0, max(1, len(entries)), 12):
            page = offset // 12 + 1
            lookup[f'index:{kind}:{page}'] = {'entries': dict(entries[offset:offset+12]),
                'next': f'index:{kind}:{page+1}' if len(entries) > offset+12 else None}
    return [item for _, item in sorted(optional_items, key=lambda pair: pair[0], reverse=True)], lookup, adverse



_SOURCE_NAME = r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*'
_RANGE = re.compile(rf'range:({_SOURCE_NAME}):([1-9]\d*)-([1-9]\d*)', re.ASCII)
_SOURCE_REF = re.compile(rf'source:({_SOURCE_NAME})', re.ASCII)


def _source_text(name, lookup):
    """Return only the canonical source already bound to this parent snapshot."""
    value = lookup.get('source:' + name)
    if isinstance(value, str):
        return value, hashlib.sha256(value.encode('utf-8')).hexdigest()
    if isinstance(value, dict):
        parts = value.get('parts')
        if isinstance(parts, list) and parts and all(isinstance(lookup.get(part), str) for part in parts):
            return '\n'.join(lookup[part] for part in parts), value.get('sha256')
    return None


def _source_range(ref, lookup):
    match = _RANGE.fullmatch(ref)
    if match is None:
        return None
    name, first, last = match.groups()
    name = name.removeprefix('Driver.')
    text = _source_text(name, lookup)
    if text is None:
        return None
    source, digest = text
    lines = source.splitlines()
    start, end = int(first), int(last)
    if not 1 <= start <= end <= len(lines) or end - start + 1 > 60:
        return None
    block = '\n'.join(lines[start - 1:end])
    if len(block.encode('utf-8')) > 3000:
        return None
    return {'reference': 'source:' + name, 'sha256': digest, 'start_line': start,
            'end_line': end, 'total_lines': len(lines), 'source': block}


def _source_search(term, lookup):
    """Literal, bounded search over source records, with usable read references."""
    if not 1 <= len(term) <= 80 or not term.strip() or not term.isprintable():
        return None
    needle = term.casefold()
    hits = []
    for ref in sorted(lookup):
        match = _SOURCE_REF.fullmatch(ref)
        if match is None:
            continue
        name = match.group(1)
        text = _source_text(name, lookup)
        if text is None:
            continue
        lines = text[0].splitlines()
        for number, line in enumerate(lines, 1):
            index = line.casefold().find(needle)
            if index < 0:
                continue
            if len(hits) == 10:
                return {'query': term, 'hits': hits, 'truncated': True}
            # A preview is not an edit anchor. Retrieve exact source via read.
            hits.append({'reference': ref, 'line': number,
                         'preview': line[max(0, index - 50):index + 120],
                         'read': f'range:{name}:{number}-{number}'})
    return {'query': term, 'hits': hits, 'truncated': False}


def available_references(lookup, reference=''):
    """Return real discovery references, without exposing unrelated paths or records."""
    if isinstance(reference, str) and reference.startswith('race:'):
        race = ':'.join(reference.split(':')[:2])
        if race + ':fields' in lookup:
            return [race + ':fields']
    return [ref for ref in ('index:source:1', 'index:official:1', 'index:experiments:1', 'champion:strategy')
            if ref in lookup]


def resolve_requests(references, lookup):
    """Resolve each authorized reference independently; a bad sibling loses no data."""
    if not isinstance(references, list) or not 1 <= len(references) <= 4:
        return {}, [{'reason': 'Use a list of 1-4 references.', 'available': available_references(lookup)}]
    details, errors = {}, []
    for ref in references:
        if not isinstance(ref, str) or len(ref) > 100 or not ref.isprintable():
            errors.append({'reason': 'Use a printable reference of at most 100 characters.',
                           'available': available_references(lookup)})
            continue
        if ref.startswith('source:Driver.'):
            ref = 'source:' + ref.removeprefix('source:Driver.')
        elif ref.startswith('range:Driver.'):
            ref = 'range:' + ref.removeprefix('range:Driver.')
        # Older instructions used FIELD as a placeholder. Treat that spelling
        # as discovery, never as an invented race field or filesystem path.
        if ref.startswith('race:') and ref.endswith(':FIELD') and ref[:-5] + 'fields' in lookup:
            ref = ref[:-5] + 'fields'
        if ref in lookup:
            details[ref] = lookup[ref]  # False, zero and null are valid evidence.
            continue
        elif ref.startswith('range:'):
            value = _source_range(ref, lookup)
        elif ref.startswith('search:source:'):
            value = _source_search(ref.removeprefix('search:source:'), lookup)
        else:
            value = None
        if value is None:
            errors.append({'reference': ref, 'reason': 'Unknown or invalid reference; use a listed ref or smaller range.',
                           'available': available_references(lookup, ref)})
        else:
            details[ref] = value
    return details, errors


def resolve_references(references, lookup):
    """Strict compatibility wrapper for callers that require the whole request."""
    details, errors = resolve_requests(references, lookup)
    return None if errors else details
