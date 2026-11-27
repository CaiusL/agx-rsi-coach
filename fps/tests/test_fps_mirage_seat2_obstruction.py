import ast
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from coach import fps_mirage_seat2, fps_preservation_plan
from coach.fps_mirage_seat2 import ApproachEpisodes, _fixture


class ProbeMover:
    p = SimpleNamespace(yaw_rate=3, dt=1 / 60)

    def __init__(self, clear):
        self.clear = clear

    def step(self, player, action, speed, world, *, tick):
        if self.clear:
            player.x += 0.04


def player(x=0, y=0, z=0):
    return SimpleNamespace(x=x, y=y, z=z, yaw=0, grounded=True, crouch=False)


class ApproachEpisodesTest(unittest.TestCase):
    def tracker(self, *, clear=False):
        return ApproachEpisodes(ProbeMover(clear), None, 4, 3, _fixture()["approaches"])

    def test_waypoint_changes_do_not_split_a_continuous_contact_or_hide_a_retry(self):
        episodes = self.tracker()
        action = {"move_forward": 0.55}
        origin = player()
        for index in range(3):
            episodes.step(origin, origin, action, index * 3, {"route": [[2, index / 10, 0]]})
        self.assertEqual(len(episodes.episodes), 1)
        self.assertTrue(episodes.episodes[0]["static"])
        self.assertEqual(episodes.episodes[0]["last_tick"], 6)
        for tick in (9, 12, 15):
            episodes.step(origin, origin, {}, tick, {})
        shifted = player(y=0.2)
        leg = {"start": [0, 0.2, 0], "end": [3, 0.2, 0], "edge": ["a", "b"]}
        episodes.step(shifted, shifted, action, 18, {"nav_selected_leg": leg})
        self.assertEqual(len(episodes.episodes), 2)
        self.assertTrue(episodes.episodes[1]["renewed_static_attempt"])
        self.assertEqual(episodes.episodes[1]["selected_leg"], leg)
        self.assertEqual(episodes.episodes[1]["floor_m"], 0)
        self.assertEqual(episodes.episodes[1]["direction"], (1, 0))

    def test_floor_and_direction_distinguish_crossings(self):
        episodes = self.tracker()
        for origin, command, start in ((player(), 1, 0), (player(z=1), 1, 12), (player(), -1, 24)):
            for tick in (start, start + 3):
                episodes.step(origin, origin, {"move_forward": command}, tick, {})
        self.assertEqual(len(episodes.episodes), 3)
        self.assertTrue(all(event["static"] for event in episodes.episodes))
        self.assertFalse(any(event["renewed_static_attempt"] for event in episodes.episodes))

    def test_actor_free_passage_does_not_confirm_static_collision(self):
        episodes = self.tracker(clear=True)
        origin = player()
        action = {"move_forward": 0.55}
        for tick in (0, 3, 15, 18):
            episodes.step(origin, origin, action, tick, {})
        self.assertTrue(episodes.episodes)
        self.assertFalse(any(event["static"] for event in episodes.episodes))
        self.assertEqual(episodes.static_crossings, [])


class FixturePlanTest(unittest.TestCase):
    def test_fixed_map_plan_reruns_exact_candidate_and_rejects_identity_mismatch(self):
        package = Path('exact-candidate.zip')
        protected = {'agent.py': 'protected'}
        reference = SimpleNamespace(identity={'bundle_sha256': 'reference', 'protected_sha256': protected})
        candidate = {'bundle_sha256': 'candidate', 'protected_sha256': protected}
        compatible = {'ok': True, 'identity': {'package_sha256': 'candidate', 'fixture_sha256': 'fixture'}}
        changed = {**compatible, 'identity': {**compatible['identity'], 'package_sha256': 'wrong'}}
        from coach import fps_plan

        with (patch.object(fps_plan, 'plan_reference', return_value=reference),
              patch.object(fps_mirage_seat2, 'replay_identity', return_value={'fixture_sha256': 'fixture'}),
              patch.object(fps_mirage_seat2, 'check_isolated_package', side_effect=[compatible, changed]) as run):
            self.assertTrue(fps_mirage_seat2.check_fixed_map_plan(package, candidate)['ok'])
            result = fps_mirage_seat2.check_fixed_map_plan(package, candidate)
        self.assertFalse(result['ok'])
        self.assertEqual(run.call_count, 2)
        run.assert_called_with(package)

    def test_b_candidate_is_replayed_with_fixed_a_without_rewriting_the_zip(self):
        with TemporaryDirectory() as directory:
            package = Path(directory) / "submission.zip"
            candidate_book = b"STRATEGY = {'default_site': 'B'}\n"
            protected = b"# exact runtime bytes\n"
            with ZipFile(package, "w") as archive:
                archive.writestr("strategy.py", candidate_book)
                archive.writestr("agent.py", protected)
            original = package.read_bytes()

            def run(runtime, mapping, fixture, folder):
                strategy = ast.literal_eval(ast.parse((folder / "strategy.py").read_text()).body[0].value)
                self.assertEqual(strategy["default_site"], "A")
                self.assertEqual((folder / "agent.py").read_bytes(), protected)
                self.assertEqual(fixture["objective"]["id"], "A")
                return {**dict.fromkeys(fixture["acceptance"], 0), "legal_action_errors": [],
                        "swallowed_errors": [], "jump_requests": 0}

            with (patch.object(fps_mirage_seat2, "_runtime", return_value=(None, None)),
                  patch.object(fps_mirage_seat2, "_run", side_effect=run)):
                result = fps_mirage_seat2.check_packaged_agent(package)

            self.assertTrue(result["ok"], result["detail"])
            self.assertEqual(package.read_bytes(), original)
            identity = result["identity"]
            self.assertEqual(identity["package_sha256"], hashlib.sha256(original).hexdigest())
            self.assertEqual(identity["candidate_plan_sha256"], hashlib.sha256(candidate_book).hexdigest())
            self.assertEqual(identity["fixture_plan_sha256"], fps_preservation_plan.STRATEGY_SHA256)
            self.assertNotEqual(identity["replay_members_sha256"], identity["package_members_sha256"])


if __name__ == "__main__":
    unittest.main()
