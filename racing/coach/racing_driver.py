"""Versioned dispatcher/driver snapshots and model-authored driver experiments.

Legacy racing code remains a dispatcher string. Driver revisions use an internal
JSON snapshot; packaging writes ordinary agent.py and formula_driver.py files.
"""
import ast
import base64
import builtins
import hashlib
import io
import json
import re
import symtable
import textwrap
import tokenize
from pathlib import Path, PurePosixPath

from coach.omlx import OmlxError, OmlxJsonConflict

FORMAT='agx-racing-driver-v1'
MAX_SOURCE=4194304
AGX_SOURCE_LIMIT = 256 * 1024
WHOLE_METHOD_PROMPT_BYTES = 7_200


class PackageBudgetError(ValueError):
    pass


class UnchangedMethod(OmlxError):
    """The model returned the existing method, rather than a new experiment."""


def baseline():
    from coach.bundle import ensure_racing_template
    return (ensure_racing_template()/'agent.py').read_text()


def unpack(code):
    if not isinstance(code,str):raise ValueError('Racing candidate source must be text')
    if code.lstrip().startswith('{'):
        row=json.loads(code)
        if row.get('format')!=FORMAT:raise ValueError('Unknown racing source snapshot')
        wrapper,driver=row.get('agent'),row.get('driver')
        if not all(isinstance(s,str) and s.strip() and len(s.encode())<=MAX_SOURCE for s in (wrapper,driver)):
            raise ValueError('Racing snapshot needs bounded dispatcher and driver source')
        return wrapper,driver
    return code,baseline()


_FSTRING_START = getattr(tokenize, 'FSTRING_START', -1)
_FSTRING_END = getattr(tokenize, 'FSTRING_END', -1)


def _strip_docstrings(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (node.body and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)):
                if len(node.body) > 1:
                    node.body = node.body[1:]
                elif not isinstance(node, ast.Module):
                    node.body = [ast.Pass()]
                else:
                    node.body = []
    return tree


