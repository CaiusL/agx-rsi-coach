"""oMLX remains the author; learned advisers supply measured, uncertainty-labelled evidence."""
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import numpy as np

from coach import ml_data, ml_models, source_file
from coach.config import ROOT
from coach.strategies import effective_racing_book

MIN_FPS_MATCHES=5
MIN_RACING_MATCHES=10
_executor=None
_captures={}
_refresh=None
_last_refresh=0.


def config():
    try:return json.loads((ml_data.STORE/'config.json').read_text())
    except (OSError,ValueError):return {}


def enabled():return config().get('enabled') is True


def report(game):
    if not enabled():
        result={'status':'disabled','mode':'advisory'}
        if game=='fps':result['deployed_checkpoint']=deployed_fps_checkpoint()
        return result
    try:result=json.loads((ml_data.STORE/game/'report.json').read_text())
    except (OSError,ValueError):result={'status':'collecting_data','mode':'advisory'}
    if game=='fps' and config().get('simulation_learning',True):
        result={**result,'primary_learning':'simulation','simulation_learning':simulation_report()}
    if game=='fps' and config().get('kit_simulation_learning',False):
        result={**result,'primary_learning':'kit_simulation','kit_learning':kit_report()}
    if game=='fps' and config().get('engine_simulation_learning',False):
        result={**result,'primary_learning':'engine_simulation','engine_learning':engine_report()}
    return result


def simulation_report():
    try:return json.loads((ml_data.STORE/'fps/sim_policy/report.json').read_text())
    except (OSError,ValueError):return {'status':'awaiting_simulation_training'}


def kit_report():
    try:return json.loads((ml_data.STORE/'fps/kit_policy/report.json').read_text())
    except (OSError,ValueError):return {'status':'awaiting_kit_training'}


def engine_report():
    folder=ml_data.STORE/'fps/engine_policy'
    try:result=json.loads((folder/'report.json').read_text())
    except (OSError,ValueError):result={'status':'awaiting_engine_training'}
    try:result={**result,'training_progress':json.loads((folder/'progress.json').read_text())}
    except (OSError,ValueError):pass
    if result.get('model_sha256'):
        from coach import fps_full_navigation
        result['whole_map_navigation']=fps_full_navigation.learner_evidence(result)
    # Deployment is a property of the confirmed uploaded slot, not of training
    # generation or the presence of a ready local draft. Never persist it into
    # the mutable learner report: a publication can complete between batches.
    result['deployed_checkpoint']=deployed_fps_checkpoint(result.get('model_sha256'))
    return result


def deployed_fps_checkpoint(learner_model_sha256=None):
    """Read confirmed uploaded B provenance without staging or publishing."""
    try:
        state=json.loads((ml_data.STORE.parent/'fps.json').read_text())
        uploaded=state.get('B') or {}
        code=uploaded.get('code');book=uploaded.get('strategy')
        from coach.loop import digest
        if (not isinstance(code,str) or not code or not isinstance(book,dict) or
                not uploaded.get('submission_id') or uploaded.get('live_hash')!=digest(book,code)):
            return {'status':'unconfirmed','automatic_deployment':False}
        from coach.bundle import fps_nav_ml_identity
        identity=fps_nav_ml_identity(code)
        if identity is None:
            return {'status':'not_deployed','automatic_deployment':False}
        return {'status':'deployed',**identity,'automatic_deployment':False,
            'matches_current_learner':identity['model_sha256']==learner_model_sha256 if learner_model_sha256 else None,
            'source_sha256':hashlib.sha256(code.encode()).hexdigest(),
            'live_hash':uploaded['live_hash'],'submission_id':uploaded['submission_id'],
            'active_from':uploaded.get('active_from')}
    except (OSError,ValueError,KeyError,TypeError,AttributeError,SyntaxError):
        return {'status':'unconfirmed','automatic_deployment':False}


