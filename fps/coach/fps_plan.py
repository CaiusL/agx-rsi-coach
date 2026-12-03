"""Build FPS tactical drafts from the admitted AGX runtime package."""

from __future__ import annotations

import ast
import hashlib
import io
import json
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from coach.bundle import ROOT, _write
from coach.strategies import render


SCHEMA = 2
ADMITTED_SCHEMA = 1
MAP_SCHEMA = 3
TACTICAL_SCHEMA = 4
_ADMITTED_CHOICES = {
    "default_site": ("A", "B"),
    "expect_site": ("A", "B"),
    "buy_style": ("full_rifle", "armor_pistol"),
}
_INTERFACE_DEFAULTS = {
    "ct_rotate_quiet_seconds": 18,
    "ct_rotate_support_seconds": 5,
    "t_primary": "ak47",
    "t_fallback": "galilar",
    "ct_primary": "m4a1",
    "ct_fallback": "mp9",
}
_T_GUNS = ("ak47", "galilar", "mac10")
_CT_GUNS = ("m4a1", "mp9")
PLAN_CHOICES = {
    **_ADMITTED_CHOICES,
    "ct_rotate_quiet_seconds": tuple(range(8, 36)),
    "ct_rotate_support_seconds": tuple(range(3, 11)),
    "t_primary": _T_GUNS,
    "t_fallback": _T_GUNS,
    "ct_primary": _CT_GUNS,
    "ct_fallback": _CT_GUNS,
}
MAP_CHOICES = {field: PLAN_CHOICES[field] for field in (
    "default_site", "expect_site", "ct_rotate_quiet_seconds", "ct_rotate_support_seconds",
)}
DEPARTURE_CHOICES = {field: (0, 30, 60, 90) for field in (
    "t_departure_delay_ticks", "ct_departure_delay_ticks",
)}
TACTICAL_CHOICES = {**MAP_CHOICES, **DEPARTURE_CHOICES}
COORDINATED_FIELDS = (
    frozenset(("default_site", "t_departure_delay_ticks")),
    frozenset(("expect_site", "ct_departure_delay_ticks")),
)
_TIMING_FIELDS = {
    "CT_ROTATE_QUIET_TICKS": "ct_rotate_quiet_seconds",
    "CT_ROTATE_SUPPORT_TICKS": "ct_rotate_support_seconds",
}
_TEXT_LIMITS = {"name": 48, "thesis": 600}
_STRATEGY = "strategy.py"
_REFERENCE = ROOT / "state/fps-policy-trials/13-navigation-runtime"
_BUNDLE_SHA = "04028783309b88d91af8a51727301fb60b33323303fb3181be5454890b8653ae"
_MANIFEST_SHA = "672fd58a60a4a310ce5fa719fef54789df166bd7989b3a6076c0058477d0c2bd"
_RECEIPT_SHA = "0513e8fa7d972d81ae133ade2f18b80121bdf118fd3bcc60dad1109371128458"
_VERSION_ID = "6c10a35e-aee3-4fb3-8ca2-373560ae684a"
_SUBMISSION_ID = "faf00f7b-a7bc-4b6c-b390-97ca54fc5265"
_CONTRACT_ID = "rsi-fps-5.5"
_INTERFACE_SOURCE_SHA = "75964e0586c4de402d2d9cc8465d96d33dba0d3a99829114d484158773eddf6b"
CHECKED_DETOURS_SHA256 = "55a5a31fc6d0f07575e13e291166464e76d77c6513bd2f913c05255a5d38967c"
CT_RAMP_REJOIN_SHA256 = "64544c3d98ace29b78e1aa1e89d2445268886abbffe985efaf44b8416307c35c"
ML_FREE_SHA256 = "8fe5bd5575a904abc6983d067b9640e8aa4c5f59a2eac21d918897c15e8fb378"
_RUNTIME_LOCK = Path(__file__).with_name("fps_plan_runtime_lock.json")
_STUDY_REFERENCE: Reference | None = None


class study_scope:
    """Use one verified offline study reference instead of the operator pin.

    Only the study driver enters this scope; default behavior is unchanged and
    publication paths remain blocked by monitoring mode and local review.
    """

    def __init__(self, study: Reference):
        self.study = study

    def __enter__(self):
        global _STUDY_REFERENCE
        self.previous = _STUDY_REFERENCE
        _STUDY_REFERENCE = self.study

    def __exit__(self, *exc):
        global _STUDY_REFERENCE
        _STUDY_REFERENCE = self.previous


@dataclass(frozen=True)
class Reference:
    bundle: bytes
    members: dict[str, bytes]
    book: dict
    identity: dict
    qualification: dict = field(default_factory=dict)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def protected_runtime_pin(agent_id: str | None) -> dict | None:
    """Read the operator's active AGX runtime pin for this agent."""
    if not agent_id:
        return None
    pin = json.loads(_RUNTIME_LOCK.read_bytes())
    if not isinstance(pin, dict) or pin.get("schema") != 1 or not pin.get("agent_id"):
        raise ValueError("Invalid FPS protected runtime pin")
    if pin["agent_id"] != agent_id:
        return None
    members = pin.get("protected_sha256")
    if (not isinstance(members, dict) or "agent.py" not in members or _STRATEGY in members
            or not pin.get("agx_version_id") or not pin.get("bundle_sha256")):
        raise ValueError("Incomplete FPS protected runtime pin")
    return pin


