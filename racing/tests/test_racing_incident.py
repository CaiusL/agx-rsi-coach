import sys
import math
import unittest
from unittest.mock import patch

from coach import racing_incident, racing_mac


class FullIncidentTests(unittest.TestCase):
    def test_unexplained_damage_cannot_be_reproduced_by_a_wall_proxy(self):
        rollout = {'events':[{'kind':'wall_contact'}], 'first_overlap':{'seat':1,'tick':100}}
        self.assertFalse(racing_incident.reproduces_event({'reason':'damage', 'tick':100}, {1}, rollout))
        self.assertTrue(racing_incident.reproduces_event({'reason':'wall_contact', 'tick':100}, set(), rollout))
        self.assertTrue(racing_incident.reproduces_event({'reason':'contact', 'tick':100}, {1}, rollout))

    def test_left_edge_projection_uses_outward_velocity(self):
        project = racing_incident.projected_left_offset
        self.assertAlmostEqual(project(3.5, math.pi/6, 5, 0), 4.5)
        self.assertEqual(project(3.5, -math.pi/6, 5, 0), 3.5)
        self.assertAlmostEqual(project(-5.0, 0, 0, 1), -4.6)

    def test_link_race_contact_and_retirement_across_short_window(self):
        public = {
            'match_id': 'race', 'our_seat': 5,
            'our_result': {'retirements': [{'phase':'race','reason':'damage','tick':91288}]},
            'our_incidents': [
                {'phase':'qualifying','tick':91280,'payload':{'reason':'off_track'}},
                {'phase':'race','tick':90000,'payload':{'reason':'off_track'}},
                {'phase':'race','tick':91269,'payload':{'reason':'contact'}}],
        }
        spec = racing_incident.incident_spec(public)
        self.assertEqual((spec['tick'],spec['end'],spec['reason']),(91269,91288,'contact'))
        public['our_incidents'].pop()
        spec = racing_incident.incident_spec(public)
        self.assertEqual((spec['tick'],spec['end'],spec['reason']),(91288,91288,'damage'))

    def test_swept_footprints_detect_between_frame_crossing(self):
        with patch.object(sys, 'path', [str(racing_mac.SIM/'sim/ref'),*sys.path]):
            p = (0,0,0)
            self.assertLess(racing_incident.swept_gap(p,p,(0,5,0),(0,-5,0)),0)
            self.assertGreater(racing_incident.swept_gap(p,p,(0,5,0),(0,4,0)),2)
