from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from coach import racing_execution


class ExecutionAuditTests(unittest.TestCase):
    def test_audit_only_exposes_diagnostics_after_exact_reconstruction(self):
        action={'throttle':.2, 'brake':0., 'steer':0.}
        cars=[
            {'time':10., 'tick':600, 'phase':'race', 'track_length_m':6000.,
             'weather':{'condition':'damp'}, 'self':{'status':'racing','s':1130.,'speed_mps':40.},
             'rivals':[]},
            {'time':11., 'tick':660, 'phase':'race', 'track_length_m':6000.,
             'weather':{'condition':'wet'}, 'self':{'status':'racing','s':1180.,'speed_mps':30.},
             'rivals':[{'status':'racing','gap_m':12.}]},
        ]
        clean=SimpleNamespace(diagnostic={'free':46.,'traffic_cap':44.,'target':44.})
        following=SimpleNamespace(diagnostic={'traffic_cap':44.,'follow_cap':31.,'target':31.})

        def trace(*_,inspect):
            inspect(cars[0],action,clean,{'action':action})
            inspect(cars[1],action,following,{'action':recorded})
            return True,{'calls':2,'phases':{'race':{'active_calls':2}}}

        recorded=action
        with patch('coach.replay_racing.run',side_effect=trace):
            audit=racing_execution.replay(Path('.'),Path('trace'))
            self.assertEqual(audit['status'],'verified_replay')
            self.assertEqual(audit['first_wet_race_tick'],660)
            self.assertEqual(audit['first_wet_race_elapsed_s'],1.)
            sections={r['context']:r for r in audit['sectors']}
            self.assertEqual(sections['clean']['station_m'],[1000,1250])
            self.assertEqual(sections['clean']['limiter_calls']['preview_or_path'],1)
            self.assertEqual(sections['traffic']['limiter_calls']['following'],1)
            recorded={**action,'throttle':.3}
            mismatch=racing_execution.replay(Path('.'),Path('trace'))
            self.assertEqual(mismatch['status'],'reconstruction_mismatch')
            self.assertEqual(mismatch['action_mismatches'],1)
            self.assertEqual(mismatch['sectors'],[])
