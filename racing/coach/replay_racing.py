"""Replay legal racing observations through the packaged driver and dispatcher."""
import importlib.util
import copy
import json
import math
from pathlib import Path
import sys


def action_error(action):
    if not isinstance(action, dict):
        return 'act must return an action object'
    for key, low, high in (('throttle', 0, 1), ('brake', 0, 1), ('steer', -1, 1)):
        value = action.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            return f'{key} must be finite and in [{low}, {high}]'
    for key, low, high in (('ers_mode', 0, 3), ('aero_mode', 0, 1)):
        if key in action and (type(action[key]) is not int or not low <= action[key] <= high):
            return f'{key} must be an integer in [{low}, {high}]'
    for key in ('override','aid','pit_request'):
        if key in action and type(action[key]) is not bool:return key+' must be boolean'
    if action.get('pit_compound') not in (None,'soft','medium','hard'):return 'Invalid pit compound'
    return None


def run(folder, trace, baseline_folder=None, *, inspect=None, inspect_pair=None):
    sys.path.insert(0, str(folder))
    for name in ('strategy', 'formula_driver', 'formula_pace'):
        sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location('racing_candidate', folder/'agent.py')
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)
    frozen = sys.modules['formula_driver']
    original = frozen.Driver.act
    swallowed = []

    def observed(driver, observation):
        try:
            return original(driver, observation)
        except Exception as exc:
            swallowed.append(f'{type(exc).__name__}: {exc}')
            raise
    frozen.Driver.act = observed
    baseline=None;baseline_swallowed=[]
    if baseline_folder is not None:
        sys.path.insert(0,str(baseline_folder))
        for name in ('strategy', 'formula_driver', 'formula_pace'):
            sys.modules.pop(name, None)
        spec=importlib.util.spec_from_file_location('racing_baseline',baseline_folder/'agent.py')
        baseline=importlib.util.module_from_spec(spec);spec.loader.exec_module(baseline)
        baseline_driver=sys.modules['formula_driver'];baseline_original=baseline_driver.Driver.act
        def observed_baseline(driver,observation):
            try:return baseline_original(driver,observation)
            except Exception as exc:
                baseline_swallowed.append(str(exc));raise
        baseline_driver.Driver.act=observed_baseline
    changed=baseline_errors=baseline_mismatches=recorded_active=0
    steering_effects={'changed_commands':0,'abs_increased':0,'abs_decreased':0,
                      'saturated_before':0,'saturated_after':0,'max_delta':0.,'examples':[]}
    calls = errors = invalid = unbound = mismatched = 0
    phases = {}
    examples = []
    initialized = False
    with trace.open() as stream:
        for line in stream:
            row = json.loads(line)
            if row.get('type') == 'metadata':
                participant = row['participants'][0]
                agent.init({'contract_id': row['rules_version'], 'seat': participant['seat'],
                            'role': participant.get('role', 0), 'seed': row.get('seed', 1),
                            'weights_dir': str(folder)})
                initialized = True
                if baseline is not None:
                    baseline.init({'contract_id':row['rules_version'],'seat':participant['seat'],
                        'role':participant.get('role',0),'seed':row.get('seed',1),'weights_dir':str(baseline_folder)})
            observation = row.get('observation')
            if not isinstance(observation, dict):
                continue
            if not initialized:
                raise ValueError('Racing replay needs metadata before observations')
            calls += 1
            car = observation.get('self') or {}
            phase = str(observation.get('phase'))
            active = phase in ('qualifying', 'race') and car.get('status') == 'racing'
            state = phases.setdefault(phase, {'calls': 0, 'active_calls': 0, 'braking_calls': 0,
                                              'full_braking_calls':0,'bound_active_calls': 0})
            state['calls'] += 1
            state['active_calls'] += active
            try:
                action = agent.act(copy.deepcopy(observation) if baseline is not None else observation)
                if inspect is not None and active:
                    inspect(observation, action, getattr(agent, '_driver', None), row)
                if baseline is not None:
                    try:
                        prior=baseline.act(copy.deepcopy(observation))
                        baseline_errors+=bool(action_error(prior))
                        if active:
                            if inspect_pair is not None:
                                inspect_pair(observation, action, prior, row)
                            delta=actions_differ(action,prior)
                            changed+=delta
                            state['changed_active_actions']=state.get('changed_active_actions',0)+delta
                            recorded=row.get('action')
                            if isinstance(recorded,dict) and not row.get('fault'):
                                recorded_active+=1
                                baseline_mismatches+=actions_differ(prior,recorded)
                            before,after=prior.get('steer'),action.get('steer')
                            if all(type(v) in (int,float) and math.isfinite(v) for v in (before,after)):
                                steering_effects['saturated_before']+=abs(before)>.95
                                steering_effects['saturated_after']+=abs(after)>.95
                                delta=abs(after-before)
                                if delta>1e-8:
                                    steering_effects['changed_commands']+=1
                                    steering_effects['abs_increased']+=abs(after)>abs(before)+1e-8
                                    steering_effects['abs_decreased']+=abs(after)<abs(before)-1e-8
                                    steering_effects['max_delta']=max(steering_effects['max_delta'],delta)
                                    example={'tick':observation.get('tick'),'phase':phase,'before':before,'after':after,
                                        'delta':delta,'front_sliding':car.get('front_sliding'),'n':car.get('n'),
                                        'reported_steer':car.get('steer'),'wetness':(observation.get('weather') or {}).get('track_wetness')}
                                    steering_effects['examples']=sorted(steering_effects['examples']+[example],
                                        key=lambda r:r['delta'],reverse=True)[:3]
                    except Exception:baseline_errors+=1
                problem = action_error(action)
                invalid += bool(problem)
                if problem and len(examples) < 3:
                    examples.append({'step': row.get('step'), 'invalid_action': problem})
                if isinstance(action, dict):
                    state['braking_calls'] += active and action.get('brake',0)>.05
                    state['full_braking_calls'] += active and action.get('throttle') == 0 and action.get('brake') == 1
                if active and all(type(car.get(k)) in (int, float) and math.isfinite(car[k]) for k in ('x', 'y')):
                    driver = getattr(agent, '_driver', None)
                    if driver is None:
                        unbound += 1
                        if len(examples) < 3:
                            examples.append({'step': row.get('step'), 'phase': phase,
                                             'error': 'Track dispatch returned idle for an active, located car'})
                    else:
                        state['bound_active_calls'] += 1
                        length = observation.get('track_length_m')
                        if type(length) in (int, float) and (not math.isfinite(length) or abs(driver.length-length) > .1):
                            mismatched += 1
                            if len(examples) < 3:
                                examples.append({'step': row.get('step'), 'phase': phase,
                                                 'error': 'Bound driver length differs from the observed track'})
            except Exception as exc:
                errors += 1
                if len(examples) < 3:
                    examples.append({'step': row.get('step'), 'error': f'{type(exc).__name__}: {exc}'})
    facts = {'calls': calls, 'phases': phases, 'exceptions': errors, 'invalid_returns': invalid,
             'unbound_active_calls': unbound, 'wrong_track_calls': mismatched,
             'swallowed_errors': len(swallowed), 'examples': examples + swallowed[:2]}
    if baseline is not None:facts.update(changed_active_actions=changed,baseline_errors=baseline_errors+len(baseline_swallowed),
        recorded_active_actions=recorded_active,baseline_action_mismatches=baseline_mismatches,steering_effects=steering_effects)
    return calls > 0 and not (errors or invalid or unbound or mismatched or swallowed), facts


def actions_differ(left, right):
    for key in set(left)|set(right):
        a,b=left.get(key,0),right.get(key,0)
        if type(a) in (int,float,bool) and type(b) in (int,float,bool):
            if not math.isclose(a,b,abs_tol=1e-8):
                return True
        elif a!=b:
            return True
    return False


if __name__ == '__main__':
    try:
        ok, facts = run(Path(sys.argv[1]), Path(sys.argv[2]),Path(sys.argv[3]) if len(sys.argv)>3 else None)
        print(json.dumps({'ok': ok, 'facts': facts}))
    except Exception as exc:
        print(json.dumps({'ok': False, 'facts': {'error': f'{type(exc).__name__}: {exc}'}}))
