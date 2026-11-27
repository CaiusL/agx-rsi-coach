"""Evidence triggers for a small set of independent racing experiments."""

import math


VERSION = 1
RECOVERY_STATION_M = (5170, 5320)
CATALOG = {
    'parkland_pit_timing': {
        'track_id': 'parkland', 'phase': 'race', 'target': 'driver',
        'function': 'Driver.pit',
        'intended_conditions': 'An early dry-compound stop with a later viable pit window, or rain approaching the early stop. The later stop is conditional on tyre health and traffic.',
        'trigger': 'Our completed stop and a positive P2 gap on the same lap count, with P2 stopping on a later lap or staying out in a wet-classified race.',
        'measure': ['Pit entry and exit, actual compound and elapsed time between common approach and merge checkpoints',
                    'Dry-rule compliance and the gap to P2 at the same completed lap'],
        'safety': ['Preserve required compound use when the wet waiver has not been observed',
                   'Preserve last feasible legal entry, tyre health and pit entry and exit safeguards'],
        'falsifier': 'The trial misses a legal stop or worsens pit-interval loss or reliability in a comparable race.',
    },
    'crossover_corner_recovery': {
        'track_id': 'crossover', 'phase': 'race', 'target': 'driver',
        'station_m': list(RECOVERY_STATION_M),
        'intended_conditions': 'The approach and recovery around 5.24 km, especially damp or wet conditions with evidence of loss of control.',
        'trigger': 'A recorded off-track incident or a damage retirement window at the target corner.',
        'measure': ['Minimum signed road clearance, steering saturation and recovery time through the affected corner',
                    'Damage or retirement, completed laps and comparable corner time'],
        'safety': ['Preserve collision and edge guards', 'Review dry and wet approach, traffic and recovery before increasing pace'],
        'falsifier': 'Loss of control or damage recurs in the same corner under matching conditions, or recovery makes the car less stable.',
    },
    'highland_clean_pace': {
        'track_id': 'highland', 'phase': 'race', 'target': 'driver',
        'intended_conditions': 'Repeatable slow sectors with clean own-seat execution in a comparable weather and compound regime.',
        'trigger': 'A positive P2 deficit in a repeatedly matched race sector plus clean, exact-source controller observations in that sector.',
        'measure': ['Target and actual speed, active limiter and clean sector time at the same station and conditions',
                    'Gap to P2 at equivalent completed-lap crossings and classified completion'],
        'safety': ['Preserve traffic, pit and road-edge guards, with no pace gain credited to unsafe recovery',
                   'Confirm a clean comparator and supported braking and grip before attributing the sector loss'],
        'falsifier': 'Matched clean sector time or the equal-distance gap fails to improve, or stability and completion worsen.',
    },
}
CATALOG_IDS = frozenset(CATALOG)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _second_place(public):
    comparisons = public.get('pace_comparison') or {}
    return next((row for row in comparisons.get('references') or [] if row.get('position') == 2), {})


def _pit_lap(public, seat, entry):
    """Count crossings whose public brackets precede the pit entry."""
    elapsed = entry.get('elapsed_from_lights_out_s')
    if not _number(elapsed):
        return None
    segments = (public.get('race_control_line_segments_by_seat') or {}).get(str(seat)) or []
    for segment in segments:
        bounds = segment.get('elapsed_from_lights_out_bounds_s')
        if not isinstance(bounds, list) or len(bounds) != 2 or not all(map(_number, bounds)):
            return None
        if elapsed < bounds[0]:
            return segment.get('from_completed_laps')
        if elapsed <= bounds[1]:
            return None
    return None