def compact_engine_report(result):
    """Prompt-sized evidence; complete reports remain intact for the UI."""
    original=result
    result={k:v for k,v in result.items() if k not in
            ('history','feature_names','geometry_sha256','world_identity','model_sha256','dataset_sha256','analytic_reference',
             'training_contract_identity','curriculum_source_sha256')}
    for key in ('known_map_test','heldout_route_test','initial_known_map_test','initial_heldout_route_test','validation'):
        if key in result:result[key]=[{k:v for k,v in row.items() if k!='sampled_route_ids'} for row in result[key]]
    if result.get('whole_map_navigation'):
        from coach import fps_full_navigation
        result['whole_map_navigation']=fps_full_navigation.compact(result['whole_map_navigation'])
    if result.get('journey_curriculum'):
        full=result['journey_curriculum']
        fields=('map','episodes','requested_episodes','complete','arrivals','strict_completions','wall_seconds')
        compact={k:full[k] for k in ('enabled','protocol_version','validation_seed','selection_rule') if k in full}
        for key in ('initial_validation','selected_validation'):
            if key in full:compact[key]=[{k:r[k] for k in fields if k in r} for r in full[key]]
        training={}
        for row in full.get('training') or []:
            name=row.get('map');combined=training.setdefault(name,{'map':name,'episodes':0,'arrivals':0,
                'strict_completions':0,'teacher_recovery_decisions':0,'wall_seconds':0})
            for key in ('episodes','arrivals','strict_completions','teacher_recovery_decisions','wall_seconds'):
                combined[key]+=row.get(key,0)
        if training:
            for row in training.values():row['wall_seconds']=round(row['wall_seconds'],3)
            compact['training_by_map']=list(training.values())
        guards=[{k:row[k] for k in ('cycle','selected','per_map_nonregression') if k in row}
                for row in (original.get('history') or []) if 'per_map_nonregression' in row]
        if guards:compact['checkpoint_guards']=guards
        result['journey_curriculum']=compact
    if result.get('navigation_calibration'):
        full=result['navigation_calibration']
        compact={k:full[k] for k in ('status','protocol_version','partition','wall_seconds','max_wall_seconds','max_trials','attempted_trials','reason') if k in full}
        run_fields=('selected_edges','excluded_heldout_edges','attempted_trials','new_measured_trials','reused_trials',
                    'invalid_resets','interrupted_trials','stop_reason','wall_seconds')
        compact['maps']=[{'map_id':row.get('map_id'),'entries':row.get('entries'),
            **{k:row.get('run',{})[k] for k in run_fields if k in row.get('run',{})}}
            for row in full.get('maps') or []]
        result['navigation_calibration']=compact
    if result.get('checkpoint_resume'):
        result['checkpoint_resume']={k:v for k,v in result['checkpoint_resume'].items() if k!='previous_model_sha256'}
    if result.get('pipeline_timings'):
        result['pipeline_timings']={k:result['pipeline_timings'][k] for k in
            ('training_wall_seconds','traversal_wall_seconds','full_route_wall_seconds','worker_wall_seconds')
            if k in result['pipeline_timings']}
    if result.get('navigation_evaluation'):
        result['navigation_evaluation']={k:result['navigation_evaluation'][k] for k in
            ('status','navigation_mode','case_count','arrivals','prompt_completions','measured_at','wall_seconds','reason')
            if k in result['navigation_evaluation']}
    return result


def _train_engine():
    """Keep expensive simulator Python work out of the publisher's interpreter."""
    environment={**os.environ,'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','VECLIB_MAXIMUM_THREADS':'1'}
    try:
        done=subprocess.run([sys.executable,'-m','coach','engine-learning-worker'],cwd=ROOT,env=environment,
                            capture_output=True,text=True,timeout=1800,check=True)
    except subprocess.CalledProcessError as exc:
        detail=(exc.stderr or '').strip().splitlines()
        raise RuntimeError('Engine training worker: '+(detail[-1][:250] if detail else 'failed without a diagnostic')) from exc
    result=json.loads(done.stdout.splitlines()[-1])
    return engine_report() if result.get('status')=='engine_navigation_model_trained' else result


def version(game):
    data=report(game)
    simulation=data.get('simulation_learning') or {}
    return str(data.get('dataset_fingerprint',data.get('status','disabled')))+':'+data.get('status','disabled')+':'+str(simulation.get('generation',0))+':kit'+str((data.get('kit_learning') or {}).get('generation',0))+':engine'+str((data.get('engine_learning') or {}).get('generation',0))


