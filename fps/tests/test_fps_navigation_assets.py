import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from coach import fps_engine_maps, fps_navigation_assets as assets

spec=importlib.util.spec_from_file_location('navigation_geometry_test',Path(__file__).resolve().parents[2]/'fps/runtime/nav_geometry.py')
geom=importlib.util.module_from_spec(spec);spec.loader.exec_module(geom)


def scene():
    return {'id':'fixture','bounds':{'min':[-10,-10,-1],'max':[10,10,8]},'ground':{'z':0},
            'nav':{'nodes':[{'id':'a','position':[-2,0,0]},{'id':'b','position':[2,0,0]}],
                   'edges':[{'from':'a','to':'b','kind':'walk'}]},
            'boxes':[{'x':0,'y':0,'z':0,'w':.2,'d':3,'h':3}],'ramps':[],'stairs':[]}


def write(directory,m):
    target=Path(directory)/assets.ASSET
    assets.build([{'map':m,'map_sha256':fps_engine_maps.fingerprint(m),'public_static_sha256':'public'}],target)
    return geom.Geometry(m,directory)


def triangles(directory,m,tri):
    tri=np.asarray(tri,dtype=np.float32);origin,dimensions,starts,flat=assets.spatial_bins(tri)
    record={'prefix':'t_','kind':'triangle','nav_sha256':assets.nav_fingerprint(m),
            'map_sha256':'public-map','cell_size':4.,'mesh_sha256':'public-mesh'}
    metadata={'schema':1,'maps':{m['id']:record}}
    values={'metadata_utf8':np.frombuffer(json.dumps(metadata).encode(),np.uint8),
            't_triangles':tri,'t_origin':origin,'t_dimensions':dimensions,'t_starts':starts,'t_indices':flat}
    path=Path(directory)/assets.ASSET;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(assets.encode(values))
    return geom.Geometry(m,directory)


def quad(a,b,c,d):return [[a,b,c],[a,c,d]]


