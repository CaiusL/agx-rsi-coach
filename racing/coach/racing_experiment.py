"""Evidence-driven Racing strategy research on the existing worker and release path."""

import ast
from datetime import datetime, timezone
import json
from statistics import median
import time

from coach import improvement_plan, racing_driver, racing_pace, racing_prompt, racing_reference, racing_strategy, racing_validation
from coach import release, series, training
from coach.bundle import build
from coach.omlx import OmlxError, OmlxPromptBudgetError, OmlxTransportError, chat_json

SCHEMA = 1
STATE_KEY = 'racing_research'
AUTHORSHIP_CONTRACT = 'racing-exact-authoring-v5'
DIAGNOSIS_LOOKUP_LIMIT = 4
AUTHORSHIP_FAILURES = ('authorship', 'parse', 'contract')
ARTIFACT_FIELDS = frozenset(('methods', 'edits', 'parameters', 'helpers', 'modules'))
ARTIFACT_METADATA = frozenset(('name', 'decision', 'reason', 'thesis', 'evidence', 'notes',
                              'attribution', 'scope_note', 'scope_justification', 'references'))
OBJECTIVES = ('reliability', 'qualifying', 'race pace', 'sector losses', 'damage', 'braking',
              'cornering', 'acceleration', 'racing line', 'traffic', 'car setup', 'tyres',
              'pit strategy', 'energy', 'weather', 'launch')


def now():
    return datetime.now(timezone.utc).isoformat()


def data(state):
    return state.setdefault(STATE_KEY, {'official': {}, 'experiments': {}, 'champions': [], 'by_condition': {}})


def applies(draft):
    return (draft.get('racing_research') or {}).get('schema') == SCHEMA


def weather_profile(weather):
    start, end, peak = (weather.get(key) for key in ('start_wetness', 'end_wetness', 'peak_wetness'))
    if racing_pace.number(start) and racing_pace.number(end):
        if end - start >= .1:
            return 'wetting'
        if start - end >= .1:
            return 'drying'
    if not racing_pace.number(peak):
        return None
    if peak >= .95:
        return 'saturated'
    return 'wet' if peak >= .5 else 'damp' if peak > .05 else 'dry'


def official_record(focus, baseline=None, identity=None):
    public = racing_reference._public(focus)
    facts = public.get('our_result') or {}
    if focus.get('status') != 'succeeded' or not facts or not focus.get('match_id'):
        return None
    weather = public.get('weather_by_phase') or {}
    track = (public.get('track') or {}).get('id')
    field = public.get('field_results') or {}
    winner_seat = public.get('winner_seat')
    winner = field.get(str(winner_seat)) or {}
    qualifying = [row['qualifying_s'] for row in field.values() if racing_pace.number(row.get('qualifying_s'))]
    own_qual = facts.get('qualifying_s')
    own_grid = facts.get('starting_position')
    laps, target = facts.get('completed_laps'), facts.get('winner_completed_laps')
    complete = (facts.get('race_status') == 'finished' and facts.get('classified') is True and laps >= target
                if type(laps) is int and type(target) is int and facts.get('race_status') in ('finished', 'running', 'retired', 'disqualified')
                else None)
    race_time = facts.get('finish_time_s')
    winner_time = winner.get('finish_time_s') or facts.get('winner_time_s')
    normal = (race_time / winner_time - 1 if complete and racing_pace.number(race_time)
              and racing_pace.number(winner_time) and winner_time > 0 else None)
    seat = str(focus.get('seat'))
    race_weather = weather.get('race') or {}
    qual_weather = weather.get('qualifying') or {}
    return {'match_id': focus['match_id'], 'date': focus.get('created_at'), 'seat': focus.get('seat'), 'track': track,
            'weather': weather_profile(race_weather), 'race_weather': race_weather, 'qual_weather': qual_weather,
            'rules_version': public.get('rules_version'), 'field_size': len(field) or None,
            'field': [{'seat': int(key) if str(key).isdigit() else key, 'position': row.get('final_position'),
                       'qualifying_s': row.get('qualifying_s'), 'laps': row.get('completed_laps'),
                       'race_time_s': row.get('finish_time_s')} for key, row in field.items()],
            'position': facts.get('final_position'), 'starting_position': own_grid,
            'qualifying_position': facts.get('qualifying_position'), 'qualifying_s': own_qual,
            'field_best_qualifying_s': min(qualifying) if qualifying else None,
            'race_status': facts.get('race_status'), 'classified': facts.get('classified'),
            'complete': complete, 'completed_laps': laps, 'winner_laps': target, 'race_time_s': race_time,
            'winner_time_s': winner_time, 'winner_name': public.get('winner_name'), 'winner_normalized_deficit': normal,
            'incidents': facts.get('incidents'), 'damage': public.get('our_damage'),
            'retirements': facts.get('retirements'), 'pit_stops': facts.get('pit_stops'),
            'pit_timeline': (public.get('pit_timeline_by_seat') or {}).get(seat),
            'lap_events': facts.get('race_laps_seen'),
            'lap_segments': (public.get('race_control_line_segments_by_seat') or {}).get(seat),
            'pace_comparison': public.get('pace_comparison'),
            'race_telemetry': ((public.get('telemetry_by_seat_and_phase') or {}).get(seat) or {}).get('race'),
            'energy_modes': facts.get('ers_modes'), 'energy_minimum_mj': facts.get('ers_soc_min'),
            'own_incident_events': public.get('our_incidents'), 'traffic_exposure': public.get('traffic_exposure'),
            'package': identity, 'analysis_schema': public.get('schema'),
            'trace_sha256': (focus.get('training') or {}).get('sha256'), 'source_sha256': racing_validation.sha(baseline['code'].encode()) if baseline else None}