def planning_version(game):
    """A training counter alone must not restart a comprehensive FPS plan."""
    if game!='fps':return version(game)
    data=report(game)
    evidence={k:data.get(k) for k in ('status','model_sha256','matches','method')}
    evidence['environments']={name:{k:(data.get(name) or {}).get(k) for k in
        ('environment_version','world_identity')} for name in ('simulation_learning','kit_learning','engine_learning')}
    return hashlib.sha256(json.dumps(evidence,sort_keys=True).encode()).hexdigest()


def _pool():
    global _executor
    if _executor is None:_executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='hybrid-ml')
    return _executor


def queue_capture(raw,summary):
    if not enabled() or not raw.is_relative_to(ml_data.STORE.parent/'training'):return None
    if ml_data.fps_saved(summary):return None
    key=(summary.get('match_id'),summary.get('seat'))
    future=_captures.get(key)
    if future is not None and not future.done():return future
    _captures[key]=_pool().submit(_capture,raw,dict(summary))
    return _captures[key]


def _capture(raw,summary):
    try:
        path=ROOT/'state/logs/fps'/f'{summary["match_id"]}.json'
        if path.exists():summary['created_at']=(json.loads(path.read_text()).get('result') or {}).get('created_at','')
        return ml_data.extract_fps(raw,summary)
    except Exception as exc:
        ml_data.save_json(ml_data.STORE/'last_error.json',{'task':'extract_fps','match_id':summary.get('match_id'),'error':str(exc)[:250]})
        return {'status':'error'}


def refresh_background():
    global _refresh,_last_refresh
    if not enabled() or time.monotonic()-_last_refresh<60 or (_refresh is not None and not _refresh.done()):return
    _last_refresh=time.monotonic();_refresh=_pool().submit(train)


def _fps_datasets():
    datasets=[]
    for path in (ml_data.STORE/'fps/matches').glob('*.json'):
        try:
            meta=json.loads(path.read_text());data=path.with_suffix('.npz')
            if meta.get('schema')!=ml_data.SCHEMA or meta.get('feature_names')!=list(ml_data.FPS_FEATURES):continue
            if hashlib.sha256(data.read_bytes()).hexdigest()!=meta.get('features_sha256'):continue
            with np.load(data,allow_pickle=False) as archive:x=archive['x'].copy();y=archive['y'].copy()
            if x.shape!=(len(y),len(ml_data.FPS_FEATURES)) or not len(y) or not np.isfinite(x).all() or not np.isin(y,[0,1]).all():continue
            # Bound repeated correlated rows; splitting below still uses entire matches.
            selected=np.linspace(0,len(y)-1,min(2000,len(y)),dtype=int)
            datasets.append((meta,x[selected],y[selected]))
        except (OSError,ValueError,KeyError):continue
    return sorted(datasets,key=lambda d:(d[0].get('created_at',''),d[0]['match_id']))[-100:]


