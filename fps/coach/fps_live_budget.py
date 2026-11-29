"""CPU-budget checks using the FPS buy-to-live callback protocol.

These are local CPU measurements, not certification of AGX hardware. The
platform's first-call grace applies to callback ONE, never to first live play.
Source: https://agx.cool/docs/agent/fps.zh.md, section 9.
"""
import argparse
import copy
import hashlib
import importlib.util
from io import BytesIO
import json
import math
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from zipfile import BadZipFile, ZipFile

VERSION=3
LIMITS={'initialization_cpu_ms':2000.,'first_callback_cpu_ms':1000.,
        'subsequent_callback_cpu_ms':50.,'seat_total_cpu_ms':64000.}
HELPERS=('strategy','nav_geometry','nav_ml','nav_budget')
# An entire seat can legally consume 64 CPU seconds. Leave wall time for
# deserialization and the independent mixed-map and side-switch probes.
RELEASE_TIMEOUT=120.


def _encode(value):
    return json.dumps(value,allow_nan=False,separators=(',',':'))


def package_identity(folder):
    folder=Path(folder)
    files={str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest()
           for p in sorted(folder.rglob('*')) if p.is_file() and p.suffix in ('.py','.npz','.json')}
    return {'files':files,'sha256':hashlib.sha256(_encode(files).encode()).hexdigest()}


def _load(folder):
    folder=Path(folder);sys.dont_write_bytecode=True
    for name in set(HELPERS) | {path.stem for path in folder.glob('*.py')}:
        sys.modules.pop(name,None)
    sys.path.insert(0,str(folder))
    try:
        spec=importlib.util.spec_from_file_location('strategy',folder/'strategy.py')
        book=importlib.util.module_from_spec(spec);spec.loader.exec_module(book);sys.modules['strategy']=book
        spec=importlib.util.spec_from_file_location('_live_budget_agent',folder/'agent.py')
        agent=importlib.util.module_from_spec(spec);spec.loader.exec_module(agent)
    finally:sys.path.pop(0)
    return agent


def run_sequence(agent,raw_observations,*,initialization_cpu_ms=0.,decoder=json.loads,encoder=_encode,
                 cpu_clock=time.process_time,wall_clock=time.perf_counter,validator=None):
    """Time JSON decode, unwrapped act and response encoding inside one CPU interval.

    Continue diagnostically after a violation so later costs remain visible.
    ``would_disable_at_callback`` reports where AGX would stop this seat.
    """
    if validator is None:
        from coach.gate_fps import action_error
        validator=action_error
    calls=[];first_fault=None;live_transitions=[];previous_side=None;previous_phase=None
    cumulative=float(initialization_cpu_ms)
    for index,raw in enumerate(raw_observations,1):
        started=cpu_clock();wall_started=wall_clock();observation={};action=None;error=None;response=None
        try:
            observation=decoder(raw)
            action=agent.act(observation)
            response=encoder(action)
        except Exception as exc:error=type(exc).__name__+': '+str(exc)[:220]
        cpu_ms=(cpu_clock()-started)*1000;wall_ms=(wall_clock()-wall_started)*1000
        cumulative+=cpu_ms
        illegal=validator(action) if error is None else None
        budget=LIMITS['first_callback_cpu_ms' if index==1 else 'subsequent_callback_cpu_ms']
        problems=[]
        if error:problems.append(error)
        if illegal:problems.append('illegal_action: '+str(illegal))
        if cpu_ms>budget:problems.append('callback_cpu_limit')
        if cumulative>LIMITS['seat_total_cpu_ms']:problems.append('seat_cumulative_cpu_limit')
        if problems and first_fault is None:first_fault=index
        phase=observation.get('phase');side=observation.get('side')
        player=observation.get('me')
        call={'callback_index':index,'phase':phase,'side':side,'round_index':observation.get('round_index'),
              'match_tick':observation.get('match_tick'),
              'round_tick':observation.get('round_tick'),'cpu_ms':round(cpu_ms,6),'wall_ms':round(wall_ms,6),
              'budget_cpu_ms':budget,'within_cpu_budget':cpu_ms<=budget,'cumulative_cpu_ms':round(cumulative,6),
              'response_bytes':len(response.encode()) if isinstance(response,str) else None,
              'empty_action':action=={},'active_live':phase=='live' and (not isinstance(player,dict) or player.get('alive',True)),
              'problems':problems}
        calls.append(call)
        if phase=='live' and (phase!=previous_phase or side!=previous_side):
            live_transitions.append(call)
        previous_phase,previous_side=phase,side
    after_first=[c['cpu_ms'] for c in calls[1:]]
    live=[c for c in calls if c['phase']=='live']
    errors=[c for c in calls if c['problems']]
    initialization_ok=initialization_cpu_ms<=LIMITS['initialization_cpu_ms']
    return {'ok':initialization_ok and not errors,'callbacks':len(calls),'calls':calls,
        'initialization_cpu_ms':round(initialization_cpu_ms,6),'initialization_within_budget':initialization_ok,
        'first_callback':calls[0] if calls else None,'first_live_callback':live[0] if live else None,
        'live_transitions':live_transitions,
        'empty_active_live_callbacks':sum(c['empty_action'] and c['active_live'] for c in live),
        'max_post_first_cpu_ms':max(after_first,default=0.),
        'post_first_p95_cpu_ms':sorted(after_first)[max(0,math.ceil(.95*len(after_first))-1)] if after_first else 0.,
        'total_cpu_ms_including_initialization':round(cumulative,6),'violations':errors,
        'would_disable_at_callback':0 if not initialization_ok else first_fault,
        'limits':LIMITS,'measurement':'process_time; JSON observation decode + original act + response encode, no instrumentation wrappers',
        'sample_only':True,'whole_game_cpu_budget_certified':False}


