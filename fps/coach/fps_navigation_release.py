"""Publisher-owned intake for an explicitly requested, tested FPS navigator.

Enqueueing only writes an intent. The singleton coach validates and stages it;
immutable round selections and published live slots are never rewritten here.
"""
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import uuid

from coach.config import ROOT
from coach.experiment_paths import is_fps_navigation_path
from coach import continuous

FLAG = 'stage_fps_navigation.json'


def _sha(content):
    return hashlib.sha256(content).hexdigest()


def _read(path):
    value=json.loads(Path(path).read_text())
    if not isinstance(value,dict):raise ValueError('Expected a navigation artifact object')
    return value


def _hybrid_proof(experiment,summary,comparison,source,*,trace_path=None):
    """Qualify a packaged hybrid without confusing cold-start targets with compatibility."""
    from coach.bundle import fps_assets
    experiment=Path(experiment).resolve(strict=True)
    assets=fps_assets(source)
    value=summary.get('hybrid_acceptance')
    if not isinstance(value,dict):raise ValueError('Hybrid packaged-agent acceptance is missing')
    path=Path(value['path']).resolve(strict=True)
    if not path.is_relative_to(experiment) or _sha(path.read_bytes())!=value.get('sha256'):
        raise ValueError('Hybrid acceptance proof changed')
    acceptance=_read(path)
    expected={'agent.py':_sha(source.encode()),**{name:_sha(data) for name,data in assets.items()}}
    files=((acceptance.get('identities') or {}).get('candidate') or {}).get('files') or {}
    if any(files.get(name)!=digest for name,digest in expected.items()):
        raise ValueError('Hybrid acceptance does not describe these packaged files')
    unchanged=acceptance.get('package_inputs_unchanged') or {}
    forbidden=acceptance.get('forbidden_runtime_dependencies') or {}
    if (acceptance.get('functional_ok') is not True or
            not all(unchanged.get(side) is True for side in ('baseline','candidate')) or
            any(forbidden.values()) or len(acceptance.get('interruptions') or [])!=60 or
            any(row.get('ok') is not True for row in acceptance['interruptions'])):
        raise ValueError('Hybrid protected behavior or runtime acceptance failed')
    # 50ms is retained as a nominal target in the raw report. An existing cold
    # map-binding overrun must not be relabelled as a new ML failure or hidden.
    # Require bounded steady calls and no material cold-start regression; AGX
    # admission separately owns the actual platform executable limits.
    latencies={(row['policy'],row['map_id'],row.get('repeat',0)):row for row in acceptance.get('latency') or []}
    candidate_rows=[row for row in latencies.values() if row['policy']=='candidate']
    if len({row['map_id'] for row in candidate_rows})!=5:raise ValueError('Hybrid latency coverage is incomplete')
    for row in candidate_rows:
        baseline=latencies.get(('baseline',row['map_id'],row.get('repeat',0)))
        if (baseline is None or row.get('errors') or row.get('steady_max_ms',float('inf'))>50 or
                row.get('first_act_ms',float('inf'))>baseline.get('first_act_ms',0)+max(10,baseline.get('first_act_ms',0)*.25)):
            raise ValueError('Hybrid actual-agent latency regressed')
    value=summary.get('cpu_budget_acceptance')
    if not isinstance(value,dict):raise ValueError('Hybrid buy-to-live CPU acceptance is missing')
    path=Path(value['path']).resolve(strict=True)
    if not path.is_relative_to(experiment) or _sha(path.read_bytes())!=value.get('sha256'):
        raise ValueError('Hybrid CPU acceptance proof changed')
    cpu=_read(path);cpu_files=((cpu.get('identities') or {}).get('candidate') or {}).get('files') or {}
    cpu_summary=(cpu.get('summary') or {}).get('candidate') or {}
    actual=cpu.get('actual_trace') or {}
    actual_runs=[row for row in cpu.get('runs') or []
                 if row.get('policy')=='candidate' and row.get('scenario')=='actual-own-trace']
    transition=bool(actual_runs and all(row.get('ok') is True and
        (row.get('first_callback') or {}).get('phase')=='buy' and
        (row.get('first_live_callback') or {}).get('phase')=='live' for row in actual_runs))
    if trace_path is not None:
        trace_path=Path(trace_path).resolve(strict=True)
        with trace_path.open('rb') as trace:
            trace_digest=hashlib.file_digest(trace,'sha256').hexdigest()
        if actual.get('path')!=str(trace_path) or actual.get('sha256')!=trace_digest:
            raise ValueError('CPU acceptance was run on a different own-seat trace')
    if (cpu.get('ok') is not True or any(cpu_files.get(name)!=digest for name,digest in expected.items()) or
            cpu.get('limits',{}).get('subsequent_callback_cpu_ms')!=50 or
            cpu.get('limits',{}).get('first_callback_cpu_ms')!=1000 or
            cpu_summary.get('runs',0)<11 or cpu_summary.get('passed')!=cpu_summary.get('runs') or
            cpu_summary.get('max_post_first_cpu_ms',float('inf'))>50 or
            not transition):
        raise ValueError('Hybrid actual buy-to-live protocol violates the CPU acceptance contract')
    path=Path(summary['varied_comparison']).resolve(strict=True)
    if not path.is_relative_to(experiment):raise ValueError('Foreign varied-reset comparison')
    varied=_read(path)
    for report in (comparison,varied):
        identities=report.get('identities') or {}
        if ((identities.get('candidate') or {}).get('source_sha256')!=expected['agent.py'] or
                (identities.get('baseline') or {}).get('source_sha256')!=
                    (comparison.get('identities',{}).get('baseline') or {}).get('source_sha256')):
            raise ValueError('Hybrid varied-reset source identity changed')
        if (report.get('compatible') is not True or report.get('lost_cases') or report.get('lost_route_arrivals') or
                report.get('candidate',{}).get('errors')!=0 or report.get('candidate',{}).get('cases')!=60 or
                any(row['candidate']['prompt_completions']<row['baseline']['prompt_completions']
                    for row in report.get('by_map') or [])):
            raise ValueError('Hybrid route/objective or per-map strict completion regressed')
    if comparison.get('prompt_completion_change',0)<=0:
        raise ValueError('Hybrid needs a measured strict-completion gain before staging')
    return acceptance