def comparison(challenger, baseline, objective=None, *, minimum=2, margin=.005):
    """Separate supported effects from conflicting and context-mismatched results."""
    def comparable(row):
        wet = row.get('race_weather') or {}
        traffic = row.get('traffic_exposure') or {}
        observed, exposed = traffic.get('observed_s'), traffic.get('station_proximity_s')
        traffic_band = (sum(exposed / observed >= bound for bound in (.15, .5))
                        if racing_pace.number(observed) and observed > 0 and racing_pace.number(exposed) else None)
        grid = row.get('starting_position')
        return (row.get('track'), row.get('weather'), row.get('winner_laps'), row.get('rules_version'),
                wet.get('start'), wet.get('end'), row.get('field_size'), traffic_band,
                (grid - 1) // 4 if type(grid) is int and grid > 0 else None)

    def grouped(rows):
        groups = {}
        for row in rows:
            key = comparable(row)
            if all(key[:4]) and row.get('complete') is not None and row.get('match_id'):
                groups.setdefault(key, {})[row['match_id']] = row
        return groups

    def times(rows, qualifying=False):
        values = []
        for row in rows:
            if qualifying:
                own, best = row.get('qualifying_s'), row.get('field_best_qualifying_s')
                if (weather_profile(row.get('qual_weather') or {}) and racing_pace.number(own)
                        and racing_pace.number(best) and best > 0):
                    values.append(own / best - 1)
            elif racing_pace.number(row.get('winner_normalized_deficit')):
                values.append(row['winner_normalized_deficit'])
        return values

    trials_by_context, parents_by_context = grouped(challenger), grouped(baseline)
    groups = []
    for key in sorted(trials_by_context, key=str):
        trials = list(trials_by_context[key].values())
        parents = list(parents_by_context.get(key, {}).values())
        result = {'context': list(key), 'challenger_matches': [r['match_id'] for r in trials],
                  'champion_matches': [r['match_id'] for r in parents], 'verdict': 'inconclusive',
                  'limitations': 'Comparisons retain uncertainty from opponent strength and unmeasured traffic.'}
        groups.append(result)
        peak = [row.get('race_weather', {}).get('peak_wetness') for row in parents + trials]
        peak = [value for value in peak if racing_pace.number(value)]
        if not parents or (peak and max(peak) - min(peak) > .15):
            result['reason'] = 'No comparable champion sample under these conditions.'
            continue
        sufficient = min(len(trials), len(parents)) >= minimum
        before, after = [sum(r['complete'] for r in rows) / len(rows) for rows in (parents, trials)]
        result.update(champion_completion=before, challenger_completion=after)
        if before != after:
            if after == 1 and before < 1:
                result.update(metric='completion', direction='improvement')
            elif before == 1 and sum(not row['complete'] for row in trials) >= minimum:
                result.update(metric='completion', direction='regression')
            else:
                result['reason'] = 'Mixed completion outcomes.'
        elif after == 1:
            counts = [[row['incidents'] for row in rows if type(row.get('incidents')) is int]
                      for rows in (parents, trials)]
            complete_incidents = all(len(values) == len(rows) for values, rows in zip(counts, (parents, trials)))
            if complete_incidents and min(counts[1]) > max(counts[0]):
                result.update(metric='incidents', direction='regression')
            else:
                for qualifying in (False, True) if objective in ('qualifying', 'qualifying pace') else (False,):
                    if qualifying:
                        conditions = {weather_profile(row.get('qual_weather') or {}) for row in parents + trials}
                        if None in conditions or len(conditions) != 1:
                            continue
                    prior, tested = times(parents, qualifying), times(trials, qualifying)
                    if len(prior) != len(parents) or len(tested) != len(trials):
                        continue
                    result.update(champion_deficit=median(prior), challenger_deficit=median(tested),
                                  metric='field_normalized_qualifying_time' if qualifying else 'winner_normalized_race_time')
                    if min(tested) - max(prior) >= margin:
                        result['direction'] = 'regression'
                        break
                    if (min(prior) - max(tested) >= margin and complete_incidents
                            and median(counts[1]) <= median(counts[0])):
                        result['direction'] = 'improvement'
                        break
        if result.get('direction') == 'improvement':
            result['verdict'] = 'confirmed_improvement' if sufficient else 'provisionally_supported'
        elif result.get('direction') == 'regression':
            result['verdict'] = 'rejected' if sufficient else 'provisional_regression'
        else:
            result.setdefault('reason', 'Overlapping outcomes or incomplete measurements.')
    return groups


def champion(state):
    return (state.get(STATE_KEY) or {}).get('champion') or {}


def research_parent(state, focus=None):
    """Resolve the monitored version's exact played ZIP for Racing research."""
    if 'racing_monitor_upload' not in state:
        return champion(state), None
    from coach import monitor_accounts
    focus = improvement_plan.focus(state) if focus is None else focus
    played = series.played_identity('racing', focus)
    if reason := monitor_accounts.baseline_issue(state, 'racing', played or {}):
        return {}, reason
    if focus.get('status') != 'succeeded' or not racing_reference._public(focus):
        return {}, 'Waiting for the monitored Racing replay and verified race results.'
    _, parent, identity = racing_reference.played_parent(state, focus)
    if not identity:
        return {}, ('Waiting for the exact Racing ZIP. Save the original archive as '
                    f"state/releases/by-sha256/{played['bundle_sha256']}.zip.")
    return parent, None


def observe(state, focus, *, bootstrap=True):
    """Attribute official results before evaluating a challenger against its parent."""
    old = state.get(STATE_KEY) or {}
    if focus.get('status') != 'succeeded' or not racing_reference._public(focus):
        return False
    previous = old.get('official', {}).get(focus.get('match_id')) or {}
    trace = focus.get('training') or {}
    prior_identity = previous.get('package') or {}
    if (old.get('champion') and prior_identity and prior_identity.get('version_id') == trace.get('version_id')
            and prior_identity.get('bundle_sha256') == trace.get('source_hash')
            and all(prior_identity.get(key) == focus.get(key) for key in ('account_id', 'agent_id'))
            and previous.get('analysis_schema') == (focus.get('public_analysis') or {}).get('schema')
            and previous.get('trace_sha256') == trace.get('sha256')):
        return False
    replay, baseline, identity = racing_reference.played_parent(state, focus)
    row = official_record(replay, baseline if identity else None, identity)
    if not row:
        return False
    if old.get('official', {}).get(row['match_id']) == row and (old.get('champion') or not (identity and bootstrap)):
        return False
    if not identity and old.get('official', {}).get(row['match_id'], {}).get('package'):
        return False  # Retention can remove an export after attribution was verified.
    book = data(state)
    book['official'][row['match_id']] = row
    previous_latest = book['official'].get(book.get('last_official_id')) or {}
    if not previous_latest.get('date') or str(row.get('date') or '') >= previous_latest['date']:
        book['last_official_id'] = row['match_id']
    if not identity:
        return True
    bundle_sha = identity['bundle_sha256']
    current = champion(state)
    if not current and bootstrap:
        book['champion'] = {**baseline, 'verdict': 'provisional', 'evidence': [row['match_id']]}
        book['champions'].append({**book['champion'], 'promoted_at': now()})
        current = book['champion']
    _evaluate_outcomes(state, bundle_sha)
    return True


def _evaluate_outcomes(state, observed_sha):
    book = data(state)
    current = champion(state)
    settings = policy(state)
    official = {}
    for row in book['official'].values():
        if package := row.get('package'):
            official.setdefault(package['bundle_sha256'], []).append(row)
    for experiment in book['experiments'].values():
        candidate_sha = experiment.get('bundle_sha256')
        parent_sha = experiment.get('parent_sha256')
        if observed_sha not in (candidate_sha, parent_sha) or not (experiment.get('functional') or {}).get('ok'):
            continue
        if (experiment.get('performance') or {}).get('status') == 'functional_failure':
            continue
        trials = official.get(candidate_sha, [])
        parents = official.get(parent_sha, [])
        if publications := experiment.get('publications'):
            trials = [row for row in trials if any(series.matches_publication(row['package'], publication)
                                                  for publication in publications.values())]
        if source := experiment.get('played_parent'):
            if source.get('account_id'):
                if not publications:
                    continue
                parents = [row for row in parents if series.matches_publication(row['package'], source)]
                trials = [row for row in trials if row['package'].get('account_id') == source['account_id']]
        if not trials:
            continue
        experiment['official_matches'] = [row['match_id'] for row in trials]
        scope = experiment['scope']
        relevant = [row for row in trials if scope['track'] in (None, row['track'])
                    and scope['weather'] in (None, row['weather'])]
        groups = comparison(relevant, parents, experiment['plan']['objective'].lower(),
                            minimum=settings['minimum_comparable_races'], margin=settings['promotion_margin'])
        positive = [group for group in groups if group.get('direction') == 'improvement']
        negative = [group for group in groups if group.get('direction') == 'regression']
        supported = [group for group in positive if group['verdict'] == 'confirmed_improvement']
        supported_contexts = len({tuple(group['context'][:2]) for group in supported})
        required = settings['shared_promotion_contexts'] if not any(scope.values()) else 1
        experiment.update(official_comparison=groups, lineage_status='current_parent' if parent_sha == current.get('bundle_sha256')
                          else 'promoted' if candidate_sha == current.get('bundle_sha256') else 'stale_parent')
        if negative and not positive and any(group['verdict'] == 'rejected' for group in negative):
            experiment.update(verdict='rejected', lesson='Comparable official outcomes regressed.')
            if candidate_sha == current.get('bundle_sha256'):
                book['rollback_review'] = {'experiment_id': experiment['id'], 'bundle_sha256': parent_sha,
                                           'reason': experiment['lesson']}
            continue
        if not negative and positive:
            experiment['verdict'] = 'officially_supported' if supported_contexts >= required else 'provisionally_supported'
            experiment['lesson'] = 'Comparable results support the hypothesis. Additional evidence is needed for promotion.'
        else:
            experiment.update(verdict='inconclusive', lesson='Official evidence is incomplete, mixed or confounded.')
        if positive:
            positive_contexts = {tuple(group['context'][:2]) for group in positive}
            warnings = [case for case in (experiment.get('performance') or {}).get('cases', [])
                        if (case.get('track'), case.get('weather')) in positive_contexts
                        and case.get('simulated_regression')]
            if warnings:
                experiment['evaluator_disagreement'] = 'Official improvement conflicts with simulated regression in the same context.'
        if candidate_sha == current.get('bundle_sha256'):
            if not negative and supported_contexts >= required:
                experiment['verdict'] = 'confirmed_improvement'
            continue
        if experiment['verdict'] != 'officially_supported':
            continue
        if predates_rollback(book, experiment):
            experiment.update(lineage_status='rolled_back_lineage',
                              lesson='Official evidence remains available. This branch predates the latest champion rollback.')
            continue
        if parent_sha != current.get('bundle_sha256'):
            experiment['lesson'] = 'Official evidence supports this branch against its original parent. Rebase or integrate it before promotion.'
            continue
        for result in trials:
            trace = result['package']
            focus = {'match_id': result['match_id'], 'seat': result.get('seat'), 'status': 'succeeded',
                     **{key: trace[key] for key in ('account_id', 'agent_id') if trace.get(key)},
                     'training': {'status': 'verified', 'game': 'racing', 'match_id': result['match_id'],
                                  'seat': result.get('seat'), 'version_id': trace['version_id'],
                                  'source_hash': trace['bundle_sha256']}}
            _, archived, binding = racing_reference.played_parent(state, focus)
            if binding and binding['bundle_sha256'] == candidate_sha:
                break
        else:
            experiment['lesson'] = 'Official results support promotion. The exact played snapshot is unavailable.'
            continue
        snapshot = {**archived, 'verdict': 'confirmed_improvement', 'parent_sha256': parent_sha,
                    'experiment_id': experiment['id'], 'evidence': experiment['official_matches'], 'promoted_at': now()}
        book['champion'] = current = snapshot
        book['champions'].append(snapshot)
        for group in supported:
            track, weather, *_ = group['context']
            book['by_condition'][f'{track}:{weather}'] = candidate_sha
        experiment.update(verdict='confirmed_improvement', lineage_status='promoted',
                          lesson='Comparable official outcomes support promotion.')



def recover_champion(state):
    pending = (state.get(STATE_KEY) or {}).get('rollback_review')
    if not pending:
        return False
    from coach.round_control import reservation
    if reservation(state):
        return False
    research = data(state)
    rejected = research['experiments'].get(pending['experiment_id']) or {}
    if rejected.get('bundle_sha256') != champion(state).get('bundle_sha256'):
        research.pop('rollback_review', None)
        return True
    try:
        stage_rollback(state, pending['bundle_sha256'])
    except (OSError, TypeError, ValueError) as exc:
        reason = str(exc)
        if pending.get('blocker') == reason:
            return False
        pending['blocker'] = reason
        return True
    research['rollback']['reason'] = pending['reason']
    research.pop('rollback_review', None)
    return True


def ready(state):
    """Use the default evidence-driven workflow once an official record is present."""
    focus = improvement_plan.focus(state)
    public = racing_reference._public(focus)
    return ('racing_monitor_upload' in state or bool((state.get(STATE_KEY) or {}).get('champion')
            or (public.get('our_result') or {}).get('race_status')))


class RacingContextError(OmlxTransportError):
    """Bounded context retrieval failed before a strategy could be judged."""
    kind = 'context_retrieval'
    retryable = False

    def __init__(self, detail, *, lookup_errors=None, available_references=None):
        super().__init__('Racing context retrieval blocked: ' + detail)
        self.lookup_errors = lookup_errors or []
        self.available_references = available_references or []


def _ask(cfg, label, instructions, required, optional, lookup, max_tokens, *, lookup_limit=2):
    """Service read-only source/evidence requests without spending strategy attempts."""
    if not 1 <= lookup_limit <= 6:
        raise ValueError('Racing context lookup limit must be between 1 and 6')
    instructions = instructions + ' ' + racing_prompt.RETRIEVAL_RULE
    required = {**required, 'context_lookups_remaining': lookup_limit}
    seen = set()
    fraction_index = 0
    lookup_errors = []

    def feedback(packet, errors):
        # Diagnostics must not displace previously accepted exact anchors or
        # convert an unfit optional lookup into a hard prompt-budget failure.
        clean = {key: value for key, value in packet.items()
                 if key not in ('context_lookup_error', 'context_lookup_errors')}
        if not errors:
            return clean
        message = errors[0]['reason']
        for extra in ({'context_lookup_error': message, 'context_lookup_errors': errors},
                      {'context_lookup_error': message}, {}):
            updated = {**clean, **extra}
            try:
                racing_prompt.pack(cfg, instructions, updated, [], max_tokens, fraction=0)
            except OmlxPromptBudgetError:
                continue
            return updated
        # The original required packet was already checked by pack. A genuine
        # change in the provider's mandatory context budget must still surface.
        racing_prompt.pack(cfg, instructions, clean, [], max_tokens, fraction=0)
        return clean

    for lookup_number in range(lookup_limit + 1):
        last_error = None
        for index in range(fraction_index, len(racing_prompt.PACK_FRACTIONS)):
            messages = racing_prompt.pack(cfg, instructions, required, optional, max_tokens,
                                          fraction=racing_prompt.PACK_FRACTIONS[index])
            signature = tuple(message['content'] for message in messages)
            if signature in seen:
                continue
            seen.add(signature)
            try:
                reply = chat_json(cfg.omlx_url, cfg.omlx_model, messages, cfg.omlx_key, timeout=360,
                                  max_tokens=max_tokens, think=False, label=label, repair_format=True)
                fraction_index = index
                break
            except OmlxPromptBudgetError as exc:
                if not exc.repackable:
                    raise
                last_error = exc
        else:
            raise OmlxPromptBudgetError(
                f'Racing could not repack this request into a distinct usable prompt. {last_error or ""}'.strip())
        if reply.get('decision') != 'inspect':
            return reply
        if lookup_number == lookup_limit:
            raise RacingContextError('lookup allowance exhausted without a final answer. '
                                     'The current strategy job and evidence were retained.',
                                     lookup_errors=lookup_errors,
                                     available_references=racing_prompt.available_references(lookup))
        details, lookup_errors = racing_prompt.resolve_requests(reply.get('references'), lookup)
        old = required.get('requested_detail', {})
        updated = {key: value for key, value in required.items()
                   if key not in ('context_lookup_error', 'context_lookup_errors')}
        updated['context_lookups_remaining'] = lookup_limit - lookup_number - 1
        for ref, value in details.items():
            if ref in old:
                lookup_errors.append({'reference': ref,
                    'reason': 'Requested detail is already present; return final JSON or request new detail.'})
                continue
            proposed = {**updated, 'requested_detail': {**updated.get('requested_detail', {}), ref: value}}
            try:
                # Fit each reference separately: one oversized record must not
                # discard a valid sibling or any earlier exact source anchor.
                racing_prompt.pack(cfg, instructions, proposed, [], max_tokens, fraction=0)
            except OmlxPromptBudgetError:
                lookup_errors.append({'reference': ref,
                    'reason': 'Requested detail exceeds the prompt budget; use a narrower source range or record field.',
                    'available': racing_prompt.available_references(lookup, ref)})
            else:
                updated = proposed
        required = feedback(updated, lookup_errors)
    raise AssertionError('Racing context lookup loop did not terminate')


def _plan(parent, proposal):
    if proposal.get('decision') in ('need_evidence', 'no_change'):
        if not isinstance(proposal.get('reason'), str) or not proposal['reason'].strip():
            raise ValueError('Specify which evidence is missing or why the opportunity is not actionable')
        return {key: proposal[key] for key in ('decision', 'reason')}
    fields = ('objective', 'problem', 'hypothesis', 'mechanism', 'falsifier')
    if not all(isinstance(proposal.get(key), str) and proposal[key].strip() for key in fields):
        raise ValueError('Supply an objective, observed problem, hypothesis, mechanism and falsifier')
    if not isinstance(proposal.get('evidence'), list) or not proposal['evidence'] or not all(
            isinstance(item, str) and item.strip() for item in proposal['evidence']):
        raise ValueError('Ground the objective in specific supplied evidence')
    scope = racing_strategy.scope(proposal.get('track'), proposal.get('weather'))
    chosen = {}
    for key, allowed in (('methods', racing_strategy.available_methods(parent['code'])),
                         ('parameters', racing_strategy.CONDITION_FIELDS if any(scope.values()) else racing_strategy.PARAMETERS)):
        values = proposal.get(key) or []
        if not isinstance(values, list) or any(not isinstance(value, str) or value not in allowed for value in values):
            raise ValueError(f'Choose {key} from the allowed strategy scope')
        chosen[key] = list(dict.fromkeys(values))
    chosen.update(racing_strategy.extensions(parent['code'], proposal))
    if not (chosen['methods'] or chosen['parameters']):
        raise ValueError('Identify concrete editable parameters or methods')
    if sum(map(len, chosen.values())) > 1 and not str(proposal.get('scope_justification') or '').strip():
        raise ValueError('Explain why the coordinated changes test one hypothesis')
    result = {key: proposal[key][:800] for key in fields}
    result.update(decision='implement', **scope, **chosen, evidence=proposal['evidence'][:8],
                  scope_justification=str(proposal.get('scope_justification') or '')[:600])
    # Select shorter evaluation only for launch hypotheses with no other strategy target.
    if (proposal.get('measure') == 'launch' and proposal['objective'].strip().lower() == 'launch'
            and chosen['methods'] and not chosen['parameters']):
        result['measure'] = 'launch'
    return result


def memory(state, focus):
    research = state.get(STATE_KEY) or {}
    public = racing_reference._public(focus)
    track = (public.get('track') or {}).get('id')
    weather = weather_profile((public.get('weather_by_phase') or {}).get('race') or {})
    trials = list((research.get('experiments') or {}).values())
    relevant = [row for row in trials if row.get('scope', {}).get('track') in (None, track)
                and (weather is None or row.get('scope', {}).get('weather') in (None, weather))]
    return [{key: row.get(key) for key in ('id', 'plan', 'scope', 'verdict', 'lesson', 'official_matches', 'changes')}
            for row in relevant[-12:]]


def basis(cfg, state, focus, parent):
    from coach import racing_execution
    audit_status = racing_execution.current(focus or {}, release.STORE.parent).get('status')
    return racing_validation.sha(json.dumps([SCHEMA, parent['bundle_sha256'], focus.get('match_id'),
        (focus.get('public_analysis') or {}).get('schema'), (focus.get('training') or {}).get('sha256'),
        state.get('improvement_plan_generation', 0), getattr(cfg, 'omlx_model', None),
        AUTHORSHIP_CONTRACT, racing_validation.fingerprint(), policy(state)['callback_budget_ms'],
        'verified_replay' if audit_status == 'verified_replay' else None,
        [(row['match_id'], (row.get('package') or {}).get('bundle_sha256'), row.get('analysis_schema'))
         for row in list((state.get(STATE_KEY) or {}).get('official', {}).values())[-16:]],
        (state.get(STATE_KEY) or {}).get('calibration', [])], sort_keys=True).encode())


PROTECTED_CONTEXT = (
    'Use legal live observations and AGX rules. Preserve dispatcher, track binding, action and pit contracts, '
    'protected vehicle state, frozen assets and evaluator. Simulation is diagnostic. '
    'Keep official outcomes, simulated outcomes and unknown measurements distinct.'
)


def recent_authorship_failures(research, focus, parent):
    """Exact-parent authoring errors are not evidence of poor racing performance."""
    rows = [row for row in research.get('experiments', {}).values()
            if row.get('parent_sha256') == parent['bundle_sha256']
            and row.get('rejection_category') in AUTHORSHIP_FAILURES]
    rows.sort(key=lambda row: (row.get('source_match_id') == focus.get('match_id'),
                               row.get('created_at') or ''), reverse=True)
    return [{'experiment_id': row['id'], 'error': str(row.get('lesson') or '')[:400],
             'scope': {key: (row.get('plan') or {}).get(key, [])
                       for key in ('methods', 'parameters', 'helpers', 'modules')}}
            for row in rows[:3]]


def previous_context_failure(state):
    """Give the bounded worker recovery concrete feedback, not a blind replay."""
    failure = ((state or {}).get('research') or {}).get('context_recovery') or {}
    if not failure:
        return None
    errors = []
    for error in (failure.get('lookup_errors') or [])[:4]:
        if isinstance(error, dict):
            errors.append({key: str(error[key])[:160] for key in ('reference', 'reason') if key in error})
    return {'error': str(failure.get('error') or '')[:400], 'lookup_errors': errors,
            'available_references': [ref[:100] for ref in (failure.get('available_references') or [])[:8]
                                     if isinstance(ref, str)],
            'instruction': 'Use available references or a narrower field/range; do not repeat the failed lookup.'}


def diagnosis_context(state, focus, parent):
    from coach import racing_execution, racing_winner_ghosts
    research = data(state)
    result = research['official'].get(focus.get('match_id')) or official_record(focus) or {}
    track, weather = result.get('track'), result.get('weather')
    optional, lookup, adverse = racing_prompt.evidence_records(
        research, track, weather, parent['bundle_sha256'], current=result.get('match_id'))
    if result.get('match_id'):
        lookup[f"race:{result['match_id']}"] = result
    wrapper, source = racing_driver.unpack(parent['code'])
    methods = racing_strategy.available_methods(parent['code'])
    nodes = racing_driver.methods(source)
    modules, _ = racing_driver.package_support(parent['code'])
    # Read access is broader than edit access. Protected methods and dispatcher
    # bindings may be inspected without becoming authorized implementation keys.
    indexes, sources = racing_prompt.source_records({
        **{name: ast.unparse(node) for name, node in nodes.items()},
        **{'module.' + filename.removesuffix('.py'): body for filename, body in modules.items()},
        'module.agent': wrapper,
    })
    lookup.update(sources)
    lookup['champion:strategy'] = parent['strategy']
    current_ref = racing_prompt.register_race(lookup, result) if result else None
    if current_ref:
        lookup['current_race_reference'] = lookup[current_ref]
        if f'{current_ref}:fields' in lookup:
            lookup['current_race_reference:fields'] = lookup[f'{current_ref}:fields']
    previous = state.get('improvement_plan') or {}
    required = {
        'champion': racing_prompt.champion_summary(parent),
        'current_race': racing_prompt.official_summary(result, current=True) if result else None,
        'current_race_reference': current_ref,
        'current_objective': previous.get('objective') if previous.get('source_match_id') == focus.get('match_id') else None,
        'historical_discrepancy': racing_validation.PARKLAND_P9,
        'adverse_official': racing_prompt.adverse_official(research, track, weather, parent['bundle_sha256'], result.get('match_id')),
        'adverse_simulation': adverse,
        'objectives': OBJECTIVES,
        'methods': methods,
        'shared_parameters': sorted(racing_strategy.PARAMETERS),
        'condition_parameters': sorted(racing_strategy.CONDITION_FIELDS),
        'retained_evidence': {'official': len(research['official']), 'experiments': len(research['experiments'])},
        'package_budget': racing_validation.source_budget(parent),
        'recent_authorship_failures': recent_authorship_failures(research, focus, parent),
    }
    # Recovery guidance is useful, but must never make the original mandatory
    # contract exceed its budget. Keep each complete diagnostic field optional.
    leading = [('previous_context_failure', key, value)
               for key, value in (previous_context_failure(state) or {}).items()]
    audit = racing_execution.current(focus or {}, release.STORE.parent)
    if audit.get('status') == 'verified_replay':
        compact_audit = racing_execution.compact(audit, focus or {})
        lookup['current_race:execution_audit'] = compact_audit
        leading.append(('current_race_detail', 'execution_audit', racing_prompt.fields(
            compact_audit, 'status', 'calls', 'first_wet_race_elapsed_s', 'phases', 'sectors')))
    legacy = sorted(enumerate(state.get('racing_sim_attempts') or []),
                    key=lambda item: (item[1].get('baseline_sha256') == parent['bundle_sha256'],
                                      str(item[1].get('scope') or '').startswith(f'{track}:'), item[0]), reverse=True)
    for priority, (index, row) in enumerate(legacy):
        ref = f'simulation:legacy-{index}'
        lookup[ref] = row
        summary = racing_prompt.fields(row, 'change', 'status', 'reason', 'hypothesis')
        if (len(adverse) < 4 and row.get('status') in ('regression', 'coverage_failed', 'sector_regression',
                                                     'traffic_regression', 'damaged', 'unexplained_damage')
                and (row.get('baseline_sha256') == parent['bundle_sha256']
                     or str(row.get('scope') or '').startswith(f'{track}:'))):
            adverse[ref] = racing_prompt.fields(row, 'change', 'status', 'scope', 'reason')
        elif priority < 8:
            leading.append(('prior_local_attempts', ref, summary))
    pace = result.get('pace_comparison') or {}
    for index, row in enumerate((pace.get('references') or [])[:2]):
        leading.append(('current_race_detail', f'pace:{index}', racing_prompt.fields(
            row, 'seat', 'position', 'same_lap_crossings', 'largest_section_deficits', 'matched_section_passages')))
    if result.get('own_incident_events'):
        leading.insert(0, ('current_race_detail', 'incidents', result['own_incident_events'][:2]))
    if 'index:source:1' in sources:
        leading.append(('source_catalog', 'index:source:1', sources['index:source:1']))
    ghost = racing_winner_ghosts.catalog(release.STORE.parent)
    for row in [item for item in ghost.get('known_best', []) if item.get('track') == track][:3]:
        leading.append(('winner_reference', str(row.get('match_id') or len(leading)),
                        racing_prompt.fields(row, 'match_id', 'track', 'weather', 'laps', 'elapsed_s', 'label')))
    # Interleave official outcomes, experiment memory and simulation summaries; long histories cannot monopolize the prompt.
    groups = [[item for item in optional if item[0] == key]
              for key in ('official_history', 'experiment_history', 'simulation')]
    for index in range(12):
        for group in groups:
            if index < len(group):
                leading.append(group[index])
    return required, leading, lookup


def _propose_plan(cfg, state, focus, parent):
    required, optional, lookup = diagnosis_context(state, focus, parent)
    proposal = _ask(cfg, 'racing · official evidence diagnosis',
        PROTECTED_CONTEXT + ' Choose the biggest actionable weakness. Compare times only at equal race distance. '
        'Use related trials and avoid repeating failed mechanisms. Return JSON: decision implement, objective, problem, '
        'evidence (list), hypothesis, mechanism, falsifier, track and weather (null means shared), methods and parameters '
        '(name lists), and scope_justification for coordinated changes. Optional helpers name new Driver methods. '
        'Optional modules name new Python modules. Use distinct fresh rsi_ names across both lists and omit unused lists. '
        'Treat authorship errors as untested hypotheses, not adverse race results. After extension or dependency '
        'failures prefer the smallest supported change to existing methods/parameters; declare extensions only if necessary. '
        'Respect package_budget: scoped method edits add scoped_adapter_overhead_bytes plus a copy of each edited method body; '
        'when source headroom is tight, choose compact methods or parameters. Use measure launch only for launch-only work. '
        'Alternatively return need_evidence or no_change with reason.', required, optional, lookup, 3000,
        lookup_limit=DIAGNOSIS_LOOKUP_LIMIT)
    return _plan(parent, proposal)


def implementation_context(parent, plan, feedback, state=None, focus=None):
    wrapper, source = racing_driver.unpack(parent['code'])
    nodes = racing_driver.methods(source)
    methods = {}
    for name in plan['methods']:
        node = nodes[name]
        if not (plan.get('track') or plan.get('weather') or plan.get('measure') == 'launch'):
            _, node.body = racing_strategy.scoped_branches(node)
        methods[name] = ast.unparse(node)
    modules, _ = racing_driver.package_support(parent['code'])
    module_sources = {'module.' + filename.removesuffix('.py'): body for filename, body in modules.items()}
    indexes, lookup = racing_prompt.source_records(
        {**{name: ast.unparse(node) for name, node in nodes.items()}, **methods,
         **module_sources, 'module.agent': wrapper})
    lookup['champion:strategy'] = parent['strategy']
    repair_fields = ('accepted', 'reasons', 'selected_draft_id')
    required = {'champion': racing_prompt.champion_summary(parent), 'plan': plan,
                'method_index': {name: indexes[name] for name in methods},
                'artifact_contract': {
                    'exact_keys': {key: list(plan.get(key) or [])
                                   for key in ('methods', 'parameters', 'helpers', 'modules')},
                    'method_signatures': {name: f'{name}({ast.unparse(nodes[name].args)})' for name in methods},
                    'example': {
                        'name': 'Descriptive strategy name',
                        'methods': {name: f'def {name}({ast.unparse(nodes[name].args)}):\n    pass'
                                    for name in methods},
                        'parameters': {name: parent['strategy'].get(name, racing_strategy.RACING_A[name])
                                       for name in plan.get('parameters', [])},
                        'helpers': {name: f'def {name}(self):\n    pass' for name in plan.get('helpers', [])},
                        'modules': {name: 'def response():\n    pass' for name in plan.get('modules', [])},
                    },
                    'format': 'name string; methods/helpers/modules map names to source strings; parameters maps names to values',
                    'exact_edits': 'methods and edits may partition the planned method names, never overlap or add names',
                    'bindings': 'existing Driver methods, self.<declared helper>, <declared module>.<function>; math and np supplied',
                    'forbidden_names': sorted(racing_strategy.FORBIDDEN_NAMES),
                    'package_budget': racing_validation.source_budget(
                        parent,
                        scoped=bool(plan.get('track') or plan.get('weather') or plan.get('measure') == 'launch'),
                        methods=plan.get('methods') or (),
                    ),
                },
                'latest_repair': racing_prompt.fields(feedback[-1], *repair_fields) if feedback else None}
    optional = [('previous_context_failure', key, value)
                for key, value in (previous_context_failure(state) or {}).items()]
    complete = []
    for name, method in methods.items():
        ref = f'source:{name}'
        if len(indexes[name]['parts']) == 1:
            optional.append(('source', ref, method))
        else:
            first = indexes[name]['parts'][0]
            optional.append(('source', first, lookup[first]))
            complete.append(('source', ref, method))
    optional.extend(complete)
    if feedback[:-1]:
        optional.extend(('prior_repair', str(index), racing_prompt.fields(row, *repair_fields))
                        for index, row in enumerate(reversed(feedback[:-1])))
    callers = set()
    for body in methods.values():
        for node in ast.walk(ast.parse(body)):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'self':
                if node.attr in nodes and node.attr not in methods:
                    callers.add(node.attr)
            if isinstance(node, ast.Name) and 'module.' + node.id in module_sources:
                callers.add('module.' + node.id)
    optional.extend(('source_index', name, indexes[name]) for name in sorted(callers))
    # Give small direct dependencies proactively; larger dependencies remain
    # discoverable and retrievable through their canonical parts or ranges.
    for name in sorted(callers):
        ref = 'source:' + name
        if isinstance(lookup[ref], str):
            optional.append(('source', ref, lookup[ref]))
    book = parent['strategy']
    profiles = book.get('weather_profiles') or {}
    track, weather = plan.get('track'), plan.get('weather')
    required['selected_overrides'] = {
        'map': (book.get('map_profiles') or {}).get(track), 'weather': profiles.get(weather),
        'combined': profiles.get(f'{track}:{weather}') if track and weather else None,
    }
    if state is not None:
        research = data(state)
        current = (focus or {}).get('match_id')
        result = research['official'].get(current) or official_record(focus or {}) or {}
        evidence_track, evidence_weather = track or result.get('track'), weather or result.get('weather')
        rows, details, adverse = racing_prompt.evidence_records(
            research, evidence_track, evidence_weather, parent['bundle_sha256'], current=current)
        # Keep a repair attached to the exact preceding rejected implementation.
        # The bounded prompt packer may omit source, but it remains retrievable.
        if feedback:
            installed = state.get('improvement_plan') or {}
            prior = [row for row in research.get('experiments', {}).values()
                     if row.get('parent_sha256') == parent['bundle_sha256']
                     and row.get('plan_basis') == installed.get('basis')
                     and row.get('plan_started_at') == installed.get('created_at')
                     and row.get('job_id', state.get('_plan_job_id')) == state.get('_plan_job_id')
                     and isinstance(row.get('artifact'), dict)]
            prior.sort(key=lambda row: row.get('created_at') or '')
            if prior:
                rejected = prior[-1]
                ref = 'artifact:rejected:' + rejected['id']
                lookup[ref] = rejected['artifact']
                required['latest_repair']['rejected_artifact_ref'] = ref
                required['latest_repair']['failure_category'] = rejected.get('rejection_category')
                optional.append(('repair_artifact', ref, rejected['artifact']))
        if result:
            required['current_race'] = racing_prompt.official_summary(result, current=True)
            required['current_race_reference'] = racing_prompt.register_race(lookup, result)
        required['adverse_simulation'] = adverse
        required['adverse_official'] = racing_prompt.adverse_official(
            research, evidence_track, evidence_weather, parent['bundle_sha256'], current)
        required['historical_discrepancy'] = racing_validation.PARKLAND_P9
        # Method text outranks history in implementation. The full history remains available by reference.
        optional.extend(rows[:8])
        lookup.update(details)
    return methods, required, optional, lookup


class ImplementationContractError(OmlxError):
    pass


def normalize_method_edits(artifact, methods):
    if not isinstance(artifact, dict):
        raise ImplementationContractError('Implementation must return one JSON object.')
    if 'object' in artifact:
        inner = artifact['object']
        if not isinstance(inner, dict) or not inner.keys() & ARTIFACT_FIELDS:
            raise ImplementationContractError('The object wrapper must contain implementation fields.')
        outer = {key: value for key, value in artifact.items() if key != 'object'}
        conflicts = [key for key in inner.keys() & outer.keys() if inner[key] != outer[key]]
        if conflicts:
            raise ImplementationContractError(f'Conflicting inner and outer fields: {sorted(conflicts)}.')
        artifact = {**inner, **outer}
    if unknown := artifact.keys() - ARTIFACT_FIELDS - ARTIFACT_METADATA:
        raise ImplementationContractError(f'Unknown implementation fields: {sorted(unknown)}.')
    edits = artifact.get('edits')
    if edits is None:
        return {key: value for key, value in artifact.items() if key != 'edits'}
    replacements = artifact.get('methods', {})
    if not isinstance(edits, dict) or not isinstance(replacements, dict):
        raise ImplementationContractError('methods and edits must be JSON objects keyed by planned method names.')
    if overlap := set(edits) & set(replacements):
        raise ImplementationContractError(f'Return full methods or exact edits once per method. Overlap: {sorted(overlap)}')
    changed = dict(replacements)
    for name, blocks in edits.items():
        if name not in methods or not isinstance(blocks, list) or not blocks:
            raise ImplementationContractError(f'Exact edits must target a selected method: {name}; allowed={sorted(methods)}.')
        original = methods[name].splitlines()
        replacements = []
        for block in blocks:
            if (not isinstance(block, dict) or set(block) != {'before', 'after'} or not isinstance(block.get('before'), str)
                    or not block['before'].strip() or not isinstance(block.get('after'), str)):
                raise ImplementationContractError('An exact edit needs before source lines and replacement text.')
            before, after = (block[key].strip('\n').splitlines() for key in ('before', 'after'))
            matches = [index for index in range(len(original) - len(before) + 1)
                       if original[index:index + len(before)] == before]
            if len(matches) != 1 or matches[0] == 0 or before == after:
                raise ImplementationContractError(f'Before lines must uniquely match the supplied method body and change it. '
                                                  f'Method {name}: {len(matches)} matching anchors.')
            replacements.append((matches[0], len(before), after))
        end = len(original)
        for index, count, after in sorted(replacements, key=lambda item: item[0], reverse=True):
            if index + count > end:
                raise ImplementationContractError('Exact edit anchors must not overlap.')
            original[index:index + count] = after
            end = index
        changed[name] = '\n'.join(original)
    return {**{key: value for key, value in artifact.items() if key != 'edits'}, 'methods': changed}


def _implementation(cfg, parent, plan, feedback, state=None, focus=None):
    methods, required, optional, lookup = implementation_context(parent, plan, feedback, state, focus)
    artifact = _ask(cfg, 'racing · strategy implementation',
        PROTECTED_CONTEXT + ' Return one top-level JSON object in the shape of artifact_contract.example. '
        'Replace example source bodies and parameter values with your implementation. Follow exact_keys. '
        'Give a descriptive name when possible. Keep methods, parameters, helpers and modules at the top level. '
        'Each planned method must have one complete def string in methods or exact before/after blocks in edits. '
        'No extra or missing names, no nested lists for helpers/modules. Every declared helper must be a complete '
        'def with self first, referenced by the edited code; every declared module must contain only referenced plain defs. '
        'Call self.<helper> or <module>.<function>; do not import modules yourself. Preserve method signatures, '
        'units and caller state. No forbidden dependencies, including getattr/setattr; read only known legal fields. '
        'No files, global mutations or unauthorized methods. The harness installs scope guards and supplies math, np '
        'and declared module bindings. Preserve all planned keys on repair; correct the exact error from latest_repair. '
        'Use the canonical method source, not search previews or raw module indentation, for exact before/after anchors. '
        'Keep edits within artifact_contract.package_budget. '
        'Inspect source parts/ranges or the rejected artifact reference. Do not guess missing source.',
        required, optional, lookup, 12000,
        lookup_limit=6 if len(methods) > 1 or plan.get('helpers') or plan.get('modules') else 4)
    if (isinstance(artifact, dict) and artifact.get('decision') == 'need_evidence'
            and isinstance(artifact.get('reason'), str) and artifact['reason'].strip()):
        raise RacingContextError(artifact['reason'][:500],
                                 available_references=racing_prompt.available_references(lookup))
    return normalize_method_edits(artifact, methods)


def select(state, candidate, experiment, parent, *, preserve_frozen=False):
    """Select one functionally valid challenger while retaining its evaluation and lineage."""
    from coach import loop
    previous = state.get('draft') or {}
    candidate.update(ready=True, report=experiment['functional']['report'], at=now(),
                     revision=int(previous.get('revision') or 0) + 1,
                     source_match_id=experiment['source_match_id'],
                     validation_stage='locally_promising' if experiment['verdict'] == 'locally_promising' else 'functionally_valid',
                     match_validated=False, experiment=experiment['plan'],
                     played_parent=experiment.get('played_parent'),
                     racing_research={'schema': SCHEMA, 'experiment_id': experiment['id'],
                                      'parent_sha256': parent['bundle_sha256']})
    candidate['id'] = loop.draft_id(candidate)
    series.stamp(state, candidate)
    candidate['release_files'] = release.prepare('racing', state, candidate)
    if candidate['release_files']['bundle_sha256'] != experiment['bundle_sha256']:
        raise ValueError('Selected package differs from the validated archive')
    experiment.update(draft_id=candidate['id'], release_files=candidate['release_files'])
    destination = 'next_draft' if preserve_frozen and (state.get('session') or {}).get('release_snapshot') else 'draft'
    state[destination] = candidate
    return candidate


def improve(cfg, state, client, request_id=None, *, local_review=None):
    """Run a durable plan job. Official publication remains owned by the scheduler."""
    from coach import continuous, loop, upload_control

    def checkpoint():
        if local_review is None:
            loop.save_state('racing', state)
        else:
            continuous.write(local_review / 'checkpoint.json',
                             {'plan': state.get('improvement_plan'), 'result': state.get('manual_result')})

    if local_review is not None:
        if not upload_control.local_rsi_enabled('racing'):
            raise ValueError('Local Racing RSI is suspended.')
        client = None

    state['manual_review'] = True
    focus = improvement_plan.focus(state)
    if (focus.get('training') or {}).get('status') != 'verified' and client is not None:
        trace = training.read(client, 'racing', focus, background=True)
        if (trace or {}).get('status') == 'verified':
            focus['training'] = trace
    if local_review is None:
        observe(state, focus)
    parent, reason = (champion(state), None) if local_review is not None else research_parent(state, focus)
    if not parent:
        raise training.EvidenceUnavailable(reason or 'Waiting for a completed, attributed Racing replay and its exact archived ZIP.')
    key = basis(cfg, state, focus, parent)
    persisted = improvement_plan.matching(state, key)
    if holding(cfg, state, local_review=local_review is not None, parent=parent):
        raise training.EvidenceUnavailable((persisted or {}).get('reason') or 'Research budget used for this evidence.')
    if persisted and persisted.get('status') in ('waiting_result', 'planning_retry', 'planning_replan'):
        improvement_plan.archive(state)
        persisted = None
    if not persisted:
        attempts = data(state).setdefault('plan_attempts', {})
        attempt_id = f'{key}:{len([row for row in attempts.values() if row["basis"] == key]) + 1}'
        attempt = attempts[attempt_id] = {'basis': key, 'at': now(), 'status': 'planning',
                                          'source_match_id': focus.get('match_id'),
                                          'parent_sha256': parent['bundle_sha256']}
        try:
            primary = _propose_plan(cfg, state, focus, parent)
            attempt.update(status=primary['decision'], hypothesis=hypothesis_key(primary),
                           contract={field: list(primary.get(field) or [])
                                     for field in ('methods', 'parameters', 'helpers', 'modules')})
            if attempt['hypothesis'] and any(
                    old_id != attempt_id and old['basis'] == key and old.get('hypothesis') == attempt['hypothesis']
                    for old_id, old in attempts.items()):
                attempt['status'] = 'repeated'
                raise ValueError('Equivalent hypothesis already attempted against this evidence. Choose another mechanism or priority.')
        except OmlxTransportError:
            attempts.pop(attempt_id)
            raise
        except (OmlxError, ValueError, TypeError) as exc:
            if attempt['status'] != 'repeated':
                attempt['status'] = 'invalid'
            attempt['error'] = str(exc)[:600]
            improvement_plan.planning_failed(state, 'racing', key, exc)
            state['improvement_plan']['status'] = 'planning_replan'
            state['manual_result'] = {'game': 'racing', 'action': 'improve', 'status': 'no_candidate',
                                      'reason': str(exc), 'request_id': request_id}
            checkpoint()
            return False
        persisted = improvement_plan.install(state, 'racing', key, primary)
        persisted['racing_attempt_id'] = attempt_id
        checkpoint()
    job = improvement_plan.current(persisted)
    if not job:
        raise training.EvidenceUnavailable(persisted.get('reason') or 'The current research plan has no runnable job.')
    plan = improvement_plan.begin(state, key)
    parent_sha = parent['bundle_sha256']
    eid = racing_validation.sha(json.dumps([key, persisted['created_at'], job['id'], job['attempts']],
                                             sort_keys=True).encode())[:20]
    if budget := policy(state).get('callback_budget_ms'):
        plan['callback_budget_ms'] = budget
    experiment = {'id': eid, 'created_at': now(), 'source_match_id': focus.get('match_id'),
                  'scope': racing_strategy.scope(plan.get('track'), plan.get('weather')), 'plan': plan,
                  'plan_basis': key, 'plan_started_at': persisted['created_at'],
                  'plan_attempt_id': persisted.get('racing_attempt_id'), 'job_id': job['id'],
                  'parent_sha256': parent_sha, 'parent_source_sha256': racing_validation.sha(parent['code'].encode()),
                  'parent_archive': parent['archive'], 'verdict': 'rejected', 'rejection_category': 'parse'}
    played = series.played_identity('racing', focus)
    if played and played['bundle_sha256'] == parent_sha:
        experiment['played_parent'] = {**played, 'match_id': focus['match_id'], 'seat': focus['seat']}
    accepted = False
    try:
        artifact = job.get('submitted_artifact')
        if artifact is None:
            experiment['implementation_calls'] = 1
            artifact = _implementation(cfg, parent, plan, job.get('verdicts', []), state, focus)
            job['submitted_artifact'] = artifact
            checkpoint()
        else:
            experiment['implementation_calls'] = 1  # Resuming the recorded provider response.
        experiment['artifact'] = artifact
        experiment['rejection_category'] = 'contract'
        candidate = racing_strategy.apply(parent, plan, artifact)
        pending = data(state)
        functional_key = racing_strategy.functional_identity(candidate)
        experiment.update(functional_key=functional_key, source_sha256=racing_validation.sha(candidate['code'].encode()))
        support = racing_driver.package_support(candidate['code'])
        legacy_key = racing_strategy.functional_identity(candidate, legacy=True) if any(support) else functional_key
        for row in pending['experiments'].values():
            if (row.get('parent_sha256') != parent_sha or row.get('rejection_category') == 'duplicate'
                    or not row.get('bundle_sha256')):
                continue
            same = row.get('functional_key') == functional_key
            if not same and row.get('functional_key') == legacy_key:
                try:
                    previous = racing_strategy.apply(parent, row['plan'], row['artifact'])
                    same = racing_strategy.functional_identity(previous) == functional_key
                except (ValueError, KeyError, TypeError, SyntaxError):
                    continue
            if same:
                experiment.update(rejection_category='duplicate', reused_experiment_id=row['id'],
                                  bundle_sha256=row.get('bundle_sha256'))
                raise ValueError(f"Equivalent candidate already evaluated in experiment {row['id']}.")
        experiment['rejection_category'] = 'packaging'
        candidate_blob = build('racing', candidate['strategy'], candidate['code'])
        experiment['bundle_sha256'] = racing_validation.sha(candidate_blob)
        improvement_plan.validating(state)
        started = time.monotonic()
        functional = racing_validation.functional(parent, candidate, focus, plan, artifact)
        experiment['functional_seconds'] = round(time.monotonic() - started, 3)
        experiment.update(functional=functional, changes=functional.get('changes'))
        if not functional['ok']:
            experiment['rejection_category'] = functional.get('category', 'functional')
            raise ValueError(functional['report'])
        started = time.monotonic()
        evaluation = racing_validation.performance(parent, candidate, plan, pending.get('calibration', []), focus=focus,
                                                  budget_s=policy(state)['simulation_budget_s'])
        experiment['performance_seconds'] = round(time.monotonic() - started, 3)
        experiment['performance'] = evaluation
        if evaluation.get('status') == 'functional_failure':
            experiment['rejection_category'] = 'functional_in_simulation'
            raise ValueError(evaluation['reason'])
        cases = evaluation.get('cases') or []
        gain = any(row.get('comparison_status') == 'measured_gain'
                   and (row['phase'] == 'qualifying' if plan['objective'].lower() in ('qualifying', 'qualifying pace')
                        else row['phase'] == 'race') for row in cases)
        experiment['verdict'] = 'locally_promising' if gain and evaluation['status'] == 'measured' else 'functionally_valid'
        experiment['lesson'] = ('Investigate adverse simulator evidence against official observations.'
                                if evaluation['status'] == 'investigate' else
                                'Candidate is eligible for an exploratory official trial.')
        experiment['rejection_category'] = 'packaging'
        if local_review is not None:
            if not upload_control.local_rsi_enabled('racing'):
                raise ValueError('Local Racing RSI was suspended during evaluation.')
            if functional.get('bundle_sha256') != experiment['bundle_sha256']:
                raise ValueError('Local Racing package differs from the qualified ZIP.')
            (local_review / 'candidate.zip').write_bytes(candidate_blob)
            continuous.write(local_review / 'candidate.json', candidate)
            experiment['lesson'] = 'Functionally qualified Racing experiment saved for local review.'
        elif prefer_candidate(state, experiment):
            select(state, candidate, experiment, parent, preserve_frozen=not state.get('_research_workspace'))
        experiment.pop('rejection_category')
        accepted = True
    except (OmlxTransportError, training.EvidenceUnavailable):
        raise
    except ImplementationContractError as exc:
        experiment.update(rejection_category='contract', lesson=str(exc)[:1000])
    except racing_driver.PackageBudgetError as exc:
        experiment.update(rejection_category='package_budget', lesson=str(exc)[:1000])
    except (OmlxError, ValueError, OSError, TypeError, SyntaxError, KeyError) as exc:
        experiment['verdict'] = 'rejected'
        experiment['lesson'] = str(exc)[:1000]
    job.pop('submitted_artifact', None)
    data(state)['experiments'][eid] = experiment
    if local_review is not None:
        continuous.write(local_review / 'experiment.json', experiment)
    improvement_plan.finish(state, job['id'], accepted, [experiment['lesson']],
                            experiment.get('draft_id'), retry=not accepted)
    if persisted['status'] == 'waiting_result':
        if plan_row := data(state).get('plan_attempts', {}).get(persisted.get('racing_attempt_id')):
            plan_row['status'] = 'completed' if any(item.get('status') == 'passed' for item in persisted['jobs']) else 'exhausted'
            trials = [row for row in data(state)['experiments'].values()
                      if row.get('plan_attempt_id') == persisted.get('racing_attempt_id')]
            plan_row['authorship_only'] = bool(trials) and all(
                row.get('rejection_category') in AUTHORSHIP_FAILURES and not row.get('functional') for row in trials)
    local_ready = local_review is not None and accepted
    state['manual_result'] = {'game': 'racing', 'action': 'improve', 'request_id': request_id,
                              'status': 'review_ready' if local_ready else
                                        'no_upload' if experiment.get('draft_id') else 'no_candidate',
                              'candidate_ready': local_ready or bool(experiment.get('draft_id')),
                              'draft_id': experiment.get('draft_id'), 'reason': experiment['lesson'], 'at': now()}
    checkpoint()
    return accepted


def merge(state, worker):
    """Merge new experiment facts without restoring stale official/champion data."""
    incoming = worker.get(STATE_KEY)
    if not incoming:
        return
    if STATE_KEY not in state:
        state[STATE_KEY] = incoming
        return
    authoritative = data(state)
    newly_attributed = set()
    for identity, row in incoming.get('official', {}).items():
        existing = authoritative['official'].get(identity) or {}
        if not existing or (not existing.get('package') and row.get('package')):
            authoritative['official'][identity] = row
            latest = authoritative['official'].get(authoritative.get('last_official_id')) or {}
            if not latest or (row.get('date') and str(row['date']) >= str(latest.get('date') or '')):
                authoritative['last_official_id'] = identity
            if row.get('package'):
                newly_attributed.add(row['package']['bundle_sha256'])
    for key in ('experiments', 'plan_attempts'):
        ledger = authoritative.setdefault(key, {})
        for identity, row in incoming.get(key, {}).items():
            if (identity not in ledger or ledger[identity].get('status') == 'planning'
                    or key == 'plan_attempts' and ledger[identity].get('status') == 'implement'
                    and row.get('status') in ('completed', 'exhausted')):
                ledger[identity] = row
    if not authoritative.get('champion') and incoming.get('champion'):
        authoritative['champion'] = incoming['champion']
        authoritative['champions'] = incoming['champions']
    for digest in sorted(newly_attributed):
        _evaluate_outcomes(state, digest)


def predates_rollback(research, experiment):
    cutoff = (research.get('rollback') or {}).get('staged_at')
    created = experiment.get('created_at')
    return bool(cutoff and created and created <= cutoff)


def publication_issue(state, draft, blob=None):
    """Check source, parent, receipt and selected ZIP at every publication boundary."""
    from pathlib import Path
    from coach import loop
    metadata = draft.get('racing_research') or {}
    files = draft.get('release_files') or {}
    try:
        candidate = Path(files['archive']).read_bytes() if blob is None else blob
        if (racing_validation.sha(candidate) != files.get('bundle_sha256')
                or loop.draft_id(draft) != draft.get('id') or not draft.get('ready')):
            raise ValueError('Selected source or archived ZIP has changed')
        research = state.get(STATE_KEY) or {}
        if metadata.get('restore'):
            if (files['bundle_sha256'] != champion(state).get('bundle_sha256')
                    or draft['code'] != champion(state).get('code')
                    or draft['strategy'] != champion(state).get('strategy')):
                raise ValueError('Rollback no longer identifies the selected champion')
            return None
        row = research.get('experiments', {}).get(metadata.get('experiment_id')) or {}
        if row.get('verdict') == 'rejected':
            raise ValueError('The selected challenger has a negative verdict')
        if predates_rollback(research, row):
            raise ValueError('The selected challenger predates the latest champion rollback')
        if 'racing_monitor_upload' in state and not row.get('operator_repair'):
            parent, issue = research_parent(state)
            if issue:
                raise ValueError(issue)
            if not parent or parent['bundle_sha256'] != row.get('parent_sha256'):
                raise ValueError('The challenger needs revalidation against the monitored Racing version')
        else:
            parent = next((record for record in research.get('champions', [])
                           if record['bundle_sha256'] == row.get('parent_sha256')), {})
            if not parent or champion(state).get('bundle_sha256') not in (parent['bundle_sha256'], files['bundle_sha256']):
                raise ValueError('The challenger needs revalidation against the current champion')
        if parent['bundle_sha256'] != metadata.get('parent_sha256'):
            raise ValueError('The challenger’s recorded validation parent changed')
        functional = row.get('functional') or {}
        if (functional.get('ok') is not True or functional.get('validator') != racing_validation.fingerprint()
                or (row.get('plan') or {}).get('callback_budget_ms') != policy(state).get('callback_budget_ms')
                or functional.get('bundle_sha256') != files['bundle_sha256']
                or functional.get('source_sha256') != racing_validation.sha(draft['code'].encode())):
            raise ValueError('The current functional validator has not approved these ZIP bytes')
        parent_blob = racing_validation.archive(parent)
        if row.get('operator_repair'):
            if not row.get('defect_evidence') or racing_strategy.repair_changes(parent_blob, candidate) != functional.get('changes'):
                raise ValueError('The operator-approved repair no longer matches the validated package')
            racing_validation.package_integrity(candidate)
        else:
            racing_strategy.package_changes(parent_blob, candidate, parent, draft, row['plan'], row['artifact'])
    except (OSError, ValueError, TypeError, SyntaxError, KeyError) as exc:
        return str(exc)
    return None


def policy(state):
    cfg = state.get('racing_submission_policy') or {}
    mode = cfg.get('mode', 'balanced')
    minimum = cfg.get('minimum_remaining_uploads', 1)
    budget = cfg.get('callback_budget_ms')
    minimum_races = cfg.get('minimum_comparable_races', 2)
    margin = cfg.get('promotion_margin', .005)
    shared_contexts = cfg.get('shared_promotion_contexts', 2)
    plans = cfg.get('maximum_plans_per_evidence', 3)
    plans = max(1, min(10, plans)) if type(plans) is int else 3
    no_draft_plans = cfg.get('maximum_plans_without_draft', 10)
    no_draft_plans = max(plans, min(20, no_draft_plans)) if type(no_draft_plans) is int else max(plans, 10)
    simulation_budget = cfg.get('simulation_budget_s', 240)
    trial_games = cfg.get('maximum_trial_games', 6)
    return {'mode': mode if mode in ('balanced', 'explore', 'exploit') else 'balanced',
            'minimum_remaining_uploads': max(1, min(5, minimum)) if type(minimum) is int else 1,
            'allow_adverse_exploration': cfg.get('allow_adverse_exploration', True) is True,
            'minimum_comparable_races': max(2, min(10, minimum_races)) if type(minimum_races) is int else 2,
            'promotion_margin': margin if racing_pace.number(margin) and 0 < margin < 1 else .005,
            'maximum_trial_games': max(2, min(24, trial_games)) if type(trial_games) is int else 6,
            'maximum_plans_per_evidence': plans,
            'explore_until_ready_draft': cfg.get('explore_until_ready_draft', False) is True,
            'maximum_plans_without_draft': no_draft_plans,
            'simulation_budget_s': simulation_budget if racing_pace.number(simulation_budget) and simulation_budget > 0 else 240,
            'shared_promotion_contexts': max(1, min(18, shared_contexts)) if type(shared_contexts) is int else 2,
            'callback_budget_ms': budget if racing_pace.number(budget) and budget > 0 else None}


def automatic_issue(state, draft, remaining):
    if not applies(draft) or (draft.get('racing_research') or {}).get('restore'):
        return None
    metadata = draft['racing_research']
    row = (state.get(STATE_KEY) or {}).get('experiments', {}).get(metadata['experiment_id']) or {}
    settings = policy(state)
    if row.get('verdict') == 'confirmed_improvement':
        return None
    if settings['mode'] == 'exploit':
        return 'Racing submission policy is retaining the champion.'
    required = settings['minimum_remaining_uploads']
    performance = row.get('performance') or {}
    if settings['mode'] == 'balanced':
        active = (state.get('B' if state.get('phase') == 'play_B' else 'A') or {})
        incumbent = next((trial for trial in (state.get(STATE_KEY) or {}).get('experiments', {}).values()
                          if trial.get('draft_id') == active.get('live_hash') and trial.get('published')), {})
        if incumbent and incumbent['verdict'] in ('functionally_valid', 'locally_promising', 'inconclusive', 'provisionally_supported'):
            if incumbent.get('publications'):
                from coach import monitor_accounts
                activation = series.publication_identity(state.get('release_attempt') or {})
                if (activation and activation['bundle_sha256'] == incumbent.get('bundle_sha256')
                        and monitor_accounts.played_matches(state, activation)['played_count'] < settings['maximum_trial_games']):
                    return 'Retaining the active challenger for additional comparable official results.'
            else:
                # Historical receipts predate account and own-seat version tracking.
                issue = _legacy_trial_hold(state, active, incumbent, settings['maximum_trial_games'])
                if issue:
                    return issue
        if any(case.get('supported_completion_risk') for case in performance.get('cases', [])):
            return 'A calibrated completion shortfall requires operator review.'
        if performance.get('status') == 'investigate' and not settings['allow_adverse_exploration']:
            return 'Racing submission policy reserves adverse trials for operator review.'
    if remaining is not None and remaining < required:
        return 'Racing submission policy is reserving the remaining UTC upload quota.'
    return None


def _legacy_trial_hold(state, active, incumbent, minimum):
    from coach import sessions
    since = active.get('active_from') or incumbent['published']['at']
    try:
        threshold = sessions.timestamp(since)
        seen = {item.get('match_id') for item in state.get('match_outcomes', []) if item.get('status') == 'succeeded'
                and item.get('created_at') and sessions.timestamp(item['created_at']) >= threshold}
        if len(seen - {None}) < minimum:
            return 'Retaining the active challenger for additional comparable official results.'
    except (ValueError, TypeError):
        pass
    return None


def champion_draft(state, snapshot=None):
    from coach import loop
    snapshot = snapshot or champion(state)
    candidate = {'strategy': snapshot['strategy'], 'code': snapshot['code'], 'ready': True,
                 'validation_stage': 'archived_champion', 'report': 'PASS archived_champion',
                 'match_validated': snapshot.get('verdict') == 'confirmed_improvement', 'at': now(),
                 'id': loop.digest(snapshot['strategy'], snapshot['code']),
                 'release_files': {'archive': snapshot['archive'], 'bundle_sha256': snapshot['bundle_sha256']},
                 'racing_research': {'schema': SCHEMA, 'restore': True}}
    live = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
    if snapshot['id'] == live.get('live_hash') or candidate['id'] == live.get('live_hash'):
        candidate['uploaded_id'] = candidate['id']
    else:
        candidate['release_files'] = release.prepare('racing', state, candidate, archive=racing_validation.archive(snapshot))
    return candidate


def stage_rollback(state, digest=None):
    """Pin a known-good archived ZIP for the normal manual or timed release."""
    from coach import round_control
    round_control.require_model_allowed(state)
    research = state.get(STATE_KEY) or {}
    current = champion(state)
    snapshot = next((item for item in reversed(research.get('champions', []))
                     if item['bundle_sha256'] == digest), {}) if digest else current
    if not snapshot:
        raise ValueError('No matching champion snapshot is retained')
    racing_validation.archive(snapshot)
    candidate = champion_draft(state, snapshot)
    research['champion'] = snapshot
    # Keep only condition support along the restored lineage.
    snapshots = {item['bundle_sha256']: item for item in research.get('champions', [])}
    lineage = set()
    ancestor = snapshot
    while ancestor and ancestor['bundle_sha256'] not in lineage:
        lineage.add(ancestor['bundle_sha256'])
        ancestor = snapshots.get(ancestor.get('parent_sha256'))
    research['by_condition'] = {}
    for item in research.get('champions', []):
        if item['bundle_sha256'] not in lineage:
            continue
        trial = research['experiments'].get(item.get('experiment_id'), {})
        for group in trial.get('official_comparison', []):
            if group.get('verdict') == 'confirmed_improvement':
                track, weather, *_ = group['context']
                research['by_condition'][f'{track}:{weather}'] = item['bundle_sha256']
    research['rollback'] = {'bundle_sha256': snapshot['bundle_sha256'], 'draft_id': candidate['id'],
                            'previous_champion_sha256': current.get('bundle_sha256'), 'staged_at': now()}
    research.setdefault('rollback_history', []).append(research['rollback'])
    destination = 'next_draft' if (state.get('session') or {}).get('release_snapshot') else 'draft'
    state[destination] = candidate
    return candidate


def effectiveness(research):
    """Aggregate tracked experiment and official records with explicit denominators."""
    from collections import Counter
    rows = list(research.get('experiments', {}).values())
    attempts = list(research.get('plan_attempts', {}).values())
    official = list(research.get('official', {}).values())
    submitted = [row for row in rows if row.get('published')]
    cases = [case for row in rows for case in (row.get('performance') or {}).get('cases', [])]
    opportunities = list(research.get('opportunities', {}).values())
    promotions = [row for row in research.get('champions', []) if row.get('experiment_id')]
    authorship = Counter(row.get('status') for row in attempts)
    rejections = Counter(row['rejection_category'] for row in rows if row.get('rejection_category'))
    statuses = Counter(row['verdict'] for row in submitted)
    releases = Counter(row.get('outcome') or 'pending' for row in opportunities)
    condition_rows = {}
    for row in official:
        if row.get('package') and row.get('track') and row.get('weather'):
            condition_rows.setdefault(f"{row['track']}:{row['weather']}", []).append(row)

    def measured(values):
        values = [value for value in values if racing_pace.number(value)]
        return {'samples': len(values), 'median': median(values) if values else None}

    def qualifying(row):
        own, best = row.get('qualifying_s'), row.get('field_best_qualifying_s')
        if racing_pace.number(own) and racing_pace.number(best) and best > 0:
            return own / best - 1
        return None

    def summarize(rows):
        return {'races': len(rows), 'completed': sum(row.get('complete') is True for row in rows),
                'completion_observed': sum(row.get('complete') is not None for row in rows),
                'qualifying_deficit': measured(map(qualifying, rows)),
                'winner_deficit': measured(row.get('winner_normalized_deficit') for row in rows),
                'incidents': measured(row.get('incidents') for row in rows),
                'damage_reports': sum(any(item.get('reason') == 'damage' for item in row.get('retirements') or [])
                                      for row in rows),
                'retirement_records': sum(row.get('retirements') is not None for row in rows),
                'matched_sector_passages': sum(ref.get('matched_section_passages', 0) for row in rows
                                               for ref in (row.get('pace_comparison') or {}).get('references', [])),
                'observed_lap_segments': sum(len(row.get('lap_segments') or []) for row in rows)}

    by_version = {}
    for row in official:
        if row.get('package'):
            by_version.setdefault(row['package']['bundle_sha256'], []).append(row)
    from coach import sessions
    durations = []
    for snapshot in promotions:
        experiment = research['experiments'].get(snapshot['experiment_id'], {})
        try:
            durations.append((sessions.timestamp(snapshot['promoted_at']) - sessions.timestamp(experiment['created_at'])).total_seconds())
        except (KeyError, ValueError, TypeError):
            continue
    return {'research': {'generated': sum('artifact' in row for row in rows), 'recorded_attempts': len(rows),
                         'distinct_hypotheses': len({row['hypothesis'] for row in attempts if row.get('hypothesis')}),
                         'repeated_hypotheses': authorship['repeated'], 'plans_completed': authorship['completed'],
                         'plans_exhausted': authorship['exhausted'], 'diagnosis_calls': len(attempts),
                         'implementation_calls': sum(row.get('implementation_calls', 0) for row in rows),
                         'implementation_call_records': sum('implementation_calls' in row for row in rows),
                         'authorship_failures': sum(rejections[category] for category in AUTHORSHIP_FAILURES),
                         'invalid_diagnoses': authorship['invalid']},
            'validation': {'functional_reports': sum(bool(row.get('functional')) for row in rows),
                           'rejections': dict(rejections), 'performance_rejections': 0,
                           'simulator_functional_rejections': rejections['functional_in_simulation'],
                           'cases': len(cases), 'adverse_cases': sum(bool(case.get('warnings')) for case in cases),
                           'calibrated_mismatches': sum((case.get('confidence') or {}).get('status') == 'evaluator_mismatch' for case in cases),
                           'official_simulation_disagreements': sum(bool(row.get('evaluator_disagreement')) for row in rows),
                           'functional_seconds': measured(row.get('functional_seconds') for row in rows),
                           'performance_seconds': measured(row.get('performance_seconds') for row in rows)},
            'exploration': {'eligible_windows': len(opportunities), 'window_outcomes': dict(releases),
                            'challengers_submitted': len(submitted),
                            'confirmed_challenger_uploads': sum(bool(row.get('experiment_id'))
                                                               for row in research.get('submissions', {}).values()),
                            'evaluated_challengers': sum(bool(row.get('official_matches')) for row in submitted),
                            'official_verdicts': dict(statuses), 'promotions': len(promotions),
                            'rollbacks': len(research.get('rollback_history', [])), 'promotion_seconds': measured(durations)},
            'competition': {'official_races': len(official), 'attributed_races': sum(len(rows) for rows in by_version.values()),
                            'by_condition': {key: summarize(values) for key, values in sorted(condition_rows.items())},
                            'by_champion': {snapshot['bundle_sha256']: summarize(by_version.get(snapshot['bundle_sha256'], []))
                                            for snapshot in research.get('champions', [])[-10:]}}}


def record_opportunity(state, round_at, selected, outcome=None, reason=None):
    if not round_at:
        return
    row = data(state).setdefault('opportunities', {}).setdefault(round_at, {'observed_at': now()})
    row['selected_id'] = selected
    if outcome:
        row.update(outcome=outcome, reason=reason)


def view(state):
    research = state.get(STATE_KEY) or {}
    snapshot = champion(state)
    selected = (state.get('session') or {}).get('release_snapshot') or state.get('draft') or {}
    metadata = selected.get('racing_research') or {}
    records = list((research.get('experiments') or {}).values())
    active = state.get('B' if state.get('phase') == 'play_B' else 'A') or {}
    last = (research.get('official') or {}).get(research.get('last_official_id')) or {}
    fields = ('id', 'verdict', 'scope', 'changes', 'lesson', 'official_matches', 'official_comparison',
              'parent_sha256', 'played_parent', 'bundle_sha256', 'draft_id', 'lineage_status', 'evaluator_disagreement',
              'rejection_category', 'publications', 'reused_experiment_id')
    diagnosis = (state.get('improvement_plan') or {}).get('diagnosis') or {}
    performance = records[-1].get('performance') if records else None
    functional = records[-1].get('functional') if records else None
    return {'champion': {key: snapshot.get(key) for key in ('id', 'bundle_sha256', 'verdict', 'evidence')}
            | {'name': (snapshot.get('strategy') or {}).get('name')},
            'condition_champions': research.get('by_condition') or {},
            'active': {'id': active.get('live_hash'), 'name': (active.get('strategy') or {}).get('name'),
                       'bundle_sha256': next((item.get('bundle_sha256') for item in reversed(state.get('release_identities', []))
                                             if item.get('draft_id') == active.get('live_hash')), None)},
            'selected': {'id': selected.get('id'), 'name': (selected.get('strategy') or {}).get('name'),
                         'experiment_id': metadata.get('experiment_id'), 'stage': selected.get('validation_stage')},
            'played': last.get('package'), 'latest_official': last,
            'official_trend': [{key: row.get(key) for key in ('match_id', 'track', 'weather', 'position',
                'complete', 'completed_laps', 'qualifying_s', 'winner_normalized_deficit', 'package')}
                for row in list((research.get('official') or {}).values())[-12:]],
            'experiments': [{**{key: row.get(key) for key in fields},
                             'performance_status': (row.get('performance') or {}).get('status')}
                            for row in records[-10:]],
            'pending_official': [row['id'] for row in records if row.get('published')
                                 and row['verdict'] in ('functionally_valid', 'locally_promising', 'inconclusive', 'provisionally_supported')],
            'effectiveness': effectiveness(research),
            'promotion_history': [{key: item.get(key) for key in ('bundle_sha256', 'parent_sha256', 'experiment_id', 'promoted_at')}
                                  for item in research.get('champions', [])[-10:]],
            'rollback_history': research.get('rollback_history', [])[-10:],
            'rollback_review': research.get('rollback_review'),
            'last_opportunity': next(reversed(research.get('opportunities', {}).values()), None),
            'waiting_reason': (state.get('research') or {}).get('last_error')
                              or (state.get('improvement_plan') or {}).get('reason'),
            'plan': {key: diagnosis.get(key) for key in ('objective', 'hypothesis', 'evidence') if key in diagnosis},
            'last_evaluation': {'functional': {'ok': functional.get('ok'), 'check_count': len(functional.get('checks', [])),
                                               'checks': functional.get('checks'), 'report': functional.get('report')}
                                if functional else None,
                                'performance': performance} if records else None,
            'historical_discrepancy': racing_validation.PARKLAND_P9, 'submission_policy': policy(state),
            'rollback': research.get('rollback')}


def published(state, draft):
    if not applies(draft):
        return
    receipt = state.get('release_attempt') or {}
    if identity := series.publication_identity(receipt):
        record_publication(state, draft, identity)
    metadata = draft['racing_research']
    research = data(state)
    if receipt.get('stage') == 'published' and (version := (receipt.get('activation_response') or {}).get('version_id')):
        research.setdefault('submissions', {}).setdefault(version, {'at': receipt.get('confirmed_at') or now(),
            'draft_id': draft['id'], 'experiment_id': metadata.get('experiment_id'), 'rollback': bool(metadata.get('restore'))})
    if metadata.get('restore'):
        rollback = research.get('rollback')
        if rollback and rollback.get('draft_id') == draft['id']:
            rollback['published_at'] = receipt.get('confirmed_at') or now()
        return
    experiment = data(state)['experiments'].get(metadata['experiment_id'])
    if experiment is not None:
        experiment['published'] = {'at': receipt.get('confirmed_at') or now(),
                                   'version_id': (receipt.get('activation_response') or {}).get('version_id'),
                                   'bundle_sha256': receipt.get('bundle_sha256')}


def record_publication(state, draft, identity):
    metadata = draft.get('racing_research') or {}
    experiment = data(state)['experiments'].get(metadata.get('experiment_id'))
    if experiment and identity['bundle_sha256'] == experiment.get('bundle_sha256'):
        key = f"{identity['account_id']}:{identity['version_id']}"
        experiment.setdefault('publications', {})[key] = identity


def backfill(state, folder):
    """Import new or refreshed retained official summaries, including late arrivals."""
    from pathlib import Path
    existing = (state.get(STATE_KEY) or {}).get('history_files', {})
    updated = {}
    historical = []
    for path in Path(folder).glob('*.json'):
        try:
            stat = path.stat()
            stamp = [stat.st_mtime_ns, stat.st_size]
            if existing.get(path.name) == stamp:
                continue
            focus = json.loads(path.read_text())['result']
            public = racing_reference._public(focus)
            updated[path.name] = stamp
            if not public:
                continue
            if (public.get('own_observed') or {}).get('status') == 'verified':
                focus['training'] = {**public['own_observed'], 'game': 'racing',
                                     'match_id': focus['match_id'], 'seat': focus['seat']}
            historical.append(focus)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if not updated:
        return False
    for focus in sorted(historical, key=lambda value: str(value.get('created_at') or '')):
        observe(state, focus, bootstrap=False)
    if historical and not champion(state):
        from coach.racing_mac import focus_for
        observe(state, focus_for(state))
        if not champion(state):
            for focus in reversed(historical):
                observe(state, focus)
                if champion(state):
                    break
    data(state).setdefault('history_files', {}).update(updated)
    return True


def hypothesis_key(plan):
    if plan.get('decision') != 'implement':
        return None
    concept = [' '.join(str(plan.get(key) or '').lower().split()) for key in
               ('objective', 'mechanism', 'track', 'weather')]
    concept.extend(sorted(plan.get('methods') or []))
    concept.extend(sorted(plan.get('parameters') or []))
    return racing_validation.sha(json.dumps(concept).encode())


def _has_ready_draft(state, focus, parent):
    match_id = (focus or {}).get('match_id')
    parent_sha = (parent or {}).get('bundle_sha256')
    if not match_id or not parent_sha:
        return False
    for slot in ('draft', 'next_draft'):
        draft = state.get(slot) or {}
        meta = draft.get('racing_research') or {}
        if (draft.get('ready') is True and draft.get('id') and draft.get('uploaded_id') != draft.get('id')
                and applies(draft) and not meta.get('restore')
                and meta.get('parent_sha256') == parent_sha and draft.get('source_match_id') == match_id):
            return True
    return False


def plan_limit(state, key, *, local_review=False):
    settings = policy(state)
    normal = settings['maximum_plans_per_evidence']
    if (not local_review and settings['explore_until_ready_draft']
            and not _has_ready_draft(state, improvement_plan.focus(state), research_parent(state)[0])):
        normal = max(normal, settings['maximum_plans_without_draft'])
    # One explicit operator-authorized extra plan, only in the local workspace.
    return normal + int(local_review and state.get('_local_racing_replan_basis') == key)


def local_research_status(cfg, state, focus, parent):
    key = basis(cfg, state, focus, parent)
    plan = improvement_plan.matching(state, key) or {}
    attempts = [row for row in data(state).get('plan_attempts', {}).values() if row.get('basis') == key]
    trials = [row for row in data(state).get('experiments', {}).values() if row.get('plan_basis') == key]
    limit = plan_limit(state, key, local_review=True)
    failures = sum(row.get('rejection_category') in AUTHORSHIP_FAILURES for row in trials)
    tested = sum(bool(row.get('functional')) for row in trials)
    authoring_only = bool(attempts) and all(row.get('status') in ('invalid', 'repeated', 'exhausted')
                                          for row in attempts) and failures == len(trials) and not tested
    decision = (plan.get('diagnosis') or {}).get('decision')
    if improvement_plan.current(plan):
        status = 'working'
    elif plan.get('status') == 'waiting_evidence':
        status = 'waiting_no_change' if decision == 'no_change' else 'waiting_evidence'
    elif len(attempts) >= limit:
        status = 'authorship_exhausted' if authoring_only else 'research_budget_exhausted'
    else:
        status = 'working'
    can_replan = (status == 'authorship_exhausted'
                  and state.get('_local_racing_replan_basis') != key)
    return {'basis': key, 'wait_state': status, 'plans_used': len(attempts), 'plan_limit': limit,
            'plans_remaining': max(0, limit - len(attempts)), 'authorship_failures': failures,
            'functional_reports': tested, 'can_replan': can_replan, 'more_work': status == 'working'}


def holding(cfg, state, *, local_review=False, parent=None):
    """Keep valid repairs runnable and bound every new diagnosis on unchanged evidence."""
    if parent is None:
        parent = champion(state) if local_review else research_parent(state)[0]
    if not parent:
        return False
    key = basis(cfg, state, improvement_plan.focus(state), parent)
    plan = improvement_plan.matching(state, key)
    if improvement_plan.current(plan):
        return False
    if plan and plan.get('status') == 'waiting_evidence':
        return True
    attempts = (state.get(STATE_KEY) or {}).get('plan_attempts', {})
    return sum(row['basis'] == key for row in attempts.values()) >= plan_limit(state, key, local_review=local_review)


def prefer_candidate(state, experiment):
    draft = state.get('draft') or {}
    if not draft.get('ready') or draft.get('uploaded_id') == draft.get('id'):
        return True
    if (draft.get('racing_research') or {}).get('restore'):
        return False
    if not applies(draft):
        return True
    prior = data(state)['experiments'].get(draft['racing_research'].get('experiment_id')) or {}
    if prior.get('verdict') == 'rejected' or prior.get('source_match_id') != experiment['source_match_id']:
        return True
    return prior.get('verdict') != 'locally_promising' and experiment['verdict'] == 'locally_promising'


def stage_foundation_repair(state, source, defect_evidence):
    """Operator entry point for a confirmed defect in a protected package component."""
    from coach import round_control
    round_control.require_model_allowed(state)
    parent = champion(state)
    if not parent or not defect_evidence.strip() or not racing_driver.is_snapshot(source):
        raise ValueError('Foundation repair needs a full source snapshot, a retained champion and defect evidence')
    plan = {'objective': 'foundation repair', 'hypothesis': defect_evidence[:600],
            'mechanism': 'Operator-supplied change to the protected runtime or its assets',
            'falsifier': 'The full functional matrix or official evidence reproduces the defect.'}
    name = 'foundation-' + racing_validation.sha(source.encode())[:12]
    candidate = {'code': source, 'strategy': {**parent['strategy'], 'name': name, 'thesis': plan['hypothesis']}}
    return stage_operator_trial(state, parent, candidate, plan, {}, defect_evidence=defect_evidence)


def stage_operator_trial(state, parent, candidate, plan, artifact, *, defect_evidence=None, experiment_ids=()):
    focus = improvement_plan.focus(state)
    if budget := policy(state).get('callback_budget_ms'):
        plan['callback_budget_ms'] = budget
    functional = racing_validation.functional(parent, candidate, focus, plan, artifact,
                                               operator_repair=defect_evidence is not None)
    if not functional['ok']:
        raise ValueError(functional['report'])
    research = data(state)
    performance = racing_validation.performance(parent, candidate, plan, research.get('calibration', []))
    if performance['status'] == 'functional_failure' or performance.get('failures') or len(performance['cases']) != 18:
        raise ValueError('Broad operator trial evaluation failed: ' + performance.get('reason', 'incomplete matrix'))
    eid = functional['bundle_sha256'][:20]
    row = {'id': eid, 'created_at': now(), 'source_match_id': focus.get('match_id'),
           'scope': racing_strategy.scope(), 'plan': plan, 'artifact': artifact,
           'parent_sha256': parent['bundle_sha256'], 'bundle_sha256': functional['bundle_sha256'],
           'parent_source_sha256': racing_validation.sha(parent['code'].encode()),
           'source_sha256': functional['source_sha256'], 'functional': functional, 'changes': functional['changes'],
           'operator_repair': defect_evidence is not None, 'defect_evidence': defect_evidence,
           'integrated_experiments': list(experiment_ids), 'performance': performance,
           'verdict': 'functionally_valid', 'lesson': 'Operator trial awaits independent official outcomes.'}
    select(state, candidate, row, parent, preserve_frozen=True)
    research['experiments'][eid] = row
    return candidate


def stage_integration(state, experiment_ids):
    """Combine independent official successes whose verified parent is selected."""
    from coach import round_control
    round_control.require_model_allowed(state)
    research = data(state)
    parent = champion(state)
    rows = [research['experiments'].get(identity) for identity in dict.fromkeys(experiment_ids)]
    if (not parent or len(rows) < 2 or any(not row or row.get('verdict') not in ('confirmed_improvement', 'officially_supported')
            or row.get('parent_sha256') != parent.get('bundle_sha256') or row.get('operator_repair')
            or 'integration_steps' in (row.get('artifact') or {}) for row in rows)):
        raise ValueError('Select at least two independently confirmed experiments from the current champion snapshot')
    name = 'integration-' + racing_validation.sha(''.join(experiment_ids).encode())[:12]
    steps = [{'plan': row['plan'], 'artifact': row['artifact']} for row in rows]
    artifact = {'name': name, 'integration_steps': steps}
    candidate = racing_strategy.integrate(parent, steps, name)
    plan = {'objective': 'strategy integration', 'hypothesis': 'Confirmed independent changes preserve their gains together.',
            'problem': 'Each improvement was tested independently.', 'evidence': list(experiment_ids),
            'falsifier': 'Any broad functional regression or loss on comparable official results.'}
    return stage_operator_trial(state, parent, candidate, plan, artifact, experiment_ids=experiment_ids)


def record_calibration(state, measurement):
    """Retain an operator-measured paired comparison against an attributed AGX race."""
    from pathlib import Path
    from coach import racing_traffic_release
    research = data(state)
    match_id = measurement.get('match_id')
    official = research['official'].get(match_id) or {}
    identity = official.get('package') or {}
    digest = identity.get('bundle_sha256')
    if (not digest or measurement.get('simulated_bundle_sha256') != digest
            or measurement.get('evaluator') != racing_validation.racing_coverage.fingerprint()
            or measurement.get('matching_conditions') is not True
            or not isinstance(measurement.get('provenance'), str) or not measurement['provenance'].strip()
            or type(measurement.get('simulated_completion')) is not bool
            or not official.get('weather')):
        raise ValueError('Calibration needs an attributed official package and a measured current replay under matching conditions')
    configuration = racing_validation.configuration(Path(racing_traffic_release.archive_for_sha(digest)).read_bytes())
    fields = ('simulated_completion', 'simulated_incident', 'simulated_damage', 'simulated_lap_time',
              'official_lap_time', 'simulated_sector_time', 'official_sector_time', 'provenance')
    row = {key: measurement.get(key) for key in fields}
    row.update(match_id=match_id, configuration=configuration, evaluator=measurement['evaluator'],
               track=official['track'], weather=official['weather'], matching_conditions=True,
               official_bundle_sha256=digest, simulated_bundle_sha256=digest, date=now(),
               official_completion=official['complete'],
               official_incident=official['incidents'] > 0 if type(official.get('incidents')) is int else None)
    rows = research.setdefault('calibration', [])
    rows[:] = [prior for prior in rows if (prior['match_id'], prior['evaluator']) != (match_id, row['evaluator'])]
    rows.append(row)
    return row


def command(argv):
    """Inspect research and stage authorized local work while the coach is stopped."""
    import argparse
    import fcntl
    from pathlib import Path
    from coach import loop

    parser = argparse.ArgumentParser(prog='python -m coach racing-rsi')
    modes = parser.add_subparsers(dest='mode', required=True)
    modes.add_parser('status')
    rollback = modes.add_parser('rollback')
    rollback.add_argument('bundle_sha256', nargs='?')
    repair = modes.add_parser('foundation-repair')
    repair.add_argument('source_snapshot', type=Path)
    repair.add_argument('--defect-evidence', required=True)
    integration = modes.add_parser('integrate')
    integration.add_argument('experiment_ids', nargs='+')
    calibration = modes.add_parser('calibrate')
    calibration.add_argument('measurement', type=Path)
    settings = modes.add_parser('policy')
    settings.add_argument('submission_mode', choices=('exploit', 'balanced', 'explore'))
    settings.add_argument('--minimum-remaining-uploads', type=int, choices=range(1, 6), default=1)
    settings.add_argument('--hold-adverse', action='store_true')
    settings.add_argument('--callback-budget-ms', type=float)
    settings.add_argument('--minimum-comparable-races', type=int, choices=range(2, 11), default=2)
    settings.add_argument('--shared-promotion-contexts', type=int, choices=range(1, 19), default=2)
    settings.add_argument('--promotion-margin', type=float, default=.005)
    settings.add_argument('--maximum-trial-games', type=int, choices=range(2, 25), default=6)
    settings.add_argument('--maximum-plans-per-evidence', type=int, choices=range(1, 11), default=3)
    settings.add_argument('--explore-until-ready-draft', action='store_true')
    settings.add_argument('--maximum-plans-without-draft', type=int, choices=range(1, 21), default=10)
    settings.add_argument('--simulation-budget-s', type=float, default=240.)
    review = modes.add_parser('review')
    review.add_argument('candidate', type=Path)
    review.add_argument('--parent', type=Path)
    review.add_argument('--hypothesis', default='')
    review.add_argument('--expected', default='')
    review.add_argument('--falsifier', default='')
    review.add_argument('--track')
    review.add_argument('--weather')
    review.add_argument('--plan', type=Path)
    review.add_argument('--artifact', type=Path)
    review.add_argument('--evidence', type=Path, action='append', default=[])
    review.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    if args.mode == 'status':
        print(json.dumps(view(loop.load_state('racing')), ensure_ascii=False, indent=2))
        return
    if args.mode == 'review':
        from coach import racing_external_review
        plan = json.loads(args.plan.read_text()) if args.plan else None
        artifact = json.loads(args.artifact.read_text()) if args.artifact else None
        packet = racing_external_review.review(
            loop.load_state('racing'), args.candidate, args.parent, hypothesis=args.hypothesis,
            expected=args.expected, falsifier=args.falsifier,
            track=args.track, weather=args.weather, plan=plan, artifact=artifact,
            evidence=args.evidence, output=args.output)
        print(json.dumps(packet, ensure_ascii=False, indent=2))
        return
    with (loop.STATE / 'coach.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('Stop the single coach publisher before staging operator Racing changes') from exc
        state = loop.load_state('racing')
        if args.mode == 'calibrate':
            row = record_calibration(state, json.loads(args.measurement.read_text()))
            loop.save_state('racing', state)
            print(json.dumps(row))
            return
        if args.mode == 'policy':
            if not racing_pace.number(args.promotion_margin) or not 0 < args.promotion_margin < 1:
                raise ValueError('Promotion margin must be a fraction between zero and one')
            if not racing_pace.number(args.simulation_budget_s) or args.simulation_budget_s <= 0:
                raise ValueError('Simulation budget must be a positive number of seconds')
            if args.callback_budget_ms is not None and (not racing_pace.number(args.callback_budget_ms) or args.callback_budget_ms <= 0):
                raise ValueError('Callback budget must be a positive number of milliseconds')
            state['racing_submission_policy'] = {'mode': args.submission_mode,
                'minimum_remaining_uploads': args.minimum_remaining_uploads,
                'allow_adverse_exploration': not args.hold_adverse, 'callback_budget_ms': args.callback_budget_ms,
                **{key: getattr(args, key) for key in ('minimum_comparable_races', 'shared_promotion_contexts',
                    'promotion_margin', 'maximum_trial_games', 'maximum_plans_per_evidence',
                    'explore_until_ready_draft', 'maximum_plans_without_draft', 'simulation_budget_s')}}
            loop.save_state('racing', state)
            print(json.dumps(policy(state)))
            return
        if args.mode == 'rollback':
            draft = stage_rollback(state, args.bundle_sha256)
        elif args.mode == 'foundation-repair':
            draft = stage_foundation_repair(state, args.source_snapshot.read_text(), args.defect_evidence)
        else:
            draft = stage_integration(state, args.experiment_ids)
        loop.save_state('racing', state)
    print(json.dumps({'draft_id': draft['id'], 'bundle_sha256': draft['release_files']['bundle_sha256'],
                      'staged': True, 'uploaded': False}))