def _worker(request):
    folder=Path(request['folder']);identity=package_identity(folder)
    raw=json.loads(Path(request['sequence']).read_text())
    context=request['context']
    start=time.process_time();wall=time.perf_counter()
    agent=_load(folder)
    agent.init(json.loads(_encode(context)))
    initialization_cpu_ms=(time.process_time()-start)*1000
    initialization_wall_ms=(time.perf_counter()-wall)*1000
    result=run_sequence(agent,raw,initialization_cpu_ms=initialization_cpu_ms)
    result.update(initialization_wall_ms=round(initialization_wall_ms,6),
        identity=identity,package_inputs_unchanged=identity==package_identity(folder),
        peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*(1 if sys.platform=='darwin' else 1024),
        python=sys.version.split()[0])
    result['ok']=result['ok'] and result['package_inputs_unchanged']
    if request.get('compact'):
        result.pop('calls')
        result['violations']=result['violations'][:3]
    return result


def staged_observations(record,*,side='attack',buy_calls=120,live_calls=30,spawn_index=0,
                        round_index=0,start_tick=0,include_map=True,seat=None):
    """Public map at first BUY only; callback 121 is live, with zero velocity.

    Static live poses intentionally stress repeated callbacks and replanning;
    this is not a movement rollout or a prediction of route completion.
    """
    from coach.fps_tactics import base_observation
    mapping=record['map'];spawns=mapping['spawns']['T' if side=='attack' else 'CT']
    spawn=spawns[min(spawn_index,len(spawns)-1)]
    observation=base_observation(side)
    observation.update(seat=(6 if side=='attack' else 5) if seat is None else seat,
        team=1,role=0,rules_version='rsi-fps-5.5',
        map_id=mapping['id'],round_index=round_index,buy_deadline_tick=start_tick+1860)
    observation['me'].update(x=spawn['position'][0],y=spawn['position'][1],z=spawn['position'][2],
        yaw=spawn.get('yaw',0.),pitch=0.,vx=0.,vy=0.,vz=0.,crouch=False,grounded=True,
        cash=150,ammo=20,armor=100.,helmet=False,carrying_bomb=False,has_kit=False,
        active_slot=1,weapons=[None,{'id':'pistol','ammo':20,'reserve':60,'shot_ready':0}, {'id':'knife'}])
    observation['bomb']={'state':'held','carrier':5,'site':None,'position':spawn['position'],'fuse_end_tick':None}
    observation.pop('map',None)
    public_map={k:v for k,v in mapping.items() if k!='render'}
    result=[]
    for index in range(buy_calls+live_calls):
        current=copy.deepcopy(observation)
        current['phase']='buy' if index<buy_calls else 'live'
        current['round_tick']=index*3
        current['match_tick']=start_tick+current['round_tick']
        current['phase_remaining_ticks']=max(0,(buy_calls-index)*3) if index<buy_calls else 6900-(index-buy_calls)*3
        if index==0 and include_map:current['map']=public_map
        result.append(_encode(current))
    return result


