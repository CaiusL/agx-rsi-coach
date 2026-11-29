"""Optional integration checks against the retained study release.

The historical release bytes and admission receipt live under the ignored
state directory. Ordinary checkouts have no copy, so this module skips with an
explicit prerequisite instead of weakening the production verifier.
"""

import copy
import unittest

import pytest

from coach import fps_harness_study, fps_plan

pytestmark = pytest.mark.fps_archive


def retained_reference():
    try:
        return fps_harness_study.reference()
    except FileNotFoundError as exc:
        raise unittest.SkipTest(f"Retained FPS study release unavailable: {exc.filename}") from exc


class StudyReleaseIntegrationTests(unittest.TestCase):
    def test_retained_release_is_a_verified_schema4_study_reference(self):
        study = retained_reference()
        self.assertEqual(study.identity["schema"], fps_plan.TACTICAL_SCHEMA)
        fps_plan.require_study_reference(study, study.identity["bundle_sha256"])
        effective = fps_plan.validate_book(copy.deepcopy(study.book), study=study)
        identity = fps_plan.verify(study.bundle, book=study.book, study=study)
        self.assertEqual(identity["bundle_sha256"], study.identity["bundle_sha256"])
        self.assertEqual(identity["plan_sha256"], study.identity["plan_sha256"])
        self.assertIn("map_profiles", effective)
