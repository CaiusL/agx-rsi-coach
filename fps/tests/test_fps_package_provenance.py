"""Replay compatibility belongs to complete, isolated submission bytes."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
import zipfile

from coach import training


class PackageReplayProvenanceTests(unittest.TestCase):
    def test_fps_replay_cache_binds_model_and_helper_with_unchanged_source(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(training,'STORE',Path(directory)),\
             patch('coach.validation_inputs.evaluator_fingerprint',return_value='fixed-evaluator'):
            raw,_=training.paths('fps',str(uuid4()),1);raw.parent.mkdir(parents=True)
            raw.write_bytes(b'{}\n');stat=raw.stat()
            focus={'training':{'status':'verified','match_id':raw.stem.split('-seat')[0],'seat':1,
                'sha256':hashlib.sha256(raw.read_bytes()).hexdigest(),'file_size':stat.st_size,
                'file_mtime_ns':stat.st_mtime_ns}}
            assets={'nav_ml.py':b'helper version one','weights/fps_nav_ml.npz':b'frozen model one'}
            observed=[]
            def build(game,book,code):
                from coach.bundle import _write
                buffer=io.BytesIO()
                with zipfile.ZipFile(buffer,'w') as archive:
                    _write(archive,'agent.py',code.encode())
                    for name,content in assets.items():_write(archive,name,content)
                return buffer.getvalue()
            def replay(command,**kwargs):
                root=Path(command[3])
                observed.append({name:(root/name).read_bytes() for name in assets})
                return SimpleNamespace(stdout='{"ok":true,"facts":{"calls":1}}')
            with patch('coach.bundle.build',side_effect=build),patch('subprocess.run',side_effect=replay) as runner:
                self.assertTrue(training.check_replay('fps','unchanged source',{},focus)[0])
                self.assertTrue(training.check_replay('fps','unchanged source',{},focus)[0])
                self.assertEqual(runner.call_count,1)
                assets['nav_ml.py']=b'helper version two'
                self.assertTrue(training.check_replay('fps','unchanged source',{},focus)[0])
                self.assertEqual(runner.call_count,2)
                assets['weights/fps_nav_ml.npz']=b'frozen model two'
                self.assertTrue(training.check_replay('fps','unchanged source',{},focus)[0])
                self.assertEqual(runner.call_count,3)
            self.assertEqual(observed[0]['nav_ml.py'],b'helper version one')
            self.assertEqual(observed[1]['nav_ml.py'],b'helper version two')
            self.assertEqual(observed[2]['weights/fps_nav_ml.npz'],b'frozen model two')

    def test_fps_worker_uses_the_same_frozen_zip_that_formed_the_cache_identity(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(training,'STORE',Path(directory)),\
             patch('coach.validation_inputs.evaluator_fingerprint',return_value='fixed-evaluator'):
            raw,_=training.paths('fps',str(uuid4()),1);raw.parent.mkdir(parents=True);raw.write_bytes(b'{}\n')
            stat=raw.stat();focus={'training':{'status':'verified','match_id':raw.stem.split('-seat')[0],
                'seat':1,'sha256':'verified trace','file_size':stat.st_size,'file_mtime_ns':stat.st_mtime_ns}}
            buffer=io.BytesIO()
            with zipfile.ZipFile(buffer,'w') as archive:
                archive.writestr('agent.py','def act(o):return {}')
                archive.writestr('nav_ml.py','frozen adapter')
                archive.writestr('weights/fps_nav_ml.npz','frozen checkpoint')
            frozen=buffer.getvalue()
            def replay(command,**kwargs):
                root=Path(command[3])
                self.assertEqual((root/'nav_ml.py').read_text(),'frozen adapter')
                self.assertEqual((root/'weights/fps_nav_ml.npz').read_text(),'frozen checkpoint')
                return SimpleNamespace(stdout='{"ok":true,"facts":{"calls":1}}')
            with patch('coach.bundle.build',return_value=frozen) as build,\
                 patch('coach.bundle.write_fps_candidate',side_effect=AssertionError('mutable assets reread')),\
                 patch('subprocess.run',side_effect=replay):
                self.assertTrue(training.check_replay('fps','source',{},focus)[0])
                build.assert_called_once_with('fps',{},'source')

    def test_each_paired_package_keeps_its_own_ml_adapter_class(self):
        from coach.fps_compare import load
        with tempfile.TemporaryDirectory() as directory,patch.object(sys,'path',list(sys.path)),patch.dict(sys.modules):
            policies=[]
            for version in (1,22):
                folder=Path(directory)/str(version);folder.mkdir()
                (folder/'strategy.py').write_text('STRATEGY={}\n')
                (folder/'nav_ml.py').write_text(f'class NavML:\n    version={version}\n')
                (folder/'agent.py').write_text('from nav_ml import NavML\ndef init(c):pass\ndef act(o):return {}\n')
                policies.append(load(folder,'ml_package_'+str(version)))
            self.assertEqual([policy.NavML.version for policy in policies],[1,22])
            self.assertIsNot(policies[0].NavML,policies[1].NavML)


if __name__=='__main__':unittest.main()