def side_switch_observations(record,*,live_calls=30,spawn_index=0):
    """Keep one initialized seat and reuse the map across opposite-side rounds."""
    opening=staged_observations(record,side='defend',live_calls=live_calls,spawn_index=spawn_index,seat=5)
    switched=staged_observations(record,side='attack',live_calls=live_calls,spawn_index=spawn_index,
                                 round_index=12,start_tick=12*7200,include_map=False,seat=5)
    return opening+switched


def _actual_observations(path):
    rows=[];metadata={};faults=[]
    with Path(path).open() as stream:
        for line in stream:
            row=json.loads(line)
            if row.get('type')=='metadata':metadata=row
            if isinstance(row.get('observation'),dict):
                rows.append(_encode(row['observation']))
                if row.get('fault'):faults.append(len(rows))
    if not rows:raise ValueError('No recorded own observations')
    return rows,{'path':str(Path(path).resolve()),'sha256':hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                 'recorded_fault_callbacks':faults,'metadata':{k:metadata.get(k) for k in ('job_id','game_id','rules_version','seed')}}


def _run_worker(path, request, timeout):
    path.write_text(_encode(request))
    try:
        done=subprocess.run([sys.executable,'-I',str(Path(__file__).resolve()),'--worker',str(path)],
                            capture_output=True,text=True,check=True,timeout=timeout)
        result=json.loads(done.stdout)
        if not isinstance(result,dict) or type(result.get('ok')) is not bool:
            raise ValueError('Invalid runtime worker result')
        return result
    except subprocess.TimeoutExpired:
        return {'ok':False,'infrastructure_error':True,'error':'Runtime worker exceeded its wall-time allowance'}
    except subprocess.CalledProcessError as exc:
        reason=(exc.stderr or '').strip().splitlines()
        return {'ok':False,'error':reason[-1][:220] if reason else f'Runtime worker exited with status {exc.returncode}'}
    except (OSError,ValueError) as exc:
        return {'ok':False,'infrastructure_error':True,'error':type(exc).__name__+': '+str(exc)[:180]}


def _verified_release_trace(focus):
    from coach import training
    trace=focus.get('training') or {}
    if (trace.get('status')!='verified' or trace.get('match_id')!=focus.get('match_id') or
            trace.get('seat')!=focus.get('seat')):
        return None
    try:
        path,_=training.paths('fps',trace['match_id'],trace['seat'])
        stat=path.stat()
    except (OSError,ValueError,KeyError):
        return None
    if (stat.st_size,stat.st_mtime_ns)==(trace.get('file_size'),trace.get('file_mtime_ns')):
        return path
    return None