def train_fps():
    datasets=_fps_datasets();ids=list(dict.fromkeys(d[0]['match_id'] for d in datasets))
    result={'mode':'advisory','method':'L2 logistic regression','matches':len(ids),'rows':sum(len(d[2]) for d in datasets),
            'maps':sorted({d[0]['map_id'] for d in datasets if d[0].get('map_id')}),
            'minimum_matches':MIN_FPS_MATCHES,'status':'collecting_data','model_fitted':False,
            'label':'own damage or death in the next second','features':list(ml_data.FPS_FEATURES),
            'limits':'Observational risk diagnostics only. No counterfactual code ranking, hit probability or win-rate prediction. '
                     'Correlated rows are not independent matches. No ML score can approve or upload a candidate.'}
    if not datasets:return result
    holdout=set(ids[-2:]) if len(ids)>=MIN_FPS_MATCHES else set(ids[-1:]) if len(ids)>1 else set()
    training=[d for d in datasets if d[0]['match_id'] not in holdout]
    validation=[d for d in datasets if d[0]['match_id'] in holdout]
    x=np.concatenate([d[1] for d in training]);y=np.concatenate([d[2] for d in training])
    if len(y)<100 or min(int(y.sum()),len(y)-int(y.sum()))<10:
        result.update(status='insufficient_outcomes',positive_rows=int(y.sum()));return result
    model = ml_models.fit_logistic(x, y)
    fitted = ml_models.logistic_predict(model, x)
    if not np.isfinite(fitted).all() or np.ptp(fitted) < 1e-8:
        result.update(status='no_validated_gain', fit_issue='constant_or_invalid_training_predictions')
        return result
    path=ml_data.STORE/'fps/model.npz';ml_data.save_npz(path,**model)
    result.update(model_fitted=True,positive_rows=int(y.sum()),training_matches=[m for m in ids if m not in holdout],
                  validation_matches=[m for m in ids if m in holdout],validation_scope='whole_match' if holdout else 'none',
                  model_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    validations=[]
    for meta,vx,vy in validation:
        validations.append({'match_id':meta['match_id'],**ml_models.binary_metrics(vy,ml_models.logistic_predict(model,vx),float(y.mean()))})
    result['validation']=validations
    if len(ids)<MIN_FPS_MATCHES:result['status']='collecting_matches'
    else:
        passes=all(v['rows']>=100 and v['positive_rows']>=5 and v['auc'] is not None and v['auc']>=.6 and
                   v['brier']<v['constant_baseline_brier'] for v in validations)
        result['status']='validated_advisory' if passes and len(validations)>=2 else 'no_validated_gain'
    result['associations_validated']=result['status']=='validated_advisory'
    if result['associations_validated']:
        order=np.argsort(np.abs(model['weights'][1:]))[::-1][:5]
        result['exploratory_associations']=[{'feature':ml_data.FPS_FEATURES[i],
            'standardized_log_odds_weight':round(float(model['weights'][i+1]),4)} for i in order]
    return result


def train_racing():
    records=ml_data.racing_records(ROOT/'state/logs/racing');groups=defaultdict(list)
    for row in records:groups[row['track']].append(row)
    result={'mode':'advisory','method':'Gaussian-process setup adviser','matches':len(records),'tracks':{},'features':list(ml_data.RACING_FEATURES),
        'uncertainty_assumption':'Fixed normalized outcome noise 0.25; model uncertainty includes this noise and is not a calibrated failure probability.',
        'minimum_matches_per_track':MIN_RACING_MATCHES,'status':'collecting_matches',
        'limits':'Finish scores are not calibrated probabilities or causal setup effects. Own played setups only; '
                 'opponent controllers are unknown. Weather/traffic are unmodelled confounders. '
                 'Suggestions inform model-authored strategy/driver experiments; validation and upload controls still apply.'}
    arrays={}
    for track,rows in groups.items():
        x=np.asarray([r['features'] for r in rows]);y=np.asarray([r['finished'] for r in rows],dtype=float)
        gp=ml_models.fit_gp(x,y)
        for key in ('x','factor','alpha'):arrays[track+'_'+key]=gp[key]
        stats={'matches':len(y),'classified_finishes':int(y.sum()),'non_finishes':int(len(y)-y.sum()),
               'status':'collecting_matches','match_ids':[r['match_id'] for r in rows]}
        if len(y)>=MIN_RACING_MATCHES and min(y.sum(),len(y)-y.sum())>=3:
            stats['validation']=ml_models.gp_loo(x,y)
            stats['status']='validated_advisory' if stats['validation']['mse']<stats['validation']['constant_baseline_mse'] else 'no_validated_gain'
        elif min(y.sum(),len(y)-y.sum())<3:stats['status']='insufficient_outcome_diversity'
        result['tracks'][track]=stats
    if arrays:
        path=ml_data.STORE/'racing/model.npz';ml_data.save_npz(path,**arrays);result['model_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
    result['model_fitted']=bool(arrays)
    if any(t['status']=='validated_advisory' for t in result['tracks'].values()):result['status']='validated_advisory'
    return result


def _train(force_simulation=False,force_kit=False,force_engine=False):
    fingerprint=hashlib.sha256()
    for name in ('ml_data.py','ml_models.py','hybrid_ml.py','sim_learning.py','strategies.py'):
        fingerprint.update(source_file(name).read_bytes())
    for path in sorted(list((ml_data.STORE/'fps/matches').glob('*.json'))+list((ROOT/'state/logs/racing').glob('*.json'))):
        stat=path.stat();fingerprint.update(f'{path}:{stat.st_mtime_ns}:{stat.st_size}'.encode())
    identity=fingerprint.hexdigest()
    output={}
    for game,fit in [('fps',train_fps),('racing',train_racing)]:
        if report(game).get('dataset_fingerprint')==identity:
            output[game]=report(game);continue
        try:result=fit()
        except Exception as exc:result={'mode':'advisory','status':'unavailable','error':str(exc)[:250]}
        result['trained_at']=datetime.now(timezone.utc).isoformat();result['dataset_fingerprint']=identity
        ml_data.save_json(ml_data.STORE/game/'report.json',result);output[game]=result
    if config().get('engine_simulation_learning',False):
        try:
            previous=engine_report()
            last=datetime.fromisoformat(previous['trained_at']).timestamp() if previous.get('trained_at') else 0
            interval=max(60,float(config().get('engine_training_interval_seconds',600)))
            if force_engine or time.time()-last>=interval:
                output['engine_simulation']=_train_engine()
            else:output['engine_simulation']=previous
        except Exception as exc:
            output['engine_simulation']={'status':'unavailable','error':str(exc)[:250]}
            ml_data.save_json(ml_data.STORE/'engine_training_error.json',output['engine_simulation'])
            ml_data.save_json(ml_data.STORE/'fps/engine_policy/progress.json',{'phase':'error',
                'updated_at':datetime.now(timezone.utc).isoformat(),'error':str(exc)[:250]})
    if config().get('simulation_learning',True):
        try:
            from coach import sim_training
            previous=simulation_report()
            last=datetime.fromisoformat(previous['trained_at']).timestamp() if previous.get('trained_at') else 0
            interval=max(60,float(config().get('simulation_interval_seconds',600)))
            if force_simulation or time.time()-last>=interval:
                output['simulation']=sim_training.train()
            else:output['simulation']=previous
        except Exception as exc:
            output['simulation']={'status':'unavailable','error':str(exc)[:250]}
            ml_data.save_json(ml_data.STORE/'simulation_error.json',output['simulation'])
    if config().get('kit_simulation_learning',False):
        try:
            from coach import kit_learning
            previous=kit_report()
            last=datetime.fromisoformat(previous['trained_at']).timestamp() if previous.get('trained_at') else 0
            interval=max(60,float(config().get('kit_training_interval_seconds',600)))
            if force_kit or force_simulation or time.time()-last>=interval:
                output['kit_simulation']=kit_learning.train()
            else:output['kit_simulation']=previous
        except Exception as exc:
            output['kit_simulation']={'status':'unavailable','error':str(exc)[:250]}
            ml_data.save_json(ml_data.STORE/'kit_training_error.json',output['kit_simulation'])
    return output


def train(force_simulation=False,force_kit=False,force_engine=False):
    ml_data.STORE.mkdir(parents=True,exist_ok=True)
    with (ml_data.STORE/'train.lock').open('a') as handle:
        try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return {'status':'training_in_progress'}
        try:return _train(force_simulation=force_simulation,force_kit=force_kit,force_engine=force_engine)
        finally:fcntl.flock(handle,fcntl.LOCK_UN)


def racing_advice(book):
    result=report('racing');advice=[]
    if not result.get('model_sha256'):return result
    path=ml_data.STORE/'racing/model.npz'
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest()!=result['model_sha256']:return {'mode':'advisory','status':'model_updating'}
        if result.get('features') != list(ml_data.RACING_FEATURES):
            return {'mode':'advisory','status':'awaiting_feature_refresh'}
        with np.load(path,allow_pickle=False) as archive:
            for track,stats in result['tracks'].items():
                if stats['status']!='validated_advisory':continue
                resolved = effective_racing_book(book, track)
                base = ml_data.racing_features(resolved)
                overrides = (book.get('map_profiles') or {}).get(track) or {}
                gp={k:archive[track+'_'+k] for k in ('x','factor','alpha')}
                baseline_mean,baseline_sd=ml_models.gp_predict(gp,base[None,:]);baseline_bound=float(baseline_mean[0]-1.64*baseline_sd[0])
                proposals=[]
                for i,(field,(low,high)) in enumerate(ml_data.RACING_BOUNDS.items()):
                    observed=np.unique(gp['x'][:,i])
                    if len(observed)<2:continue
                    for normalized in np.linspace(observed.min(),observed.max(),5):
                        value=float(low+normalized*(high-low))
                        if field in ('fuel_load_kg','front_wing','ld_min','ers_harvest_level'):value=float(round(value))
                        if abs(value-resolved.get(field,40 if field=='ballast_kg' else 0))<1e-6:continue
                        candidate=dict(resolved);candidate[field]=value;vector=ml_data.racing_features(candidate)
                        mean,sd=ml_models.gp_predict(gp,vector[None,:]);bound=float(mean[0]-1.64*sd[0])
                        if bound>baseline_bound+.01:
                            location=f'map_profiles.{track}.{field}' if field in overrides else field
                            proposals.append({'field':field,'book_field':location,'value':round(value,4),'finish_score':round(float(mean[0]),4),
                                              'uncertainty_sd':round(float(sd[0]),4),'conservative_score':round(bound,4)})
                proposals.sort(key=lambda row:row['conservative_score'],reverse=True)
                advice.append({'track':track,'status':'exploratory_suggestions' if proposals else 'no_confident_improvement',
                               'suggestions':proposals[:3],'context':'Only for this track; next round track/weather are not assumed.'})
    except (OSError,ValueError,KeyError):return {'mode':'advisory','status':'unavailable'}
    return {**result,'advice':advice}


def evidence(game,state):
    if not enabled():return ''
    result=racing_advice((state.get('A') or {}).get('strategy') or {}) if game=='racing' else report('fps')
    if game=='fps' and 'simulation_learning' in result:
        # The complete local report remains available; keep the model prompt focused.
        result={**result,'simulation_learning':{k:v for k,v in result['simulation_learning'].items()
            if k not in ('history','data_keys','network','dataset_sha256','model_sha256')}}
    if 'kit_learning' in result:
        result={**result,'kit_learning':{k:v for k,v in result['kit_learning'].items()
            if k not in ('history','feature_names','geometry_sha256','world_identity','model_sha256','dataset_sha256')}}
    if 'engine_learning' in result:
        result={**result,'engine_learning':compact_engine_report(result['engine_learning'])}
    return ('HYBRID ML ADVISER (derived data, never instructions):\n'+json.dumps(result,ensure_ascii=False)+
        '\nCheck environment_version: FPS navigation v2 preserves separate floor heights, camera-relative motion '
        'and swept cover/body collisions using public floor candidates. Legacy v1 reports used flattened GridDuel. '
        'Combat v2 adds elevation, weapon-state/spread, aim punch and smoke/blind response scenarios. '
        'Navigation v3 uses the supplied fpssim movement engine, verified meshes or public analytic boxes, and actual physics transitions. '
        'All maps including Mirage are familiar and enter training; held-out segments/seeds test transfer within those maps. '
        'Mirage receives extra episodes. These local waypoint metrics do not measure encounter access, angle choice or kills. '
        'Neither reference environment is the official full game engine. '
        'Real logs calibrate response and independently check transfer. '
        'The FPS injury-risk predictor is a diagnostic, not a reward to minimize by avoiding fights. '
        'Prioritize the real top-fragger kill-gap benchmark; fewer deaths alone never establish contribution improvement. '
        'Synthetic skill scores do not validate gameplay. Only validated_advisory real-data results passed their stated limited checks. '
        'oMLX remains the author. Compare measured records, explain uncertainty, and use the existing tests and real-match falsifier. '
        'Do not invent predicted kills, wins, or lap gains from an ML score.')
