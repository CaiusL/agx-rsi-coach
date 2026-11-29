"""Read-only review of a Racing candidate built outside the autonomous harness.

The review reconstructs the literal strategy and packaged source of both the
declared parent and the candidate, runs the production builder, classifies
every changed ZIP member and asks the current functional validator to judge the
rebuildable representation. It never selects, uploads or saves coach state.
"""
import ast
import difflib
import hashlib
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from coach import bundle, racing_driver, racing_validation, series
from coach.racing_local_rsi import _DESIGN_FIELDS

STANDARD_MEMBERS = frozenset({'agent.py', 'formula_driver.py', 'formula_pace.py', 'strategy.py', 'design.json'})
RUNTIME_MEMBERS = ('agent.py', 'formula_driver.py', 'formula_pace.py')


def _sha(blob):
    return hashlib.sha256(blob).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _functions(source):
    tree = ast.parse(source)
    rows = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            rows[node.name] = node
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, ast.FunctionDef):
                    rows[f'{node.name}.{child.name}'] = child
    return rows


def _function_changes(old_source, new_source):
    old, new = _functions(old_source), _functions(new_source)
    return {'changed': sorted(name for name in old.keys() & new.keys()
                              if ast.dump(old[name]) != ast.dump(new[name])),
            'added': sorted(new.keys() - old.keys()), 'removed': sorted(old.keys() - new.keys())}


def _read_package(blob):
    """Recover the literal strategy, packaged source and sealed design differences."""
    with ZipFile(io.BytesIO(blob)) as package:
        book = series.archive_book(package)
        modules = {name: package.read(name).decode() for name in package.namelist()
                   if name.endswith('.py') and name not in ('agent.py', 'formula_driver.py', 'strategy.py')}
        code = racing_driver.snapshot(package.read('agent.py').decode(),
                                      package.read('formula_driver.py').decode(), modules=modules)
        design = json.loads(package.read('design.json'))
        with ZipFile(io.BytesIO(bundle.build('racing', book, code))) as rebuilt:
            expected = json.loads(rebuilt.read('design.json'))['design']
        sealed = {}
        for key, (section, field) in _DESIGN_FIELDS.items():
            actual = design['design'][section][field]
            if actual != expected[section][field]:
                book[key] = actual
                sealed[key] = actual
    return {'strategy': book, 'code': code, 'design': design, 'sealed_design': sealed}


def _record(blob, path):
    return {**_read_package(blob), 'id': _sha(blob), 'source_id': None,
            'archive': str(path), 'bundle_sha256': _sha(blob)}


def _members(blob):
    with ZipFile(io.BytesIO(blob)) as package:
        return {name: _sha(package.read(name)) for name in package.namelist()}


def _member_kind(name):
    if name == 'design.json':
        return 'sealed_design'
    if name == 'strategy.py':
        return 'strategy_parameters'
    if name in RUNTIME_MEMBERS:
        return 'runtime_source'
    if name.endswith('.py'):
        return 'strategy_module'
    return 'numeric_or_asset'


def _runtime_method_changes(parent_code, candidate_code, name):
    old_wrapper, old_driver = racing_driver.unpack(parent_code)
    new_wrapper, new_driver = racing_driver.unpack(candidate_code)
    old_source, new_source = (old_wrapper, new_wrapper) if name == 'agent.py' else (old_driver, new_driver)
    return _function_changes(old_source, new_source)


def _module_function_changes(parent_code, candidate_code, name):
    old_modules, _ = racing_driver.package_support(parent_code)
    new_modules, _ = racing_driver.package_support(candidate_code)
    old_source, new_source = old_modules.get(name), new_modules.get(name)
    if old_source is None and new_source is None:
        return {'changed': [], 'added': [], 'removed': []}
    if old_source is None:
        return {'changed': [], 'added': sorted(_functions(new_source)), 'removed': []}
    if new_source is None:
        return {'changed': [], 'added': [], 'removed': sorted(_functions(old_source))}
    return _function_changes(old_source, new_source)


