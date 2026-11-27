"""A deployed ML checkpoint is immutable, source-pinned and self-contained."""
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np

from coach import bundle,kit_policy
from coach.strategies import seed


class FrozenNavigationBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.runtime=self.root/'fps/runtime'
        self.folder=self.root/'fps/assets/nav-ml';self.folder.mkdir(parents=True)
        self.runtime.mkdir(parents=True)
        (self.runtime/'nav_ml.py').write_text('class NavML:\n    pass\n')
        archive=io.BytesIO();np.savez_compressed(archive,**kit_policy.initialize(43,seed=19,actions=25))
        self.content=archive.getvalue();self.digest=hashlib.sha256(self.content).hexdigest()
        self.model=self.folder/(self.digest+'.npz');self.model.write_bytes(self.content)
        self.manifest=self.folder/(self.digest+'.json')
        self.metadata={'schema':1,'model_sha256':self.digest,'features':43,'actions':25,
            'hidden_units':[64,64],'feature_contract':'fps_engine_env_v3_43x25','generation':37}
        self.manifest.write_text(json.dumps(self.metadata,sort_keys=True))
        self.code=('from nav_ml import NavML\nNAV_ML_MODEL_SHA256 = '+repr(self.digest)+
                   '\ndef init(c): pass\ndef act(o): return {}\n')
        self.addCleanup(patch.stopall)
        patch.object(bundle,'ROOT',self.root).start()

    def test_zip_pins_model_helper_manifest_and_is_reproducible(self):
        blob=bundle.build('fps',seed('fps'),self.code)
        self.assertEqual(blob,bundle.build('fps',seed('fps'),self.code))
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            self.assertEqual(set(archive.namelist()),{'agent.py','strategy.py','nav_ml.py',
                'weights/fps_nav_ml.npz','weights/fps_nav_ml_manifest.npz'})
            self.assertEqual(archive.read('weights/fps_nav_ml.npz'),self.content)
            self.assertEqual(archive.read('nav_ml.py'),(self.runtime/'nav_ml.py').read_bytes())
            with np.load(io.BytesIO(archive.read('weights/fps_nav_ml_manifest.npz')),allow_pickle=False) as manifest:
                self.assertEqual(manifest.files,['json_utf8'])
                self.assertEqual(manifest['json_utf8'].dtype,np.uint8)
                self.assertEqual(manifest['json_utf8'].ndim,1)
                self.assertEqual(json.loads(manifest['json_utf8'].tobytes().decode('utf-8')),self.metadata)
            self.assertTrue(all(name.endswith(('.py','.npz')) for name in archive.namelist()))
        identity=bundle.fps_nav_ml_identity(self.code)
        self.assertEqual(identity['model_sha256'],self.digest)
        self.assertEqual(identity['adapter_sha256'],hashlib.sha256((self.runtime/'nav_ml.py').read_bytes()).hexdigest())

    def test_background_learning_state_never_changes_a_reviewed_bundle(self):
        before=bundle.build('fps',seed('fps'),self.code)
        mutable=self.root/'state/ml/fps/engine_policy';mutable.mkdir(parents=True)
        (mutable/'model.npz').write_bytes(b'new mutable weights')
        (mutable/'report.json').write_text('{"generation":999999}')
        self.assertEqual(before,bundle.build('fps',seed('fps'),self.code))

    def test_missing_or_changed_checkpoint_and_manifest_fail_closed(self):
        self.model.unlink()
        with self.assertRaisesRegex(ValueError,'Missing frozen'):bundle.fps_assets(self.code)
        self.model.write_bytes(b'corrupt checkpoint')
        with self.assertRaisesRegex(ValueError,'checksum'):bundle.fps_assets(self.code)
        self.model.write_bytes(self.content)
        wrong=copy.deepcopy(self.metadata);wrong['feature_contract']='another runtime'
        self.manifest.write_text(json.dumps(wrong))
        with self.assertRaisesRegex(ValueError,'manifest'):bundle.fps_assets(self.code)

    def test_literal_pin_is_required_and_comments_do_not_opt_in(self):
        for source in ('from nav_ml import NavML\n',
                'from nav_ml import NavML\nNAV_ML_MODEL_SHA256="a"*64\n',
                self.code+'\nNAV_ML_MODEL_SHA256='+repr(self.digest),
                'import nav_ml\nNAV_ML_MODEL_SHA256='+repr(self.digest)):
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError,'literal|module-level'):bundle.fps_assets(source)
        self.assertEqual(bundle.fps_assets('# from nav_ml import NavML\npass\n'),{})
        self.assertEqual(bundle.fps_assets('EXAMPLE = "from nav_ml import NavML"\n'),{})

    def test_checksum_match_does_not_override_tensor_contract(self):
        archive=io.BytesIO();np.savez_compressed(archive,w0=np.zeros((1,1),np.float32))
        content=archive.getvalue();digest=hashlib.sha256(content).hexdigest()
        (self.folder/(digest+'.npz')).write_bytes(content)
        with self.assertRaisesRegex(ValueError,'tensor contract'):
            bundle.fps_assets(self.code.replace(self.digest,digest))

    def test_optional_costs_are_numeric_and_hash_bound(self):
        archive=io.BytesIO();np.savez_compressed(archive,edges=np.asarray([[1.,2.,3.]],np.float32))
        content=archive.getvalue();digest=hashlib.sha256(content).hexdigest()
        folder=self.folder/'costs';folder.mkdir();(folder/(digest+'.npz')).write_bytes(content)
        code=self.code+'\nNAV_ML_COST_SHA256='+repr(digest)
        self.assertEqual(bundle.fps_assets(code)['weights/fps_nav_ml_costs.npz'],content)
        self.assertEqual(bundle.fps_nav_ml_identity(code)['costs_sha256'],digest)
        (folder/(digest+'.npz')).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'checksum'):bundle.fps_assets(code)


if __name__=='__main__':unittest.main()
