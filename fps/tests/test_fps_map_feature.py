import json
from pathlib import Path
import tempfile
import unittest

from coach import fps_map_feature, fps_peek_zones, fps_context
from coach.fps_compare import load

# Test controller only: verifies the feature probe's feasible positive control.
SOURCE = '''import json
import math
from pathlib import Path
DATA = {}
MAP = None
def init(context):
    global DATA, MAP
    DATA = json.loads((Path(context['weights_dir']) / 'fps_peek_zones.json').read_text())
    MAP = None
def act(obs):
    global MAP
    MAP = (obs.get('map') or {}).get('id', MAP)
    cells = (DATA.get('maps', {}).get(MAP) or {}).get('cells') or []
    if not cells: return {}
    target = cells[0]; me = obs['me']
    dx, dy = target[0]-me['x'], target[1]-me['y']
    yaw = math.atan2(-dy, dx)
    pitch = math.atan2(target[2]+1.2-me['z']-1.62, math.hypot(dx, dy))
    error = math.atan2(math.sin(yaw-me['yaw']), math.cos(yaw-me['yaw']))
    return {'yaw_rate':max(-1,min(1,error/.15)), 'pitch_rate':max(-1,min(1,(pitch-me['pitch'])/.1))}
'''


class PublicMapFeatureTests(unittest.TestCase):
    def test_catalog_influence_does_not_create_behavioral_headroom(self):
        self.assertFalse(fps_context.development({})['measurements'])
        rows=fps_context.development({'public_map_awareness':{'baseline':{'applicable':False,'covered_maps':0}}})['measurements']
        self.assertEqual(rows,[])

    def stage(self, root, source):
        (root / 'agent.py').write_text(source)
        (root / 'strategy.py').write_text('STRATEGY = {}\n')
        maps = {name: {'map_id': name, 'landmarks': [{'id': 'A', 'position': [0., 0., 3.]}],
                      'cells': [[0., 0., 3., 1], [3., 0., 3., 1]]}
                for name in ('borgo', 'dust2', 'mirage', 'molo', 'nevaio')}
        (root / fps_peek_zones.ASSET).write_text(json.dumps({'schema': 1, 'maps': maps}))

    def test_positive_control_aligns_height_and_camera_on_every_map(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); self.stage(root, SOURCE)
            result = fps_map_feature.audit(root, lambda p: load(p, 'feature_control'))
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['covered_maps'], 5)
        self.assertTrue(result['fallback_preserved'])
        self.assertEqual(result['errors'], [])

    def test_actual_five_map_catalog_has_feasible_camera_cases(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);self.stage(root,SOURCE)
            (root/fps_peek_zones.ASSET).write_bytes(fps_peek_zones.asset_bytes())
            result=fps_map_feature.audit(root,lambda p:load(p,'actual_map_control'))
        self.assertTrue(result['ok'],result)
        self.assertEqual(result['covered_maps'],5)

    def test_reading_a_file_without_camera_use_is_not_an_improvement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.stage(root, SOURCE[:SOURCE.index('def act(obs):')] + 'def act(obs):\n    return {}\n')
            result = fps_map_feature.audit(root, lambda p: load(p, 'feature_unused'))
            self.assertEqual(result['covered_maps'], 0)
            self.assertFalse(result['ok'])
            (root / fps_peek_zones.ASSET).unlink()
            self.assertFalse(fps_map_feature.audit(root, None)['applicable'])


if __name__ == '__main__': unittest.main()