def _parkland(public, seat, audit):
    result = public.get('our_result') or {}
    timing = public.get('pit_timeline_by_seat')
    reference = _second_place(public)
    own_laps, ref_laps = result.get('completed_laps'), reference.get('completed_laps')
    if not isinstance(timing, dict) or not reference or type(own_laps) is not int or type(ref_laps) is not int:
        return 'waiting_evidence', 'Need verified pit events, lap counts and a P2 comparator.', {}
    if (result.get('race_status') in ('retired', 'disqualified')
            or result.get('classified') is False or own_laps != ref_laps):
        return 'not_triggered', 'This comparison calls for completion or lap recovery before pit timing.', {}
    own_events = timing.get(str(seat)) or []
    entry = next((row for row in own_events if row.get('kind') == 'pit_entry'), None)
    exit_ = next((row for row in own_events if row.get('kind') == 'pit_exit'), None)
    if not entry or not exit_:
        return 'not_triggered', 'No completed own stop was recorded.', {}
    gap = next((row.get('deficit_s') for row in reference.get('same_lap_crossings') or []
                if row.get('completed_laps') == own_laps), None)
    wet = result.get('wet_race')
    if not _number(gap) or type(wet) is not bool:
        return 'waiting_evidence', 'Need the equal-distance P2 gap and official wet-waiver status.', {}
    own_lap = _pit_lap(public, seat, entry)
    reference_entry = next((row for row in timing.get(str(reference.get('seat'))) or []
                            if row.get('kind') == 'pit_entry'), None)
    reference_lap = _pit_lap(public, reference['seat'], reference_entry) if reference_entry else None
    first_wet_tick = audit.get('first_wet_race_tick')
    entry_tick = entry.get('tick')
    before_waiver = entry_tick < first_wet_tick if _number(first_wet_tick) and _number(entry_tick) else None
    observations = {'p2_gap_s': gap, 'wet_waiver_observed': wet, 'pit_before_observed_wet': before_waiver,
                    'own_stop_completed_laps_at_entry': own_lap, 'p2_stop_completed_laps_at_entry': reference_lap,
                    'p2_pit_entries': reference.get('pit_entries'),
                    'entry_elapsed_s': entry.get('elapsed_from_lights_out_s'),
                    'exit_elapsed_s': exit_.get('elapsed_from_lights_out_s'),
                    'pit_lane_elapsed_s': (exit_.get('payload') or {}).get('pit_elapsed_s')}
    if gap <= 0:
        return 'not_triggered', 'There is no positive equal-distance gap to P2.', observations
    if before_waiver is False:
        return 'not_triggered', 'The wet waiver was already observed by pit entry. Review the reason for this stop separately.', observations
    if type(own_lap) is not int:
        return 'waiting_evidence', 'Need the completed lap at our pit entry to establish a later stop option.', observations
    if own_lap != 1:
        return 'not_triggered', 'This first timing experiment applies to a stop on lap 1, counted from zero.', observations
    if wet and reference.get('pit_entries') == 0:
        return 'eligible', 'P2 stayed out and both cars completed equal laps. Review the wet transition, wear and safe dry fallback before proposing a delay.', observations
    if reference_entry and (type(own_lap) is not int or type(reference_lap) is not int):
        return 'waiting_evidence', 'Pit events could not be placed on comparable completed-lap boundaries.', observations
    if reference_entry and reference_lap > own_lap:
        return 'eligible', 'P2 made its stop on a later lap. Test one timing change with the same dry-rule fallback.', observations
    return 'not_triggered', 'P2 did not show a later stop or a wet-race no-stop comparison.', observations


def _crossover(public, _seat, _audit):
    def in_corner(station):
        return _number(station) and RECOVERY_STATION_M[0] <= station <= RECOVERY_STATION_M[1]

    incidents = public.get('our_incidents')
    retirements = public.get('retirement_windows')
    if not isinstance(incidents, list) or not isinstance(retirements, list):
        return 'waiting_evidence', 'Need comparable race incidents or retirement telemetry at the corner.', {}
    off_track = [event['payload'].get('s') for event in incidents if event.get('phase') == 'race'
                 and (event.get('payload') or {}).get('reason') == 'off_track'
                 and in_corner(event['payload'].get('s'))]
    damage = []
    location_unknown = False
    for window in retirements:
        if window.get('phase') != 'race' or window.get('reported_reason') != 'damage':
            continue
        samples = window.get('preceding_public_samples') or []
        # Use the last located sample so a car that passed this interval
        # earlier in the window is not mistaken for retiring there.
        located = [sample for sample in samples if _number(sample.get('s'))]
        if not located:
            location_unknown = True
            continue
        last = located[-1]
        if in_corner(last['s']):
            damage.append({key: last.get(key) for key in ('s', 'lap', 'wetness', 'speed_mps', 'compound')})
    observations = {'off_track_stations_m': off_track[:5], 'damage_retirement_samples': damage[:3]}
    if off_track or damage:
        return 'eligible', 'The replay places a loss-of-control symptom or damage retirement in this corner. Review the exact approach and recovery before identifying a mechanical cause.', observations
    if location_unknown:
        return 'waiting_evidence', 'A damage retirement was recorded without a reliable station.', observations
    return 'not_triggered', 'The replay does not localize an off-track incident or damage retirement to this corner.', observations