class NavigationAssetsTests(unittest.TestCase):
    def test_unknown_and_changed_map_stay_unknown_instead_of_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();g=write(directory,m);self.assertTrue(g.ready)
            wrong=copy.deepcopy(m);wrong['nav']['nodes'][0]['position'][0]=5
            other=geom.Geometry(wrong,directory);self.assertFalse(other.ready);self.assertFalse(other.clear([-2,0,0],[2,0,0]))
            wrong=copy.deepcopy(m);wrong['boxes'][0]['w']=2
            self.assertFalse(geom.Geometry(wrong,directory).ready)
            self.assertFalse(geom.Geometry({'id':'unknown'},directory).ready)

    def test_wall_clearance_and_floor_are_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            g=write(directory,scene())
            self.assertEqual(g.floor(-2,0,0),0)
            self.assertFalse(g.clear([-2,0,0],[2,0,0]))
            self.assertTrue(g.clear([-2,3,0],[2,3,0]))
            self.assertFalse(g.clear([-2,1.6,0],[2,1.6,0]))
            self.assertTrue(g.clear([-2,1.6,0],[2,1.6,0],radius=.05))
            self.assertIsNone(g.floor(-2,0,5,max_down=1))
            self.assertIsNone(g.floor(20,20,0))

    def test_floor_height_transition_cannot_connect_through_ceiling(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();m['boxes']=[{'x':0,'y':0,'z':1.25,'w':8,'d':8,'h':.25}]
            g=write(directory,m)
            self.assertFalse(g.clear([-2,0,0],[2,0,0]))
            self.assertTrue(g.clear([-2,0,0],[2,0,0],height=1.1))
            self.assertFalse(g.clear([-2,0,0],[2,0,1.5]))

    def test_public_stair_support_preserves_directional_rise_and_drop(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();m['boxes']=[{'x':8,'y':8,'z':0,'w':1,'d':1,'h':1}]
            m['ramps']=[{'id':'r','x':0,'y':0,'w':4,'d':3,'axis':'x','z0':0,'z1':1}]
            m['stairs']=[{'ramp_id':'r','steps':5}]
            g=write(directory,m)
            self.assertTrue(g.clear([-3,0,0],[1.5,0,.9]))
            self.assertTrue(g.clear([1.5,0,.9],[-3,0,0]))
            self.assertFalse(g.clear([-3,0,0],[1.5,0,.9],max_step=.1))

    def test_triangle_queries_keep_distinct_floors_and_detect_thin_wall(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();m.pop('boxes');m.pop('ramps');m.pop('stairs')
            mesh=quad([-5,-5,0],[5,-5,0],[5,5,0],[-5,5,0])+quad([-5,-5,3],[5,-5,3],[5,5,3],[-5,5,3])
            mesh+=quad([0,-2,0],[0,2,0],[0,2,2.8],[0,-2,2.8])
            g=triangles(directory,m,mesh)
            self.assertTrue(g.ready)
            self.assertEqual(g.floor(-2,0,0),0)
            self.assertEqual(g.floor(-2,0,3),3)
            self.assertFalse(g.clear([-2,0,0],[2,0,0]))
            self.assertTrue(g.clear([-2,3,0],[2,3,0]))
            self.assertFalse(g.clear([-2,3,0],[2,3,3]))
            hit,t,p=g.raycast([-2,0,1],[2,0,1])
            self.assertTrue(hit);self.assertAlmostEqual(t,.5);self.assertAlmostEqual(p[0],0)
            self.assertIsNone(g.floor(-2,0,1.6,max_up=.1,max_down=.1))

    def test_diagonal_footprint_support_is_used_without_relaxing_step_height(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();m.pop('boxes');m.pop('ramps');m.pop('stairs')
            ground=quad([-5,-5,0],[5,-5,0],[5,5,0],[-5,5,0])
            # A low step touches only the square hull's northeast corner.
            step=quad([.2,.2,.2],[.4,.2,.2],[.4,.4,.2],[.2,.4,.2])
            g=triangles(directory,m,ground+step)
            self.assertFalse(g._body_clear((0,0,0),.3,1.8))
            self.assertTrue(g.clear([0,0,0],[0,0,0]))
            self.assertTrue(g.clear([-1,0,0],[0,0,0]))
            too_high=quad([.2,.2,.6],[.4,.2,.6],[.4,.4,.6],[.2,.4,.6])
            g=triangles(directory,m,ground+too_high)
            self.assertFalse(g.clear([0,0,0],[0,0,0]))
            self.assertFalse(g.clear([-1,0,0],[0,0,0]))

    def test_cached_bins_and_plane_coefficients_preserve_floor_queries(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();m.pop('boxes');m.pop('ramps');m.pop('stairs')
            mesh=quad([-5,-5,0],[5,-5,1],[5,5,2],[-5,5,1])+quad([-5,-5,4],[5,-5,4],[5,5,4],[-5,5,4])
            g=triangles(directory,m,mesh)
            p=np.asarray([0.,0.,1.]);first=g._candidates(p,p);self.assertIs(first,g._candidates(p+.01,p+.01))
            for x,y in np.random.default_rng(419).uniform(-4,4,(100,2)):
                for near in (1.,4.):
                    idx=np.arange(len(g.triangles));e1=g.e1[idx];e2=g.e2[idx]
                    dx=x-g.v0[idx,0];dy=y-g.v0[idx,1];det=e1[:,0]*e2[:,1]-e1[:,1]*e2[:,0]
                    inv=np.divide(1.,det,out=np.zeros(len(idx)),where=np.abs(det)>1e-8)
                    u=(dx*e2[:,1]-dy*e2[:,0])*inv;v=(dy*e1[:,0]-dx*e1[:,1])*inv
                    z=g.v0[idx,2]+u*e1[:,2]+v*e2[:,2];normal=np.cross(e1,e2)
                    values=z[(np.abs(det)>1e-8)&(np.abs(normal[:,2])>=.6*np.linalg.norm(normal,axis=1))&
                             (u>=-1e-6)&(v>=-1e-6)&(u+v<=1+1e-6)&(z>=near-1-1e-5)&(z<=near+.5+1e-5)]
                    expected=float(values.max()) if len(values) else None;actual=g.floor(x,y,near)
                    if expected is None:self.assertIsNone(actual)
                    else:self.assertAlmostEqual(actual,expected,places=9)

    def test_packaging_refreshes_bytes_after_external_asset_rebuild(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'navigation.npz';path.write_bytes(b'first')
            with patch.object(assets,'PATH',path):
                self.assertEqual(assets.asset_bytes(),b'first')
                path.write_bytes(b'rebuilt numeric archive')
                self.assertEqual(assets.asset_bytes(),b'rebuilt numeric archive')

    def test_preload_does_not_bypass_observed_map_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertFalse(geom.Geometry.preload(directory))
            m=scene();write(directory,m);self.assertTrue(geom.Geometry.preload(directory))
            self.assertFalse(geom.Geometry({'id':'unknown'},directory).ready)

    def test_precomputed_graph_checks_walls_adds_near_links_and_keeps_direction(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();m['nav']['nodes']=[{'id':name,'position':point} for name,point in
                [('a',[-4,3,.2]),('b',[4,3,.2]),('c',[-2,0,0]),('d',[2,0,0]),('e',[-2,3,0])]]
            m['nav']['edges']=[{'from':'a','to':'b','kind':'source-adjacency'},
                               {'from':'c','to':'d','kind':'walk'}]
            g=write(directory,m);self.assertTrue(g.validated_graph)
            nodes,by_id,adj=g.navigation();self.assertEqual(by_id['a']['position'][2],0)
            links={(edge['from'],edge['to']) for rows in adj.values() for edge in rows}
            self.assertIn(('a','b'),links);self.assertNotIn(('b','a'),links)
            self.assertNotIn(('c','d'),links);self.assertNotIn(('d','c'),links)
            self.assertIn(('a','e'),links);self.assertIn(('e','a'),links)
            for rows in adj.values():
                for edge in rows:
                    self.assertTrue(edge['geometry_checked'])
                    self.assertTrue(g.clear(by_id[edge['from']]['position'],by_id[edge['to']]['position']))
            self.assertEqual(g.record['navigation_graph']['parameters'],assets.GRAPH_PARAMETERS)

    def test_precomputed_graph_rejects_old_helper_or_parameter_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();g=write(directory,m);self.assertTrue(g.validated_graph)
            path=Path(directory)/assets.ASSET
            with np.load(path,allow_pickle=False) as archive:values={key:archive[key].copy() for key in archive.files}
            metadata=json.loads(values['metadata_utf8'].tobytes())
            metadata['geometry_helper_sha256']='different-version'
            values['metadata_utf8']=np.frombuffer(json.dumps(metadata).encode(),np.uint8);path.write_bytes(assets.encode(values))
            other=geom.Geometry(m,directory);self.assertTrue(other.ready);self.assertFalse(other.validated_graph)
            self.assertIsNone(other.navigation())
            metadata['geometry_helper_sha256']=geom._GEOMETRY_HELPER_SHA256
            metadata['maps'][m['id']]['navigation_graph']['parameters']['neighbor_range_m']=50
            values['metadata_utf8']=np.frombuffer(json.dumps(metadata).encode(),np.uint8);path.write_bytes(assets.encode(values))
            other=geom.Geometry(m,directory);self.assertTrue(other.ready);self.assertFalse(other.validated_graph)
            self.assertIsNone(other.navigation())

    def test_asset_encoding_is_numeric_deterministic_and_stat_cache_refreshes(self):
        with tempfile.TemporaryDirectory() as directory:
            m=scene();g=write(directory,m);path=Path(directory)/assets.ASSET
            first=path.read_bytes();write(directory,m);self.assertEqual(path.read_bytes(),first)
            with np.load(path,allow_pickle=False) as archive:
                self.assertTrue(all(not archive[name].dtype.hasobject for name in archive.files))
            changed=copy.deepcopy(m);changed['boxes'][0]['y']=7;write(directory,changed)
            self.assertFalse(geom.Geometry(m,directory).ready)
            self.assertTrue(geom.Geometry(changed,directory).clear([-2,0,0],[2,0,0]))
            self.assertFalse(g.clear([-2,0,0],[2,0,0]))


if __name__=='__main__':unittest.main()
