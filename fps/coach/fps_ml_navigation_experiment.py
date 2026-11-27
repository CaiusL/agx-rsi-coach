"""Reproducible, bounded navigation-planner experiment with frozen ML weights.

This is an offline adviser experiment. It never stages or uploads an agent.
"""
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

from coach import fps_full_navigation as navigation, ml_data
from coach.experiment_paths import new_fps_run
from coach.public_match_data import save


def summary(report):
    rows=[]
    for mid in report['maps']:
        cases=[case for case in report['cases'] if case['map_id']==mid]
        if cases:
            rows.append({'map_id':mid,'cases':len(cases),
                         'strict':sum(bool(c.get('prompt_completion')) for c in cases),
                         'eventual':sum(bool(c.get('arrived')) for c in cases),
                         'blocked_motion_s':round(sum(c.get('blocked_motion_s',0) for c in cases),3),
                         'worst_dwell_s':max(c.get('longest_dwell_s',0) for c in cases)})
    return {'strict':report['prompt_completions'],'eventual':report['arrivals'],
            'cases':report['case_count'],'errors':report['errors'],
            'unavailable':report['unavailable_cases'],'wall_seconds':report['wall_seconds'],
            'navigation_summary':report.get('navigation_summary'),'by_map':rows}


def freeze_checkpoint(destination):
    """Copy an internally consistent checkpoint without changing the learner."""
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    model_path=destination/'model.npz';report_path=destination/'report.json'
    if model_path.exists() or report_path.exists():
        report=json.loads(report_path.read_text())
        if hashlib.sha256(model_path.read_bytes()).hexdigest()!=report['model_sha256']:
            raise ValueError('Frozen experiment checkpoint does not match its report')
        return report,model_path
    folder=ml_data.STORE/'fps/engine_policy'
    for _ in range(5):
        raw=(folder/'report.json').read_bytes();report=json.loads(raw)
        content=(folder/'model.npz').read_bytes()
        if hashlib.sha256(content).hexdigest()==report['model_sha256']:
            save(report_path,report);model_path.write_bytes(content)
            return report,model_path
    raise ValueError('Learner checkpoint changed while freezing the experiment')


def run(destination,*,calibration_seconds=90,max_trials=64,heldout_seed=731391,reuse=True):
    from coach import fps_ml_curriculum as curriculum
    from coach.fps_ml_traversal import cache_digest
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    report,model_path=freeze_checkpoint(destination);started=time.monotonic()
    phases={};reports={}

    def measure(name,mode,*,selected_report=None,caches=None,reset_seed=None):
        selected_report=selected_report or report
        path=destination/name/'learner.json'
        expected={**navigation.identity(report=selected_report),'navigation_mode':mode,
                  'arrival_contract':'exact_site_0.7m_3d_settled_0.5s_v1'}
        if caches is not None:expected['traversal_cache_sha256']={mid:cache_digest(c) for mid,c in caches.items()}
        current=None
        if reuse:
            try:
                prior=json.loads(path.read_text())
                if (all(prior.get(k)==v for k,v in expected.items()) and prior.get('case_count')==60
                        and (prior.get('selection') or {}).get('reset_seed')==reset_seed):current=prior
            except (OSError,ValueError,KeyError):pass
        if current is None:
            current=navigation.measure(report=selected_report,model_path=model_path,output_dir=path.parent,
                learner_navigation=mode,traversal_cache=caches,reset_seed=reset_seed)
        reports[name]=current;phases[name]=summary(current)
        save(destination/'progress.json',{'phase':name,'completed':phases,'model_sha256':report['model_sha256']})
        print(json.dumps({'phase':name,**phases[name]}),flush=True)
        return current

    measure('raw','raw')
    measure('checked','checked')
    calibration_started=time.monotonic()
    prepared=curriculum.prepare_navigation(report,model_path=model_path,
        max_wall_seconds=calibration_seconds,max_trials=max_trials)
    calibrated_report=copy.deepcopy(report);calibration=copy.deepcopy(prepared['summary'])
    calibration['cache_paths']={};caches=prepared['caches']
    # Freeze costs before any development/held-out evaluation; test outcomes
    # never update these connection statistics or the local model.
    for mid,cache in caches.items():
        cache_path=destination/'traversal'/f'{mid}.json';save(cache_path,cache)
        calibration['cache_paths'][mid]=str(cache_path.resolve())
    calibration['cache_sha256']={mid:cache_digest(cache) for mid,cache in caches.items()}
    calibrated_report['navigation_calibration']=calibration
    save(destination/'calibrated-report.json',calibrated_report)
    phases['calibration']={**calibration,'experiment_wall_seconds':round(time.monotonic()-calibration_started,6)}
    measure('learned','learned',selected_report=calibrated_report,caches=caches)
    measure('heldout-raw','raw',reset_seed=heldout_seed)
    measure('heldout-learned','learned',selected_report=calibrated_report,caches=caches,reset_seed=heldout_seed)
    comparisons={
        'geometry_and_recovery':navigation.compare_reports(reports['raw'],reports['checked']),
        'learned_cost_increment':navigation.compare_reports(reports['checked'],reports['learned']),
        'combined':navigation.compare_reports(reports['raw'],reports['learned']),
        'heldout_resets':navigation.compare_reports(reports['heldout-raw'],reports['heldout-learned'])}
    result={'status':'measured','measured_at':datetime.now(timezone.utc).isoformat(),
            'model_sha256':report['model_sha256'],'generation':report['generation'],
            'wall_seconds':round(time.monotonic()-started,6),'phases':phases,'comparisons':comparisons,
            'may_promote':False,
            'protocol':'Frozen local ML model; identical exact 0.7m 3D site-centre arrival and 0.5s settling, '
                'reference allowances and timeout. Same 60 development cases for raw, checked/recovery and '
                'simulation-cost planners. A separate 60-case reset book varies supported positions/headings '
                'using an evaluation-only seed. Calibration uses TRAIN-only graph journeys and its own seeds. '
                'Rule recovery interventions are disclosed. No weight fitting or calibration uses test outcomes.',
            'limits':'Seen maps and a small route book, not exhaustive map coverage or an independent unseen-map test. '
                'Simulator physics and collision approximation can differ from the game. No opponents/combat.'}
    save(destination/'results.json',result)
    print(json.dumps({'status':'completed','results':str(destination/'results.json'),'wall_seconds':result['wall_seconds']}),flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination',nargs='?',type=Path,
                        help='Output directory (default: a new run under state/experiments/fps)')
    parser.add_argument('--calibration-seconds',type=float,default=90)
    parser.add_argument('--max-trials',type=int,default=64)
    parser.add_argument('--heldout-seed',type=int,default=731391)
    parser.add_argument('--no-reuse',action='store_true')
    args=parser.parse_args()
    destination=args.destination if args.destination is not None else new_fps_run('ml-navigation')
    run(destination,calibration_seconds=args.calibration_seconds,max_trials=args.max_trials,
        heldout_seed=args.heldout_seed,reuse=not args.no_reuse)
