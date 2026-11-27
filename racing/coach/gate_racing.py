"""Structural/map-binding smoke checks; real-input replay runs separately."""
import importlib.util
import json
from pathlib import Path
import sys


def run(folder):
    checks=[]
    def record(name,ok,detail):checks.append({'name':name,'ok':bool(ok),'detail':detail})
    sys.path.insert(0,str(folder))
    for key in ('strategy', 'formula_driver', 'formula_pace'):
        sys.modules.pop(key, None)
    spec=importlib.util.spec_from_file_location('candidate_racing',folder/'agent.py')
    agent=importlib.util.module_from_spec(spec);spec.loader.exec_module(agent)
    driver=sys.modules['formula_driver']
    record('driver_api',all(callable(getattr(driver,k,None)) for k in ('Driver','load_plan','load_mechanics')),
           'Candidate exports the dispatcher/asset loading contract')
    agent.init({'contract_id':'rsi-racing-4.4','seat':0,'role':0,'seed':1,'weights_dir':str(folder)})
    for track in ('parkland','highland','crossover'):
        bound=agent._drivers.get(track)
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


if __name__=='__main__':
    try:checks=run(Path(sys.argv[1]))
    except Exception as exc:checks=[{'name':'driver_runtime','ok':False,'detail':f'{type(exc).__name__}: {exc}'}]
    report='\n'.join(('PASS' if c['ok'] else 'FAIL')+' '+c['name']+': '+c['detail'] for c in checks)
    print(json.dumps({'ok':all(c['ok'] for c in checks),'checks':checks,'report':report+
        '\nMap binding and API smoke checks only; recorded-input replay and real matches remain necessary.'}))
