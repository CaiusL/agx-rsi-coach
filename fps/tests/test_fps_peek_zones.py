import io
import json
import math
import tempfile
import unittest
import zipfile
import numpy as np
from pathlib import Path
from unittest.mock import patch

from coach import bundle, fps_peek_zones
from coach.strategies import seed


class PeekZonesTests(unittest.TestCase):
    def test_boundary_cells_require_cover_and_preserve_floor_height(self):
        data={'map_id':'test','walkable_surface_candidates':{'origin_xy':[0,0],'cell_size_m':1,
            'cells':[[0,0,0],[0,0,4]]},'wall_cover_contours':[]}
        self.assertEqual(fps_peek_zones.build_map(data,'sha')['cells'],[])
        data['wall_cover_contours']=[{'polygon_xy':[[1,0],[2,0],[2,1],[1,1]],'height_range_m':[0,2]}]
        cells=fps_peek_zones.build_map(data,'sha')['cells']
        self.assertEqual(cells,[[.5,.5,0.,1]])

    def test_camera_projection_rotates_and_keeps_unseen_height_outside_envelope(self):
        row={'cell_size_m':1,'cells':[[10,0,0,1],[-10,0,0,1],[1,0,20,1]]}
        me={'x':0,'y':0,'z':0,'yaw':0,'pitch':0}
        first=fps_peek_zones.project(row,me)
        second=fps_peek_zones.project(row,{**me,'yaw':math.pi})
        self.assertEqual([r['id'] for r in first],[0])
        self.assertEqual([r['id'] for r in second],[1])
        self.assertEqual(first[0]['bounds_xy'],[9.5,-.5,10.5,.5])

    def test_agent_guidance_uses_the_admitted_numeric_asset(self):
        map_id=next(iter(fps_peek_zones.catalog()['maps']))
        focus={'match_id':'match','seat':0,'public_analysis':{'status':'verified','match_id':'match',
            'our_seat':0,'map':{'id':map_id}}}
        report=fps_peek_zones.evidence(focus)
        self.assertIn(fps_peek_zones.BUNDLE_ASSET,report['runtime_contract'])
        self.assertNotIn(fps_peek_zones.ASSET,report['runtime_contract'])
        self.assertIn('allow_pickle=False',report['runtime_contract'])

    def test_retained_verified_summary_survives_raw_trace_cleanup(self):
        focus={'match_id':'retained','seat':0,'training':{'status':'verified','match_id':'retained',
            'seat':0,'sha256':'trace','behavior':{'blocked_examples':[{'step':1}]}}}
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with patch.object(fps_peek_zones,'ROOT',root),patch('coach.training.paths',return_value=(root/'removed.jsonl',root/'summary.json')):
                self.assertEqual(fps_peek_zones.camera_samples(focus,{},'asset'),[])

    def test_all_maps_and_identical_assets_reach_gate_and_release(self):
        data=fps_peek_zones.catalog()
        self.assertEqual(len(data['maps']),5)
        self.assertTrue(all(r['cells'] and r['geometry_sha256'] for r in data['maps'].values()))
        source='def act(obs):\n    return {}\n'
        book=seed('fps')
        with zipfile.ZipFile(io.BytesIO(bundle.build('fps',book,source))) as archive:
            self.assertEqual(set(archive.namelist()),{'agent.py','strategy.py'})
        uses=source+'\n# reads weights/fps_peek_zones.npz\n'
        with tempfile.TemporaryDirectory() as folder:
            bundle.write_fps_candidate(folder,uses,book)
            staged=(Path(folder)/fps_peek_zones.BUNDLE_ASSET).read_bytes()
        with zipfile.ZipFile(io.BytesIO(bundle.build('fps',book,uses))) as archive:
            self.assertEqual(archive.read(fps_peek_zones.BUNDLE_ASSET),staged)
            self.assertNotIn(fps_peek_zones.ASSET,archive.namelist())
            with np.load(io.BytesIO(staged),allow_pickle=False) as arrays:
                self.assertEqual(arrays['json_utf8'].dtype,np.uint8)
                self.assertEqual(len(json.loads(arrays['json_utf8'].tobytes())['maps']),5)
        self.assertEqual(staged,fps_peek_zones.encode_npz())
        with self.assertRaisesRegex(ValueError,'not admitted'):
            bundle.build('fps',book,source+'\n# reads fps_peek_zones.json\n')

    def test_data_reader_migration_preserves_catalog_and_other_functions(self):
        source="""MEM = {}
def act(obs):
    return {'move_forward': 1}
def _peek_zone_look(obs, me, pos):
    catalog = {}
    try:
        import json
        import os
        path = os.path.join(MEM.get('weights_dir') or '.', 'fps_peek_zones.json')
        with open(path, 'r') as handle:
            catalog = json.load(handle)
    except Exception:
        catalog = {}
    return catalog
"""
        converted=fps_peek_zones.migrate_source(source)
        self.assertIn("return {'move_forward': 1}",converted)
        with tempfile.TemporaryDirectory() as directory:
            results=[]
            for code in (source,converted):
                root=Path(directory)/str(len(results));root.mkdir()
                bundle.write_fps_candidate(root,code,seed('fps'))
                namespace={};exec(code,namespace);namespace['MEM']['weights_dir']=str(root)
                results.append(namespace['_peek_zone_look']({}, {}, (0,0,0)))
            self.assertEqual(results[0],results[1])
        self.assertEqual(fps_peek_zones.migrate_source(converted),converted)