def _classify_changes(parent_blob, candidate_blob, parent, candidate):
    from coach import racing_strategy
    editable = set(racing_strategy.available_methods(parent['code']))
    before, after = _members(parent_blob), _members(candidate_blob)
    rows = []
    for name in sorted(set(before) | set(after)):
        if before.get(name) == after.get(name):
            continue
        kind = _member_kind(name)
        row = {'member': name, 'kind': kind, 'before_sha256': before.get(name), 'after_sha256': after.get(name)}
        if kind == 'runtime_source':
            row['functions'] = _runtime_method_changes(parent['code'], candidate['code'], name)
            changed = [part.split('.')[-1] for part in row['functions']['changed']]
            row['editable_methods'] = sorted(set(changed) & editable) if name == 'formula_driver.py' else []
            row['classification'] = ('runtime_source_editable_methods'
                                     if row['editable_methods'] and set(changed) <= editable
                                     else 'protected_runtime_source')
        elif kind == 'strategy_module':
            row['functions'] = _module_function_changes(parent['code'], candidate['code'], name)
            row['classification'] = 'strategy_module_change'
        elif kind == 'strategy_parameters':
            row['classification'] = 'strategy_parameters_or_provenance'
        elif kind == 'sealed_design':
            row['classification'] = 'sealed_design_change'
        else:
            row['classification'] = 'numeric_or_asset_change'
        rows.append(row)
    return rows


def _diff(parent_blob, candidate_blob, changes):
    lines = []
    with ZipFile(io.BytesIO(parent_blob)) as before, ZipFile(io.BytesIO(candidate_blob)) as after:
        for row in changes:
            name = row['member']
            if not name.endswith('.py'):
                continue
            try:
                old = before.read(name).decode().splitlines(keepends=True)
                new = after.read(name).decode().splitlines(keepends=True)
            except (UnicodeDecodeError, KeyError):
                continue
            lines.extend(difflib.unified_diff(old, new, fromfile=f'a/{name}', tofile=f'b/{name}'))
    return ''.join(lines)


def _lineage(state, parent_sha, candidate_sha, champion):
    from coach import racing_experiment
    research = state.get(racing_experiment.STATE_KEY) or {}
    champion_sha = (champion or {}).get('bundle_sha256')
    retained = {row.get('bundle_sha256') for row in research.get('champions') or []}
    if not champion_sha:
        relation = 'no_current_champion'
    elif parent_sha == champion_sha:
        relation = 'declared_parent_is_current_champion'
    elif candidate_sha == champion_sha:
        relation = 'candidate_is_current_champion'
    elif parent_sha in retained:
        relation = 'declared_parent_is_retained_champion'
    else:
        relation = 'declared_parent_is_unrelated_to_current_champion'
    return {'relation': relation, 'declared_parent_sha256': parent_sha,
            'candidate_sha256': candidate_sha, 'current_champion_sha256': champion_sha,
            'parent_is_retained_champion_snapshot': parent_sha in retained,
            'champion_available': bool(champion)}


def _rebase_analysis(champion_blob, champion, parent_blob, parent, candidate, changes):
    if not champion_blob or champion.get('bundle_sha256') == parent['bundle_sha256']:
        return None
    champion_record = _record(champion_blob, champion.get('archive'))
    parent_members, champion_members = _members(parent_blob), _members(champion_blob)
    changed = {row['member'] for row in changes}
    champion_changed = {name for name in set(parent_members) | set(champion_members)
                        if parent_members.get(name) != champion_members.get(name)}
    conflict = sorted(changed & champion_changed)
    conflicts = []
    for name in conflict:
        if name == 'formula_driver.py':
            ours = _runtime_method_changes(parent['code'], candidate['code'], name)
            theirs = _runtime_method_changes(parent['code'], champion_record['code'], name)
            conflicts.extend(f'{name}:{method}' for method in sorted(set(ours['changed']) & set(theirs['changed'])))
    return {'current_champion_sha256': champion['bundle_sha256'],
            'champion_changed_members': sorted(champion_changed),
            'candidate_changed_members': sorted(changed),
            'conflicting_members': conflict, 'transferable_members': sorted(changed - champion_changed),
            'conflicting_functions': conflicts, 'verdict': 'rebase_required',
            'note': 'A rebased candidate receives a new identity and cannot inherit the declared-parent receipts.'}


def _evidence_rows(candidate_sha, paths):
    rows = []
    for path in paths or ():
        path = Path(path)
        blob = path.read_bytes()
        row = {'path': str(path), 'file_sha256': _sha(blob), 'identity_match': False}
        try:
            record = json.loads(blob)
        except (ValueError, TypeError):
            row['parsed'] = False
            rows.append(row)
            continue
        row['parsed'] = True
        identities = {key: record.get(key) for key in
                      ('bundle_sha256', 'candidate_sha256', 'archive_sha256', 'package') if record.get(key)}
        row['artifact_identity'] = identities
        related = {key: record.get(key) for key in ('raced_package', 'parent_sha256', 'parent_bundle_sha256')
                   if record.get(key)}
        if related:
            row['related_identity'] = related
        row['evaluator'] = record.get('evaluator') or record.get('validator')
        row['identity_match'] = candidate_sha in identities.values()
        result = record.get('result')
        if isinstance(result, dict):
            row['race_outcome'] = {key: result.get(key) for key in
                                   ('track', 'profile', 'end', 'completed_laps', 'clean', 'elapsed_s')
                                   if key in result}
            if record.get('deadline_s') is not None:
                row['race_outcome']['deadline_s'] = record['deadline_s']
        row['outcome'] = {key: record.get(key) for key in ('ok', 'status', 'passed', 'verdict', 'reason')
                          if key in record}
        rows.append(row)
    return rows