def _highland(public, _seat, audit):
    result = public.get('our_result') or {}
    reference = _second_place(public)
    if result.get('race_status') == 'retired' or result.get('classified') is False:
        return 'not_triggered', 'Diagnose the retirement or unclassified result before clean pace.', {}
    if not reference or result.get('classified') is not True:
        return 'waiting_evidence', 'Need a verified classified result and P2 sector comparisons.', {}
    candidates = [row for row in reference.get('largest_section_deficits') or []
                  if type(row.get('matched_laps')) is int and row['matched_laps'] >= 2
                  and _number(row.get('median_deficit_s')) and row['median_deficit_s'] > 0]
    if not candidates:
        return 'waiting_evidence', 'Need a repeatable positive gap in a matched race sector.', {}
    observations = {'p2_sector_deficits': candidates[:5], 'p2_same_lap_crossings': reference.get('same_lap_crossings') or []}
    clean = []
    for row in audit.get('sectors') or []:
        if (row.get('phase') == 'race' and row.get('context') == 'clean'
                and type(row.get('calls')) is int and row['calls'] > 0
                and _number(row.get('speed_mean_mps')) and _number(row.get('target_mean_mps'))
                and any(row.get('station_m') == sector.get('station_m') for sector in candidates)):
            clean.append({key: row.get(key) for key in ('station_m', 'regime', 'calls', 'speed_mean_mps',
                                                        'target_mean_mps', 'limiter_calls')})
    if not clean:
        return 'waiting_evidence', 'Need verified exact-source clean-air controller diagnostics in a matched slow sector.', observations
    observations['own_clean_sectors'] = clean[:5]
    observations['comparison_limit'] = 'Public P2 sector comparisons match lap, compound and wetness. They may include traffic. The clean tag describes only the audited own-seat calls.'
    return 'eligible', 'Repeated sector losses overlap clean own-seat controller observations. Confirm the limiter and compare clean runs before proposing more pace.', observations


def evidence(focus, audit=None):
    """Nominate planning scope from current verified records, without choosing a tune."""
    focus = focus or {}
    match_id, seat = focus.get('match_id'), focus.get('seat')
    public = focus.get('public_analysis') or {}
    if (public.get('status') != 'verified' or not match_id or public.get('match_id') != match_id
            or type(seat) is not int or public.get('our_seat', public.get('seat')) != seat):
        public = {}
    track = (public.get('track') or {}).get('id')
    trace = focus.get('training') or {}
    audit = audit or {}
    if (audit.get('status') != 'verified_replay' or audit.get('match_id') != match_id
            or audit.get('seat', seat) != seat or audit.get('action_mismatches') != 0
            or trace.get('status') != 'verified' or trace.get('match_id') != match_id
            or trace.get('seat') != seat or not trace.get('sha256') or audit.get('trace_sha256') != trace['sha256']):
        audit = {}

    checks = {'parkland_pit_timing': _parkland, 'crossover_corner_recovery': _crossover,
              'highland_clean_pace': _highland}
    eligible = []
    entries = {}
    for key, card in CATALOG.items():
        if not track:
            status, reason, observations = 'waiting_evidence', 'Need the verified public replay for this match and seat.', {}
        elif track != card['track_id']:
            status, reason, observations = 'out_of_scope', 'The latest verified result is from a different circuit.', {}
        else:
            status, reason, observations = checks[key](public, seat, audit)
        if status == 'eligible':
            eligible.append(key)
        entries[key] = {**card, 'catalog_id': key, 'status': status, 'reason': reason, 'observations': observations}
    return {'schema': VERSION, 'source_match_id': match_id, 'track_id': track, 'eligible': eligible, 'entries': entries,
            'limits': 'Eligibility supports a bounded hypothesis. Replay cannot establish race gains or transfer to an unobserved condition.'}
