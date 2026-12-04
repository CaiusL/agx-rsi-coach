"""Structural/map-binding smoke checks; real-input replay runs separately."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import time


def load(folder):
    sys.path.insert(0,str(folder))
    for key in {p.stem for p in folder.glob('*.py')}:
        sys.modules.pop(key, None)
    spec=importlib.util.spec_from_file_location('candidate_racing',folder/'agent.py')
    agent=importlib.util.module_from_spec(spec);spec.loader.exec_module(agent)
    return agent


def run(folder):
    checks=[]
    def record(name,ok,detail):checks.append({'name':name,'ok':bool(ok),'detail':detail})
    agent = load(folder)
    driver=sys.modules['formula_driver']
    record('driver_api',all(callable(getattr(driver,k,None)) for k in ('Driver','load_plan','load_mechanics')),
           'Candidate exports the dispatcher/asset loading contract')
    agent.init({'contract_id':'rsi-racing-4.4','seat':0,'role':0,'seed':1,'weights_dir':str(folder)})
    loader=getattr(agent,'_load_main',None)
    for track in ('parkland','highland','crossover'):
        bound=agent._drivers.get(track)
        if bound is None and callable(loader):
            bound=loader(track)
        record('driver_bind_'+track,bound is not None and bound.length>0,
               'Candidate constructed using this track\'s validated numeric assets')
    action=agent.act({'phase':'qualifying'})
    contract=importlib.util.spec_from_file_location('racing_action_contract',Path(__file__).with_name('replay_racing.py'))
    validator=importlib.util.module_from_spec(contract);contract.loader.exec_module(validator)
    problem=validator.action_error(action)
    record('driver_action_contract',not problem,problem or 'act returned finite legal racing controls')
    record('unknown_position_idle',isinstance(action,dict) and action.get('throttle')==0,
           'Missing track position does not launch a car on guessed geometry')
    return checks


def experiment_checks(folder, baseline, grid, scope, budget_ms=None):
    """Exercise all binding/condition paths and enforce isolation on fresh inputs."""
    spec = importlib.util.spec_from_file_location('racing_action_contract', Path(__file__).with_name('replay_racing.py'))
    validator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(validator)

    def bind(path):
        agent = load(path)
        module = sys.modules['formula_driver']
        original = module.Driver.act
        errors = []

        def act(driver, observation):
            try:
                return original(driver, observation)
            except Exception as exc:
                errors.append(str(exc))
                raise

        module.Driver.act = act
        return agent, errors

    before, prior_errors = bind(baseline)
    after, candidate_errors = bind(folder)
    checks = []
    profiles = {'dry': (0., 0.), 'damp': (.25, .25), 'wet': (.75, .75),
                'saturated': (1., 1.), 'wetting': (.25, .26), 'drying': (.75, .74)}
    for track in ('parkland', 'highland', 'crossover'):
        fixture = json.loads((grid / f'{track}.json').read_text())
        context = {'contract_id': fixture['metadata']['rules_version'], 'seat': 0,
                   'role': 0, 'seed': 1}
        for profile, samples in profiles.items():
            for phase in ('race', 'qualifying'):
                before.init({**context, 'weights_dir': str(baseline)})
                after.init({**context, 'weights_dir': str(folder)})
                prior_errors.clear()
                candidate_errors.clear()
                problems = []
                elapsed_ms = 0.
                observation = copy.deepcopy(fixture['observation'])
                observation['phase'] = phase
                observation.setdefault('rivals', [])
                previously_active = False
                for index, wetness in enumerate(samples):
                    observation['time'] += .034
                    observation['tick'] += 2
                    observation['weather'].update(track_wetness=wetness,
                        condition='wet' if wetness >= .5 else 'damp' if wetness > .05 else 'dry')
                    prior = before.act(copy.deepcopy(observation))
                    start = time.perf_counter()
                    action = after.act(copy.deepcopy(observation))
                    elapsed_ms = max(elapsed_ms, (time.perf_counter() - start) * 1000)
                    if problem := validator.action_error(action):
                        problems.append(problem)
                    elif (type(action.get('ers_mode')) is not int or not 0 <= action['ers_mode'] <= 3
                          or type(action.get('aero_mode')) is not int or not 0 <= action['aero_mode'] <= 1):
                        problems.append('Invalid energy or aero mode')
                    if after._track_id != track or candidate_errors:
                        problems.append('Driver failed to bind or used fallback: ' + ', '.join(candidate_errors[:2]))
                    active_profile = profile if index or samples[0] == samples[1] else (
                        'damp' if profile == 'wetting' else 'wet')
                    in_scope = (scope['track'] in (None, track) and scope['weather'] in (None, active_profile)
                                and (not scope.get('launch') or phase == 'race'))
                    if not in_scope and not previously_active and (prior_errors or validator.actions_differ(prior, action)):
                        problems.append('Out-of-scope action differs from the archived parent')
                    previously_active |= in_scope
                    if index == 1 and hasattr(after, '_rsi_weather'):
                        driver = after._drivers[track]
                        if driver._rsi_weather_profile != profile:
                            problems.append('Weather adapter selected a different profile')
                if budget_ms is not None and elapsed_ms > budget_ms:
                    problems.append(f'Callback exceeded {budget_ms:g} ms')
                if phase == 'race' and profile in ('dry', 'damp'):
                    before_driver, after_driver = before._drivers[track], after._drivers[track]
                    def mandatory_pit(driver):
                        active = getattr(driver, '_opening_race_driver', None)
                        if active is not None and not hasattr(driver, 'c') and hasattr(active, 'c'):
                            driver = active
                        compound = driver.c['compound']
                        driver.s = driver.p['pit_entry_s'] - 50
                        driver.c.update(pit_state=0, lap=observation['laps_total'] - 2)
                        driver.compounds = {compound}
                        driver.wet_race = False
                        request, compound_next = driver.pit()
                        return request is True and compound_next in {'soft', 'medium', 'hard'} - {compound}

                    if mandatory_pit(before_driver) and not mandatory_pit(after_driver):
                        problems.append('Missing the required second dry compound at the final legal stop')
                checks.append({'name': f'{track}/{profile}/{phase}', 'ok': not problems,
                               'detail': '; '.join(dict.fromkeys(problems)), 'max_callback_ms': round(elapsed_ms, 3)})
    return checks


if __name__=='__main__':
    try:
        checks = run(Path(sys.argv[1]))
        if len(sys.argv) == 6:
            checks += experiment_checks(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), json.loads(sys.argv[4]), json.loads(sys.argv[5]))
    except Exception as exc:checks=[{'name':'driver_runtime','ok':False,'detail':f'{type(exc).__name__}: {exc}'}]
    report='\n'.join(('PASS' if c['ok'] else 'FAIL')+' '+c['name']+': '+c['detail'] for c in checks)
    print(json.dumps({'ok':all(c['ok'] for c in checks),'checks':checks,'report':report+
        '\nMap binding and API smoke checks only; recorded-input replay and real matches remain necessary.'}))
