"""Run a model-written candidate through the local gate before it can be uploaded."""

from __future__ import annotations

import json
import ast
import hashlib
from io import BytesIO
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

from coach.strategies import render
from coach import source_file, validation_policy

GATE = source_file('gate_fps.py')
MAX_SOURCE = 4194304
TIMEOUT = 90


def check(game: str, code: str, strategy: dict, timeout: int = TIMEOUT, *, contract_only: bool = False,
          preserve_peek: bool = False, archive: bytes | None = None,
          plan_only: bool = False, study=None) -> tuple[bool, str]:
    """Return (passed, report). The report is written for the model, not for a human."""
    if game=='racing':
        from coach.racing_driver import is_snapshot,unpack,methods
        if not is_snapshot(code):return True,'PASS racing_baseline: existing dispatcher and validated baseline assets; recorded-input replay required.'
        try:
            wrapper,driver=unpack(code);compile(wrapper,'agent.py','exec');compile(driver,'formula_driver.py','exec')
            if not all(name in methods(driver) for name in ('__init__','act')):raise ValueError('Driver must expose __init__ and act')
            from coach.bundle import build
            import io,zipfile
            with tempfile.TemporaryDirectory(prefix='racing-gate-') as folder:
                root=Path(folder)
                with zipfile.ZipFile(io.BytesIO(build(game,strategy,code))) as archive:archive.extractall(root)
                done=subprocess.run([sys.executable,'-I',str(source_file('gate_racing.py')),str(root)],
                    capture_output=True,text=True,timeout=timeout,cwd=root)
            payload=_payload(done.stdout)
            if payload is None:return False,'FAIL racing_driver: '+(done.stderr or done.stdout)[-1000:]
            return validation_policy.functional(payload,game)
        except (ValueError,SyntaxError,StopIteration,TypeError,OSError,subprocess.TimeoutExpired) as exc:
            return False,'FAIL racing_driver: '+str(exc)
    if game != "fps":
        return True, "no local gate for this game"
    if not isinstance(code, str) or not code.strip():
        return False, "LOCAL GATE: the candidate contained no agent.py source."
    size = len(code.encode())
    if size > MAX_SOURCE:
        return False, f"LOCAL GATE: agent.py is {size} bytes, the limit is {MAX_SOURCE}."
    if plan_only:
        from coach import fps_plan

        try:
            if archive is None:
                raise ValueError('Plan validation requires the exact candidate ZIP.')
            identity = fps_plan.verify(archive, book=strategy, study=study)
            if identity['source_sha256'] != hashlib.sha256(code.encode()).hexdigest():
                raise ValueError('Candidate source differs from the verified ZIP.')
        except (OSError, ValueError, TypeError) as exc:
            return False, f'FAIL package_integrity: {exc}'
    if strategy.get('map_profiles'):
        try:uses_profiles=any(isinstance(n,ast.Constant) and n.value=='map_profiles' for n in ast.walk(ast.parse(code)))
        except SyntaxError:uses_profiles=False
        if not uses_profiles and not validation_policy.experimental(game):return False,'FAIL map_profile_consumption: Book contains map_profiles but agent.py never reads that field. Implement and validate public map-ID detection/cache and unknown-map fallback; unused settings are not improvement.'
    with tempfile.TemporaryDirectory(prefix="gate-") as folder:
        root = Path(folder) / 'candidate'
        root.mkdir()
        flags = ['--contract-only'] if contract_only or (not plan_only and validation_policy.experimental(game)) else []
        if archive is None:
            from coach.bundle import write_fps_candidate
            write_fps_candidate(root,code,strategy)
        else:
            if not plan_only:
                with ZipFile(BytesIO(archive)) as snapshot:
                    snapshot.extractall(root)
            package = Path(folder) / 'submission.zip'
            package.write_bytes(archive)
            flags.extend(('--package', str(package)))
        if preserve_peek:
            flags.append('--preserve-peek')
        if plan_only:
            flags.append('--plan-only')
        if study is not None:
            provenance = study.identity['reference']
            if provenance.get('release_directory'):
                flags.extend(('--study-release', provenance['release_directory'],
                              '--study-bundle', provenance['bundle_sha256'],
                              '--study-version', provenance['agx_version_id'],
                              '--study-submission', provenance['submission_id']))
            else:
                study_path = Path(folder) / 'study_reference.zip'
                study_path.write_bytes(study.bundle)
                flags.extend(('--study-archive', str(study_path),
                              '--study-bundle', provenance['bundle_sha256'],
                              '--study-version', provenance['agx_version_id'],
                              '--study-match', provenance['played_match_id']))
                if provenance.get('agx_contract_id'):
                    flags.extend(('--study-contract', provenance['agx_contract_id']))
                if provenance.get('research_only'):
                    flags.append('--study-research-only')
        try:
            done = subprocess.run(
                [sys.executable, "-I", str(GATE), str(root), *flags],
                capture_output=True, text=True, timeout=timeout, cwd=root,
            )
        except subprocess.TimeoutExpired:
            return False, (
                f"LOCAL GATE: the candidate ran past {timeout}s and was killed. "
                "A decision must return in well under 50 ms. Remove any loop that can run forever."
            )
    payload = _payload(done.stdout)
    if payload is None:
        detail = (done.stderr or done.stdout or "no output").strip()[-1500:]
        return False, f"LOCAL GATE: the candidate crashed the fixture.\n{detail}"
    if plan_only:
        # The gate normalizes the plan for preservation fixtures. These are
        # gameplay checks even when tactical experiments are permissive.
        checks = payload.get('checks')
        report = str(payload.get('report') or '')
        if not isinstance(checks, list) or not checks or any(
                not isinstance(row, dict) or type(row.get('ok')) is not bool for row in checks):
            return False, 'FAIL fps_plan_preservation: The gameplay gate returned invalid checks.'
        passed = done.returncode == 0 and payload.get('ok') is True and all(row['ok'] for row in checks)
        if not passed and not any(line.startswith('FAIL ') for line in report.splitlines()):
            report += '\nFAIL fps_plan_preservation: The gameplay gate did not pass.'
        return passed, report
    ok,report=validation_policy.functional(payload,game)
    if strategy.get('map_profiles') and not uses_profiles:report+='\nWARN map_profile_consumption: strategy has profiles but the source does not read them; no profile effect established.'
    return ok,report


def _payload(text: str) -> dict | None:
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and "checks" in parsed:
                return parsed
    return None