def enqueue(experiment,store=None,*,target_round_at=None):
    """Queue an authorized local repair for the singleton publisher; no upload."""
    from coach import loop, fps_workflow
    store=Path(store or loop.STATE);experiment=Path(experiment).resolve(strict=True)
    if not is_fps_navigation_path(experiment, ROOT/'state'):
        raise ValueError('Use a retained local navigation experiment')
    manifest=experiment/'manifest.json'
    if not manifest.is_file():raise ValueError('Navigation experiment manifest is missing')
    state=loop.load_state('fps');fixed=fps_workflow.anchor(state)
    request={'request_id':uuid.uuid4().hex,'game':'fps','action':'stage_navigation',
        'experiment':str(experiment),'manifest_sha256':_sha(manifest.read_bytes()),
        'expected_working_id':continuous.working(state).get('id'),'anchor_id':fixed.get('id'),
        'requested_at':datetime.now(timezone.utc).isoformat(),'user_authorized':True}
    if target_round_at:
        from coach.sessions import timestamp
        request['target_round_at']=timestamp(target_round_at).isoformat()
    path=store/FLAG
    if path.exists():raise ValueError('A navigation staging request is already pending')
    continuous.write(path,request)
    return request


def prepare(state,request):
    """Build a fresh validated snapshot. Caller must be the canonical publisher."""
    from coach import loop, fps_workflow, fps_context, fps_full_navigation, fps_evaluation
    from coach import training, validate, validation_policy, series, release, improvement_plan, sessions
    from coach.bundle import build, fps_nav_ml_identity
    if request.get('game')!='fps' or request.get('user_authorized') is not True:
        raise ValueError('Invalid navigation staging intent')
    fixed=fps_workflow.anchor(state)
    if request.get('anchor_id')!=fixed.get('id'):
        raise ValueError('The played source changed before navigation staging')
    if request.get('expected_working_id')!=continuous.working(state).get('id'):
        raise ValueError('The selected draft changed before navigation staging; inspect it before retrying')
    target=request.get('target_round_at')
    session=state.get('session') or {}
    if target and (not session.get('enabled') or not session.get('round_at') or
            sessions.timestamp(target)!=sessions.timestamp(session['round_at']) or
            datetime.now(timezone.utc)>=sessions.timestamp(session['model_stop_at']) or session.get('release_snapshot')):
        raise ValueError('The requested FPS trial round is unavailable or already frozen')
    experiment=Path(request['experiment']).resolve(strict=True)
    if not is_fps_navigation_path(experiment, ROOT/'state'):
        raise ValueError('Navigation experiment is outside the retained artifact directory')
    manifest_path=experiment/'manifest.json';manifest_raw=manifest_path.read_bytes()
    if _sha(manifest_raw)!=request.get('manifest_sha256'):
        raise ValueError('Navigation manifest changed after the staging request')
    manifest=json.loads(manifest_raw);source=(experiment/'candidate.py').read_text()
    book=_read(experiment/'strategy.json');summary=_read(experiment/'results.json')
    comparison_path=Path(summary['comparison']).resolve(strict=True)
    if not comparison_path.is_relative_to(experiment):raise ValueError('Foreign navigation comparison')
    comparison=_read(comparison_path)
    candidate_report_path=Path(comparison['report_paths']['candidate']).resolve(strict=True)
    if not candidate_report_path.is_relative_to(experiment):raise ValueError('Foreign candidate report')
    candidate_report=_read(candidate_report_path)
    if _sha(source.encode())!=manifest.get('source_sha256'):
        raise ValueError('Navigation source differs from its tested manifest')
    if _sha(build('fps',book,source))!=manifest.get('bundle_sha256') or _sha((experiment/'submission.zip').read_bytes())!=manifest['bundle_sha256']:
        raise ValueError('Packaged navigation source/assets differ from the tested ZIP')
    identity=fps_full_navigation.identity(source,book)
    if candidate_report.get('status')!='measured' or any(candidate_report.get(k)!=v for k,v in identity.items()):
        raise ValueError('Navigation report source, assets, map or evaluator identity changed')
    if candidate_report.get('selection') is not None or candidate_report.get('case_count')!=60:
        raise ValueError('The shared navigation repair needs its complete five-map report')
    if fps_context.book_key(book)!=fps_context.book_key(fixed.get('strategy') or {}):
        raise ValueError('The tested navigation repair changes functional strategy settings')
    hybrid=bool(fps_nav_ml_identity(source))
    if hybrid:
        from coach.fps_hybrid_validation import validate_archive
        archive_check=validate_archive((experiment/'submission.zip').read_bytes())
        if not archive_check['ok']:raise ValueError('Hybrid package violates AGX numeric archive format')
    watched=state.get('B' if state.get('phase')=='play_B' else 'A') or {};focus=watched.get('last') or {}
    trace=focus.get('training') or {}
    if trace.get('status')!='verified':
        raise training.EvidenceUnavailable('Waiting for verified current FPS observations before staging')
    acceptance=None
    if hybrid:
        trace_path,_=training.paths('fps',trace['match_id'],trace['seat'])
        acceptance=_hybrid_proof(experiment,summary,comparison,source,trace_path=trace_path)
    # Name/thesis are metadata; the tested functional book stays identical.
    completed=sum(bool(row.get('arrived')) for row in candidate_report['cases'])
    strict=sum(bool(row.get('prompt_completion')) for row in candidate_report['cases'])
    total=candidate_report['case_count']
    if not target:
        book.update(name='frozen-ml-navigation' if hybrid else 'shared-geometry-recovery',thesis=(
            ('Frozen learned quiet-travel movement with public geometry, rule fallback and combat/objective preemption. ' if hybrid else
             'Shared public-geometry navigation with floor-safe directed connectors and final-command recovery. ')+
            f'The actual packaged-agent suite completed {completed}/{total} scenarios; {strict}/{total} meet timing/dwell references. '
            'Official match improvement remains unverified.'))
    valid,report=validate.check('fps',source,book)
    if not valid:raise ValueError('Navigation candidate failed current executable checks: '+report)
    valid,replay=training.check_replay('fps',source,book,focus)
    if not valid:raise ValueError('Navigation candidate failed current recorded-input replay: '+replay)
    assessment={'ok':True,'status':'offline_navigation_repair','gains':['navigation_recovery'],
        'regressions':[],'reasons':[],'evaluation_version':fps_evaluation.VERSION,
        'whole_map_navigation':fps_full_navigation.compact(candidate_report),
        'whole_map_comparison':comparison,'match_validated':False}
    if hybrid:assessment.update(status='offline_hybrid_navigation',hybrid_acceptance=summary['hybrid_acceptance'],
        varied_comparison=summary['varied_comparison'],nominal_latency_ok=acceptance.get('nominal_latency_ok'))
    current=continuous.working(state) or {};now=datetime.now(timezone.utc).isoformat()
    draft={'strategy':book,'code':source,'ready':True,'author':'codex','upload_requested':False,
        'revision':int(current.get('revision') or 0)+1,'at':now,'optimization_goal':'quality',
        'validation_stage':'offline_experiment','match_validated':False,'anchor_id':fixed['id'],
        'evaluation_version':fps_evaluation.VERSION,'admission_policy':validation_policy.mode('fps'),
        'behavior_assessment':assessment,'report':report+'\n'+replay+f'\nPASS whole_map_navigation: {completed}/{total} completed; {strict}/{total} within time/dwell references. No official match validation.',
        'harness_revision':fps_workflow.navigation_revision(source,book,fixed,comparison_path,user_authorized=True)}
    draft['id']=loop.draft_id(draft)
    updated=copy.deepcopy(state);updated['fps_navigation_base']=copy.deepcopy(draft)
    # This exact user-approved base must be recognized by the same generator
    # that subsequent isolated workers will execute.
    if fps_workflow.navigation_repair_base(updated,fixed,lambda *args:(valid,report)) is None:
        raise ValueError('Navigation proof is not eligible as a retained generation base')
    series.stamp(updated,draft)
    if updated.get('counted_series'):draft['release_files']=release.prepare('fps',updated,draft)
    updated['fps_navigation_base']=copy.deepcopy(draft)
    session=updated.get('session') or {}
    frozen=bool(session.get('release_snapshot') or session.get('upload_started') or
        session.get('status') in ('uploaded','no_candidate','upload_failed','confirmation_required','missed_window'))
    destination='next_draft' if frozen else 'draft'
    if target:
        if frozen or datetime.now(timezone.utc)>=sessions.timestamp(session['model_stop_at']):
            raise ValueError('The requested FPS trial round froze during validation')
        updated['round_authority']={'round_at':target,'draft_id':draft['id'],'author':'codex',
                                    'request_id':request['request_id']}
    updated[destination]=draft
    improvement_plan.archive(updated)
    updated['improvement_plan_generation']=updated.get('improvement_plan_generation',0)+1
    updated.pop('repair_diagnosis',None);updated.pop('fps_planning',None)
    updated['fps_generation_base']={'id':draft['id'],'anchor_id':fixed['id'],
        'status':'approved_shared_navigation_repair','match_validated':False}
    updated['manual_result']={'game':'fps','action':'stage_navigation','status':'no_upload',
        'request_id':request['request_id'],'at':now,'draft_id':draft['id'],'name':book['name'],
        'candidate_ready':True,'destination':destination,
        'candidate_passed':sum(line.startswith('PASS ') for line in report.splitlines()),
        'candidate_total':sum(line.startswith(('PASS ','FAIL ')) for line in report.splitlines()),
        'route_completions':completed,'prompt_completions':strict,'route_cases':total,
        'blockers':[],'change':'Staged tested shared navigation; retained as the generation base. Publication remains scheduled.'}
    # Publish the exact source-matched diagnostic for normal model packets.
    continuous.write(fps_full_navigation.path(source,book),candidate_report)
    return updated,draft,destination


