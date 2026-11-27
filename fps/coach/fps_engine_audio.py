"""Compare simulator sound delivery with exact-tick own-seat observations."""
from collections import Counter
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from coach import fps_engine_sim as sim, training
from coach.public_match_data import rows,save,sha


def path():return sim.ROOT/'state/awareness/fps-engine/audio.json'


def signature(focus):
    trace=focus.get('training') or {};public=focus.get('public_analysis') or {}
    if (trace.get('status')!='verified' or public.get('status')!='verified' or trace.get('game')!='fps' or public.get('game')!='fps' or
            trace.get('match_id')!=focus.get('match_id') or public.get('match_id')!=focus.get('match_id') or
            trace.get('seat')!=focus.get('seat') or public.get('seat')!=focus.get('seat')):
        raise ValueError('Verified current own-seat trace and public frames required')
    return {'match_id':focus['match_id'],'seat':focus['seat'],'training_sha256':trace['sha256'],
            'frames_sha256':public['source_files']['frames']['sha256'],
            'engine_archive_sha256':sim.manifest(),'audit_source_sha256':sha(Path(__file__))}


def evidence(focus):
    try:
        key=signature(focus);report=json.loads(path().read_text())
        if any(report.get(k)!=v for k,v in key.items()):return {'status':'pending','reason':'Sound audit identity changed'}
        return report
    except (OSError,ValueError,KeyError,TypeError) as exc:return {'status':'unavailable','reason':str(exc)[:200]}


def measure(focus):
    key=signature(focus);raw,_=training.paths('fps',focus['match_id'],focus['seat'])
    if training.summarize(raw,'fps',focus['match_id'],focus['seat'])['sha256']!=key['training_sha256']:
        raise ValueError('Training decision-stream checksum mismatch')
    frames=sim.ROOT/'state/recordings/fps'/focus['match_id']/'frames.download'
    if sha(frames)!=key['frames_sha256']:raise ValueError('Public frames checksum mismatch')
    if 'fpssim.obs' in sys.modules:raise RuntimeError('Sound audit requires a fresh simulator process')
    sys.path.insert(0,str(sim.ENGINE));reader=importlib.import_module('fpssim.obs')
    if not Path(reader.__file__).resolve().is_relative_to(sim.ENGINE.resolve()):raise ValueError('Wrong simulator package loaded')
    observations={}
    for row in rows(raw):
        obs=row.get('observation')
        if isinstance(obs,dict):observations[obs['match_tick']]={'me':obs['me'],'sounds':obs.get('sounds') or []}
    seen=set();counts=Counter();types=Counter();examples=[];seat=focus['seat']
    for frame in rows(frames):
        tick=frame.get('match_tick',frame.get('tick'))
        if tick not in observations or tick in seen:continue
        seen.add(tick);obs=observations[tick];view=dict(frame);players=list(frame['players'])
        players[seat]={**players[seat],**obs['me']};view['players']=players
        view['audio_events']=(frame.get('audio_events') or [])+(frame.get('audio_ambient') or [])
        predicted=reader.sounds_for(view,seat);actual=obs['sounds']
        counts['matched_decisions']+=1;counts['exact_decisions']+=predicted==actual
        counts['actual_sound_entries']+=len(actual);types.update(r['type'] for r in actual)
        if actual:
            counts['decisions_with_sounds']+=1;counts['exact_nonempty_decisions']+=predicted==actual
        if predicted!=actual and len(examples)<3:examples.append({'tick':tick,'actual':actual,'predicted':predicted})
    report={**key,'status':'measured','map_id':focus['public_analysis']['map']['id'],
            'training_decisions':len(observations),'unmatched_decisions':len(observations)-len(seen),
            'counts':dict(counts),'actual_types':dict(types),'mismatch_examples':examples,
            'rules':{'center_sine_threshold':reader.CENTER_PAN,'near_m':reader.NEAR,'mid_m':reader.MID,
                     'heard_by_self':sorted(getattr(reader,'HEARD_BY_SELF',[])),
                     'heard_by_others':sorted(getattr(reader,'HEARD_BY_OTHERS',[])),
                     'relative_yaw_sign':{'left':'positive','right':'negative'},'distance_origin':'feet',
                     'delivery':'Decision-tick emitters only; no occlusion filtering or bank deduplication'},
            'emitter_timing_validated':False,
            'limits':'Only frames on exact own decision ticks are compared. Recorded emitters are replayed; '
                     'this validates listener/delivery rules, not newly generated footstep cadence or full-game combat. '
                     'Missing frame ticks are excluded, not interpolated. Source positions are post-match evaluator data, never policy input.'}
    save(path(),report);return report


def ensure(focus):
    current=evidence(focus)
    if current.get('status')=='measured':return current
    try:signature(focus)
    except (OSError,ValueError,KeyError,TypeError):return current
    with tempfile.TemporaryDirectory(prefix='fps-audio-audit-') as folder:
        source=Path(folder)/'focus.json';source.write_text(json.dumps(focus))
        try:
            subprocess.run([sys.executable,'-m','coach.fps_engine_audio',str(source)],cwd=sim.ROOT,
                           capture_output=True,text=True,check=True,timeout=180)
        except (OSError,subprocess.SubprocessError) as exc:
            return {'status':'unavailable','reason':'Sound audit could not complete: '+str(exc)[:180]}
    return evidence(focus)


if __name__=='__main__':
    result=measure(json.loads(Path(sys.argv[1]).read_text()))
    print(json.dumps({'status':result['status'],'counts':result['counts']}))