def require_protected_runtime(agent_id: str | None, identity: dict, *,
                              expected: dict[str, str] | None = None,
                              version_label: str | None = None) -> None:
    """Keep every gameplay ZIP member byte-for-byte through tactical releases."""
    if expected is not None:
        if (not isinstance(expected, dict) or "agent.py" not in expected or _STRATEGY in expected
                or not all(isinstance(name, str) and isinstance(digest, str) and len(digest) == 64
                           for name, digest in expected.items())):
            raise ValueError("Invalid FPS protected runtime checksums")
        if identity.get("protected_sha256") != expected:
            label = version_label or "the verified played build"
            raise ValueError(f"The tactical plan runtime differs from active AGX version {label}. "
                             "Tactical drafts must use its exact gameplay files.")
        return
    pin = protected_runtime_pin(agent_id)
    if pin is not None and identity.get("protected_sha256") != pin["protected_sha256"]:
        raise ValueError(f"The tactical plan runtime differs from active AGX version {pin['agx_version_id']}. "
                         "Tactical drafts must use its exact gameplay files.")


def require_study_reference(reference: Reference, source_hash: str) -> None:
    """Allow local trials only on the verified, inactive release they cite."""
    provenance = reference.identity.get("reference") or {}
    if (provenance.get("study_reference") is not True
            or provenance.get("activation_state") != "reported_inactive"
            or reference.identity.get("bundle_sha256") != source_hash):
        raise ValueError("Local research requires the verified inactive study release that produced its evidence")


def _pinned_file(directory: Path, name: str, expected: str) -> bytes:
    data = (directory / name).read_bytes()
    if _sha(data) != expected:
        raise ValueError(f"FPS plan reference hash differs for {name}")
    return data


def _members(blob: bytes, expected: set[str] | None, sizes: dict[str, set[int]] | None = None) -> dict[str, bytes]:
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if (len(names) != len(set(names)) or not {"agent.py", _STRATEGY} <= set(names)
                    or (expected is not None and set(names) != expected)):
                raise ValueError("FPS plan ZIP must contain each uploaded member exactly once")
            for info in infos:
                member = PurePosixPath(info.filename)
                mode = (info.external_attr >> 16) & 0o170000
                if (mode not in (0, 0o100000) or info.flag_bits & 1 or info.is_dir()
                        or member.is_absolute() or ".." in member.parts or str(member) != info.filename
                        or "\\" in info.filename):
                    raise ValueError(f"FPS plan ZIP member must be an ordinary file: {info.filename}")
                if info.filename == _STRATEGY and info.file_size > 12_000:
                    raise ValueError("FPS strategy exceeds the size of an allowlisted plan")
                if sizes is not None and info.filename in sizes and info.file_size not in sizes[info.filename]:
                    raise ValueError(f"FPS plan changed protected ZIP member {info.filename}")
            return {name: archive.read(name) for name in names}
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, OverflowError) as exc:
        raise ValueError("Invalid FPS plan ZIP") from exc


def _literal_book(data: bytes) -> dict:
    try:
        statement, = ast.parse(data.decode("utf-8")).body
        if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
            raise ValueError
        target = statement.targets[0]
        if not isinstance(target, ast.Name) or target.id != "STRATEGY":
            raise ValueError
        book = ast.literal_eval(statement.value)
    except (SyntaxError, ValueError, TypeError, RecursionError) as exc:
        raise ValueError("FPS strategy must contain one literal STRATEGY dictionary") from exc
    if not isinstance(book, dict):
        raise ValueError("FPS strategy must contain one literal STRATEGY dictionary")
    return book


def plan_choices(schema: int = SCHEMA) -> dict[str, tuple]:
    if type(schema) is not int:
        raise ValueError(f"Unsupported FPS plan schema {schema!r}")
    if schema == ADMITTED_SCHEMA:
        return dict(_ADMITTED_CHOICES)
    if schema == SCHEMA:
        return dict(PLAN_CHOICES)
    if schema == MAP_SCHEMA:
        return dict(MAP_CHOICES)
    if schema == TACTICAL_SCHEMA:
        return dict(TACTICAL_CHOICES)
    raise ValueError(f"Unsupported FPS plan schema {schema!r}")


def _schema(book: dict) -> int:
    if not isinstance(book, dict):
        raise ValueError("FPS plan book must be a dictionary")
    if "map_profiles" in book:
        return book.get("tactical_schema", MAP_SCHEMA)
    return SCHEMA if book.keys() & _INTERFACE_DEFAULTS.keys() else ADMITTED_SCHEMA


def map_fields(book: dict, map_id: str) -> dict:
    """Read the fields consumed by the admitted per-map planning interface."""
    profile = book["map_profiles"][map_id]
    defaults = {**_INTERFACE_DEFAULTS, **dict.fromkeys(DEPARTURE_CHOICES, 0)}
    return {field: profile.get(field, book.get(field, defaults.get(field)))
            for field in plan_choices(_schema(book))}


def is_map_schema(schema):
    return schema in (MAP_SCHEMA, TACTICAL_SCHEMA)


def migrate_map_book(book):
    """Schema 3 keeps the same effective decisions with zero departure delays."""
    if _schema(book) != MAP_SCHEMA:
        raise ValueError("FPS tactical migration requires a Schema 3 map book")
    return {**book, "tactical_schema": TACTICAL_SCHEMA}


def _effective(book: dict, schema: int) -> dict:
    if is_map_schema(schema):
        return {"map_profiles": {map_id: map_fields(book, map_id) for map_id in book["map_profiles"]}}
    return {field: book[field] for field in plan_choices(schema)}


