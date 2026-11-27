from pathlib import Path
import unittest

from coach.fps_navigation_scope import changes


SOURCE = (Path(__file__).resolve().parents[2] / 'fps/runtime/agent.py').read_text()


class FpsNavigationScopeTests(unittest.TestCase):
    def test_source_formatting_and_unrelated_policy_edits_are_allowed(self):
        candidate = (SOURCE
                     .replace('PEEK_LOOKAHEAD = 12.', 'PEEK_LOOKAHEAD=12.0  # metres')
                     .replace('    """A bounded peek before continuing the route."""',
                              '    """Alternate description of the same peek."""')
                     .replace('and settled and ready', 'and ready')
                     .replace('    item = buy(observation, me, side)',
                              '    item = buy(observation, me, side)\n'
                              '    if me.get("throw_ready"):\n'
                              '        action["throw_state"] = "cancel"')
                     .replace('if speed < 0.5:', 'if speed < 0.49:'))
        self.assertNotEqual(candidate, SOURCE)
        self.assertEqual(changes(SOURCE, candidate), [])

    def test_direct_helper_and_threshold_changes_are_protected(self):
        candidate = (SOURCE.replace('PEEK_LOOKAHEAD = 12.', 'PEEK_LOOKAHEAD = 7.')
                     .replace("window['travel'] < 0.6", "window['travel'] < 1.2")
                     .replace("NAV_ML_MODE = 'travel'", "NAV_ML_MODE = 'recovery'"))
        self.assertEqual(changes(SOURCE, candidate), ['NAV_ML_MODE', 'PEEK_LOOKAHEAD', 'recover_navigation'])

    def test_rebinding_a_navigation_dependency_is_protected(self):
        candidate = SOURCE + '\nGeometry = object\n'
        self.assertEqual(changes(SOURCE, candidate), ['Geometry'])
        candidate = SOURCE.replace('from nav_budget import Geometry, PlanningPending',
                                   'from nav_budget import Geometry as ForgetGeometry, PlanningPending')
        self.assertEqual(changes(SOURCE, candidate), ['Geometry'])
        candidate = SOURCE + '\nact = _act\n'
        self.assertEqual(changes(SOURCE, candidate), ['act'])

    def test_peek_call_and_route_completion_wiring_are_protected(self):
        candidate = (SOURCE.replace('look = _side_peek_look(eye, eye_height, next_point, geometry)', 'look = None')
                     .replace('action = _hybrid_travel(observation, action)', 'action = _hybrid_travel(observation, {})'))
        self.assertEqual(changes(SOURCE, candidate), ['_act navigation and peek', 'act navigation and peek'])
        candidate = SOURCE.replace('            look = _side_peek_look(eye, eye_height, next_point, geometry)',
                                   '            look = _side_peek_look(eye, eye_height, dest, geometry)')
        self.assertEqual(changes(SOURCE, candidate), ['_act navigation and peek'])
        candidate = SOURCE.replace('        if not route and geometry and geometry.ready and not planting and not defusing:',
                                   '        if not route and geometry and geometry.ready and not planting:')
        self.assertEqual(changes(SOURCE, candidate), ['_act navigation and peek'])
        candidate = SOURCE.replace('        geometry = MEM.get(\'nav_geometry\')\n        dist_to_dest',
                                   '        geometry = None\n        dist_to_dest')
        self.assertEqual(changes(SOURCE, candidate), ['_act navigation and peek'])

    def test_map_binding_and_round_reset_are_protected(self):
        candidate = (SOURCE.replace("build_nav(MEM['map'])", 'build_nav({})')
                     .replace("    MEM['peeked'] = set()", "    MEM['peeked'] = {'stale'}"))
        self.assertEqual(changes(SOURCE, candidate), ['_act map binding', 'reset_round navigation state'])

    def test_walk_eligibility_and_its_callback_guard_are_protected(self):
        source = '''
def _nav_walk_eligible(leg):
    return leg not in MEM['nav_blocked_crossings']

def _act(observation):
    if observation['phase'] == 'live':
        return _nav_walk_eligible(observation['leg'])
    return {}
'''
        self.assertEqual(changes(source, source.replace('not in', 'in')), ['_nav_walk_eligible'])
        self.assertEqual(changes(source, source.replace('== \'live\'', '== \'buy\'')), ['_act walk eligibility'])
        self.assertEqual(changes(source, source.replace('return {}', 'return {"reload": True}')), [])

    def test_search_deadline_and_cleanup_are_protected(self):
        source = '''
def act(observation):
    MEM['nav_search_deadline'] = process_time() + .012
    try:
        return _act(observation)
    finally:
        MEM.pop('nav_search_deadline', None)
'''
        for candidate in (source.replace('process_time() + .012', 'math.inf'),
                          source.replace("MEM.pop('nav_search_deadline', None)", 'pass')):
            self.assertEqual(changes(source, candidate), ['act navigation and peek'])

    def test_reviewed_legacy_runtime_setup_keeps_the_same_navigation_scope(self):
        legacy = (SOURCE.replace('NAV_MESH_PLANNING_SECONDS = .012\n', '')
                  .replace('NAV_OPTIONAL_CPU_SECONDS = .020\n', '')
                  .replace("MEM['side_peek_deadline'] = started + NAV_OPTIONAL_CPU_SECONDS",
                           "MEM['side_peek_deadline'] = process_time() + .020")
                  .replace("geometry.begin_budget(_navigation_allowance(geometry, MEM.get('nav_phase')), token=MEM.get('nav_frame_token'))",
                           'geometry.begin_budget(NAV_PLANNING_SECONDS, token=MEM.get("nav_frame_token"))')
                  .replace("build_nav(MEM['map'])", "build_nav(observation['map'])"))
        self.assertNotEqual(legacy, SOURCE)
        self.assertEqual(changes(SOURCE, legacy), [])
        shortened = legacy.replace("MEM['side_peek_deadline'] = process_time() + .020",
                                   "MEM['side_peek_deadline'] = process_time() + .005")
        self.assertEqual(changes(SOURCE, shortened), ['NAV_OPTIONAL_CPU_SECONDS', 'act navigation and peek'])


if __name__ == '__main__':
    unittest.main()
