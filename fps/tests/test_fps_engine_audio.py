import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coach import fps_engine_audio as audio, fps_engine_sim as sim


class SoundEvidenceTests(unittest.TestCase):
    def focus(self):
        shared={'status':'verified','game':'fps','match_id':'current','seat':4}
        return {'match_id':'current','seat':4,'training':{**shared,'sha256':'trace'},
                'public_analysis':{**shared,'source_files':{'frames':{'sha256':'frames'}}}}

    def test_cached_audit_cannot_cross_match_seat_engine_or_trace_identity(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(sim,'ROOT',Path(folder)),\
             patch.object(sim,'manifest',return_value='new-engine'):
            focus=self.focus();report={**audio.signature(focus),'status':'measured'}
            audio.path().parent.mkdir(parents=True);audio.path().write_text(json.dumps(report))
            self.assertEqual(audio.evidence(focus),report)
            for field in ('match_id','seat','engine_archive_sha256','training_sha256','frames_sha256','audit_source_sha256'):
                audio.path().write_text(json.dumps({**report,field:'wrong'}))
                self.assertEqual(audio.evidence(focus)['status'],'pending',field)

    def test_pending_or_other_seat_data_does_not_spawn_audit(self):
        for field,value in (('status','preparing'),('seat',3),('match_id','other'),('game','racing')):
            focus=self.focus();focus['training'][field]=value
            with patch.object(audio.subprocess,'run') as run:
                self.assertEqual(audio.ensure(focus)['status'],'unavailable')
                run.assert_not_called()


if __name__=='__main__':unittest.main()
