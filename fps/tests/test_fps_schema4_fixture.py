import copy
import json
import unittest
from pathlib import Path

from coach import fps_engine_maps, fps_plan, fps_research
from fps.tests import schema4_fixture


class Schema4FixtureTests(unittest.TestCase):
    def setUp(self):
        self.study = schema4_fixture.reference()

    def test_fixture_uses_real_validation_construction_and_verification(self):
        effective = fps_plan.validate_book(copy.deepcopy(self.study.book), study=self.study)
        self.assertIn(schema4_fixture.MAPS[0], effective["map_profiles"])
        identity = fps_plan.verify(self.study.bundle, book=self.study.book, study=self.study)
        self.assertEqual(identity["bundle_sha256"], self.study.identity["bundle_sha256"])
        self.assertEqual(identity["plan_sha256"], self.study.identity["plan_sha256"])
        self.assertEqual(identity["protected_sha256"], self.study.identity["protected_sha256"])
        candidate = fps_plan.apply_proposal(
            self.study.book, {"map_id": schema4_fixture.MAPS[0], "default_site": "B"}, study=self.study)
        archive = fps_plan.build(candidate, study=self.study)
        built = fps_plan.verify(archive, book=candidate, study=self.study)
        self.assertNotEqual(built["bundle_sha256"], self.study.identity["bundle_sha256"])
        self.assertEqual(built["protected_sha256"], self.study.identity["protected_sha256"])

    def test_fixture_is_not_a_publication_or_runtime_authority(self):
        provenance = self.study.identity["reference"]
        self.assertEqual(provenance["admission"], "test")
        self.assertEqual(provenance["release_directory"], "<test-fixture>")
        fps_plan.require_study_reference(self.study, self.study.identity["bundle_sha256"])
        with self.assertRaises(ValueError):
            fps_plan.require_study_reference(self.study, "0" * 64)
        lock = json.loads(Path(fps_plan.__file__).with_name("fps_plan_runtime_lock.json").read_text())
        if lock.get("agent_id"):
            with self.assertRaisesRegex(ValueError, "differs from active AGX version"):
                fps_plan.require_protected_runtime(lock["agent_id"], self.study.identity)
        with self.assertRaisesRegex(ValueError, "protected ZIP member agent.py"):
            fps_plan.build(self.study.book, source=b"other-runtime", study=self.study)

    def test_fixture_map_record_uses_the_real_fingerprint_contract(self):
        record = schema4_fixture.map_record()
        self.assertEqual(record["map_sha256"], fps_engine_maps.fingerprint(record["map"]))
        self.assertEqual(record["source"], "deterministic test-only map record")
        self.assertIs(fps_research._map_record(record["map"]["id"], [record]), record)
        changed = copy.deepcopy(record)
        changed["map"]["nav"]["nodes"].append({"id": "tampered"})
        with self.assertRaisesRegex(fps_research.MeasurementError, "fingerprint changed"):
            fps_research._map_record(record["map"]["id"], [changed])
