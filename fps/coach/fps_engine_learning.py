"""Resumable simulator-guided navigation imitation; all five maps participate."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import time

import numpy as np
from coach import fps_engine_env as env, fps_engine_sim, kit_policy, ml_data
from coach import fps_ml_curriculum as curriculum

SCHEMA=1
DEFAULT_WEIGHTS={'mirage':4}
# The immediately preceding implementation has the same feature/action,
# simulator and replay contracts. Allow this explicit migration only; arbitrary
# source changes never silently resume old checkpoints.
LEGACY_COMPATIBLE_SOURCE='6a2ba078a42f0a0abc3df56bbacc0263f2ef7921b95610981460f80563926cbd'


def folder():return ml_data.STORE/'fps/engine_policy'


def progress(phase,**values):
    ml_data.save_json(folder()/'progress.json',{'phase':phase,'updated_at':datetime.now(timezone.utc).isoformat(),**values})


def _copy(model):return {k:v.copy() for k,v in model.items()}


def _merge(old,new,rng,capacity):
    data={k:np.concatenate([old[k],new[k]]) for k in env.KEYS} if old is not None else new
    if len(data['x'])>capacity:
        broad=rng.choice(len(data['x']),capacity//2,replace=False)
        remaining=np.setdiff1d(np.arange(len(data['x'])),broad)
        weights=np.maximum(data['priority'][remaining],1);weights/=weights.sum()
        hard=rng.choice(remaining,capacity-len(broad),replace=False,p=weights)
        data={k:v[np.concatenate((broad,hard))] for k,v in data.items()}
    return data


def _validate_data(data,worlds):
    count=len(data['x'])
    if not count or data['x'].shape!=(count,len(env.FEATURES)) or data['target'].shape!=(count,len(env.ACTIONS)):
        raise ValueError('Incompatible engine training features/labels')
    if any(len(v)!=count or not np.isfinite(v).all() for v in data.values()):raise ValueError('Invalid engine replay rows')
    if not np.allclose(data['target'].sum(axis=1),1):raise ValueError('Invalid engine teacher probabilities')
    if not np.isin(data['map_index'],range(len(worlds))).all():raise ValueError('Unknown training map')
    for index,world in enumerate(worlds):
        allowed=[int(r[2][:15],16) for r in world.routes['train']]
        if not np.isin(data['route_group'][data['map_index']==index],allowed).all():
            raise ValueError('Held-out or foreign routes cannot enter engine training replay')


def _evaluate(worlds,model,seed,count,horizon,split):
    policy=None if model is None else lambda x:kit_policy.forward(model,x)
    return [env.rollouts(world,[*seed,index],episodes=count,horizon=horizon,policy=policy,split=split)[0]
            for index,world in enumerate(worlds)]


def _score(rows,weights):
    importance=np.asarray([weights.get(r['map'],1) for r in rows],float)
    return float(np.average([r['arrival_rate']-.001*r['mean_steps']-.02*r.get('mean_final_distance_m',0) for r in rows],weights=importance))


def _compatible(previous,identity,worlds,engine_sha):
    if previous.get('schema')!=SCHEMA:return False
    if previous.get('training_contract_identity')==identity:return True
    return bool(previous.get('environment_source_sha256')==LEGACY_COMPATIBLE_SOURCE and
        previous.get('engine_archive_sha256')==engine_sha and previous.get('environment_version')==3 and
        previous.get('feature_names')==list(env.FEATURES) and
        previous.get('network',{}).get('actions')==[list(a) for a in env.ACTIONS] and
        previous.get('geometry_sha256')=={w.name:w.identity for w in worlds})


def _local_nonregressing(previous,candidate):
    old={r['map']:r for r in previous};new={r['map']:r for r in candidate}
    return old.keys()==new.keys() and all(new[k]['arrivals']>=old[k]['arrivals'] for k in old)


def train(seed=419,warmup_per_map=4,learner_per_map=4,cycles=1,epochs=20,max_rows=100000,
          validation_episodes=3,test_episodes=6,horizon=160,map_weights=None,worlds=None,
          journey_episodes=1,journey_validation_episodes=2,journey_horizon=600):
    if min(warmup_per_map,learner_per_map,cycles,epochs,max_rows,validation_episodes,test_episodes,horizon)<1:
        raise ValueError('Training sizes must be positive')
    started=time.monotonic();weights={**DEFAULT_WEIGHTS,**(map_weights or {})}
    if any(type(v) is not int or v<1 for v in weights.values()):raise ValueError('Map weights must be positive integers')
    progress('loading_maps');worlds=env.maps() if worlds is None else worlds
    if not worlds:raise ValueError('No retained public simulator maps; collect map geometry first')
    source=b''.join(Path(__file__).with_name(n).read_bytes() for n in
                   ('fps_engine_env.py','fps_engine_learning.py','fps_engine_maps.py','fps_engine_sim.py','kit_policy.py'))
    engine_sha=fps_engine_sim.manifest()
    contract_source=b''.join(Path(__file__).with_name(n).read_bytes() for n in
        ('fps_engine_env.py','fps_engine_maps.py','fps_engine_sim.py','kit_policy.py'))
    identity=hashlib.sha256(contract_source+json.dumps([SCHEMA,seed,weights,engine_sha,
        list(env.FEATURES),list(env.ACTIONS),[(w.name,w.identity) for w in worlds]],sort_keys=True).encode()).hexdigest()
    model=kit_policy.initialize(len(env.FEATURES),seed,actions=len(env.ACTIONS));previous={};data=None
    try:
        previous=json.loads((folder()/'report.json').read_text())
        if not _compatible(previous,identity,worlds,engine_sha):previous={}
        if previous:
            for kind in ('model','dataset'):
                if hashlib.sha256((folder()/(kind+'.npz')).read_bytes()).hexdigest()!=previous[kind+'_sha256']:
                    raise ValueError('Engine checkpoint integrity mismatch')
            with np.load(folder()/'model.npz',allow_pickle=False) as z:loaded={k:z[k].copy() for k in model}
            if any(loaded[k].shape!=model[k].shape or not np.isfinite(loaded[k]).all() for k in model):
                raise ValueError('Invalid engine checkpoint')
            with np.load(folder()/'dataset.npz',allow_pickle=False) as z:data={k:z[k].copy() for k in env.KEYS}
            _validate_data(data,worlds);model=loaded
    except (OSError,ValueError,KeyError):
        previous={};data=None;model=kit_policy.initialize(len(env.FEATURES),seed,actions=len(env.ACTIONS))
    generation=previous.get('generation',0)+1;offset=previous.get('next_episode',0)
    resumed=bool(previous);migrated=resumed and previous.get('training_contract_identity')!=identity
    rng=np.random.default_rng([seed,generation]);initial=_copy(model);best=_copy(model)
    progress('validation',generation=generation)
    validation_seed=[seed,1]
    best_validation=_evaluate(worlds,model,validation_seed,validation_episodes,horizon,'train')
    journeys_enabled=journey_episodes>0 and all(hasattr(w,'map') and hasattr(w,'mv') for w in worlds)
    best_journeys=curriculum.validate(worlds,model,count=journey_validation_episodes,horizon=journey_horizon) if journeys_enabled else []
    initial_journeys=best_journeys;journey_training=[];history=[];generated=episodes=0
    for cycle in range(cycles+1):
        batches=[]
        for index,world in enumerate(worlds):
            count=(warmup_per_map if cycle==0 else learner_per_map)*weights.get(world.name,1)
            progress('generating',generation=generation,cycle=cycle,map=world.name,episodes=count,generated_transitions=generated)
            policy=None if cycle==0 else lambda x:kit_policy.forward(model,x)
            _,batch=env.rollouts(world,[seed,generation,0,cycle,index],episodes=count,horizon=horizon,policy=policy,
                record=True,split='train',episode_offset=offset,map_index=index)
            offset+=count;episodes+=count;generated+=len(batch['x']);batches.append(batch)
            if journeys_enabled:
                row,extra=curriculum.rollouts(world,None if cycle==0 else model,count=journey_episodes,
                    seed=curriculum.VALIDATION_SEED+1000+index+generation*17,horizon=journey_horizon,
                    record=True,episode_offset=offset,map_index=index,max_wall_seconds=12)
                journey_training.append(row);offset+=row['episodes'];episodes+=row['episodes']
                if extra is not None:generated+=len(extra['x']);batches.append(extra)
        batch={k:np.concatenate([b[k] for b in batches]) for k in env.KEYS}
        data=_merge(data,batch,rng,max_rows);_validate_data(data,worlds)
        progress('fitting',generation=generation,cycle=cycle,buffer_transitions=len(data['x']))
        loss=kit_policy.fit(model,data,epochs=epochs,seed=seed+generation*100+cycle)
        validation=_evaluate(worlds,model,validation_seed,validation_episodes,horizon,'train')
        journeys=curriculum.validate(worlds,model,count=journey_validation_episodes,horizon=journey_horizon) if journeys_enabled else []
        guard=_local_nonregressing(best_validation,validation) and (not journeys_enabled or curriculum.nonregressing(best_journeys,journeys))
        selected=guard and _score(validation,weights)>=_score(best_validation,weights)
        if selected:best=_copy(model);best_validation=validation;best_journeys=journeys
        history.append({'cycle':cycle,'teacher_warmup':cycle==0,'training_loss':loss,
                        'buffer_rows':len(data['x']),'validation':validation,'selected':selected,
                        'journey_validation':journeys,'per_map_nonregression':guard})
    progress('testing',generation=generation)
    # Stream 2 tests familiar segments from fresh resets. Stream 3 uses disjoint
    # geometric edge groups, including reversed directions, on every seen map.
    known=_evaluate(worlds,best,[seed,generation,2],test_episodes,horizon,'train')
    heldout=_evaluate(worlds,best,[seed,generation,3],test_episodes,horizon,'heldout')
    initial_known=_evaluate(worlds,initial,[seed,generation,2],test_episodes,horizon,'train')
    initial_heldout=_evaluate(worlds,initial,[seed,generation,3],test_episodes,horizon,'heldout')
    reference=_evaluate(worlds,None,[seed,generation,3],test_episodes,horizon,'heldout')
    ml_data.save_npz(folder()/'model.npz',**best);ml_data.save_npz(folder()/'dataset.npz',**data)
    result={'schema':SCHEMA,'world_identity':identity,'training_contract_identity':identity,
        'checkpoint_resume':{'resumed':resumed,'migrated_compatible_contract':migrated,
            'previous_generation':previous.get('generation'),'previous_model_sha256':previous.get('model_sha256')},
        'generation':generation,'next_episode':offset,
        'trained_at':datetime.now(timezone.utc).isoformat(),'status':'engine_navigation_model_trained',
        'engine':'User-supplied fpssim: 60 Hz movement, 20 Hz decisions','environment_version':3,
        'method':'Simulator-guided neural imitation with TRAIN journey recovery and per-map checkpoint guards',
        'device':'local CPU / NumPy','training_maps':[w.name for w in worlds],
        'map_weights':weights,'focus_map':'mirage','heldout_protocol':'routes_within_seen_maps',
        'geometry_coverage':{w.name:w.coverage for w in worlds},
        'geometry_sha256':{w.name:w.identity for w in worlds},'engine_archive_sha256':engine_sha,
        'environment_source_sha256':hashlib.sha256(source).hexdigest(),
        'curriculum_source_sha256':hashlib.sha256(Path(curriculum.__file__).read_bytes()).hexdigest(),
        'network':{'features':len(env.FEATURES),'hidden_units':[64,64],'actions':list(env.ACTIONS)},
        'feature_names':list(env.FEATURES),'physics_hz':60,'decision_hz':20,
        'new_transitions':generated,'buffer_transitions':len(data['x']),
        'total_generated_transitions':previous.get('total_generated_transitions',0)+generated,
        'new_training_episodes':episodes,'total_training_episodes':offset,
        'known_map_test':known,'heldout_route_test':heldout,'initial_known_map_test':initial_known,
        'initial_heldout_route_test':initial_heldout,'validation':best_validation,'analytic_reference':reference,
        'journey_curriculum':{'enabled':journeys_enabled,'protocol_version':curriculum.VERSION,
            'training':journey_training,'initial_validation':initial_journeys,'selected_validation':best_journeys,
            'validation_seed':curriculum.VALIDATION_SEED,
            'selection_rule':'Every map retains fixed TRAIN-journey strict completions and arrivals, and local validation arrivals, before aggregate score selection; held-out and 60-case diagnostic outcomes never select weights'},
        'improved_on_training_routes':_score(known,weights)>_score(initial_known,weights)+.01,
        'improved_on_heldout_routes':_score(heldout,weights)>_score(initial_heldout,weights)+.01,
        'history':history,'model_bytes':(folder()/'model.npz').stat().st_size,
        'dataset_bytes':(folder()/'dataset.npz').stat().st_size,
        'model_sha256':hashlib.sha256((folder()/'model.npz').read_bytes()).hexdigest(),
        'dataset_sha256':hashlib.sha256((folder()/'dataset.npz').read_bytes()).hexdigest(),
        'wall_seconds':round(time.monotonic()-started,3),'may_promote':False,'real_match_validated':False,
        'route_length_m':[2,10],'arrival_definition':'Within 0.7 m of the local goal and horizontal speed below 0.8 m/s',
        'split_protocol':'All five maps participate. Stream 0 generates training data; stream 1 selects weights on training-route resets. '
            'Fresh stream 2 tests training segments; stream 3 tests disjoint held-out geometric segments. '
            'Reverse/duplicate geometric edges remain together. Held-out rows never enter labels, fitting, replay or checkpoint selection.',
        'feedback_protocol':'Checked multi-edge TRAIN journeys supply learner-visited recovery labels with bounded teacher rescues during collection only. Fixed TRAIN journey resets guard every map during checkpoint selection. '
            'Mirage receives four times the local episodes per other map by default. Half of training-route sampling uses nearby historical own-stall segments when available. '
            'Actual simulator transitions supply state/action/reward/next-state and separate termination/truncation flags. '
            'The teacher checks candidate controls with short simulator lookahead on learner-visited states. '
            'Stalls, disagreement and near-goal stopping examples increase replay priority. Rewards are recorded feedback; this is imitation learning, not full-game RL.',
        'control_boundary':'Learns local movement, camera turn, crouch and jump toward a supplied public waypoint. '
            'Features contain own state and public static geometry, never hidden opponents or simulated future outcomes. '
            'The separate route planner uses checked public geometry and bounded simulation-calibrated connection costs. Encounter tactics remain separate. Public rays require equivalent geometry access before any deployment.',
        'limits':'Short public-nav segments are route hypotheses, not certified traversal. Triangle maps use hash-verified Awpy geometry; '
            'custom maps use public boxes/ramps with facade trim missing. No opponents, combat, utility, player contact, ladders or full-match objectives are trained. '
            'Arrival rates are simulation skill checks, not kill/win predictions. Mirage weighting does not establish rank-dependent map selection. '
            'Weights remain local advisers until a separately validated agent revision integrates them.'}
    ml_data.save_json(folder()/'report.json',result);progress('completed',generation=generation)
    return result