def _identity(blob: bytes, members: dict[str, bytes], book: dict, provenance: dict,
              schema: int, interface: dict | None = None) -> dict:
    identity = {
        "schema": schema,
        "bundle_sha256": _sha(blob),
        "source_sha256": _sha(members["agent.py"]),
        "strategy_sha256": _sha(members[_STRATEGY]),
        "plan_sha256": _sha(json.dumps(_effective(book, schema), sort_keys=True).encode("utf-8")),
        "protected_sha256": {name: _sha(data) for name, data in members.items() if name != _STRATEGY},
        "reference": provenance,
    }
    if interface is not None:
        identity["runtime_interface"] = interface
    return identity


def reference(*, directory: Path = _REFERENCE) -> Reference:
    """Read the anchored upload receipt, manifest, and archive afresh."""
    directory = Path(directory)
    receipt = json.loads(_pinned_file(directory, "agx-receipt.json", _RECEIPT_SHA))
    manifest = json.loads(_pinned_file(directory, "manifest.json", _MANIFEST_SHA))
    if (receipt.get("admission") != "passed" or receipt.get("agx_bundle_hash_confirmed") is not True
            or receipt.get("agx_version_id") != _VERSION_ID or receipt.get("submission_id") != _SUBMISSION_ID
            or receipt.get("agx_contract_id") != _CONTRACT_ID
            or receipt.get("bundle_sha256") != _BUNDLE_SHA or manifest.get("bundle_sha256") != _BUNDLE_SHA):
        raise ValueError("FPS plan reference does not match the verified AGX upload")

    blob = _pinned_file(directory, "submission.zip", _BUNDLE_SHA)
    checksums = {
        "agent.py": manifest["source_sha256"],
        _STRATEGY: manifest["strategy_sha256"],
        **manifest["asset_sha256"],
    }
    members = _members(blob, set(checksums))
    for name, expected in checksums.items():
        if _sha(members[name]) != expected:
            raise ValueError(f"FPS uploaded reference member differs from its manifest: {name}")
    book = _literal_book(members[_STRATEGY])
    provenance = {
        "bundle_sha256": _BUNDLE_SHA,
        "manifest_sha256": _MANIFEST_SHA,
        "admission_receipt_sha256": _RECEIPT_SHA,
        "agx_version_id": _VERSION_ID,
        "submission_id": _SUBMISSION_ID,
        "agx_contract_id": _CONTRACT_ID,
        "admission": receipt["admission"],
        "admission_updated_at": receipt["updated_at"],
        "bounded_runtime_reference": manifest["bounded_runtime_reference"],
    }
    identity = _identity(blob, members, book, provenance, ADMITTED_SCHEMA)
    return Reference(blob, members, book, identity, manifest['validation'])


def _interface_source(source: bytes) -> bytes:
    """Bind only the reviewed buy preferences and rotation timing inputs."""
    replacements = []
    for constant, field in _TIMING_FIELDS.items():
        default = _INTERFACE_DEFAULTS[field]
        replacements.append((f'\n{constant} = {default} * 60\n',
                             f'\n{constant} = STRATEGY.get("{field}", {default}) * 60\n'))
    for field in ("primary", "fallback"):
        attack = _INTERFACE_DEFAULTS[f't_{field}']
        defend = _INTERFACE_DEFAULTS[f'ct_{field}']
        replacements.append((f'\n    {field} = "{attack}" if side == "attack" else "{defend}"\n',
                             f'\n    {field} = STRATEGY.get("t_{field}", "{attack}") if side == "attack" '
                             f'else STRATEGY.get("ct_{field}", "{defend}")\n'))
    candidate = source
    for original, revised in replacements:
        if candidate.count(original.encode()) != 1:
            raise ValueError(f"FPS plan interface expected one uploaded assignment {original.strip()}")
        candidate = candidate.replace(original.encode(), revised.encode(), 1)

    def frozen_ast(data):
        tree = ast.parse(data)
        buy, = (node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "buy")
        for scope, names in ((tree, _TIMING_FIELDS), (buy, ("primary", "fallback"))):
            for name in names:
                assignment, = (node for node in scope.body if isinstance(node, ast.Assign)
                               and any(isinstance(target, ast.Name) and target.id == name for target in node.targets))
                assignment.value = ast.Constant(None)
        return ast.dump(tree)

    if frozen_ast(candidate) != frozen_ast(source):
        raise ValueError("FPS plan interface would change unrelated runtime statements")
    return candidate


