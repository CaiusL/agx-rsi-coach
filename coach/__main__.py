"""Run the AGX counter-strategy loop.

    python3 -m coach self-check
    python3 -m coach gate
    python3 -m coach dry-run
    python3 -m coach rewrite
    python3 -m coach status
    python3 -m coach once
    python3 -m coach run
    python3 -m coach ui
    python3 -m coach ml-train
    python3 -m coach ml-status
    python3 -m coach ml-sim
    python3 -m coach ml-kit
    python3 -m coach ml-engine
    python3 -m coach fps-engine --check
    python3 -m coach racing-pace-research [--run]
    python3 -m coach racing-traffic SCENARIO PARENT CANDIDATE
    python3 -m coach racing-multicar SUMMARY TRACE PARENT CANDIDATE OUTPUT
    python3 -m coach register-archive ZIP_PATH
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import zipfile
from pathlib import Path

from coach.config import load, load_service
from coach.loop import dry_run, run_forever, status, tick_all
from coach.strategies import clamp, seed


def self_check() -> None:
    from coach.bundle import build

    wild = {
        "front_wing": 99,
        "stops": [{"lap": 9, "compound": "slick"}],
        "start_compound": "soft",
        "buy_style": "awp",
        "default_site": "Z",
    }
    racing = clamp("racing", wild, seed("racing"))
    fps = clamp("fps", wild, seed("fps"))
    if racing["front_wing"] != 25 or racing["stops"][0]["compound"] == "soft":
        raise SystemExit(f"racing clamp failed: {racing}")
    if fps["buy_style"] != "full_rifle" or fps["default_site"] not in ("A", "B"):
        raise SystemExit(f"fps clamp failed: {fps}")
    for game in ("racing", "fps"):
        blob = build(game, seed(game))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with zipfile.ZipFile(__import__("io").BytesIO(blob)) as archive:
                archive.extractall(root)
            if game == "fps":
                _exercise_fps(root)
            else:
                _exercise_racing(root)
            print(f"{game} bundle ok, {len(blob)} bytes, files={sorted(p.name for p in root.iterdir())}")
    print("self-check passed")


def _load(path: Path, name: str):
    sys.modules.pop("strategy", None)
    sys.modules.pop("formula_driver", None)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _exercise_fps(root: Path) -> None:
    sys.path.insert(0, str(root))
    agent = _load(root / "agent.py", "fps_agent_check")
    agent.init({"contract_id": "rsi-fps-5.5", "seat": 0, "role": 0, "seed": 1, "weights_dir": str(root)})
    bought = agent.act({
        "phase": "buy",
        "side": "attack",
        "round_index": 0,
        "round_tick": 0,
        "me": {"alive": True, "cash": 800, "armor": 0, "weapons": [None, {"id": "pistol"}, {"id": "knife"}], "throwable_kinds": []},
        "visible": [],
        "teammates": [],
        "bomb": {"state": "carried"},
    })
    if "buy" not in bought:
        raise SystemExit(f"fps buy failed: {bought}")
    fought = agent.act({
        "phase": "live",
        "side": "attack",
        "round_index": 0,
        "round_tick": 2000,
        "match_tick": 2000,
        "buy_deadline_tick": 1860,
        "me": {"alive": True, "x": 0, "y": 0, "z": 0, "yaw": 0, "pitch": 0, "vx": 0, "vy": 0, "cash": 0, "armor": 650, "weapons": [None, {"id": "pistol", "ammo": 12}, {"id": "knife"}], "throwable_kinds": [], "carrying_bomb": False},
        "visible": [{"x": 8, "y": 0, "z": 0, "seat": 9, "parts": ["head"]}],
        "teammates": [],
        "bomb": {"state": "dropped"},
    })
    if "yaw_rate" not in fought:
        raise SystemExit(f"fps aim failed: {fought}")
    sys.path.pop(0)


def _exercise_racing(root: Path) -> None:
    sys.path.insert(0, str(root))
    agent = _load(root / "agent.py", "racing_agent_check")
    agent.init({
        "contract_id": "rsi-racing-4.4",
        "seat": 0,
        "role": 0,
        "seed": 1,
        "weights_dir": str(root),
    })
    idle = agent.act({"phase": "qualifying"})
    if not isinstance(idle, dict) or "throttle" not in idle:
        raise SystemExit(f"racing act failed: {idle}")
    sys.path.pop(0)


def gate() -> None:
    from coach import fps_plan, fps_plan_workflow, loop
    from coach.validate import check

    state = loop.load_state('fps')
    draft = state.get('draft') or {}
    try:
        agent_id = fps_plan_workflow.shared_agent_id(state)
        pin = fps_plan.protected_runtime_pin(agent_id)
        study = fps_plan_workflow.draft_study(state, draft) if fps_plan_workflow.is_plan(draft) else None
        if fps_plan_workflow.is_plan(draft) and (
                study is not None or not pin or (draft.get('fps_plan') or {}).get('protected_sha256') == pin['protected_sha256']):
            scope_kwargs = {'study': study, 'state': state} if study is not None else {}
            archive, _ = fps_plan_workflow.scope(draft, **scope_kwargs)
            code, book = draft['code'], draft['strategy']
            print('Checking the selected FPS plan ZIP.')
        else:
            reference = fps_plan.active_reference(agent_id)
            archive = reference.bundle
            code, book = reference.members['agent.py'].decode(), reference.book
            print('Checking the pinned FPS reference ZIP.')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f'FPS package integrity check failed: {exc}') from exc
    ok, report = check('fps', code, book, archive=archive, preserve_peek=True, plan_only=True,
                       **({'study': study} if study is not None else {}))
    print(report)
    raise SystemExit(0 if ok else 1)


def rewrite(cfg) -> None:
    """Compatibility command for generating a local FPS tactical plan."""
    from coach.agx import Agx
    from coach.loop import load_state, manual_improve

    state = load_state("fps")
    client = Agx(cfg.base_url, cfg.account_key("fps", "A"))
    manual_improve(cfg, "fps", state, client)
    result = state["manual_result"]
    if result["status"] != "no_upload":
        raise SystemExit("; ".join(result["rejection_reasons"]))
    print(f"Validated FPS plan {result['name']!r} is ready for review.")


def main(argv: list[str]) -> None:
    command = argv[1] if len(argv) > 1 else "run"
    if command == 'racing-rsi':
        from coach import racing_experiment
        try:
            racing_experiment.command(argv[2:])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SystemExit(str(exc)) from None
        return
    if command == 'racing-multicar':
        from coach import racing_multicar

        try:
            racing_multicar.main(argv[2:])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SystemExit(f'Local multicar replay could not run: {exc}') from None
        return
    if command == 'racing-traffic':
        from coach import racing_traffic

        try:
            racing_traffic.command(argv[2:])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SystemExit(f'Local racing traffic test could not run: {exc}') from None
        return
    if command == 'racing-pace-research':
        import json
        from coach import loop, racing_pace_research
        from coach.omlx import OmlxError

        if argv[2:] not in ([], ['--run']):
            raise SystemExit('Usage: python -m coach racing-pace-research [--run]')
        try:
            result = (racing_pace_research.run_next(loop.STATE, load()) if argv[2:]
                      else racing_pace_research.plan(loop.STATE))
        except (OSError, ValueError, KeyError, TypeError, OmlxError) as exc:
            raise SystemExit(f'Local racing pace research could not run: {exc}') from None
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    if command == 'pin-fps-plan':
        from coach import fps_plan

        if len(argv) != 3:
            raise SystemExit('Usage: python -m coach pin-fps-plan TRIAL_DIRECTORY')
        try:
            pin = fps_plan.pin_manual_release(Path(argv[2]))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SystemExit(f'Could not pin the FPS release: {exc}') from None
        print(f"FPS plan reference pinned to AGX version {pin['agx_version_id']} ({pin['bundle_sha256']}).")
        return
    if command == 'register-archive':
        import json
        from coach import release

        if len(argv) != 3:
            raise SystemExit('Usage: python -m coach register-archive ZIP_PATH')
        try:
            result = release.register_archive(Path(argv[2]))
        except (OSError, ValueError) as exc:
            raise SystemExit(f'Could not register archive: {exc}') from None
        print(json.dumps(result, indent=2))
        return
    if command == 'stage-fps-navigation':
        import json
        from coach.fps_navigation_release import enqueue
        if len(argv)!=3 and (len(argv)!=5 or argv[3]!='--round'):
            raise SystemExit('stage-fps-navigation EXPERIMENT [--round ISO_TIMESTAMP]')
        print(json.dumps(enqueue(argv[2],target_round_at=argv[4] if len(argv)==5 else None)))
        return
    if command=='engine-learning-worker':
        import fcntl,json,os,time
        from coach import fps_engine_learning, hybrid_ml, ml_data
        ml_data.STORE.mkdir(parents=True,exist_ok=True)
        with (ml_data.STORE/'engine_train.lock').open('a') as handle:
            try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                print(json.dumps({'status':'training_in_progress'}));return
            try:os.nice(5)
            except OSError:pass  # Some sandboxes disallow even lowering process priority.
            started=time.monotonic();settings=hybrid_ml.config()
            result=fps_engine_learning.train(map_weights=settings.get('engine_map_weights'))
            if result.get('model_sha256'):
                from coach import fps_full_navigation,fps_ml_curriculum
                calibration_started=time.monotonic();caches={}
                try:
                    prepared=fps_ml_curriculum.prepare_navigation(result,
                        max_wall_seconds=min(300,max(0,float(settings.get('engine_navigation_calibration_seconds',90)))),
                        max_trials=min(512,max(0,int(settings.get('engine_navigation_calibration_trials',256)))))
                    caches=prepared['caches'];result['navigation_calibration']={'status':'measured',**prepared['summary']}
                except (OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:
                    result['navigation_calibration']={'status':'unavailable','reason':str(exc)[:240],
                        'cache_sha256':{},'wall_seconds':round(time.monotonic()-calibration_started,3)}
                ml_data.save_json(fps_engine_learning.folder()/'report.json',result)
                testing_started=time.monotonic()
                try:
                    navigation=fps_full_navigation.measure(report=result,learner_navigation='learned',traversal_cache=caches)
                    result['navigation_evaluation']={k:navigation.get(k) for k in
                        ('status','navigation_mode','case_count','arrivals','prompt_completions','measured_at','wall_seconds')}
                except (OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:
                    ml_data.save_json(fps_full_navigation.path(learner=True),
                        {'status':'unavailable','generation':result.get('generation'),'reason':str(exc)[:240]})
                    result['navigation_evaluation']={'status':'unavailable','reason':str(exc)[:240]}
                result['pipeline_timings']={'training_wall_seconds':result.get('wall_seconds'),
                    'traversal_wall_seconds':result['navigation_calibration']['wall_seconds'],
                    'full_route_wall_seconds':round(time.monotonic()-testing_started,3),
                    'worker_wall_seconds':round(time.monotonic()-started,3)}
                ml_data.save_json(fps_engine_learning.folder()/'report.json',result)
            print(json.dumps({'status':result['status'],'generation':result['generation']}));return
    if command=='racing-eval':
        import json
        from coach import loop, continuous, racing_evaluation
        state=loop.load_state('racing');slot=state['B' if state.get('phase')=='play_B' else 'A']
        draft=continuous.working(state) or slot;focus=slot.get('last') or {}
        result=racing_evaluation.assess(draft.get('code') or loop.runtime_code('racing'),draft['strategy'],
            slot.get('code') or loop.runtime_code('racing'),slot['strategy'],focus)
        print(json.dumps({'coverage':racing_evaluation.evidence(),'evaluation':result},indent=2));return
    if command=='fps-engine':
        import json
        from coach import continuous, fps_engine_sim, fps_engine_audio, fps_full_navigation, loop, fps_context
        if '--install' in argv[2:]:
            index=argv.index('--install')
            if index+1>=len(argv):raise SystemExit('fps-engine --install needs the supplied .tar.gz archive path')
            if (fps_engine_sim.ENGINE/'install-manifest.json').exists():
                from coach import fps_engine_upgrade
                result=fps_engine_upgrade.install(Path(argv[index+1]))
            else:result=fps_engine_sim.install_archive(Path(argv[index+1]))
            print(json.dumps(result,indent=2));return
        state=loop.load_state('fps');draft=continuous.working(state) or state.get('B') or state.get('A') or {}
        focus=fps_context.plan_focus(state)
        operation=fps_engine_sim.ensure if '--check' in argv[2:] else fps_engine_sim.evidence
        result=operation(focus,draft.get('code') or '',draft.get('strategy') or {})
        result['sound_delivery']=(fps_engine_audio.ensure if '--check' in argv[2:] else fps_engine_audio.evidence)(focus)
        result['whole_map_navigation']=(fps_full_navigation.ensure if '--check' in argv[2:] else fps_full_navigation.evidence)(
            draft.get('code') or '',draft.get('strategy') or {})
        print(json.dumps(result,indent=2));return
    if command=='research-worker':
        from coach.continuous import run_worker
        if len(argv)!=3:raise SystemExit('research-worker needs an isolated job directory')
        run_worker(Path(argv[2]));return
    if command == "self-check":
        self_check()
        return
    if command == "gate":
        gate()
        return
    if command in ('ml-train','ml-status','ml-sim','ml-kit','ml-engine'):
        import json
        from coach import hybrid_ml, ml_data
        if command=='ml-status':
            fps = {'status': 'archived', 'recurring_training': False}
            if '--archive' in argv[2:]:
                fps.update(simulation_learning=hybrid_ml.simulation_report(), kit_learning=hybrid_ml.kit_report(),
                           engine_learning=hybrid_ml.engine_report())
            print(json.dumps({'fps': fps, 'racing': hybrid_ml.report('racing')},indent=2));return
        if command=='ml-train':
            ml_data.save_json(ml_data.STORE/'config.json',{**hybrid_ml.config(),'enabled':True,'mode':'advisory'})
            result=hybrid_ml.train()
        else:
            if command=='ml-engine' and '--collect-maps' in argv[2:]:
                from coach import fps_engine_maps
                from coach.agx import Agx
                cfg=load()
                refs=json.loads((Path(__file__).resolve().parents[1]/'state/route-learning/fps.json').read_text())['maps']
                fps_engine_maps.collect(Agx(cfg.base_url,cfg.api_key),refs)
            result=hybrid_ml.train(force_engine=command=='ml-engine', force_kit=command=='ml-kit',
                                   force_simulation=command=='ml-sim')
        print(json.dumps(result,indent=2));return
    if command == "ui":
        from coach.ui import serve
        serve()
        return
    if command == "run":
        run_forever(load_service())
        return
    cfg = load_service() if command == "status" else load()
    if command == "dry-run":
        dry_run(cfg)
    elif command == "rewrite":
        rewrite(cfg)
    elif command == "status":
        status(cfg)
    elif command == "once":
        tick_all(cfg)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
