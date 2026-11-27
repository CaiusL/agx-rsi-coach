import hashlib
import io
import json
from pathlib import Path
import tempfile
import tarfile
import unittest
from unittest.mock import patch

from coach import fps_engine_sim as engine, map_awareness


class EngineIdentityTests(unittest.TestCase):
    def test_installer_preserves_existing_engine_when_an_archive_path_is_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);target=root/'installed';target.mkdir();(target/'keep.txt').write_text('existing')
            archive=root/'bad.tar.gz'
            with tarfile.open(archive,'w:gz') as out:
                row=tarfile.TarInfo('fpssim-release/../outside.py');body=b'raise RuntimeError()';row.size=len(body)
                out.addfile(row,io.BytesIO(body))
            with patch.object(engine,'ENGINE',target):
                with self.assertRaisesRegex(ValueError,'Unsupported'):engine.install_archive(archive)
            self.assertEqual((target/'keep.txt').read_text(),'existing')
            self.assertFalse((root/'outside.py').exists())

    def test_geometry_and_installed_source_must_match_without_cross_map_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); package=root/'engine'; package.mkdir(); data=root/'data';(data/'assets').mkdir(parents=True)
            source=package/'movement.py';source.write_text('# supplied engine snapshot\n')
            manifest={'archive_sha256':'archive','files':[{'path':'movement.py','sha256':hashlib.sha256(source.read_bytes()).hexdigest()}]}
            (package/'install-manifest.json').write_text(json.dumps(manifest))
            geometry=b'\0'*36;path=data/'assets/mirage-positions.f32';path.write_bytes(geometry)
            collision={'positions':{'path':path.name,'sha256':hashlib.sha256(geometry).hexdigest(),'triangles':1}}
            m={'id':'mirage-cs2-v54','collision':[collision]}
            focus={'match_id':'match','seat':5,'public_analysis':{'status':'verified','match_id':'match','seat':5,
                    'source_files':{'static':{'sha256':'static'}}}}
            with patch.object(engine,'ENGINE',package),patch.object(engine,'DATA',data),patch.object(map_awareness,'load_nav',return_value=m):
                self.assertEqual(engine.identity(focus)['status'],'ready')
                wrong={**focus,'seat':4}
                self.assertEqual(engine.identity(wrong)['status'],'unavailable')
                path.rename(data/'assets/map_positions.f32')
                self.assertEqual(engine.identity(focus)['status'],'unavailable')
                (data/'assets/map_positions.f32').rename(path)
                source.write_text('# changed controller implementation\n')
                self.assertIn('source changed',engine.identity(focus)['reason'])

    def test_stale_or_different_source_diagnostics_do_not_reach_model(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(engine,'ROOT',Path(directory)):
            focus={'match_id':'current','seat':5};current={'status':'ready','mesh_sha256':'mesh','static_sha256':'static',
                'engine_archive_sha256':'engine','adapter_sha256':'adapter'}
            source='def act(o): return {}';book={}
            from coach.fps_context import book_key
            record={**current,'source_match_id':'current','seat':5,'source_sha256':hashlib.sha256(source.encode()).hexdigest(),
                    'book_sha256':book_key(book),'arrived':2}
            path=engine._path('navigation',source,book);path.parent.mkdir(parents=True);path.write_text(json.dumps(record))
            with patch.object(engine,'identity',return_value=current):
                self.assertEqual(engine.evidence(focus,source,book)['navigation']['arrived'],2)
                self.assertNotIn('navigation',engine.evidence(focus,source+'\n',book))
                record['source_match_id']='old';path.write_text(json.dumps(record))
                self.assertNotIn('navigation',engine.evidence(focus,source,book))

    def test_missing_local_engine_is_advisory(self):
        with patch.object(engine,'identity',return_value={'status':'unavailable','reason':'Not installed'}),\
             patch.object(engine,'calibrate') as calibrate,patch.object(engine,'probe') as probe:
            self.assertEqual(engine.ensure({},'source',{})['status'],'unavailable')
            calibrate.assert_not_called();probe.assert_not_called()

    def test_pending_training_does_not_prevent_a_public_geometry_probe(self):
        with patch.object(engine,'evidence',return_value={'status':'ready'}),\
             patch.object(engine,'calibrate',side_effect=ValueError('Training export pending')),\
             patch.object(engine,'probe') as probe:
            result=engine.ensure({'match_id':'current'},'source',{})
        probe.assert_called_once()
        self.assertIn('Training export pending',result['diagnostic_errors']['calibration'])


if __name__=='__main__':unittest.main()