def _archive(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            _write(archive, name, data)
    return buffer.getvalue()


def _versioned_reference(admitted: Reference) -> Reference:
    book = {**admitted.book, **_INTERFACE_DEFAULTS}
    source = _interface_source(admitted.members["agent.py"])
    if _sha(source) != _INTERFACE_SOURCE_SHA:
        raise ValueError("FPS plan runtime differs from the reviewed decision interface")
    interface = {"schema": SCHEMA, "source_sha256": _INTERFACE_SOURCE_SHA,
                 "admitted_source_sha256": admitted.identity["source_sha256"]}
    members = {**admitted.members, "agent.py": source, _STRATEGY: render(book).encode("utf-8")}
    archive = _archive(members)
    identity = _identity(archive, members, book, admitted.identity["reference"], SCHEMA, interface)
    return Reference(archive, members, book, identity, admitted.qualification)


def active_reference(agent_id: str | None) -> Reference:
    """Use the operator-approved planning baseline for the active agent."""
    if _STUDY_REFERENCE is not None:
        return _STUDY_REFERENCE
    pin = protected_runtime_pin(agent_id)
    return plan_reference(pin.get("plan_schema", SCHEMA) if pin else SCHEMA)


def research_reference(agent_id: str | None, *, monitored=False) -> Reference:
    """Use the approved tactical foundation for research across monitored accounts."""
    if monitored and _STUDY_REFERENCE is None and not protected_runtime_pin(agent_id):
        pin = json.loads(_RUNTIME_LOCK.read_bytes())
        return plan_reference(pin["plan_schema"])
    return active_reference(agent_id)


def _map_reference(pin=None) -> Reference:
    if pin is None:
        pin = json.loads(_RUNTIME_LOCK.read_bytes())
    schema = pin.get("plan_schema")
    if pin.get("schema") != 1 or not is_map_schema(schema):
        raise ValueError("The FPS map plan baseline is not pinned")
    archive = ROOT / pin["qualified_archive"]
    receipt = json.loads(_pinned_file(archive.parent, "agx-receipt.json", pin["receipt_sha256"]))
    if (receipt.get("state") != "activated" or receipt.get("admission") != "passed"
            or receipt.get("version_id") != pin["agx_version_id"]
            or any(receipt.get(key) != pin[key] for key in ("agent_id", "competition_id", "bundle_sha256"))
            or ("target_round_at" in pin and receipt.get("target_round_at") != pin["target_round_at"])):
        raise ValueError("FPS map plan baseline lacks an exact activated AGX receipt")
    blob = _pinned_file(archive.parent, archive.name, pin["bundle_sha256"])
    protected = pin["protected_sha256"]
    members = _members(blob, {*protected, _STRATEGY})
    if any(_sha(members[name]) != digest for name, digest in protected.items()):
        raise ValueError("FPS map plan baseline changed a protected ZIP member")
    book = _literal_book(members[_STRATEGY])
    _validated(book, book, schema)
    if "qualification_sha256" in pin:
        qualification_sha = pin["qualification_sha256"]
        qualification = _manual_qualification(archive.parent, receipt, qualification_sha)
    else:
        qualification_sha = pin["review_sha256"]
        review = json.loads(_pinned_file(archive.parent, "review.json", qualification_sha))
        if review["package"]["sha256"] != pin["bundle_sha256"]:
            raise ValueError("FPS map plan review describes a different ZIP")
        qualification = {
            "ct_hold_review": {site: {field: row[field] for field in (
                "slowest_opening_s", "sightline_margin_s", "support_rotation_s",
                "from_settled_no_kit_worst_seconds_at_other",
            )} for site, row in review["sites"].items()},
            "counts": review["counts"], "gate": review["gate"]["passed"], "runtime": review["runtime"],
        }
    provenance = {"bundle_sha256": pin["bundle_sha256"], "admission_receipt_sha256": pin["receipt_sha256"],
                  "qualification_sha256": qualification_sha, "agx_version_id": pin["agx_version_id"],
                  "submission_id": receipt["submission_id"], "agx_contract_id": receipt["contract_id"],
                  "admission": receipt["admission"], "admission_updated_at": receipt["updated_at"]}
    if "target_round_at" in pin:
        provenance["target_round_at"] = pin["target_round_at"]
    return Reference(blob, members, book, _identity(blob, members, book, provenance, schema), qualification)


_RETAKE_REQUIRED_CHECKS = frozenset({
    "reproducible_exact_package", "tight_defuses", "ct_survival", "plant_and_routes",
    "objective", "functional_rotations", "physical_navigation", "obstruction",
    "recorded_runtime", "runtime_gates", "schema4_and_ml", "regression_suites",
})


def _retake_release_qualification(report, bundle_sha256):
    from coach.fps_live_budget import LIMITS

    checks = report.get("checks") or {}
    replays = report.get("replay_runtime") or []
    tight = report.get("tight_defuses") or {}
    survival = report.get("ct_survival") or {}
    python_suite = report.get("python") or {}
    evidence = report.get("evidence_sha256") or {}
    try:
        suite_tests = int(python_suite.get("tests", 0))
    except (TypeError, ValueError):
        suite_tests = 0
    return (
        report.get("release_eligible") is True
        and report.get("bundle_sha256") == bundle_sha256
        and isinstance(checks, dict) and _RETAKE_REQUIRED_CHECKS <= checks.keys()
        and all(value is True for value in checks.values())
        and isinstance(tight, dict)
        and type(tight.get("original")) is int and type(tight.get("candidate")) is int
        and tight["original"] > 0 and tight["candidate"] >= tight["original"]
        and isinstance(survival, dict)
        and type(survival.get("original")) is int and type(survival.get("candidate")) is int
        and survival["original"] > 0 and survival["candidate"] >= survival["original"]
        and type(report.get("t_plant_routes")) is int and report["t_plant_routes"] > 0
        and type(report.get("default_action_pairs_real_clock")) is int
        and report["default_action_pairs_real_clock"] > 0
        and isinstance(python_suite, dict) and str(python_suite.get("errors")) == "0"
        and str(python_suite.get("failures")) == "0" and suite_tests > 0
        and isinstance(evidence, dict) and bool(evidence)
        and isinstance(replays, list) and bool(replays)
        and all(
            isinstance(row, dict) and row.get("ok") is True
            and row.get("callback_cpu_overruns") == 0
            and row.get("violations") == []
            and isinstance(row.get("seat_cpu_ms"), (int, float))
            and 0 < row["seat_cpu_ms"] <= LIMITS["seat_total_cpu_ms"]
            and isinstance((row.get("callback_cpu") or {}).get("maximum_ms"), (int, float))
            and 0 < row["callback_cpu"]["maximum_ms"] <= LIMITS["subsequent_callback_cpu_ms"]
            for row in replays
        )
    )


def _manual_qualification(directory, receipt, digest):
    report = json.loads(_pinned_file(directory, "qualification.json", digest))
    activation = receipt.get("activation_response") or {}
    if (receipt.get("contract_id") != _CONTRACT_ID or receipt.get("qualification_sha256") != digest
            or any(not receipt.get(key) or activation.get(key) != receipt[key]
                   for key in ("agent_id", "version_id", "submission_id"))):
        raise ValueError("FPS plan baseline needs the exact tested ZIP and its confirmed AGX activation")
    if (report.get("status") == "passed_local_qualification"
            and (report.get("packages") or {}).get("candidate") == receipt["bundle_sha256"]):
        return {key: report[key] for key in ("status", "protocol", "route_counts", "gates", "cpu") if key in report}
    if _retake_release_qualification(report, receipt["bundle_sha256"]):
        return {key: report[key] for key in ("release_eligible", "checks", "tight_defuses", "ct_survival",
                                             "t_plant_routes", "replay_runtime", "python") if key in report}
    if (receipt["bundle_sha256"] == CHECKED_DETOURS_SHA256 == report.get("bundle_sha256")
            and report.get("ok") is True and report.get("gates") == {"full": 64, "contract": 7}
            and report.get("preplant_cases") == 20 and report.get("retake_cases") == 10):
        return {key: report[key] for key in ("gates", "routes", "runtime")}

    from coach import fps_peek_preaim_baseline
    from coach.fps_live_budget import LIMITS

    reviewed = fps_peek_preaim_baseline.fixture()
    maps = report.get("by_map") or {}
    expected_maps = {key.split("-")[0]: row["map_sha256"] for key, row in reviewed["maps"].items()}
    if (receipt["bundle_sha256"] == CT_RAMP_REJOIN_SHA256 == report.get("bundle_sha256")
            and report.get("ok") is True and report.get("parent_sha256") == CHECKED_DETOURS_SHA256
            and report.get("gates") == {"full": 64, "contract": 7}
            and report.get("routes") == {name: {"count": 36, "map_sha256": digest}
                                         for name, digest in expected_maps.items()}
            and report.get("spawn_opening_cases") == 10 and report.get("preplant_cases") == 20
            and report.get("retake_cases") == 10 and report.get("ramp_maps_passed") == 5
            and report.get("mirage_heldout_completions") == 8 and report.get("runtime_callbacks", 0) > 0
            and 0 < report.get("max_post_first_cpu_ms", 0) <= LIMITS["subsequent_callback_cpu_ms"]
            and 0 < report.get("max_measured_seat_cpu_ms", 0) <= LIMITS["seat_total_cpu_ms"]):
        return {key: report[key] for key in ("gates", "routes", "ramp_maps_passed", "runtime_callbacks",
                                             "max_post_first_cpu_ms", "max_measured_seat_cpu_ms")}
    recorded = report.get("recorded_contact") or {}
    reaction = (recorded.get("candidate") or {}).get("seconds_from_visible")
    if (report.get("ok") is True and report.get("bundle_sha256") == receipt["bundle_sha256"]
            == reviewed["reference_bundle_sha256"] and maps.keys() == expected_maps.keys()
            and all(maps[key].get("map_sha256") == value and maps[key].get("route_cases") == 36
                    and maps[key].get("combat_pairs") == 96 for key, value in expected_maps.items())
            and report.get("gate_checks") == {"full": 64, "contract": 7}
            and report.get("obstruction_cases") == 3 and type(reaction) in (int, float)
            and 0 <= reaction <= reviewed["recorded_contact"]["max_latency_s"]
            and 0 < report.get("peak_local_callback_ms", 0) < LIMITS["subsequent_callback_cpu_ms"]
            and 0 < report.get("recorded_seat_cpu_ms", 0) < LIMITS["seat_total_cpu_ms"]):
        return {"status": "passed_local_qualification", "route_cases": report["route_cases"],
                "combat_pairs": report["combat_pairs"], "gate_checks": report["gate_checks"],
                "peak_local_callback_ms": report["peak_local_callback_ms"],
                "recorded_seat_cpu_ms": report["recorded_seat_cpu_ms"],
                "moving_target_fire_request_s": reaction}
    raise ValueError("FPS plan baseline needs the exact tested ZIP and its confirmed AGX activation")


def pin_manual_release(directory: Path) -> dict:
    """Adopt an activated manual build as the local map-plan reference."""
    from coach import upload_control
    from coach.public_match_data import save

    if upload_control.monitoring_only():
        raise ValueError('Monitoring-only mode preserves the current FPS runtime pin.')
    directory = directory.resolve()
    archive = directory / "candidate.zip"
    if not archive.is_file():
        archive = directory / "qualified.zip"
    receipt_bytes = (directory / "agx-receipt.json").read_bytes()
    receipt = json.loads(receipt_bytes)
    previous = json.loads(_RUNTIME_LOCK.read_bytes())
    if any(receipt.get(key) != previous[key] for key in ("agent_id", "competition_id")):
        raise ValueError("Manual release belongs to a different AGX agent or competition")
    blob = archive.read_bytes()
    protected = _members(blob, None)
    schema = _schema(_literal_book(protected[_STRATEGY]))
    from coach import fps_foundation

    report = json.loads((directory / "qualification.json").read_bytes())
    if report.get("protocol") == fps_foundation.QUALIFICATION:
        if report != fps_foundation.qualification(directory):
            raise ValueError("Foundation qualification evidence differs from the reviewed report")
    elif schema == TACTICAL_SCHEMA and not _retake_release_qualification(report, receipt.get("bundle_sha256")):
        raise ValueError("Schema 4 requires deterministic foundation and departure qualification")
    pin = {
        "schema": 1, "plan_schema": schema,
        **{key: receipt[key] for key in ("agent_id", "competition_id", "bundle_sha256")},
        "agx_version_id": receipt["version_id"], "qualified_archive": str(archive.relative_to(ROOT)),
        "receipt_sha256": _sha(receipt_bytes), "qualification_sha256": receipt["qualification_sha256"],
        "protected_sha256": {name: _sha(data) for name, data in protected.items() if name != _STRATEGY},
    }
    if receipt.get("target_round_at"):
        pin["target_round_at"] = receipt["target_round_at"]
    _map_reference(pin)
    if receipt["bundle_sha256"] == CT_RAMP_REJOIN_SHA256:
        evidence = report.get("evidence_sha256") or {}
        if not evidence:
            raise ValueError("CT ramp rejoin qualification evidence is missing")
        for name, digest in evidence.items():
            path = (directory / name).resolve()
            if not path.is_relative_to(directory):
                raise ValueError("Invalid CT ramp rejoin evidence path")
            _pinned_file(directory, name, digest)
    save(_RUNTIME_LOCK, pin)
    return pin


def plan_reference(schema: int = SCHEMA, *, directory: Path = _REFERENCE,
                   study: Reference | None = None) -> Reference:
    """Return the admitted archive or the guarded, default-equivalent plan interface.

    An explicit ``reference`` is only used by the offline study adapter and never
    replaces the operator pin or weakens package verification.
    """
    plan_choices(schema)
    if study is None:
        study = _STUDY_REFERENCE
    if study is not None:
        if study.identity["schema"] != schema:
            raise ValueError(f"FPS study reference schema {study.identity['schema']} != {schema}")
        return study
    if is_map_schema(schema):
        mapped = _map_reference()
        if mapped.identity["schema"] != schema:
            raise ValueError(f"FPS plan schema {schema} lacks an operator-pinned runtime")
        return mapped
    admitted = reference(directory=directory)
    return admitted if schema == ADMITTED_SCHEMA else _versioned_reference(admitted)


def _plan_anchor(schema: int, study: Reference | None) -> Reference:
    return plan_reference(schema) if study is None else plan_reference(schema, study=study)


def release_reference(directory: Path, *, expected_bundle: str, expected_version: str,
                      expected_submission: str) -> Reference:
    """Verify an admitted-but-inactive release bundle as an offline study reference.

    This never writes the runtime pin, never claims activation and never enables
    publication; it only proves the exact bytes for local evaluation.
    """
    directory = Path(directory)
    receipt_bytes = _pinned_file(directory, "agx-receipt.json", _sha((directory / "agx-receipt.json").read_bytes()))
    receipt = json.loads(receipt_bytes)
    hosted = receipt.get("hosted_bundle") or {}
    if (receipt.get("bundle_sha256") != expected_bundle
            or hosted.get("bundle_sha256") != expected_bundle
            or hosted.get("version_id") != expected_version
            or receipt.get("submission_id") != expected_submission
            or receipt.get("admission") != "passed"
            or receipt.get("activation_requested") is not False
            or receipt.get("production_pin_changed") is not False):
        raise ValueError("FPS study reference lacks the expected admitted release identity")
    blob = _pinned_file(directory / "package", "candidate.zip", expected_bundle)
    manifest = json.loads(_pinned_file(directory / "package", "manifest.json",
                                       _sha((directory / "package/manifest.json").read_bytes())))
    if manifest.get("bundle_sha256") != expected_bundle or not isinstance(manifest.get("members"), dict):
        raise ValueError("FPS study release manifest describes different bytes")
    members = _members(blob, set(manifest["members"]))
    for name, digest in manifest["members"].items():
        if _sha(members[name]) != digest:
            raise ValueError(f"FPS study release member differs from its manifest: {name}")
    book = _literal_book(members[_STRATEGY])
    schema = _schema(book)
    _validated(book, book, schema)
    provenance = {"bundle_sha256": expected_bundle,
                  "manifest_sha256": _sha((directory / "package/manifest.json").read_bytes()),
                  "admission_receipt_sha256": _sha(receipt_bytes),
                  "agx_version_id": expected_version, "submission_id": expected_submission,
                  "release_directory": str(directory.resolve()),
                  "agx_contract_id": receipt.get("contract_id"), "admission": receipt["admission"],
                  "activation_state": "reported_inactive", "study_reference": True}
    return Reference(blob, members, book, _identity(blob, members, book, provenance, schema))


def played_research_reference(blob: bytes, *, version_id: str, bundle_sha256: str, match_id: str,
                              research_only: bool = True, contract_id: str | None = None,
                              protected_sha256: dict[str, str] | None = None) -> Reference:
    """Validate the exact local copy of a verified played package for planning."""
    from coach.fps_hybrid_validation import validate_archive

    if _sha(blob) != bundle_sha256:
        raise ValueError("FPS research ZIP differs from the verified replay")
    package = validate_archive(blob)
    if not package["ok"]:
        raise ValueError("FPS research ZIP failed package checks: " + "; ".join(package["errors"]))
    members = _members(blob, None)
    if protected_sha256 is not None:
        if (not isinstance(protected_sha256, dict) or "agent.py" not in protected_sha256
                or _STRATEGY in protected_sha256):
            raise ValueError("FPS archive metadata lacks valid protected member checksums")
        actual_protected = {name: _sha(data) for name, data in members.items() if name != _STRATEGY}
        if actual_protected != protected_sha256:
            raise ValueError("FPS ZIP protected members differ from the admitted AGX build")
    book = _literal_book(members[_STRATEGY])
    schema = _schema(book)
    if not is_map_schema(schema):
        raise ValueError("FPS played research requires a supported map plan schema")
    _validated(book, book, schema)
    provenance = {
        "bundle_sha256": bundle_sha256,
        "agx_version_id": version_id,
        "played_match_id": match_id,
        "agx_contract_id": contract_id or _CONTRACT_ID,
        "monitored_played": True,
    }
    if research_only:
        provenance["research_only"] = True
    return Reference(blob, members, book, _identity(blob, members, book, provenance, schema))


def _validated(book: dict, uploaded: dict, schema: int) -> dict:
    choices = plan_choices(schema)
    if not isinstance(book, dict) or book.keys() != uploaded.keys():
        raise ValueError("FPS plan book must use only the strategy fields of its runtime schema")
    if _schema(book) != schema:
        raise ValueError("FPS book schema differs from the runtime schema")
    if schema == TACTICAL_SCHEMA and book.keys() & DEPARTURE_CHOICES.keys():
        raise ValueError("FPS departure timing belongs to a qualified map profile")
    for field, value in book.items():
        if is_map_schema(schema) and field == "map_profiles":
            original = uploaded[field]
            if not isinstance(value, dict) or not value or value.keys() != original.keys():
                raise ValueError("FPS plan must retain the approved public map IDs")
            for map_id, profile in value.items():
                if not isinstance(profile, dict) or set(profile) - choices.keys() or not {
                        "default_site", "expect_site"} <= profile.keys():
                    raise ValueError(f"Invalid FPS tactical profile for {map_id}")
                for lever, setting in profile.items():
                    if type(setting) is not type(choices[lever][0]) or setting not in choices[lever]:
                        raise ValueError(f"Invalid effective FPS plan value for {map_id} {lever}: {setting!r}")
        elif not is_map_schema(schema) and field in choices:
            if type(value) is not type(choices[field][0]) or value not in choices[field]:
                raise ValueError(f"Invalid effective FPS plan value for {field}: {value!r}")
        elif field in _TEXT_LIMITS:
            if type(value) is not str or not value.strip() or len(value) > _TEXT_LIMITS[field]:
                raise ValueError(f"Invalid FPS plan description field: {field}")
        elif type(value) is not type(uploaded[field]) or value != uploaded[field]:
            raise ValueError(f"FPS plan changed dormant strategy field {field}")
    return {field: book[field] for field in uploaded}


def validate_book(book: dict, *, study: Reference | None = None) -> dict:
    """Validate the complete book and return the effective plan fields."""
    schema = _schema(book)
    anchor = _plan_anchor(schema, study)
    return _effective(_validated(book, anchor.book, schema), schema)


def upgrade_book(book: dict) -> dict:
    """Carry forward the selected plan, adding defaults for newly exposed inputs."""
    schema = _schema(book)
    validated = _validated(book, plan_reference(schema).book, schema)
    return {**validated, **_INTERFACE_DEFAULTS} if schema == ADMITTED_SCHEMA else validated


def _one_lever(base: dict, candidate: dict, schema: int) -> str:
    if is_map_schema(schema):
        return changed_map_field(base, candidate)[1]
    changes = [field for field in plan_choices(schema) if base[field] != candidate[field]]
    if len(changes) != 1:
        raise ValueError("An FPS proposal must change exactly one effective plan field")
    return changes[0]


def changed_map_field(base: dict, candidate: dict) -> tuple[str, str]:
    """Identify the one live map setting changed by a map-schema trial."""
    map_id, fields = changed_map_fields(base, candidate)
    if len(fields) != 1:
        raise ValueError("An FPS proposal must change exactly one effective field on one map")
    return map_id, fields[0]


def changed_map_fields(base: dict, candidate: dict) -> tuple[str, tuple[str, ...]]:
    """Validate the scope of one map experiment and return its effective delta."""
    schema = _schema(base)
    choices = plan_choices(schema)
    changes = {}
    for name in base["map_profiles"]:
        before, after = map_fields(base, name), map_fields(candidate, name)
        fields = tuple(field for field in choices if before[field] != after[field])
        if fields:
            changes[name] = fields
    if len(changes) != 1:
        raise ValueError("An FPS proposal must change effective fields on exactly one map")
    (map_id, fields), = changes.items()
    if len(fields) != 1 and (schema != TACTICAL_SCHEMA or frozenset(fields) not in COORDINATED_FIELDS):
        raise ValueError("An FPS proposal needs one field or an allowlisted site and departure pair")
    for name, before in base["map_profiles"].items():
        after = candidate["map_profiles"][name]
        allowed = fields if name == map_id else ()
        if {key: value for key, value in before.items() if key not in allowed} != {
                key: value for key, value in after.items() if key not in allowed}:
            raise ValueError("An FPS proposal changed an unrelated map setting")
    return map_id, fields


def changed_lever(base_book: dict, candidate_book: dict, *, study: Reference | None = None) -> str:
    schema = _schema(base_book)
    uploaded = _plan_anchor(schema, study).book
    return _one_lever(_validated(base_book, uploaded, schema), _validated(candidate_book, uploaded, schema), schema)


def apply_proposal(base_book: dict, proposal: dict, *, study: Reference | None = None) -> dict:
    """Apply one structured change and preserve dormant book fields verbatim."""
    schema = _schema(base_book)
    uploaded = _plan_anchor(schema, study).book
    base = _validated(base_book, uploaded, schema)
    if is_map_schema(schema):
        choices = plan_choices(schema)
        if not isinstance(proposal, dict) or proposal.keys() - (
                choices.keys() | _TEXT_LIMITS.keys() | {"map_id"}):
            raise ValueError("FPS map proposals accept a map ID, tactical settings, name, and thesis")
        map_id = proposal.get("map_id")
        if not isinstance(map_id, str) or map_id not in base["map_profiles"]:
            raise ValueError("FPS plan requires an approved public map_id")
        profiles = base["map_profiles"]
        settings = {lever: value for lever, value in proposal.items() if lever in choices}
        candidate = {**base, **{k: v for k, v in proposal.items() if k in _TEXT_LIMITS},
                     "map_profiles": {**profiles, map_id: {**profiles[map_id], **settings}}}
        candidate = _validated(candidate, uploaded, schema)
        _, changed = changed_map_fields(base, candidate)
        if set(changed) != settings.keys():
            raise ValueError("Each supplied FPS setting must change an effective field")
        return candidate
    if not isinstance(proposal, dict) or proposal.keys() - (plan_choices(schema).keys() | _TEXT_LIMITS.keys()):
        raise ValueError("FPS proposals accept only effective plan fields, name, and thesis")
    candidate = _validated({**base, **proposal}, uploaded, schema)
    _one_lever(base, candidate, schema)
    return candidate


def _checked(blob: bytes, anchors: tuple[Reference, ...], book: dict | None = None,
             digest: str | None = None) -> tuple[dict, dict]:
    bundle_sha = _sha(blob)
    if digest is not None and bundle_sha != digest:
        raise ValueError("FPS plan ZIP differs from the evaluated bundle SHA-256")
    protected = anchors[0].identity["protected_sha256"]
    sizes = {name: {len(anchor.members[name]) for anchor in anchors} for name in protected}
    members = _members(blob, set(anchors[0].members), sizes)
    source_sha = _sha(members["agent.py"])
    anchor = next((candidate for candidate in anchors if source_sha == candidate.identity["source_sha256"]), None)
    if anchor is None:
        raise ValueError("FPS plan changed protected ZIP member agent.py")
    schema = anchor.identity["schema"]
    protected = anchor.identity["protected_sha256"]
    for name, expected in protected.items():
        if _sha(members[name]) != expected:
            raise ValueError(f"FPS plan changed protected ZIP member {name}")
    candidate = _validated(_literal_book(members[_STRATEGY]), anchor.book, schema)
    if bundle_sha != anchor.identity["bundle_sha256"] and members[_STRATEGY] != render(candidate).encode("utf-8"):
        raise ValueError("FPS strategy does not match the rendered allowlisted plan")
    if book is not None and candidate != _validated(book, anchor.book, schema):
        raise ValueError("FPS plan ZIP does not contain the selected book")
    return candidate, _identity(blob, members, candidate, anchor.identity["reference"], schema,
                                anchor.identity.get("runtime_interface"))


def _anchors(blob, book=None, study=None):
    if book is not None:
        return (_plan_anchor(_schema(book), study),)
    # The literal book selects its schema. Historical verification can run
    # with its own pinned inputs even when the current package is unavailable.
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            info = archive.getinfo(_STRATEGY)
            if info.file_size > 12_000:
                raise ValueError("FPS strategy exceeds the size of an allowlisted plan")
            schema = _schema(_literal_book(archive.read(info)))
    except (zipfile.BadZipFile, zlib.error, EOFError, KeyError, RuntimeError) as exc:
        raise ValueError("Invalid FPS plan ZIP or missing strategy") from exc
    return (_plan_anchor(schema, study),)


def verify(blob: bytes, *, book: dict | None = None, digest: str | None = None,
           study: Reference | None = None) -> dict:
    """Verify protected contents and optionally pin the selected book and ZIP bytes."""
    return _checked(blob, _anchors(blob, book, study), book, digest)[1]


def read_book(blob: bytes, *, study: Reference | None = None) -> dict:
    """Read the structured book from a verified plan package."""
    return _checked(blob, _anchors(blob, None, study))[0]


def build(book: dict, *, source: str | bytes | None = None, study: Reference | None = None) -> bytes:
    """Render a plan and transplant it into the verified uploaded package."""
    schema = _schema(book)
    anchor = _plan_anchor(schema, study)
    candidate = _validated(book, anchor.book, schema)
    if isinstance(source, str):
        source = source.encode("utf-8")
    if source is not None and source != anchor.members["agent.py"]:
        raise ValueError("FPS plan changed protected ZIP member agent.py")
    if candidate == anchor.book:
        return anchor.bundle
    blob = _archive({**anchor.members, _STRATEGY: render(candidate).encode("utf-8")})
    _checked(blob, (anchor,), book=candidate)
    return blob
