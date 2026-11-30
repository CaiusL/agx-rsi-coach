"""Reproduce and repair the exact v87 executable inspected in two lost matches.

This is an offline candidate builder. It does not update a protected runtime pin,
select a draft, enqueue publication, or make an AGX request. The operator supplies
the original package locally; its source and replay exports are not redistributed.

    python -m coach.fps_loss_repair --reference /path/to/v87.zip --output /tmp/fps-v87-loss-repair
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
from pathlib import Path
import zipfile

from coach.bundle import _write


BASELINE_BUNDLE_SHA256 = "5857e05ad32f814d9a597790eea9ae884d5b3e7b524b43d7da387f08e515c54c"
BASELINE_SOURCE_SHA256 = "64cddd64282b9a46a56d316c95a6bc5539485dae24e50f0139dcc3489eff8e6e"
REPAIR_ID = "v87-replay-2026-11-30"
MEMBERS = (
    "agent.py", "strategy.py", "weights/fps_navigation.npz", "nav_geometry.py",
    "nav_budget.py", "contact_atlas.py", "utility_lineups.py", "ct_rejoin_extra.py",
    "mirage_detour.py", "fps_release_fire_lanes.py", "ct_ramps.py",
)


# Make the firearm default explicit after every early return and wrapper so
# quiet route waits do not draw the pistol when weapon_slot is omitted.
FINALIZER = '''
def _finalize_live_action(o, a):
    m = o.get('me') or {}
    if o.get('phase') != 'live' or not m.get('alive', True) or 'weapon_slot' in a:
        return a
    MEM['loss_repair_weapon_defaults'] = MEM.get('loss_repair_weapon_defaults', 0) + 1
    return {**a, 'weapon_slot': 0 if _has_primary(m) else 1}
'''


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _finalize_returns(source: str) -> str:
    tree = ast.parse(source)
    caller = next(node for node in tree.body
                  if isinstance(node, ast.FunctionDef) and node.name == "act")
    returns = [node for node in ast.walk(caller) if isinstance(node, ast.Return)]
    if (len(returns) != 1 or not isinstance(returns[0].value, ast.Name)
            or returns[0].value.id != "action"):
        raise ValueError("The audited v87 final action boundary changed")
    final = returns[0]
    # Insert at the final boundary, after all optional overrides and recovery.
    lines = source.splitlines(keepends=True)
    indent = " " * final.col_offset
    lines.insert(final.lineno - 1,
                 indent + "action = _finalize_live_action(observation, action)\n")
    return "".join(lines).rstrip() + "\n\n" + FINALIZER.lstrip()


def apply(source: str) -> str:
    """Repair only the reviewed executable; reject a different or patched one."""
    if _sha(source.encode("utf-8")) != BASELINE_SOURCE_SHA256:
        raise ValueError("FPS loss repair requires the exact reviewed v87 agent.py")
    from coach.fps_loss_repair_combat import transform as combat
    from coach.fps_loss_repair_navigation import transform as navigation

    result = _finalize_returns(navigation(combat(source)))
    compile(result, "agent.py", "exec")
    return result


HELPER_MODULE = "fps_loss_repair_helpers.py"
MAX_SOURCE_FILE_BYTES = 256 * 1024


def _split_helpers_for_size_limit(source: str) -> tuple[str, bytes | None]:
    """Move injected repair helpers into a sibling module when agent.py exceeds 256 KiB."""
    if len(source.encode("utf-8")) <= MAX_SOURCE_FILE_BYTES:
        return source, None
    from coach.fps_loss_repair_combat import BODY_TRACKING
    from coach.fps_loss_repair_navigation import SUPPORT_REDIRECT

    body_block = BODY_TRACKING.lstrip()
    nav_block = SUPPORT_REDIRECT.lstrip()
    if source.count(body_block) != 1 or source.count(nav_block) != 1:
        raise ValueError("Expected injected combat and navigation helper blocks in repaired agent.py")
    helper_source = (
        "import math\n"
        "from time import process_time\n\n"
        "LOSS_REPAIR_NEVAIO = '3baf67d178b516b30fc11a6415d068d028451be5c1780eaca728546ec5f1b9af'\n\n"
        + body_block.replace(
            "def _visible_body_drift(me, enemy, identity, tick, bearing, part, distance):",
            "def visible_body_drift(MEM, wrap, me, enemy, identity, tick, bearing, part, distance):",
            1,
        )
        + nav_block.replace(
            "LOSS_REPAIR_NEVAIO = '3baf67d178b516b30fc11a6415d068d028451be5c1780eaca728546ec5f1b9af'\n\n\n",
            "",
            1,
        ).replace(
            "def _loss_repair_support_redirect(pos, previous_goal, center, radius, support):",
            "def support_redirect(dist2, dist3, pos, previous_goal, center, radius, support):",
            1,
        ).replace(
            "def _loss_repair_approach_ray(geometry, me, target, direction):",
            "def approach_ray(MEM, geometry, me, target, direction):",
            1,
        )
    )
    compile(helper_source, HELPER_MODULE, "exec")
    stub_combat = (
        "import fps_loss_repair_helpers as _lr\n"
        "def _visible_body_drift(me, enemy, identity, tick, bearing, part, distance):\n"
        "    return _lr.visible_body_drift(MEM, wrap, me, enemy, identity, tick, bearing, part, distance)\n\n"
    )
    stub_nav = (
        "LOSS_REPAIR_NEVAIO = _lr.LOSS_REPAIR_NEVAIO\n"
        "def _loss_repair_support_redirect(pos, previous_goal, center, radius, support):\n"
        "    return _lr.support_redirect(dist2, dist3, pos, previous_goal, center, radius, support)\n"
        "def _loss_repair_approach_ray(geometry, me, target, direction):\n"
        "    return _lr.approach_ray(MEM, geometry, me, target, direction)\n"
    )
    trimmed = source.replace(body_block, stub_combat, 1).replace(nav_block, stub_nav, 1)
    compile(trimmed, "agent.py", "exec")
    return trimmed, helper_source.encode("utf-8")


def build(reference_zip: bytes) -> tuple[bytes, dict]:
    """Return a deterministic executable candidate and its local provenance."""
    original = reference_zip
    if _sha(original) != BASELINE_BUNDLE_SHA256:
        raise ValueError("FPS loss repair requires the exact reviewed v87 archive")
    with zipfile.ZipFile(io.BytesIO(original)) as archive:
        if tuple(archive.namelist()) != MEMBERS:
            raise ValueError("Unexpected members in the reviewed v87 archive")
        before = {name: archive.read(name) for name in MEMBERS}
    after = dict(before)
    repaired_source, helper_bytes = _split_helpers_for_size_limit(
        apply(before["agent.py"].decode("utf-8"))
    )
    after["agent.py"] = repaired_source.encode("utf-8")
    if len(after["agent.py"]) > MAX_SOURCE_FILE_BYTES:
        raise ValueError(f"Repaired agent.py exceeds 256 KiB ({len(after['agent.py'])} bytes)")
    output_members = list(MEMBERS)
    if helper_bytes is not None:
        if len(helper_bytes) > MAX_SOURCE_FILE_BYTES:
            raise ValueError(f"{HELPER_MODULE} exceeds 256 KiB ({len(helper_bytes)} bytes)")
        after[HELPER_MODULE] = helper_bytes
        output_members.append(HELPER_MODULE)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in output_members:
            _write(archive, name, after[name])
    candidate = buffer.getvalue()
    changed = [name for name in output_members if before.get(name) != after[name]]
    expected_changed = ["agent.py"] if helper_bytes is None else ["agent.py", HELPER_MODULE]
    if changed != expected_changed:
        raise ValueError("The repair must change only the executable agent.py (and optional helper module)")
    manifest = {
        "schema": 1,
        "repair_id": REPAIR_ID,
        "status": "local_candidate",
        "official_deployment": False,
        "baseline": {"bundle_sha256": _sha(original),
                     "members": {name: _sha(data) for name, data in before.items()}},
        "candidate": {"bundle_sha256": _sha(candidate),
                      "members": {name: _sha(data) for name, data in after.items()}},
        "changed_members": changed,
        "repairs": [
            "explicit_live_weapon_selection",
            "preserve_valid_first_shot",
            "bounded_visible_body_tracking",
            "public_lane_preaim",
            "same_site_postplant_route_reattachment",
        ],
        "qualification": "Run the documented regression and integration gates; this manifest is provenance, not release approval.",
    }
    return candidate, manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True,
                        help="Original v87 ZIP supplied locally; exact reviewed hash required")
    parser.add_argument("--output", type=Path, required=True,
                        help="Directory for the offline candidate, executable source, and provenance")
    args = parser.parse_args(argv)
    try:
        candidate, manifest = build(args.reference.read_bytes())
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    args.output.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(candidate)) as archive:
        (args.output / "agent.py").write_bytes(archive.read("agent.py"))
        if HELPER_MODULE in archive.namelist():
            (args.output / HELPER_MODULE).write_bytes(archive.read(HELPER_MODULE))
    (args.output / "candidate.zip").write_bytes(candidate)
    (args.output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "status": manifest["status"],
                      "bundle_sha256": manifest["candidate"]["bundle_sha256"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
