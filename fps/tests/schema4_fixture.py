"""Deterministic Schema 4 reference for ordinary FPS unit tests.

The production study reference is verified against a retained AGX release in
the ignored state directory. Tests of generation, measurement provenance,
selection and experiment memory do not need those historical bytes; they use
this fixture instead. It goes through the real Reference, book validation,
package construction and verification contracts, and it carries test-only
provenance that can never match an activated release or the runtime pin.
"""

from __future__ import annotations

import hashlib

from coach import fps_engine_maps, fps_plan
from coach.strategies import render

MAPS = ("dust2-cs2-v54", "mirage-cs2-v54")
AGENT_SOURCE = b"def act(observation):\n    return {}\n"
PROTECTED_ASSET = "weights/fps_navigation.npz"
PROTECTED_BYTES = b"deterministic test-only navigation weights\n"


def book(maps=MAPS):
    return {
        "tactical_schema": fps_plan.TACTICAL_SCHEMA,
        "map_profiles": {
            map_id: {
                "default_site": "A",
                "expect_site": "B",
                "ct_rotate_quiet_seconds": 18,
                "ct_rotate_support_seconds": 5,
                "t_departure_delay_ticks": 0,
                "ct_departure_delay_ticks": 0,
            }
            for map_id in maps
        },
        "name": "fixture-plan",
        "thesis": "Deterministic test-only plan over the approved public maps.",
    }


def reference(maps=MAPS):
    plan = book(maps)
    members = {"agent.py": AGENT_SOURCE, PROTECTED_ASSET: PROTECTED_BYTES,
               "strategy.py": render(plan).encode("utf-8")}
    blob = fps_plan._archive(members)
    provenance = {
        "bundle_sha256": hashlib.sha256(blob).hexdigest(),
        "manifest_sha256": hashlib.sha256(b"test-fixture-manifest").hexdigest(),
        "admission_receipt_sha256": hashlib.sha256(b"test-fixture-receipt").hexdigest(),
        "agx_version_id": "00000000-0000-4000-8000-000000000001",
        "submission_id": "00000000-0000-4000-8000-000000000002",
        "agx_contract_id": "test-fixture",
        "release_directory": "<test-fixture>",
        "admission": "test",
        "activation_state": "reported_inactive",
        "study_reference": True,
    }
    identity = fps_plan._identity(blob, members, plan, provenance, fps_plan.TACTICAL_SCHEMA)
    return fps_plan.Reference(blob, members, plan, identity)


def map_record(map_id=MAPS[0]):
    geometry = {"id": map_id, "source": "test-fixture", "nav": {"nodes": []}}
    return {
        "schema": 1,
        "map": geometry,
        "map_sha256": fps_engine_maps.fingerprint(geometry),
        "source_match_id": "test-fixture-match",
        "public_static_sha256": hashlib.sha256(b"test-fixture-static").hexdigest(),
        "retained_at": "1980-01-01T00:00:00+00:00",
        "source": "deterministic test-only map record",
    }
