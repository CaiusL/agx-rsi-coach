"""Run the staged CT rotation policy through its normal decision callback."""

from copy import deepcopy
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from coach.bundle import write_fps_candidate
from coach.fps_compare import load
from coach.fps_engine_maps import fingerprint
from coach.fps_navigation_assets import ASSET, build
from coach.fps_tactics import base_observation

pytestmark = pytest.mark.fps_archive


ROOT = Path(__file__).resolve().parents[2]
TRIAL = ROOT / 'state/fps-policy-trials/09-ct-rotation'
BASELINE = ROOT / 'state/fps-policy-trials/08-directed-obstruction/submission.zip'
ORIGIN = (0., 0., 0.)
OTHER = (16., 0., 0.)
QUIET_TICKS = 18 * 60


def fixture_map(blocked=False):
    points = (ORIGIN, (4., 4., 0.), (12., 4., 0.), OTHER, (4., -9., 0.), (12., -9., 0.))
    links = ((0, 1), (1, 2), (2, 3), (0, 4), (4, 5), (5, 3))
    return {
        'id': 'fixture-ct-blocked' if blocked else 'fixture-ct-two-routes',
        'sites': [{'id': 'A', 'center': list(ORIGIN), 'radius': 3.},
                  {'id': 'B', 'center': list(OTHER), 'radius': 3.}],
        'bounds': {'min': [-10., -12., 0.], 'max': [26., 8., 10.]},
        'ground': {'z': 0.},
        'boxes': [{'x': 8., 'y': -2., 'z': 0., 'w': 4.,
                   'd': 40. if blocked else 9., 'h': 6.}],
        'nav': {
            'nodes': [{'id': str(i), 'position': list(point)} for i, point in enumerate(points)],
            'edges': [{'from': str(a), 'to': str(b), 'kind': 'walk'} for a, b in links],
        },
    }


class CTRotationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = TRIAL / 'agent.py'
        if not source.is_file():
            raise unittest.SkipTest('The local CT rotation trial source is unavailable')
        package = TRIAL / 'submission.zip'
        assets_from = package if package.is_file() else BASELINE
        if not assets_from.is_file():
            raise unittest.SkipTest('The local CT rotation package assets are unavailable')
        work = TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.root = Path(work.name)
        cls.maps = [fixture_map(), fixture_map(blocked=True)]
        asset_path = cls.root / ASSET
        build([{'map': map_obj, 'map_sha256': fingerprint(map_obj)} for map_obj in cls.maps],
              target=asset_path)
        with ZipFile(assets_from) as archive:
            assets = {name: archive.read(name) for name in archive.namelist()
                      if name not in ('agent.py', 'strategy.py', ASSET)}
        write_fps_candidate(cls.root, source.read_text(), {'expect_site': 'A', 'default_site': 'A'},
                            assets=assets)

    def setUp(self):
        # The packaged loader otherwise leaves the trial's helper modules and
        # temporary path in the process for the rest of the test suite.
        with patch.dict(sys.modules), patch.object(sys, 'path', list(sys.path)):
            self.agent = load(self.root, 'ct_rotation_test_policy')
        self.agent.init({'contract_id': 'rsi-fps-5.5', 'seat': 0, 'weights_dir': str(self.root)})
        self.obs = base_observation('defend')
        self.obs.update(map=deepcopy(self.maps[0]), bomb={'state': 'unknown'}, team=0,
                        teammates=[{'seat': 1, 'alive': True, 'zone': 'A'},
                                   {'seat': 2, 'alive': True, 'zone': 'B'}])
        self.tick = 600

    def step(self, ticks=3):
        self.tick += ticks
        self.obs.update(round_tick=self.tick, match_tick=self.tick)
        action = self.agent.act(deepcopy(self.obs))
        self.obs.pop('map', None)
        self.assertIsNone(self.agent._comparison_action_error(action))
        self.assertFalse(self.agent._gate_empty_errors)
        return action

    def rotation_site(self):
        return (self.agent.MEM.get('ct_rotation') or {}).get('target')

    def assert_rotation(self, site='B'):
        # Consecutive calls let a budgeted geometry query finish without
        # changing the decision that caused the rotation.
        for _ in range(20):
            action = self.step()
            if self.rotation_site() == site and movement(action) > .1:
                return action
        self.fail(f'Expected a committed walk to {site}; target={self.rotation_site()!r}')

    def test_quiet_rotation_uses_shorter_checked_route_and_stays_committed(self):
        self.assertLess(movement(self.step()), .1)
        for _ in range(QUIET_TICKS // 3 - 1):
            self.assertLess(movement(self.step()), .1)
            self.assertIsNone(self.rotation_site())
        self.assert_rotation()
        geometry = self.agent.MEM['nav_geometry']
        self.assertTrue(geometry.ready)
        self.assertFalse(geometry.clear(ORIGIN, OTHER))
        path = [ORIGIN, *(tuple(point) for point in self.agent.MEM['route'])]
        self.assertEqual(path[-1], OTHER)
        self.assertTrue(all(geometry.clear(a, b) for a, b in zip(path, path[1:])))
        self.assertAlmostEqual(sum(math.dist(a, b) for a, b in zip(path, path[1:])),
                               8. + 2. * math.hypot(4., 4.))

        self.obs['me'].update(x=OTHER[0], y=OTHER[1], z=OTHER[2])
        self.step()
        self.obs['teammates'][0]['alive'] = False
        self.assertLess(movement(self.step(QUIET_TICKS)), .1)
        self.assertEqual(self.rotation_site(), 'B')
        self.obs['round_index'] += 1
        self.obs['me'].update(x=ORIGIN[0], y=ORIGIN[1], z=ORIGIN[2])
        self.step()
        self.assertIsNone(self.rotation_site())

    def test_timer_starts_at_settled_hold_instead_of_round_age(self):
        self.obs['me'].update(x=-5., vx=2.)
        self.step(QUIET_TICKS + 60)
        self.assertIsNone(self.rotation_site())
        self.obs['me'].update(x=0., vx=0.)
        self.assertLess(movement(self.step()), .1)
        self.assertLess(movement(self.step(QUIET_TICKS - 3)), .1)
        self.assertIsNone(self.rotation_site())
        self.assert_rotation()

    def test_recent_other_site_teammate_loss_rotates_before_timeout(self):
        self.obs['teammates'].pop(0)
        self.step()
        self.obs['teammates'][0] = {'seat': 2, 'alive': False}
        self.assert_rotation()
        self.assertLess(self.tick - 600, QUIET_TICKS)

    def test_timeout_keeps_the_last_defender_on_the_opening_site(self):
        self.obs['teammates'].pop(0)
        self.step()
        self.assertLess(movement(self.step(QUIET_TICKS + 60)), .1)
        self.assertIsNone(self.rotation_site())

    def test_generic_gunfire_and_missing_friendly_status_are_not_site_evidence(self):
        self.step()
        self.obs['teammates'].pop()
        self.obs['sounds'] = [{'type': 'fire', 'direction': 'right', 'distance_band': 'far'}]
        self.assertLess(movement(self.step(60)), .1)
        self.obs['teammates'].append({'seat': 2, 'alive': False, 'zone': 'B'})
        self.assertLess(movement(self.step(60)), .1)
        self.assertIsNone(self.rotation_site())

    def test_own_contact_delays_or_expires_the_support_cue(self):
        self.step()
        self.obs['teammates'][1]['alive'] = False
        self.obs['visible'] = [{'seat': 5, 'alive': True, 'x': 2., 'y': 0., 'z': 0., 'parts': ['chest']}]
        self.assertLess(movement(self.step()), .1)
        self.assertIsNone(self.rotation_site())
        self.obs['visible'] = []
        self.obs['me']['blind_ticks'] = 380
        self.step(360)
        self.obs['me']['blind_ticks'] = 0
        self.assertLess(movement(self.step()), .1)
        self.assertIsNone(self.rotation_site())

    def test_damage_restarts_the_quiet_window(self):
        self.step()
        self.step(QUIET_TICKS - 3)
        self.obs['me']['hp'] = 90.
        self.assertLess(movement(self.step()), .1)
        self.assertIsNone(self.rotation_site())
        self.step(120)
        self.assertLess(movement(self.step(QUIET_TICKS - 3)), .1)
        self.assertIsNone(self.rotation_site())
        self.assert_rotation()

    def test_rotation_needs_a_checked_route_even_with_friendly_loss(self):
        self.obs['map'] = deepcopy(self.maps[1])
        self.step()
        self.obs['teammates'][1]['alive'] = False
        for _ in range(30):
            self.assertLess(movement(self.step()), .1)
            self.assertIsNone(self.rotation_site())

    def test_known_planted_bomb_preempts_rotation(self):
        self.step()
        self.obs['teammates'][1]['alive'] = False
        self.assert_rotation()
        self.obs['bomb'] = {'state': 'planted', 'site': 'A', 'position': list(ORIGIN)}
        action = self.step()
        self.assertEqual(action.get('use'), 'defuse')
        self.assertEqual(movement(action), 0.)

    def test_attack_carrier_keeps_plant_destination(self):
        self.obs.update(side='attack', bomb={'state': 'held', 'carrier': 0})
        self.obs['me']['carrying_bomb'] = True
        self.assertEqual(self.step(QUIET_TICKS + 60).get('use'), 'plant')
        self.assertIsNone(self.rotation_site())


def movement(action):
    return math.hypot(action.get('move_forward', 0.), action.get('move_right', 0.))


if __name__ == '__main__':
    unittest.main()