def release_check(archive, focus, records):
    """Time the exact release ZIP on a bounded set of runtime transitions."""
    from coach.training import EvidenceUnavailable
    deadline=time.monotonic()+RELEASE_TIMEOUT
    trace_path=_verified_release_trace(focus)
    synthetic_records=records or [{'map':{'id':'runtime-smoke-test','sites':[
        {'id':'A','center':[12.,0.,0.],'radius':4.},{'id':'B','center':[-12.,0.,0.],'radius':4.}],
        'spawns':{'T':[{'position':[0.,0.,0.]}],'CT':[{'position':[20.,0.,0.]}]},
        'nav':{'nodes':[],'edges':[]}}}]
    cases=[(r['map']['id']+':'+side,staged_observations(r,side=side,live_calls=100),419)
           for r in synthetic_records for side in ('attack','defend')]
    cases.extend((r['map']['id']+':side-switch',side_switch_observations(r,live_calls=100),419)
                 for r in synthetic_records)
    actual=None
    if trace_path:
        try:
            rows,actual=_actual_observations(trace_path)
        except (OSError,ValueError,TypeError) as exc:
            raise EvidenceUnavailable('Runtime preflight could not read the verified own-seat export.') from exc
        cases.append(('recorded-own-seat',rows,actual['metadata'].get('seed') or 419))
    from coach import fps_engine_maps

    identity = {
        'bundle_sha256': hashlib.sha256(archive).hexdigest(),
        'strategy_sha256': None,
        'evaluator_sha256': hashlib.sha256(
            Path(__file__).read_bytes() + Path(__file__).with_name('gate_fps.py').read_bytes()
        ).hexdigest(),
        'maps': {record['map']['id']: fps_engine_maps.fingerprint(record['map']) for record in synthetic_records},
        'recorded_inputs_sha256': actual['sha256'] if actual else None,
    }
    with tempfile.TemporaryDirectory(prefix='fps-release-runtime-') as directory:
        root=Path(directory);package=root/'bundle';sequence=root/'sequence.json';request_path=root/'request.json'
        try:
            with ZipFile(BytesIO(archive)) as bundle:
                bundle.extractall(package)
                identity['strategy_sha256'] = hashlib.sha256(bundle.read('strategy.py')).hexdigest()
        except (BadZipFile,OSError,KeyError) as exc:
            return False,'FAIL runtime_callbacks: package extraction failed: '+str(exc)[:160]
        max_callback=0.;max_transition=0.;calls=0
        scenario_results = []
        for name,rows,seed in cases:
            sequence_bytes = _encode(rows).encode()
            sequence.write_bytes(sequence_bytes)
            remaining=deadline-time.monotonic()
            if remaining<=0:
                raise EvidenceUnavailable('Runtime preflight ran out of local time before '+name)
            first=json.loads(rows[0]);context={'contract_id':'rsi-fps-5.5','seat':first.get('seat',0),
                'role':first.get('role',0),'seed':seed,'weights_dir':str(package)}
            result=_run_worker(request_path,{'folder':str(package),'sequence':str(sequence),
                'context':context,'compact':True},remaining)
            if result.get('infrastructure_error'):
                raise EvidenceUnavailable('Runtime worker unavailable for '+name+': '+result['error'])
            scenario = {
                'name': name,
                'observations_sha256': hashlib.sha256(sequence_bytes).hexdigest(),
                'seed': seed,
                **{key: result[key] for key in ('ok', 'callbacks', 'initialization_cpu_ms',
                    'max_post_first_cpu_ms', 'total_cpu_ms_including_initialization', 'empty_active_live_callbacks')
                   if key in result},
            }
            if result.get('ok') is not True:
                detail={k:result[k] for k in ('error','would_disable_at_callback','initialization_cpu_ms','violations') if k in result}
                detail.update(identity=identity, scenario=scenario, limits=LIMITS)
                violation=next(iter(result.get('violations') or ()),{})
                callback=result.get('would_disable_at_callback')
                if callback==0:
                    reason='initialization exceeded the CPU budget'
                elif callback:
                    reason=f"callback {callback} ({violation.get('phase') or 'unknown phase'}): "+', '.join(violation.get('problems') or ())
                else:
                    reason=result.get('error') or 'package changed during the check'
                return False,'FAIL runtime_callbacks: '+name+' · '+reason+' | '+_encode(detail)
            scenario_results.append(scenario)
            calls+=result['callbacks']
            max_callback=max(max_callback,result['max_post_first_cpu_ms'])
            max_transition=max(max_transition,max((c['cpu_ms'] for c in result['live_transitions']),default=0.))
    fact={'scenarios':len(cases),'callbacks':calls,'retained_maps':len(records),
          'max_post_first_cpu_ms':max_callback,'max_live_transition_cpu_ms':max_transition,
          'identity':identity,'limits':LIMITS,'scenario_results':scenario_results,
          'recorded_fault_callbacks':actual['recorded_fault_callbacks'] if actual else None,
          'recorded_inputs':'checked' if actual else 'no verified trace available'}
    return True,'PASS runtime_callbacks: '+_encode(fact)


