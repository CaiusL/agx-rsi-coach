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


FINALIZER = '''
def _finalize_live_action(observation, action):
    """Make the firearm default explicit after every early return and wrapper.

    The engine defaults an omitted weapon_slot to the pistol slot. Quiet route
    waits must not draw it and incur another draw delay when contact resumes.
    Explicit combat, objective, and utility selections retain priority.
    """
    me = observation.get('me') or {}
    if (observation.get('phase') != 'live' or not me.get('alive', True)
            or 'weapon_slot' in action):
        return action
    MEM['loss_repair_weapon_defaults'] = MEM.get('loss_repair_weapon_defaults', 0) + 1
    return {**action, 'weapon_slot': 0 if _has_primary(me) else 1}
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
    after["agent.py"] = apply(before["agent.py"].decode("utf-8")).encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in MEMBERS:
            _write(archive, name, after[name])
    candidate = buffer.getvalue()
    changed = [name for name in MEMBERS if before[name] != after[name]]
    if changed != ["agent.py"]:
        raise ValueError("The repair must change only the executable agent.py")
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
    (args.output / "candidate.zip").write_bytes(candidate)
    (args.output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "status": manifest["status"],
                      "bundle_sha256": manifest["candidate"]["bundle_sha256"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
