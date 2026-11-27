"""Driving skills and the race evidence used to choose a single intervention."""
from coach import racing_reference


# Ordered by when a failure costs a finish, then by where it first costs time.
# These are competing explanations to test, not diagnoses inferred from weather.
SKILLS = {
    'grip': 'Estimate front and rear reserve from compound, tyre temperatures, wear and current wetness. Compare slide onset on each axle and actual speed on the approach. A front washout and a rotating rear need different responses.',
    'braking': 'Choose entry speed while there is stopping distance. Compare target, actual speed, requested and applied brake, achieved deceleration and remaining distance. Release brake progressively as lateral demand builds.',
    'cornering': 'Turn in on a line with room for the car, balance rotation through the apex and unwind steering before adding exit throttle. Use sideslip, yaw, heading, signed wall/edge clearance and time to a common exit.',
    'traffic': 'Choose a line and relative speed that leave space to cars ahead, alongside and closing behind. Measure predicted and minimum gaps to both neighbours, overlap and lost progress, including starts and rejoins.',
    'stint': 'Complete the legal distance with enough fuel, viable tyres and a safe pit entry and merge. Measure fuel at retirement, wear, compounds used and pit interval before attributing a loss to strategy.',
    'pace': 'After a clean passage, localize time loss to entry, apex, exit or straight at common stations. Compare similar tyres, wetness and traffic; trace throttle, delivered ERS power, drag and exit speed before changing setup or deployment.',
}

PRIORITY = ('Protect legal, damage-free distance first. Follow the earliest observable loss of control or clearance '
            'before the incident. For a clean finish, prioritize the largest repeatable equal-distance time loss. '
            'Choose one driving skill, one available control or setup change and one falsifier. '
            'On a wetting or drying surface, check each axle at the bend; a race-wide wet label cannot identify which axle lost grip. '
            'Test from before the control changes through a common exit against the scoped baseline, keeping clean passes and an independent replay. '
            'Count a trial when the car reaches the relevant section and the rule changes an applied control.')


def guidance():
    return PRIORITY + '\n' + '\n'.join(f'{name} — {description}' for name, description in SKILLS.items())


def brief(focus):
    focus = focus or {}
    match = focus.get('match_id')
    public = racing_reference._public(focus) if match and type(focus.get('seat')) is int else {}
    result = public.get('our_result') or {}
    packet = {'match_id': match, 'track': (public.get('track') or {}).get('id'),
              'race_status': result.get('race_status'), 'completed_laps': result.get('completed_laps'),
              'objective': 'locate the first loss', 'investigate': [], 'mechanism': 'unresolved'}
    if not result:
        packet['next_measurement'] = 'Locate a verified same-seat race passage and its first failing or slow station.'
        return packet
    windows = [w for w in public.get('retirement_windows') or [] if w.get('phase') == 'race']
    incidents = [i for i in public.get('our_incidents') or [] if i.get('phase') == 'race']
    reason = windows[-1].get('reported_reason') if windows else None
    if windows:
        packet['retirement_reason'] = reason
        packet['approach'] = [{k: row[k] for k in ('tick','lap','s','wetness','compound','tyre_temp_c','tyre_wear',
                                'speed_mps','g_long','g_lat','brake','steer','throttle','fuel_kg') if k in row}
                              for row in windows[-1].get('preceding_public_samples') or []]
    if incidents:
        event = incidents[-1]
        packet['incident'] = {'tick': event.get('tick'), **{k:v for k,v in (event.get('payload') or {}).items() if k in ('reason','s','lap')}}
    if reason in ('fuel', 'out_of_fuel', 'fuel_depleted') or result.get('race_status') == 'disqualified':
        packet.update(objective='recover legal completion', investigate=['stint'],
                      next_measurement='Verify the official reason, fuel at the event, compound sequence and pit timeline.')
    elif reason == 'damage' or incidents or result.get('race_status') == 'retired':
        packet.update(objective='recover damage-free distance', investigate=['grip','braking','cornering','traffic'],
                      next_measurement='Replay from before the first deviation. Compare axle slip, speed error, applied brake, yaw and both traffic gaps against a clean passage.')
        sample_ticks = [s['tick'] for s in packet.get('approach', []) if type(s.get('tick')) is int]
        incident = packet.get('incident') or {}
        if incident.get('reason') == 'contact' and sample_ticks and type(incident.get('tick')) is int and min(sample_ticks) <= incident['tick'] <= max(sample_ticks):
            packet.update(investigate=['traffic','cornering'],
                          next_measurement='Locate the recorded contact against the mapped wall and the cars ahead and behind. Compare clearance before and after the first steer, yield or brake change.')
    elif result.get('race_status') == 'finished' and result.get('classified') is True:
        packet.update(objective='localize clean time loss', investigate=['pace','stint','traffic'],
                      next_measurement='Find the first repeated time deficit at common stations, separating clean air, traffic and pit intervals.')
    else:
        packet['next_measurement'] = 'Check classification, winner distance, pit legality and where forward progress was lost.'
    return packet
