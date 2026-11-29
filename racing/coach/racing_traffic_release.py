"""Shared release boundary for traffic-affecting Racing archives."""
import ast
import hashlib
import io
from pathlib import Path
from zipfile import ZipFile

from coach.config import ROOT


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def traffic_change(parent, candidate):
    """Treat executable changes as potentially traffic-affecting, including helpers.

    A bundled helper can affect passing indirectly, so a filename or proposal
    keyword cannot prove it irrelevant. Only setup-only design changes and AST-equivalent source retain the existing workflow.
    Unknown runtime assets are treated as executable dependencies.
    """
    with ZipFile(io.BytesIO(parent)) as old, ZipFile(io.BytesIO(candidate)) as new:
        def sources(z):
            out = {}
            for name in z.namelist():
                if name == 'design.json' or name.endswith('/'):
                    continue
                raw = z.read(name)
                if name.endswith('.py'):
                    try:
                        out[name] = ast.dump(ast.parse(raw), include_attributes=False)
                    except (SyntaxError, UnicodeDecodeError):
                        out[name] = raw
                else:
                    out[name] = raw
            return out
        return sources(old) != sources(new)


def archive_for_sha(sha, preferred=None):
    if not isinstance(sha, str) or len(sha) != 64:
        raise ValueError('The current parent archive identity is missing.')
    paths = ([Path(preferred)] if preferred else [])
    paths += [ROOT/'state/releases/by-sha256'/f'{sha}.zip']
    for path in paths:
        if path.is_file() and digest(path.read_bytes()) == sha:
            return path
    import json
    root = ROOT/'state/releases'
    for manifest in root.rglob('manifest.json'):
        try:
            metadata = json.loads(manifest.read_text())
            if metadata.get('bundle_sha256') != sha:
                continue
            for name, file_sha in (metadata.get('files') or {}).items():
                if name.endswith('.zip') and file_sha == sha:
                    path = manifest.parent/name
                    if path.is_file() and digest(path.read_bytes()) == sha:
                        return path
        except (OSError, ValueError, TypeError):
            continue
    raise ValueError('The exact current parent archive is unavailable.')


def issue(parent, candidate, parent_sha, candidate_sha, field, assignment):
    """Validate identity and the shared field receipt at the release boundary."""
    from coach import racing_field_gate
    if digest(parent) != parent_sha or digest(candidate) != candidate_sha:
        return 'The exact candidate or current parent archive changed; revalidate.'
    if not traffic_change(parent, candidate):
        return None
    if not assignment:
        return 'Traffic evidence is inconclusive: a paired recorded encounter and independent holdout are required.'
    try:
        if not racing_field_gate.release_valid(field or {}, assignment, candidate_sha, parent_sha):
            return 'Traffic evidence is inconclusive: verify a persistent gain above replay error and a clean independent traffic holdout.'
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return 'Traffic evidence is inconclusive: the exact replay, calibration or official recording changed.'
    return None


def state_issue(state, draft, *, candidate_blob=None):
    """Check against the currently published archive, not a possibly stale fork."""
    from coach import racing_experiment
    if racing_experiment.applies(draft):
        return racing_experiment.publication_issue(state, draft, candidate_blob)
    from coach.bundle import build
    attempt = state.get('release_attempt') or {}
    pending = attempt.get('stage') in ('uploading_bundle', 'admission', 'publishing') and attempt.get('outcome') != 'complete'
    parent_sha = attempt.get('traffic_parent_sha256') if pending else attempt.get('bundle_sha256')
    if pending and not parent_sha:
        return 'Traffic evidence is inconclusive: the in-flight publication does not identify its current parent.'
    if not parent_sha:
        if any((state.get(slot) or {}).get('live_hash') for slot in ('A', 'B')):
            return 'Traffic evidence is inconclusive: the current published archive identity is unavailable.'
        return None  # Initial submission has no parent to compare.
    try:
        candidate = candidate_blob if candidate_blob is not None else build('racing', draft['strategy'], draft.get('code'))
        candidate_sha = digest(candidate)
        live_files = (state.get('draft') or {}).get('release_files') or {}
        preferred = attempt.get('archive') or (live_files.get('archive') if live_files.get('bundle_sha256') == parent_sha else None)
        parent = archive_for_sha(parent_sha, preferred).read_bytes()
        review = draft.get('racing_mac') or {}
        field = draft.get('publication_traffic') or review.get('traffic_field') or {}
        assignment = (draft.get('experiment') or {}).get('traffic_assignment') or field.get('assignment')
        problem = issue(parent, candidate, parent_sha, candidate_sha, field, assignment)
        if problem or candidate_sha == parent_sha:
            return problem
        from coach import racing_coverage
        coverage = draft.get('publication_coverage') or review.get('coverage') or {}
        if (not coverage.get('ok') or coverage.get('failures') or coverage.get('cases') != 18
                or coverage.get('bundle_sha256') != candidate_sha
                or coverage.get('baseline_sha256') != parent_sha
                or coverage.get('evaluator') != racing_coverage.fingerprint()):
            return 'The exact candidate and current parent require a current 18/18 full-distance screen.'
        import json
        matrix = json.loads((Path(coverage['folder'])/'report.json').read_text())
        expected = {(track, profile) for track in racing_coverage.TRACKS for profile in racing_coverage.PROFILES}
        cases = matrix['cases']
        if (matrix.get('bundle_sha256') != candidate_sha or matrix.get('evaluator') != coverage['evaluator']
                or len(cases) != 18 or {(r['track'], r['profile']) for r in cases} != expected
                or any(racing_coverage.case_failures(r) for r in cases)):
            return 'The exact candidate requires a complete clean 18/18 matrix.'
    except (OSError, ValueError, KeyError, TypeError):
        return 'Traffic evidence is inconclusive: the current parent, candidate or matrix could not be verified.'
    return None