def compact_source(source: str) -> str:
    """Safely strip comments, docstrings, blank lines, and wide indent while preserving AST."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    doc_starts = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (node.body and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)):
                expr = node.body[0]
                needs_pass = len(node.body) == 1 and not isinstance(node, ast.Module)
                doc_starts[(expr.lineno, expr.col_offset)] = needs_pass

    src_lines = source.splitlines(keepends=True)

    def slice_src(start, end):
        r1, c1 = start
        r2, c2 = end
        if r1 == r2:
            return src_lines[r1 - 1][c1:c2]
        parts = [src_lines[r1 - 1][c1:]]
        parts.extend(src_lines[r1:r2 - 1])
        parts.append(src_lines[r2 - 1][:c2])
        return ''.join(parts)

    tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    indent_level = 0
    lines_out = []
    cur = []
    at_line_start = True
    prev_end_col = 0
    prev_line = 0
    skip_stmt = False
    i = 0
    n = len(tokens)
    while i < n:
        ttype, tstr, start, end, _ = tokens[i]
        i += 1
        if ttype == tokenize.ENDMARKER:
            break
        if ttype == tokenize.ENCODING:
            continue
        if ttype == tokenize.INDENT:
            indent_level += 1
            continue
        if ttype == tokenize.DEDENT:
            indent_level -= 1
            continue
        if ttype in (tokenize.NL, tokenize.COMMENT):
            continue
        if ttype == tokenize.NEWLINE:
            if cur:
                lines_out.append(''.join(cur).rstrip())
                cur = []
            at_line_start = True
            skip_stmt = False
            continue
        if skip_stmt:
            if ttype == tokenize.OP and tstr == ';':
                skip_stmt = False
            continue
        if ttype == tokenize.STRING and start in doc_starts:
            if doc_starts[start]:
                if at_line_start:
                    cur.append(' ' * indent_level)
                    at_line_start = False
                cur.append('pass')
            skip_stmt = True
            continue
        if ttype == _FSTRING_START:
            f_start = start
            depth = 1
            f_end = end
            while i < n and depth > 0:
                nt, _, _, ne, _ = tokens[i]
                i += 1
                if nt == _FSTRING_START:
                    depth += 1
                elif nt == _FSTRING_END:
                    depth -= 1
                    f_end = ne
            tstr = slice_src(f_start, f_end)
            end = f_end
        if at_line_start:
            cur.append(' ' * indent_level)
            at_line_start = False
        elif start[0] != prev_line or start[1] > prev_end_col:
            cur.append(' ')
        cur.append(tstr)
        prev_line = end[0]
        prev_end_col = end[1]
    if cur:
        lines_out.append(''.join(cur).rstrip())
    out = ('\n'.join(lines_out) + '\n') if lines_out else ''
    try:
        comp_tree = ast.parse(out)
        if ast.dump(_strip_docstrings(tree)) != ast.dump(_strip_docstrings(comp_tree)):
            return source
        compile(out, '<compact>', 'exec')
    except (SyntaxError, ValueError):
        return source
    return out if len(out.encode()) < len(source.encode()) else source


def package_extra_weights(code):
    if not is_snapshot(code):
        return {}
    raw = json.loads(code).get('extra_weights') or {}
    if not isinstance(raw, dict):
        raise ValueError('Invalid racing extra weights snapshot')
    weights = {}
    for name, encoded in raw.items():
        if not isinstance(name, str) or not isinstance(encoded, str):
            raise ValueError('Invalid racing extra weight entry')
        path = PurePosixPath(name)
        if (path.is_absolute() or '..' in path.parts or path.as_posix() != name
                or not name.startswith('weights/') or path.suffix != '.npz'):
            raise ValueError(f'Invalid racing extra weight path: {name}')
        weights[name] = base64.b64decode(encoded.encode('ascii'), validate=True)
    return weights


def snapshot(wrapper,driver,profiles=None,*,base=None,modules=None,pace_imports=None,extra_weights=None):
    row={'format':FORMAT,'agent':wrapper,'driver':driver}
    if profiles:row['profiles']=profiles
    if base is not None:
        if modules is None and pace_imports is None:
            modules,pace_imports=package_support(base)
        if extra_weights is None:
            extra_weights=package_extra_weights(base)
    if modules:row['modules']=modules
    if pace_imports:row['pace_imports']=pace_imports
    if extra_weights:
        row['extra_weights']={
            name:(value if isinstance(value,str) else base64.b64encode(value).decode('ascii'))
            for name,value in sorted(extra_weights.items())
        }
    return json.dumps(row,sort_keys=True,ensure_ascii=False)


def package_support(code):
    if not is_snapshot(code):return {},''
    row=json.loads(code)
    modules=row.get('modules',{})
    imports=row.get('pace_imports','')
    if not isinstance(modules,dict) or not isinstance(imports,str):
        raise ValueError('Invalid racing module snapshot')
    reserved={'agent.py','strategy.py','formula_driver.py'}
    for name,source in modules.items():
        if name in reserved or not re.fullmatch(r'[a-zA-Z_]\w*\.py',name,flags=re.ASCII):
            raise ValueError(f'Invalid racing helper module name: {name}')
        if isinstance(source, str) and len(source.encode()) > AGX_SOURCE_LIMIT:
            raise PackageBudgetError(f'{name} exceeds the AGX 256 KiB source limit')
        if not isinstance(source,str):
            raise ValueError(f'{name} must contain Python source')
        compile(source,name,'exec')
    return modules,imports


def is_snapshot(code):
    return isinstance(code,str) and code.lstrip().startswith('{')


def refresh_wrapper(code,wrapper):
    from coach.racing_profiles import profiles
    return snapshot(wrapper,unpack(code)[1],profiles(code),base=code) if is_snapshot(code) else wrapper


def methods(source):
    tree=ast.parse(source)
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Driver')
    return {n.name:n for n in cls.body if isinstance(n,ast.FunctionDef)}


def indentation(line):
    return line[:len(line) - len(line.lstrip(' \t'))]


def packaged_sources(source, *, code=None):
    """Lay out a large driver as ordinary Python modules for AGX admission."""
    modules,pace_imports=package_support(code)
    if 'formula_pace.py' in modules:
        # An exact archived ZIP can supply the already split module. Preserve
        # its bytes and edit the methods defined in the main driver source.
        if pace_imports:
            raise ValueError('Archived Racing pace module cannot also be regenerated')
        if len(source.encode()) > AGX_SOURCE_LIMIT:
            source = compact_source(source)
        if len(source.encode()) > AGX_SOURCE_LIMIT:
            raise PackageBudgetError('formula_driver.py exceeds the AGX 256 KiB source limit')
        return {'formula_driver.py': source, **modules}
    if len(source.encode()) <= AGX_SOURCE_LIMIT and not pace_imports:
        return {'formula_driver.py': source, **modules}
    if not pace_imports:
        compacted = compact_source(source)
        if len(compacted.encode()) <= AGX_SOURCE_LIMIT:
            return {'formula_driver.py': compacted, **modules}

    tree = ast.parse(source)
    driver = next((node for node in tree.body
                   if isinstance(node, ast.ClassDef) and node.name == 'Driver'), None)
    clip = next((node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name == 'clip'), None)
    names = ('prepare_pace', 'open_road_speed')
    if driver is None or clip is None:
        raise PackageBudgetError('Oversized racing driver needs a separate pace module for AGX admission')
    pace = [node for node in driver.body if isinstance(node, ast.FunctionDef) and node.name in names]
    if (len(pace) != len(names) or {node.name for node in pace} != set(names)
            or any(node.decorator_list for node in [clip, *pace])):
        raise PackageBudgetError('Oversized racing driver needs a separate pace module for AGX admission')

    # The pace methods use self and the same math, NumPy and clip bindings as
    # the main driver. Importing the functions in the class keeps method binding.
    lines = source.splitlines(keepends=True)
    dependencies = ast.parse(pace_imports).body
    if any(not isinstance(node,ast.ImportFrom) or node.level or
           f'{node.module}.py' not in modules or
           any(alias.name=='*' for alias in node.names) for node in dependencies):
        raise ValueError('Racing pace imports must bind names from bundled helpers')
    strategy_modules = [alias for node in tree.body if isinstance(node, ast.Import) for alias in node.names
                        if alias.asname is None and alias.name.startswith('rsi_') and f'{alias.name}.py' in modules]
    pace_source = pace_imports + ''.join(f'import {alias.name}\n' for alias in strategy_modules)
    pace_source += 'import math\nimport numpy as np\n\n'
    for node in [clip, *pace]:
        if any(isinstance(part, ast.Attribute) and part.attr.startswith('__') and not part.attr.endswith('__')
               for part in ast.walk(node)):
            raise ValueError(f'{node.name} uses private class attributes that cannot move to the pace module')
        definition = textwrap.dedent(''.join(lines[node.lineno-1:node.end_lineno])).rstrip()
        if ast.dump(ast.parse(definition).body[0]) != ast.dump(node):
            raise ValueError(f'{node.name} changed when moved to the pace module')
        pace_source += '\n' + definition + '\n'
    bindings = {alias.asname or alias.name for node in dependencies for alias in node.names}
    bindings.update(alias.name for alias in strategy_modules)
    available = (set(dir(builtins)) | {'math', 'np', 'clip', *names} | bindings) - {'super', 'globals', 'locals'}
    scopes = list(symtable.symtable(pace_source, 'formula_pace.py', 'exec').get_children())
    while scopes:
        scope = scopes.pop()
        unbound = {item.get_name() for item in scope.get_symbols() if item.is_global() and item.is_referenced()} - available
        if unbound:
            raise ValueError(f'Pace module binding is unavailable for {scope.get_name()}: {", ".join(sorted(unbound))}')
        scopes.extend(scope.get_children())
    for node in sorted([clip, *pace], key=lambda node: node.lineno, reverse=True):
        indent = indentation(lines[node.lineno - 1])
        lines[node.lineno-1:node.end_lineno] = [f'{indent}from formula_pace import {node.name}\n']
    files = {'formula_driver.py': ''.join(lines), 'formula_pace.py': pace_source}
    for name, text in list(files.items()):
        if len(text.encode()) > AGX_SOURCE_LIMIT:
            text = compact_source(text)
            files[name] = text
        if len(text.encode()) > AGX_SOURCE_LIMIT:
            raise PackageBudgetError(f'{name} exceeds the AGX 256 KiB source limit')
        compile(text, name, 'exec')
    return {**files, **modules}


def replace_method(source,name,reply):
    """Apply one complete model method; retain module globals and all other code."""
    name=name.removeprefix('Driver.')
    old=methods(source)
    if name not in old:raise OmlxError('Driver method does not exist: '+name)
    try:
        tree=ast.parse(textwrap.dedent(reply).strip())
    except SyntaxError as exc:raise OmlxError('Invalid driver method syntax: '+str(exc)) from exc
    if len(tree.body)!=1 or not isinstance(tree.body[0],ast.FunctionDef):
        raise OmlxError('Return exactly one complete Driver method')
    new=tree.body[0]
    if new.name!=name or new.decorator_list:raise OmlxError('Preserve the selected method name; omit decorators')
    if ast.dump(new.args)!=ast.dump(old[name].args):raise OmlxError('Preserve the existing method signature')
    def body(node):
        rows=node.body
        if rows and isinstance(rows[0],ast.Expr) and isinstance(rows[0].value,ast.Constant) and isinstance(rows[0].value.value,str):rows=rows[1:]
        return ast.dump(ast.Module(body=rows,type_ignores=[]),include_attributes=False)
    if body(new)==body(old[name]):
        raise UnchangedMethod('Driver method has no semantic change')
    lines=source.splitlines(keepends=True);prior=old[name]
    indent = indentation(lines[prior.lineno - 1])
    lines[prior.lineno-1:prior.end_lineno]=[textwrap.indent(ast.unparse(new),indent)+'\n']
    result=''.join(lines);compile(result,'formula_driver.py','exec')
    return result


def context(code, *, include_pace=True):
    from coach.racing_distance_edit import method_context
    _,source=unpack(code);index=methods(source)
    return {'driver_sha256':hashlib.sha256(source.encode()).hexdigest(),
            'methods':['Driver.'+name for name in index],
            'station_lookup_source':ast.get_source_segment(source,index['at']) if 'at' in index else None,
            **({'open_road_speed_excerpt':method_context(index['open_road_speed'])}
               if include_pace and 'open_road_speed' in index else {}),
            'contract':'Choose one existing method. The implementation call supplies its source. Preserve numeric assets and safety guards.'}


def route_diagnosis(diagnosis,code):
    """Recover an explicit method intervention without turning it into setup tuning."""
    if not isinstance(diagnosis,dict) or diagnosis.get('decision') in ('need_evidence','no_change'):return diagnosis
    if diagnosis.get('target') in ('setup','track_profile'):return diagnosis
    index=methods(unpack(code)[1]);name=diagnosis.get('function') or diagnosis.get('method')
    if not isinstance(name,str) or name.removeprefix('Driver.') not in index:
        change=diagnosis.get('change') or ''
        mentions=set(re.findall(r'\bDriver\.([A-Za-z_]\w*)\b',change)) if isinstance(change,str) else set()
        prefix=re.match(r'^\s*(?:(?:Change|Modify|Revise|Update)\s+)?Driver\.([A-Za-z_]\w*)\b',change) if isinstance(change,str) else None
        name=prefix[1] if prefix and len(mentions)==1 and mentions.issubset(index) else None
    if name:
        return {**diagnosis,'target':'driver','function':'Driver.'+name.removeprefix('Driver.')}
    if diagnosis.get('target')=='driver' or re.search(r'\bDriver\.',str(diagnosis.get('change') or '')):
        raise OmlxError('Driver diagnosis needs one existing method; do not fall through to a setup artifact')
    return diagnosis


def resolve_diagnosis(cfg,diagnosis,code,sampling=None):
    """Correct one invalid method reference without repeating the full investigation."""
    try:return route_diagnosis(diagnosis,code)
    except OmlxError as exc:error=str(exc)
    from coach.omlx import chat_json
    corrected=chat_json(cfg.omlx_url,cfg.omlx_model,[
        {'role':'system','content':'Correct the existing racing diagnosis method reference only. Return JSON with '
         'target:driver, function:one exact existing Driver.method name, and change using that same method. '
         'Preserve the hypothesis, intervention and setup values; do not supply source or start a new investigation. '
         'Do not fall through to a setup artifact. If no existing method can implement the hypothesis, return '
         'decision:need_evidence with a concrete reason identifying the missing contract.'},
        {'role':'user','content':json.dumps({'diagnosis':diagnosis,'reference_error':error,
            'actual_driver':context(code)},ensure_ascii=False)}],cfg.omlx_key,timeout=90,max_tokens=1000,
        sampling=sampling,think=False,label='racing · method reference correction',repair_format=True)
    if corrected.get('decision')=='need_evidence' and isinstance(corrected.get('reason'),str) and corrected['reason'].strip():
        return {**diagnosis,'decision':'need_evidence','reason':corrected['reason']}
    if corrected.get('target')!='driver':raise OmlxError('Method correction must preserve the driver experiment')
    return route_diagnosis({**diagnosis,**{k:corrected[k] for k in ('target','function','change') if k in corrected}},code)


def pending_artifact(code,book,focus):
    """Retain model source across a failed metadata step, with exact attribution."""
    from coach.config import ROOT
    from coach.continuous import read
    from coach.fps_context import book_key
    row=read(ROOT/'state/candidates/racing-driver-pending.json')
    if (row.get('status') in ('review_required','source_revision_required') and (focus or {}).get('match_id') and
            row.get('match_id')==focus['match_id'] and row.get('source_sha256')==hashlib.sha256(code.encode()).hexdigest() and
            row.get('book_sha256')==book_key(book) and isinstance(row.get('diagnosis'),dict) and
            isinstance(row.get('artifact'),dict)):
        return row
    return None


def remember_artifact(code,book,focus,diagnosis,artifact,status='review_required'):
    from coach.config import ROOT
    from coach.continuous import write
    from coach.fps_context import book_key
    if not (focus or {}).get('match_id'):return
    write(ROOT/'state/candidates/racing-driver-pending.json',{'status':status,'match_id':focus['match_id'],
        'source_sha256':hashlib.sha256(code.encode()).hexdigest(),'book_sha256':book_key(book),
        'diagnosis':diagnosis,'artifact':artifact})


def effect_review(code,book,focus):
    from coach.config import ROOT
    from coach.continuous import read
    from coach.fps_context import book_key
    row=read(ROOT/'state/awareness/racing-driver-effects.json')
    if (row.get('match_id')==(focus or {}).get('match_id') and
            row.get('baseline_source_sha256')==hashlib.sha256(code.encode()).hexdigest() and
            row.get('baseline_book_sha256')==book_key(book)):
        return row
    return {'status':'unavailable'}


def source_view(source,name):
    index=methods(source);name=name.removeprefix('Driver.')
    if name not in index:raise OmlxError('Choose an existing Driver method')
    target = ast.get_source_segment(source,index[name])
    wanted = dict.fromkeys(['at','__init__'] + [n.func.attr for n in ast.walk(index[name]) if isinstance(n,ast.Call) and
        isinstance(n.func,ast.Attribute) and isinstance(n.func.value,ast.Name) and n.func.value.id=='self'])
    helpers = []
    remaining = 2_500
    for key in wanted:
        if key == name or key not in index:
            continue
        node = index[key]
        text = ast.get_source_segment(source,node)
        if len(text.encode()) > 1_200:
            text = f'def {key}({ast.unparse(node.args)}):  # Called method signature'
        size = len(text.encode())+2
        if size <= remaining:
            helpers.append(text)
            remaining -= size
    return '\n\n'.join([target,*helpers])


def needs_scoped_edit(code, method):
    _,source = unpack(code)
    node = methods(source).get(method.removeprefix('Driver.'))
    return bool(node and len(ast.get_source_segment(source,node).encode()) > WHOLE_METHOD_PROMPT_BYTES)


def _join_split_artifact(conflict, method):
    """Recover a source envelope followed by its unambiguous experiment metadata."""
    bare = not conflict.separator and not conflict.suffix
    premature_close = conflict.suffix == '}' and re.fullmatch(r',\s*"experiment"\s*:', conflict.separator)
    if len(conflict.fragments) != 2 or not (bare or premature_close):
        raise conflict
    source, experiment = conflict.fragments
    metadata = {'lever', 'why_this_lever', 'dry_hypothesis', 'wet_hypothesis',
                'uncertainty', 'falsifier', 'simulation_effect_s'}
    method_names = (method, method.removeprefix('Driver.'))
    if (set(source) != {'name', 'thesis', 'method', 'source'} or not metadata <= experiment.keys()
            or experiment.keys() - metadata - {'completion'}
            or source['method'] not in method_names or experiment['lever'] not in method_names):
        raise conflict
    return {**source, 'experiment': experiment}


def propose(cfg,book,code,diagnosis,ledger,evidence,sampling=None,focus=None,*,sector_length=None):
    from coach.omlx import chat_json
    from coach import racing_workflow, racing_execution, racing_fundamentals, racing_prompt, racing_sector_screen, code_review_skill
    skill=code_review_skill.load('racing')
    guidance=skill.get('instructions','')
    sampling={**(sampling or {}),'temperature':getattr(cfg,'omlx_temp',.3),
              'top_p':getattr(cfg,'omlx_top_p',.95),'top_k':getattr(cfg,'omlx_top_k',20)}
    wrapper,source=unpack(code)
    name=diagnosis.get('function') or diagnosis.get('method')
    if not isinstance(name,str) or name.removeprefix('Driver.') not in methods(source):
        raise OmlxError('Driver diagnosis must name one existing Driver method')
    name='Driver.'+name.removeprefix('Driver.')
    index=context(code, include_pace=False)
    index.pop('station_lookup_source')
    pit_witness = None
    from coach import racing_pit_witness, training
    if focus and (diagnosis.get('pit_request_witness') is not None or
            racing_pit_witness.cancellation({'strategy': {'thesis': ' '.join(
                str(diagnosis.get(k) or '') for k in ('change', 'hypothesis', 'objective'))}})):
        trace = focus.get('training') or {}
        if trace.get('match_id') and trace.get('seat') is not None:
            raw, _ = training.paths('racing', trace['match_id'], trace['seat'])
            try:
                pit_witness = racing_pit_witness.anchor(focus, raw)
            except (OSError, ValueError, TypeError, KeyError):
                pit_witness = {'status': 'official_witness_unavailable'}
    pending=pending_artifact(code,book,focus)
    artifact=pending['artifact'] if pending and pending.get('status')=='review_required' and pending['diagnosis']==diagnosis else None
    if sector_length and artifact and not (artifact.get('experiment') or {}).get('test_target'):
        artifact = None
    reused_artifact=artifact is not None
    if artifact is None:
        messages = [
            {'role':'system','content':'Author ONE temporary racing Driver candidate for isolated local testing. Driver code edits are enabled by the user. '
             'This is the prototype needed to run a controlled experiment, not approval, selection or publication. '
             'Unknown physical success is an uncertainty to disclose, not a prerequisite for creating the test candidate. '
             'Return one JSON object with name (fresh strategy label), thesis, method (the selected Driver method), '
             'source (one complete def with its original signature and no decorators), and a nested experiment object. '
             'Place experiment inside the same outer object as source. Its fields are lever equal to the method, '
             'why_this_lever, dry_hypothesis, wet_hypothesis, uncertainty, falsifier and simulation_effect_s:null. '
             + (racing_sector_screen.TARGET_INSTRUCTIONS + ' Put test_target inside experiment. ' if sector_length else '') +
             'Include the requested completion review when supplied. '
             'Do not change the strategy values, public contracts, other methods or numeric assets. '
             'Preserve legal actions and mandatory dry-compound/pit rules. '
             'Read constructor state and preserve scalar/vector shapes and physical units. A NumPy array cannot be used as a scalar Boolean. '
             'An expression speed*speed*curvature is acceleration, not force; do not divide it by vehicle mass again. '
             'Use observed inputs only. Preserve state initialization and callers. No predicted race gains from replay. '
             'Check that the revised method changes an output or control state for the named replay inputs. '
             'If the previous attempt was skipped as unchanged, revise the relevant condition or output from the exact source provided. '
             'Reconcile prior_response_review with the hypothesis: widening a steering slew-rate bound does not establish reduced steering amplitude. '
             'Do not repeat a refuted command-effect claim under a new name. '
             'Apply the following code quality criteria to your candidate before returning it. '
             'Keep the requested artifact schema.\n'+guidance},
            {'role':'user','content':json.dumps({'diagnosis':diagnosis,'book':book,'pit_request_witness':pit_witness,
                'driving_priority':racing_fundamentals.brief(focus),
                'skill_guidance':racing_fundamentals.SKILLS.get(str(diagnosis.get('skill')), racing_fundamentals.PRIORITY),
                'method_index':index,'completion_evidence':racing_prompt.completion_context(ledger),
                'execution_audit':{k:v for k,v in racing_execution.compact(
                    racing_workflow.execution_audit(focus,code,book),focus).items() if k in ('status','action_mismatches','phases')} if focus else None,
                'prior_response_review':effect_review(code,book,focus),
                'previous_implementation':{k:v for k,v in pending['artifact'].items() if k!='source'}
                    if pending and pending.get('status')=='source_revision_required' else None,
                'source':source_view(source,name),'code_quality_guidance':code_review_skill.identity(skill),
                'evidence':evidence[:3200]},ensure_ascii=False)},
        ]
        try:
            artifact = chat_json(cfg.omlx_url,cfg.omlx_model,messages,cfg.omlx_key,
                                 timeout=240,max_tokens=7000,sampling=sampling,think=False,
                                 label='racing · driver method experiment',repair_format=True)
        except OmlxJsonConflict as conflict:
            artifact = _join_split_artifact(conflict, name)
    racing_workflow.deferred(artifact)
    if str(artifact.get('method','')).removeprefix('Driver.')!=name.removeprefix('Driver.'):
        raise OmlxError('Driver implementation changed the planned method')
    if not all(isinstance(artifact.get(k),str) and artifact[k].strip() for k in ('name','thesis','source')):
        raise OmlxError('Driver artifact needs a fresh name, thesis and complete method')
    if artifact['name']==book.get('name'):raise OmlxError('A driver revision needs a fresh submission name')
    try:driver=replace_method(source,name,artifact['source'])
    except UnchangedMethod as exc:
        raise racing_workflow.NoNewRacingExperiment(str(exc),'duplicate_functional') from exc
    candidate={**book,'name':artifact['name'],'thesis':artifact['thesis']}
    experiment=dict(artifact.get('experiment') or {})
    # This semantic intent is harness-owned, not an author-provided claim.
    experiment.pop('semantic_lever', None)
    if name == 'Driver.pit' and pit_witness and pit_witness.get('status') == 'verified':
        experiment['semantic_lever'] = 'pit_request_cancellation'
    if sector_length:
        try:
            target = (racing_pit_witness.canonical_target(pit_witness, sector_length)
                      if name == 'Driver.pit' and pit_witness is not None
                      else racing_sector_screen.validate(experiment.get('test_target'), sector_length))
            experiment = {**experiment, 'test_target': target}
        except ValueError as exc:
            raise OmlxError(str(exc)) from exc
    # This records authoring guidance, not an independent review or a pass.
    used_skill=(experiment.get('code_quality_guidance') or {'status':'historical_artifact','applied':False}) if reused_artifact else code_review_skill.identity(skill)
    experiment={**experiment,'code_quality_guidance':used_skill}
    artifact={**artifact,'experiment':experiment}
    remember_artifact(code,book,focus,diagnosis,artifact)
    if experiment.get('lever')==name.removeprefix('Driver.'):experiment={**experiment,'lever':name}
    completion_issue=racing_workflow.completion_problem(experiment,ledger)
    if completion_issue:
        review=chat_json(cfg.omlx_url,cfg.omlx_model,[
            {'role':'system','content':'Complete review metadata for the existing model-authored racing method experiment. '
             'Return JSON with completion: {source_match_id, hypothesis, pace_tradeoff, falsifier, cross_track_risk}. '
             'source_match_id must identify latest_failure. Address the observed lap/classification shortfall, '
             'the actual method change, dry/wet tradeoffs and cross-track risk. Distinguish hypothesis from proven safety. '
             'Do not change source, method, strategy, name or experiment lever. No new intervention or reasoning transcript.'},
            {'role':'user','content':json.dumps({'metadata_error':completion_issue,'diagnosis':diagnosis,
                'existing_experiment':experiment,'completion_awareness':racing_prompt.completion_context(ledger),
                'method_source':artifact['source']},ensure_ascii=False)}],
            cfg.omlx_key,timeout=120,max_tokens=1800,sampling=sampling,think=False,
            label='racing · driver completion metadata')
        # Some providers return the requested review object directly. Preserve
        # its fields; completion_problem still checks the exact match and every
        # required statement. An explicit nested value always takes precedence.
        completion=review.get('completion') if 'completion' in review else review
        experiment={**experiment,'completion':completion}
    issue=racing_workflow.experiment_problem({'experiment':experiment},candidate,book,ledger,driver_method=name)
    if issue:
        if not issue.startswith('experiment.completion'):
            remember_artifact(code,book,focus,diagnosis,{**artifact,'experiment':experiment},status='rejected')
        raise OmlxError(issue)
    remember_artifact(code,book,focus,diagnosis,{**artifact,'experiment':experiment},status='consumed')
    from coach.racing_profiles import profiles
    return candidate,snapshot(wrapper,driver,profiles(code),base=code),experiment


def assess(code,book,baseline_code,baseline_book,focus):
    """Require actual command effects on verified observations, not prose-only edits."""
    from coach import racing_reference, training
    import io,subprocess,sys,tempfile,zipfile
    trace=focus.get('training') or {}
    if (trace.get('status')!='verified' or trace.get('match_id')!=focus.get('match_id') or trace.get('seat')!=focus.get('seat')):
        raise training.EvidenceUnavailable('Driver experiment requires verified inputs for this exact match and seat')
    raw,_=training.paths('racing',trace['match_id'],trace['seat'])
    stat=raw.stat()
    if (trace.get('file_size'),trace.get('file_mtime_ns'))!=(stat.st_size,stat.st_mtime_ns):
        raise training.EvidenceUnavailable('Racing inputs changed before paired driver validation')
    blobs=[racing_reference.bundle_for(focus,b,c) for b,c in ((book,code),(baseline_book,baseline_code))]
    runner=Path(__file__).with_name('replay_racing.py')
    key=hashlib.sha256(blobs[0]+blobs[1]+trace['sha256'].encode()+runner.read_bytes()+Path(__file__).read_bytes()).hexdigest()
    cache=training.STORE/'racing-behavior'/f'{key}.json'
    try:
        cached=json.loads(cache.read_text())
        if isinstance(cached,dict) and type(cached.get('ok')) is bool and isinstance(cached.get('facts'),dict):return cached
    except (OSError,ValueError):pass
    with tempfile.TemporaryDirectory(prefix='racing-paired-') as folder:
        paths=[Path(folder)/n for n in ('candidate','baseline')]
        for path,blob in zip(paths,blobs):
            path.mkdir()
            with zipfile.ZipFile(io.BytesIO(blob)) as archive:archive.extractall(path)
        try:
            done=subprocess.run([sys.executable,'-I',str(runner),str(paths[0]),str(raw),str(paths[1])],
                capture_output=True,text=True,timeout=180,cwd=folder)
            result=json.loads(done.stdout.splitlines()[-1]);facts=result.get('facts') or {}
        except (OSError,ValueError,IndexError,subprocess.TimeoutExpired) as exc:
            raise training.EvidenceUnavailable('Paired driver evaluation unavailable: '+str(exc)) from exc
    reasons=[]
    if not result.get('ok'):reasons.append('Candidate failed recorded-input compatibility')
    if facts.get('baseline_errors'):reasons.append('Baseline comparison unavailable')
    if not facts.get('changed_active_actions'):reasons.append('No measured driver-command change on captured active inputs; request a source-grounded scenario')
    result={'ok':not reasons,'facts':facts,'reasons':reasons,'source_match_id':focus.get('match_id'),
        'limitation':'Fixed-input command comparison, not a physical rollout, finish probability or lap-time estimate.'}
    training._save(cache,result)
    return result