def consume(state,store=None):
    """Consume once in the singleton's tick, preserving the current live round."""
    from coach import loop
    store=Path(store or loop.STATE);flag=store/FLAG
    if not flag.exists():return None
    request=_read(flag);running=store/'stage_fps_navigation.running.json';flag.replace(running)
    receipt={'request_id':request.get('request_id'),'at':datetime.now(timezone.utc).isoformat()}
    try:
        updated,draft,destination=prepare(state,request)
        backup=store/'backups'/('fps-before-navigation-'+str(request['request_id'])+'.json')
        continuous.write(backup,state)
        state.clear();state.update(updated);loop.save_state('fps',state)
        receipt.update(status='staged',draft_id=draft['id'],series_version=draft.get('series_version'),destination=destination,
            source_sha256=_sha(draft['code'].encode()),archive=(draft.get('release_files') or {}).get('archive'))
        message=f"Staged shared navigation {draft['id'][:12]} in {destination}; published round unchanged."
    except Exception as exc:
        receipt.update(status='failed',error=str(exc))
        state['manual_result']={'game':'fps','action':'stage_navigation','status':'stage_failed',
            'request_id':request.get('request_id'),'error':str(exc),'at':receipt['at']}
        loop.save_state('fps',state)
        message='Navigation staging failed: '+str(exc)
    finally:
        continuous.write(store/'fps_navigation_stage.json',receipt);running.unlink(missing_ok=True)
    return message
