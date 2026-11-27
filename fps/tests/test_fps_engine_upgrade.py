import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from coach import fps_engine_upgrade as upgrade,fps_engine_sim as sim,fps_engine_learning as learning,fps_engine_env as env,ml_data,kit_policy


class SimulatorUpgradeTests(unittest.TestCase):
    def test_audio_only_update_preserves_checkpoint_bytes_and_training_counter(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(ml_data,'STORE',Path(directory)):
            world=SimpleNamespace(name='mirage',identity='map',routes={'train':[(None,None,'a'*64)]})
            model=kit_policy.initialize(len(env.FEATURES),419,actions=len(env.ACTIONS))
            data={k:np.zeros(1,np.int64) for k in env.KEYS}
            data.update(x=np.zeros((1,len(env.FEATURES)),np.float32),next_x=np.zeros((1,len(env.FEATURES)),np.float32),
                target=np.eye(len(env.ACTIONS),dtype=np.float32)[:1],priority=np.ones(1,np.float32),
                reward=np.zeros(1,np.float32),route_group=np.array([int('a'*15,16)],np.int64))
            folder=learning.folder();ml_data.save_npz(folder/'model.npz',**model);ml_data.save_npz(folder/'dataset.npz',**data)
            source=b''.join(Path(learning.__file__).with_name(n).read_bytes() for n in upgrade.TRAINING_FILES)
            def identity(archive):return hashlib.sha256(source+json.dumps([learning.SCHEMA,419,{'mirage':4},archive,[('mirage','map')]],sort_keys=True).encode()).hexdigest()
            report={'world_identity':identity('old'),'environment_source_sha256':hashlib.sha256(source).hexdigest(),
                'map_weights':{'mirage':4},'feature_names':list(env.FEATURES),'network':{'actions':[list(a) for a in env.ACTIONS]},
                'generation':7,'engine_archive_sha256':'old','trained_at':'original-time',
                'model_sha256':hashlib.sha256((folder/'model.npz').read_bytes()).hexdigest(),
                'dataset_sha256':hashlib.sha256((folder/'dataset.npz').read_bytes()).hexdigest()}
            ml_data.save_json(folder/'report.json',report)
            before=[(folder/n).read_bytes() for n in ('model.npz','dataset.npz')]
            with patch.object(env,'maps',return_value=[world]):result=upgrade._resume_checkpoint('old','new',True)
            after=json.loads((folder/'report.json').read_text())
            self.assertTrue(result['preserved']);self.assertEqual(after['generation'],7)
            self.assertEqual(after['world_identity'],identity('new'));self.assertEqual(after['engine_archive_sha256'],'old')
            self.assertEqual(after['runtime_engine_archive_sha256'],'new');self.assertEqual(after['trained_at'],'original-time')
            self.assertEqual(before,[(folder/n).read_bytes() for n in ('model.npz','dataset.npz')])
            self.assertTrue((folder/'upgrade-backup/report.json').exists())
            self.assertFalse(upgrade._resume_checkpoint('old','newer',False)['preserved'])

    def test_failed_compatibility_check_restores_previous_installation(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);installed=root/'fpssim-release';installed.mkdir();files=[]
            for name in (*upgrade.NAVIGATION_FILES,'NOTICE','fpssim/obs.py'):
                p=installed/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'# original\n')
                files.append({'path':name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
            (installed/'install-manifest.json').write_text(json.dumps({'archive_sha256':'old','files':files}))
            archive=root/'update.tar.gz'
            with tarfile.open(archive,'w:gz') as target:
                for row in files:
                    content=b'# updated sound\n' if row['path']=='fpssim/obs.py' else b'# original\n'
                    entry=tarfile.TarInfo('fpssim-release/'+row['path']);entry.size=len(content);target.addfile(entry,io.BytesIO(content))
            with patch.object(sim,'ENGINE',installed),patch.object(ml_data,'STORE',root/'ml'),\
                 patch.object(upgrade,'_resume_checkpoint',side_effect=ValueError('bad checkpoint')):
                with self.assertRaisesRegex(ValueError,'bad checkpoint'):upgrade.install(archive)
            self.assertEqual(json.loads((installed/'install-manifest.json').read_text())['archive_sha256'],'old')
            self.assertEqual((installed/'fpssim/obs.py').read_bytes(),b'# original\n')

    def test_active_training_prevents_source_replacement(self):
        import fcntl
        with tempfile.TemporaryDirectory() as directory,patch.object(ml_data,'STORE',Path(directory)):
            with (Path(directory)/'engine_train.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with patch.object(sim,'install_archive') as install:
                    with self.assertRaisesRegex(RuntimeError,'training batch'):upgrade.install('unused.tar.gz')
                    install.assert_not_called()


if __name__=='__main__':unittest.main()
