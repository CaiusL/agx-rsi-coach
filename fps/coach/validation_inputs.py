"""Identify the executable checks used for FPS replay and release validation."""
import hashlib
import json
import sys

from coach import source_file
from coach.config import ROOT


def evaluator_fingerprint():
    modules = (
        'validate', 'gate_fps', 'replay_training', 'training', 'fps_compare',
        'fps_evaluation', 'fps_quality', 'fps_signals', 'fps_geometry', 'fps_workflow', 'fps_navigation_release',
        'fps_tactics', 'fps_objectives', 'fps_encounters', 'fps_navigation', 'fps_route_probe', 'strategies',
        'match_retention', 'validation_inputs','validation_policy','fps_entry_sim','fps_interactions','fps_training_geometry','fps_peek_zones','fps_map_feature','fps_corner_aim','fps_side_peek','fps_peek_seed','bundle',
        'fps_navigation_scope', 'fps_protected_baseline', 'fps_mirage_seat2', 'fps_preservation_plan',
        'fps_obstruction_trial', 'fps_full_navigation', 'fps_live_budget', 'fps_plan', 'fps_ct_hold_baseline',
        'fps_peek_preaim_baseline',
    )
    digest = hashlib.sha256(sys.version.encode())
    for module in modules:
        digest.update(module.encode())
        digest.update(source_file(module+'.py').read_bytes())
    digest.update(source_file('fps_peek_seed.patch').read_bytes())
    digest.update(source_file('fps_protected_baseline.json').read_bytes())
    digest.update(source_file('fps_plan_runtime_lock.json').read_bytes())
    from coach import fps_ct_hold_baseline, fps_peek_preaim_baseline
    digest.update(json.dumps(fps_ct_hold_baseline.identity(), sort_keys=True).encode())
    digest.update(fps_ct_hold_baseline.CURRENT_FIXTURE.read_bytes())
    digest.update(json.dumps(fps_peek_preaim_baseline.identity(), sort_keys=True).encode())
    from coach.fps_mirage_seat2 import replay_identity
    digest.update(json.dumps(replay_identity(), sort_keys=True).encode())
    for path in sorted((ROOT/'fps/agx-fps-kit/data').glob('fps-*.mapdata.json')):
        digest.update(path.name.encode());digest.update(path.read_bytes())
    digest.update((ROOT/'fps/assets/training_contract.json').read_bytes())
    for relative in ('fps/runtime/nav_geometry.py','fps/assets/navigation.npz'):
        path=ROOT/relative
        if path.exists():digest.update(relative.encode());digest.update(path.read_bytes())
    return digest.hexdigest()
