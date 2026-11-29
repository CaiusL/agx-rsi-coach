"""Trusted adapter for optional Racing strategy profiles in archived dispatchers."""

# This source is appended to a verified dispatcher by the Racing experiment harness.
# The dispatcher retains circuit binding, action handling and emergency fallback.
_rsi_base_act = act
_rsi_base_init = init
_rsi_weather_state = None


def init(context):
    global _rsi_weather_state
    _rsi_weather_state = None
    _rsi_base_init(context)


def _rsi_weather(observation):
    global _rsi_weather_state
    weather = observation.get('weather') or {}
    if not isinstance(weather, dict):
        _rsi_weather_state = None
        return None
    moisture = weather.get('track_wetness')
    if type(moisture) not in (int, float) or not 0 <= moisture <= 1:
        _rsi_weather_state = None
        return None
    phase = observation.get('phase')
    stamp = observation.get('time')
    explicit = weather.get('condition')
    trend = explicit if explicit in ('wetting', 'drying') else None
    if type(stamp) in (int, float):
        anchor, since, prior = moisture, stamp, (None, stamp)
        if _rsi_weather_state is not None and _rsi_weather_state[0] == phase:
            _, anchor, since, prior = _rsi_weather_state
            delta = moisture - anchor
            if stamp < since:
                anchor, since, prior = moisture, stamp, (None, stamp)
            elif abs(delta) >= .001:
                anchor, since, prior = moisture, stamp, ('wetting' if delta > 0 else 'drying', stamp)
            elif stamp - since > 2:
                anchor, since = moisture, stamp
        _rsi_weather_state = phase, anchor, since, prior
        if trend is None and 0 <= stamp - prior[1] <= 2:
            trend = prior[0]
    return trend or ('saturated' if moisture >= .95 else 'wet' if moisture >= .5
                     else 'damp' if moisture > .05 else 'dry')


def _rsi_updates(driver, track, profile):
    defaults = getattr(driver, '_rsi_defaults', None)
    if defaults is None:
        defaults = driver._rsi_defaults = dict(driver.ctrl)
    if getattr(driver, '_rsi_weather_profile', False) == profile:
        return
    driver._rsi_weather_profile = profile
    driver._rsi_track = track
    policies = STRATEGY.get('weather_profiles', {})
    overrides = {**policies.get(profile, {}), **policies.get(f'{track}:{profile}', {})}
    # Restore only fields controlled by this adapter. Driver state and caches
    # outside those fields remain owned by the underlying strategy.
    keys = {key for name, values in policies.items() if ':' not in name or name.startswith(track + ':')
            for key in values}
    for key in keys:
        driver.ctrl[key] = overrides.get(key, defaults[key])
    if 'stops' in keys:
        driver.ctrl['wet_stops'] = list(driver.ctrl['stops'])


def act(observation):
    try:
        track = _track_id if _driver is not None else select_track(observation)
    except (ValueError, TypeError, KeyError, AttributeError):
        return _rsi_base_act(observation)
    profile = _rsi_weather(observation)
    if track in _drivers:
        driver = _drivers[track]
        phase_tick = observation.get('phase_tick')
        driver._rsi_launch = (observation.get('phase') == 'race' and type(phase_tick) is int
                              and 0 <= phase_tick < 900)
        _rsi_updates(driver, track, profile)
    return _rsi_base_act(observation)