def measure_pair(baseline_folder,candidate_folder,*,actual_trace=None,records=None,repeats=3,live_calls=30,
                 both_sides=True,side_switch=True,spawn_indices=(0,),timeout=120):
    """Measure frozen packages in fresh subprocesses, three repeats by default."""
    if repeats<1 or live_calls<1:raise ValueError('Positive repeats and live calls required')
    from coach import fps_engine_maps
    records=fps_engine_maps.maps() if records is None else records
    scenarios=[];actual=None
    if actual_trace is not None:
        rows,actual=_actual_observations(actual_trace)
        scenarios.append(('actual-own-trace',rows))
    for record in records:
        for index in spawn_indices:
            for side in ('attack','defend') if both_sides else ('attack',):
                scenarios.append((record['map']['id']+':'+side+':spawn'+str(index),
                    staged_observations(record,side=side,live_calls=live_calls,spawn_index=index)))
            if side_switch:
                scenarios.append((record['map']['id']+':side_switch:spawn'+str(index),
                    side_switch_observations(record,live_calls=live_calls,spawn_index=index)))
    policies={'baseline':Path(baseline_folder).resolve(),'candidate':Path(candidate_folder).resolve()}
    identities={name:package_identity(folder) for name,folder in policies.items()};results=[]
    with tempfile.TemporaryDirectory(prefix='fps-live-budget-') as directory:
        directory=Path(directory)
        for scenario_index,(name,sequence) in enumerate(scenarios):
            data=directory/f'sequence-{scenario_index}.json';data.write_text(json.dumps(sequence))
            first=json.loads(sequence[0]);seat=first.get('seat',0)
            for policy,folder in policies.items():
                for repeat in range(repeats):
                    request={'folder':str(folder),'sequence':str(data),'context':{
                        'contract_id':'rsi-fps-5.5','seat':seat,'role':0,'seed':419,'weights_dir':str(folder)}}
                    if name=='actual-own-trace' and actual:
                        request['context']['seed']=actual['metadata'].get('seed') or 419
                    result=_run_worker(directory/'request.json',request,timeout)
                    results.append({'scenario':name,'policy':policy,'repeat':repeat,**result})
    unchanged={name:identity==package_identity(policies[name]) for name,identity in identities.items()}
    candidate=[r for r in results if r['policy']=='candidate']
    summary={}
    for name in policies:
        samples=[r for r in results if r['policy']==name]
        summary[name]={'runs':len(samples),'passed':sum(r['ok'] for r in samples),
            'max_post_first_cpu_ms':max((r.get('max_post_first_cpu_ms',0) for r in samples),default=0.),
            'max_first_live_cpu_ms':max(((r.get('first_live_callback') or {}).get('cpu_ms',0) for r in samples),default=0.),
            'max_live_transition_cpu_ms':max((c['cpu_ms'] for r in samples for c in r.get('live_transitions',[])),default=0.),
            'max_initialization_cpu_ms':max((r.get('initialization_cpu_ms',0) for r in samples),default=0.),
            'min_post_first_margin_ms':min((50-r.get('max_post_first_cpu_ms',50) for r in samples),default=0.)}
    return {'version':VERSION,'ok':bool(candidate and all(r['ok'] for r in candidate) and all(unchanged.values())),
        'source':'https://agx.cool/docs/agent/fps.zh.md#budgets','limits':LIMITS,'repeats':repeats,
        'identities':identities,'package_inputs_unchanged':unchanged,'actual_trace':actual,'summary':summary,'runs':results,
        'protocol':'Fresh process per package/scenario/repeat. Initialization includes module loading and init. '
            'Every callback CPU interval includes JSON observation decode, unwrapped act, and response encode. '
            'Only callback1 has 1s grace. Public maps arrive on the first buy callback; first live is callback121. '
            'The side-switch control keeps the same seat and agent process and omits a second map delivery. '
            'Static live poses stress repeated calls; diagnostic execution continues after budget violations.',
        'limits_of_evidence':'Local CPU/hardware and Python differ from AGX. The sampled callback windows do not certify '
            'the full 64s seat ledger or complete game. Official match/runtime receipts remain authoritative.'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker',type=Path,help=argparse.SUPPRESS)
    parser.add_argument('--baseline',type=Path,help='Extracted incumbent package')
    parser.add_argument('--candidate',type=Path,help='Extracted candidate package')
    parser.add_argument('--trace',type=Path,help='Verified own-seat JSONL')
    parser.add_argument('--repeats',type=int,default=3)
    parser.add_argument('--live-calls',type=int,default=100)
    args=parser.parse_args()
    if args.worker:
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
        print(_encode(_worker(json.loads(args.worker.read_text()))))
        return
    if not args.baseline or not args.candidate:
        parser.error('--baseline and --candidate are required')
    result=measure_pair(args.baseline,args.candidate,actual_trace=args.trace,repeats=args.repeats,live_calls=args.live_calls)
    print(_encode(result))
    if not result['ok']:
        raise SystemExit(1)


if __name__=='__main__':
    main()