def _write_packet(output, packet, candidate, changes_diff, representation):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / 'review.json').write_text(json.dumps(packet, ensure_ascii=False, indent=2) + '\n')
    if candidate is not None:
        (output / 'candidate.json').write_text(json.dumps(candidate, ensure_ascii=False, indent=2) + '\n')
    if changes_diff:
        (output / 'changes.diff').write_text(changes_diff)
    if representation is not None:
        (output / 'reviewed-representation.zip').write_bytes(representation)


def review(state, candidate_path, parent_path=None, *, hypothesis='', expected='', falsifier='',
           track=None, weather=None, plan=None, artifact=None, evidence=(), output=None, focus=None):
    """Review an external candidate without writing coach state or publishing."""
    from coach import racing_experiment, racing_strategy
    candidate_blob = Path(candidate_path).read_bytes()
    candidate_sha = _sha(candidate_blob)
    champion = racing_experiment.champion(state) or None
    blockers = []
    parent_blob = parent_record = candidate_record = None
    if parent_path is None:
        try:
            if not champion:
                raise ValueError('No current champion archive is available; supply --parent explicitly.')
            parent_blob = racing_validation.archive(champion)
            parent_path = champion.get('archive')
        except (ValueError, OSError) as exc:
            blockers.append('Parent archive: ' + str(exc))
    else:
        parent_blob = Path(parent_path).read_bytes()
    for label, blob in (('candidate', candidate_blob), ('parent', parent_blob)):
        if blob is None:
            continue
        try:
            racing_validation.package_integrity(blob)
        except (ValueError, OSError, BadZipFile, SyntaxError) as exc:
            blockers.append(f'{label} package integrity: {exc}')
    if parent_blob is not None:
        try:
            parent_record = _record(parent_blob, parent_path)
        except (ValueError, OSError, BadZipFile, SyntaxError, KeyError, TypeError) as exc:
            blockers.append(f'parent reconstruction: {exc}')
    try:
        candidate_record = _record(candidate_blob, candidate_path)
    except (ValueError, OSError, BadZipFile, SyntaxError, KeyError, TypeError) as exc:
        blockers.append(f'candidate reconstruction: {exc}')
    changes = (_classify_changes(parent_blob, candidate_blob, parent_record, candidate_record)
               if parent_record and candidate_record else [])
    rebuilt = bundle.build('racing', candidate_record['strategy'], candidate_record['code']) if candidate_record else None
    rebuild = {'production_builder_sha256': _sha(rebuilt) if rebuilt else None,
               'exact_bytes_reproduced': rebuilt == candidate_blob if rebuilt is not None else False,
               'sealed_design_reconciliation': candidate_record.get('sealed_design') if candidate_record else None}
    if rebuilt is not None and rebuilt != candidate_blob:
        with ZipFile(io.BytesIO(rebuilt)) as a, ZipFile(io.BytesIO(candidate_blob)) as b:
            rebuild['differing_members'] = sorted(name for name in b.namelist()
                                                  if name not in a.namelist() or a.read(name) != b.read(name))
        blockers.append('The production builder cannot reproduce the exact candidate bytes; '
                        'registration would create a new reviewed identity.')
    schema = None
    if plan is not None and artifact is not None and parent_record and candidate_record:
        if not isinstance(plan, dict) or not isinstance(artifact, dict):
            schema = {'ok': False, 'reason': 'Plan and artifact must both be JSON objects.'}
        else:
            try:
                racing_strategy.package_changes(parent_blob, candidate_blob, parent_record, candidate_record, plan, artifact)
                schema = {'ok': True, 'reason': 'Candidate equals the authorized experiment representation.'}
            except (ValueError, OSError, SyntaxError, KeyError, TypeError) as exc:
                schema = {'ok': False, 'reason': str(exc)}
    elif plan is not None or artifact is not None:
        schema = {'ok': False, 'reason': 'Review needs both --plan and --artifact to check schema representation.'}
    else:
        schema = {'ok': False, 'reason': 'No plan/artifact supplied; the candidate is not an authorized schema experiment.'}
    if schema and not schema['ok']:
        blockers.append('Experiment schema: ' + schema['reason'])
    functional = None
    if parent_record and candidate_record and rebuilt is not None:
        try:
            functional = racing_validation.functional(
                parent_record, candidate_record, focus or {}, plan or {}, artifact or {},
                candidate_blob=rebuilt, operator_repair=not (plan is not None and artifact is not None))
        except (ValueError, OSError, SyntaxError, KeyError, TypeError) as exc:
            functional = {'ok': False, 'report': f'FAIL review validation: {exc}'}
        if functional.get('ok') is not True:
            blockers.append('Functional validator: ' + str(functional.get('report') or 'failed').splitlines()[-1])
        else:
            functional['validated_archive_sha256'] = _sha(rebuilt)
    lineage = _lineage(state, parent_record['bundle_sha256'] if parent_record else None,
                       candidate_sha, champion)
    if lineage['relation'] == 'declared_parent_is_unrelated_to_current_champion':
        blockers.append('Lineage: the declared parent is not the current champion; the candidate needs revalidation against '
                        + str(lineage['current_champion_sha256']))
    champion_blob = None
    if champion and champion.get('archive'):
        try:
            champion_blob = racing_validation.archive(champion)
        except (ValueError, OSError):
            champion_blob = None
    rebase = (_rebase_analysis(champion_blob, champion, parent_blob, parent_record, candidate_record, changes)
              if champion_blob and parent_record and candidate_record else None)
    evidence_rows = _evidence_rows(candidate_sha, evidence)
    for row in evidence_rows:
        if not row['parsed']:
            blockers.append(f'Evidence {row["path"]} is not a JSON record.')
        elif not row['identity_match']:
            blockers.append(f'Evidence {row["path"]} does not name the exact candidate archive.')
    packet = {
        'schema': 1, 'created_at': _now(), 'scope': racing_strategy.scope(track, weather),
        'hypothesis': hypothesis, 'expected_behavior': expected, 'falsifier': falsifier,
        'authorization': {
            'local_review_only': True, 'state_written': False, 'official_upload': 'not authorized',
            'activation': 'not authorized', 'protected_runtime_pins': 'unchanged', 'submission_policy': 'unchanged'},
        'candidate': {'path': str(candidate_path), 'sha256': candidate_sha,
                      'strategy_name': (candidate_record or {}).get('strategy', {}).get('name')},
        'parent': {'path': str(parent_path), 'sha256': parent_record['bundle_sha256'] if parent_record else None},
        'champion': {'sha256': champion.get('bundle_sha256') if champion else None,
                     'verdict': champion.get('verdict') if champion else None,
                     'archive': champion.get('archive') if champion else None},
        'lineage': lineage, 'changes': changes, 'rebuild': rebuild,
        'schema_experiment': schema, 'functional': functional, 'evidence': evidence_rows,
        'rebase': rebase,
        'validation_requirements': {
            'package_integrity': 'mandatory',
            'functional_validator': 'current mandatory validator',
            'schema_representation': 'required for modern experiment admission',
            'lineage': 'declared parent must be the current champion or be rebased as a new identity',
            'publication_preflight': 'publication_issue/automatic_issue unchanged',
            'operator_authorization': 'required for upload, activation or policy change',
        },
        'conditional_performance': {
            'status': 'not_run',
            'evidence_rows': len(evidence_rows),
            'reason': 'The read-only review establishes functional and representation eligibility; competitive '
                      'performance needs an authorized experiment trial under the applicable evidence policy.',
        },
        'classification': {
            'research_artifact': True,
            'functionally_valid_representation': bool((functional or {}).get('ok')),
            'modern_experiment_representable': bool((schema or {}).get('ok')),
            'release_qualified': False,
            'officially_supported': False,
        },
        'publication_pathway': {
            'reviewed_representation_sha256': _sha(rebuilt) if rebuilt is not None else None,
            'existing_path': 'racing_experiment.select -> publication_issue/automatic_issue -> operator-authorized upload',
            'accepts_reviewed_representation': bool((schema or {}).get('ok') and (functional or {}).get('ok')
                                                    and rebuild['exact_bytes_reproduced']),
            'requires_new_identity': bool(rebuilt is not None and not rebuild['exact_bytes_reproduced']),
            'required_authorization': 'operator approval for upload, activation or policy change',
        },
        'blockers': blockers,
        'commands': {
            'review': f'PYTHONPATH=. python -m coach racing-rsi review {candidate_path} '
                      f'--parent {parent_path} --output {output or "<dir>"}',
        },
    }
    if output:
        _write_packet(Path(output), packet, candidate_record,
                      _diff(parent_blob, candidate_blob, changes)
                      if parent_blob and parent_record and candidate_record else '', rebuilt)
    return packet
