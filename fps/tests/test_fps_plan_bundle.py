"""Exercise the exact uploaded FPS package boundary for tactical drafts."""

import hashlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import warnings
from zipfile import ZipFile

from coach import fps_mirage_seat2, fps_plan, fps_tactics


class FPSPlanBundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.reference = fps_plan.reference()
        except FileNotFoundError as exc:
            raise unittest.SkipTest(f"Local admitted package inputs unavailable: {exc.filename}") from exc

    def setUp(self):
        self.book = fps_plan.apply_proposal(self.reference.book, {"default_site": "B"})
        self.bundle = fps_plan.build(self.book)

    def _replace(self, name, transform, *, add_extra=False, keep_original=False):
        output = io.BytesIO()
        with ZipFile(io.BytesIO(self.bundle)) as original, ZipFile(output, "w") as archive:
            for key in original.namelist():
                data = original.read(key)
                if name != key or keep_original:
                    archive.writestr(key, data)
                if name == key:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", UserWarning)
                        archive.writestr(key, transform(data))
            if add_extra:
                archive.writestr("extra.py", "pass")
        return output.getvalue()

    def test_derivation_transplants_only_strategy(self):
        digest = hashlib.sha256(self.bundle).hexdigest()
        identity = fps_plan.verify(self.bundle, book=self.book, digest=digest)
        self.assertEqual(identity["protected_sha256"], self.reference.identity["protected_sha256"])
        self.assertNotEqual(identity["strategy_sha256"], self.reference.identity["strategy_sha256"])
        self.assertEqual(identity["bundle_sha256"], digest)
        self.assertEqual(fps_plan.read_book(self.bundle), self.book)
        self.assertEqual(fps_plan.build(self.book), self.bundle)
        self.assertEqual(fps_plan.build(self.reference.book), self.reference.bundle)

    def test_rejects_source_helper_and_asset_even_when_member_sizes_match(self):
        for name in self.reference.identity["protected_sha256"]:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "protected ZIP member"):
                fps_plan.verify(self._replace(name, lambda data: data[:-1] + bytes([data[-1] ^ 1])))
        with self.assertRaisesRegex(ValueError, "agent.py"):
            fps_plan.build(self.book, source=self.reference.members["agent.py"] + b"\n")

    def test_rejects_source_injection_ambiguous_archives_and_changed_digest(self):
        with self.assertRaisesRegex(ValueError, "literal STRATEGY"):
            fps_plan.verify(self._replace("strategy.py", lambda code: code + b"changed = True\n"))
        with self.assertRaisesRegex(ValueError, "rendered allowlisted"):
            fps_plan.verify(self._replace("strategy.py", lambda code: code + b"# alternate rendering\n"))
        with self.assertRaisesRegex(ValueError, "exactly once"):
            fps_plan.verify(self._replace("strategy.py", lambda code: code, keep_original=True))
        with self.assertRaisesRegex(ValueError, "exactly once"):
            fps_plan.verify(self._replace("strategy.py", lambda code: code, add_extra=True))
        with self.assertRaisesRegex(ValueError, "bundle SHA-256"):
            fps_plan.verify(self.bundle, digest=self.reference.identity["bundle_sha256"])
        with self.assertRaisesRegex(ValueError, "selected book"):
            fps_plan.verify(self.bundle, book=self.reference.book)

    def test_rejects_non_decisions_and_multiple_levers(self):
        for proposal in ({"name": "new title"}, {"utility": "none"}, {"buy_style": "force_rifle"},
                         {"default_site": "B", "expect_site": "B"}, {"map_profiles": {}},
                         {"agent.py": "pass"}, {"expect_site": False}):
            with self.subTest(proposal=proposal), self.assertRaises(ValueError):
                fps_plan.apply_proposal(self.reference.book, proposal)
        with self.assertRaisesRegex(ValueError, "dormant strategy field"):
            fps_plan.build({**self.book, "execute_live_seconds": 13})

    def test_versioned_plans_change_only_strategy_and_keep_admitted_provenance(self):
        pinned = fps_plan.plan_reference()
        base = fps_plan.upgrade_book(self.book)
        candidate = fps_plan.apply_proposal(base, {"ct_rotate_quiet_seconds": 12})
        self.assertEqual(fps_plan.changed_lever(base, candidate), "ct_rotate_quiet_seconds")
        self.assertEqual(candidate["default_site"], "B")
        bundle = fps_plan.build(candidate, source=pinned.members["agent.py"])
        identity = fps_plan.verify(bundle, book=candidate)
        self.assertEqual(identity["protected_sha256"], pinned.identity["protected_sha256"])
        self.assertEqual(identity["reference"], self.reference.identity["reference"])
        self.assertEqual(identity["runtime_interface"]["admitted_source_sha256"], self.reference.identity["source_sha256"])
        self.assertEqual(fps_plan.read_book(bundle), candidate)
        self.assertEqual(fps_plan.verify(self.reference.bundle), self.reference.identity)
        with self.assertRaisesRegex(ValueError, "agent.py"):
            fps_plan.build(candidate, source=self.reference.members["agent.py"])

    def test_timing_types_and_side_specific_weapon_inputs_are_checked(self):
        plan = fps_plan.plan_reference().book
        for field, value in (("ct_rotate_quiet_seconds", True), ("ct_rotate_quiet_seconds", 36),
                             ("ct_rotate_support_seconds", 4.0), ("ct_rotate_support_seconds", 2),
                             ("t_primary", "m4a1"), ("ct_primary", "ak47"),
                             ("t_fallback", "pistol"), ("ct_fallback", "mac10")):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                fps_plan.apply_proposal(plan, {field: value})
        with self.assertRaisesRegex(ValueError, "one effective"):
            fps_plan.apply_proposal(plan, {"t_primary": "galilar", "ct_primary": "mp9"})

    def test_default_buy_actions_stay_exact_and_new_preferences_change_legal_buys(self):
        reference = fps_plan.plan_reference()
        inputs = [(side, cash) for side in ("attack", "defend")
                  for cash in (800, 1750, 1900, 2450, 2900, 10000)]

        def purchases(bundle):
            actions = {}
            with TemporaryDirectory() as folder:
                path = Path(folder)
                with ZipFile(io.BytesIO(bundle)) as archive:
                    archive.extractall(path)
                with fps_mirage_seat2._policy(path) as agent:
                    for side, cash in inputs:
                        agent.init({'contract_id': 'rsi-fps-5.5', 'seat': 0, 'weights_dir': folder})
                        observation = fps_tactics.base_observation(side)
                        observation.update(phase='buy', round_tick=0, match_tick=0)
                        observation['me'].update(cash=cash, armor=0, weapons=[None, {'id': 'pistol'}, None])
                        actions[side, cash] = agent.act(observation)
            return actions

        original = purchases(self.reference.bundle)
        self.assertEqual(purchases(reference.bundle), original)
        for field, value, key, expected in (
            ("t_primary", "galilar", ("attack", 2900), "galilar"),
            ("t_fallback", "mac10", ("attack", 1750), "mac10"),
            ("ct_primary", "mp9", ("defend", 2900), "mp9"),
            ("ct_fallback", "m4a1", ("defend", 1900), "armor"),
        ):
            with self.subTest(field=field):
                book = fps_plan.apply_proposal(reference.book, {field: value})
                self.assertNotEqual(original[key].get("buy"), expected)
                self.assertEqual(purchases(fps_plan.build(book))[key].get("buy"), expected)


if __name__ == "__main__":
    unittest.main()
