"""Build a submission zip from a clamped strategy dict."""

from __future__ import annotations

import base64
import ast
import hashlib
import io
import json
import re
import urllib.request
import zipfile
from pathlib import Path

from coach.strategies import design_document, render

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "state" / "templates"


def runtime_dir(game: str) -> Path:
    return ROOT / game / 'runtime'


def _write(bundle, name, data):
    # Rebuilding the reviewed snapshot must yield the same upload bytes/hash.
    info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
    info.compress_type=zipfile.ZIP_DEFLATED;info.create_system=3
    info.external_attr=0o100644<<16
    bundle.writestr(info,data)


def fps_assets(code,allow_legacy=True):
    from coach import fps_peek_zones
    files={}
    if fps_peek_zones.BUNDLE_ASSET in code:files[fps_peek_zones.BUNDLE_ASSET]=fps_peek_zones.encode_npz()
    if not allow_legacy and fps_peek_zones.ASSET in code:
        raise ValueError('FPS JSON catalog assets are not admitted; migrate the selected loader to numeric NPZ weights')
    if fps_peek_zones.ASSET in code:files[fps_peek_zones.ASSET]=fps_peek_zones.asset_bytes()
    if 'from nav_geometry import Geometry' in code:
        from coach import fps_navigation_assets
        files[fps_navigation_assets.ASSET]=fps_navigation_assets.asset_bytes()
        files['nav_geometry.py']=(runtime_dir('fps')/'nav_geometry.py').read_bytes()
    if 'from nav_budget import Geometry' in code:
        tree=ast.parse(code)
        pins=[node.value.value for node in tree.body if isinstance(node,ast.Assign)
              and any(isinstance(target,ast.Name) and target.id=='NAV_BUDGET_SHA256' for target in node.targets)
              and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str)]
        helper=(runtime_dir('fps')/'nav_budget.py').read_bytes()
        if len(pins)!=1 or hashlib.sha256(helper).hexdigest()!=pins[0]:
            raise ValueError('Budgeted navigation helper needs its exact frozen SHA-256')
        files['nav_budget.py']=helper
    files.update(_fps_nav_ml_files(code))
    return files


def _nav_ml_pins(code):
    """Recognize executable imports and unambiguous, literal checkpoint pins.

    Comments and string examples never opt a submission into the ML runtime.
    The immutable asset name is source-controlled; mutable learner state is
    deliberately absent from this loading path.
    """
    if 'nav_ml' not in code:return None
    try:tree=ast.parse(code)
    except SyntaxError as exc:raise ValueError('Cannot identify navigation ML assets in invalid source') from exc
    imports=[node for node in ast.walk(tree) if
             (isinstance(node,ast.ImportFrom) and node.level==0 and node.module=='nav_ml') or
             (isinstance(node,ast.Import) and any(alias.name=='nav_ml' for alias in node.names))]
    if not imports:return None
    if (not any(isinstance(node,ast.ImportFrom) and any(alias.name=='NavML' for alias in node.names)
                for node in imports) or any(isinstance(node,ast.Import) for node in imports)):
        raise ValueError('Use from nav_ml import NavML with a literal NAV_ML_MODEL_SHA256')
    result={}
    for name in ('NAV_ML_MODEL_SHA256','NAV_ML_COST_SHA256','NAV_ML_ADAPTER_SHA256'):
        values=[]
        for node in tree.body:
            if isinstance(node,ast.Assign) and any(isinstance(target,ast.Name) and target.id==name for target in node.targets):
                values.append(node.value)
            elif isinstance(node,ast.AnnAssign) and isinstance(node.target,ast.Name) and node.target.id==name:
                values.append(node.value)
        if not values and name in ('NAV_ML_COST_SHA256','NAV_ML_ADAPTER_SHA256'):continue
        if (len(values)!=1 or not isinstance(values[0],ast.Constant) or
                not isinstance(values[0].value,str) or re.fullmatch('[0-9a-f]{64}',values[0].value) is None):
            raise ValueError(name+' must be one module-level literal lowercase SHA-256')
        result[name]=values[0].value
    return result


def _frozen_numeric_npz(path,expected_sha,*,model=False):
    import numpy as np
    try:content=path.read_bytes()
    except OSError as exc:raise ValueError('Missing frozen navigation ML asset: '+str(path)) from exc
    if hashlib.sha256(content).hexdigest()!=expected_sha:
        raise ValueError('Frozen navigation ML asset checksum differs: '+str(path))
    if len(content)>1024*1024:raise ValueError('Frozen navigation ML asset exceeds 1 MiB')
    try:
        with np.load(io.BytesIO(content),allow_pickle=False) as archive:
            arrays={name:archive[name] for name in archive.files}
        if not arrays or any(value.dtype.kind not in 'bifu' or not np.isfinite(value).all() for value in arrays.values()):
            raise ValueError('Non-numeric or non-finite navigation ML tensors')
        if model:
            shapes={'w0':(43,64),'b0':(64,),'w1':(64,64),'b1':(64,),'w2':(64,25),'b2':(25,)}
            if arrays.keys()!=shapes.keys() or any(arrays[name].shape!=shape or arrays[name].dtype!=np.float32
                    for name,shape in shapes.items()):
                raise ValueError('Navigation ML tensor contract must be float32 43→64→64→25')
    except (OSError,ValueError,TypeError,KeyError) as exc:
        raise ValueError('Invalid frozen navigation ML asset: '+str(exc)) from exc
    return content


def _fps_nav_ml_files(code):
    pins=_nav_ml_pins(code)
    if pins is None:return {}
    digest=pins['NAV_ML_MODEL_SHA256'];folder=ROOT/'fps/assets/nav-ml'
    model=_frozen_numeric_npz(folder/(digest+'.npz'),digest,model=True)
    try:
        manifest=(folder/(digest+'.json')).read_bytes();metadata=json.loads(manifest)
    except (OSError,ValueError,TypeError) as exc:raise ValueError('Missing or invalid frozen navigation ML manifest') from exc
    required={'schema':1,'model_sha256':digest,'features':43,'actions':25,
              'hidden_units':[64,64],'feature_contract':'fps_engine_env_v3_43x25'}
    if not isinstance(metadata,dict) or any(metadata.get(k)!=v for k,v in required.items()):
        raise ValueError('Frozen navigation ML manifest does not match the pinned runtime contract')
    # AGX accepts Python and numeric NPZ files in the deployed ZIP. Preserve
    # readable JSON as offline provenance, transporting its canonical UTF-8
    # bytes in a uint8 tensor just like the existing public catalog assets.
    import numpy as np
    encoded=json.dumps(metadata,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf-8')
    if len(encoded)>64*1024:raise ValueError('Frozen navigation ML manifest exceeds 64 KiB')
    tensor=io.BytesIO();np.save(tensor,np.frombuffer(encoded,dtype=np.uint8),allow_pickle=False)
    numeric_manifest=io.BytesIO()
    with zipfile.ZipFile(numeric_manifest,'w') as archive:_write(archive,'json_utf8.npy',tensor.getvalue())
    try:helper=(runtime_dir('fps')/'nav_ml.py').read_bytes()
    except OSError as exc:raise ValueError('Portable navigation ML runtime helper is missing') from exc
    if pins.get('NAV_ML_ADAPTER_SHA256') and hashlib.sha256(helper).hexdigest()!=pins['NAV_ML_ADAPTER_SHA256']:
        raise ValueError('Portable navigation ML helper differs from the pinned adapter')
    files={'weights/fps_nav_ml.npz':model,'weights/fps_nav_ml_manifest.npz':numeric_manifest.getvalue(),'nav_ml.py':helper}
    if 'NAV_ML_COST_SHA256' in pins:
        digest=pins['NAV_ML_COST_SHA256']
        files['weights/fps_nav_ml_costs.npz']=_frozen_numeric_npz(folder/'costs'/(digest+'.npz'),digest)
    return files


def fps_nav_ml_identity(code):
    """Exact deployed model/adapter/cost identity, without learner-state reads."""
    pins=_nav_ml_pins(code)
    if pins is None:return None
    files=_fps_nav_ml_files(code)
    return {'model_sha256':pins['NAV_ML_MODEL_SHA256'],
            'adapter_sha256':hashlib.sha256(files['nav_ml.py']).hexdigest(),
            'manifest_sha256':hashlib.sha256(files['weights/fps_nav_ml_manifest.npz']).hexdigest(),
            'costs_sha256':pins.get('NAV_ML_COST_SHA256'),
            'feature_contract':'fps_engine_env_v3_43x25'}


def write_fps_candidate(root,code,strategy,*,assets=None):
    root=Path(root)
    (root/'agent.py').write_text(code)
    (root/'strategy.py').write_text(render(strategy))
    for name,data in (fps_assets(code) if assets is None else assets).items():
        target=root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)


def build(game: str, strategy: dict, code: str | None = None) -> bytes:
    buffer = io.BytesIO()
    driver = None
    profile_files = {}
    source_snapshot = code
    if game == 'racing' and code is not None:
        from coach.racing_driver import unpack
        from coach.racing_profiles import bundled_overrides
        profile_files=bundled_overrides(code)
        code,driver=unpack(code)
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        if game == "racing":
            from coach.racing_assets import bundled_files
            from coach.racing_driver import compact_source, package_extra_weights, package_support, packaged_sources
            from coach.racing_strategy import compact_dispatcher
            template = ensure_racing_template()
            agent_text = code if code is not None else (runtime_dir(game) / "agent.py").read_bytes().decode()
            strategy_bytes = render(strategy).encode()
            driver_text = driver if driver is not None else (template / 'agent.py').read_bytes().decode()
            packaged = packaged_sources(driver_text, code=source_snapshot)
            base = json.loads((template / "design.json").read_text())
            document = design_document(base, strategy)
            design_bytes = json.dumps(document, indent=2, sort_keys=True).encode()
            extra_weights = package_extra_weights(source_snapshot) if source_snapshot is not None else {}
            total_source = (len(agent_text.encode()) + len(strategy_bytes)
                            + sum(len(source.encode()) for source in packaged.values()) + len(design_bytes))
            if (total_source > 1024 ** 2 or len(agent_text.encode()) > 256 * 1024
                    or any(len(packaged[k].encode()) > 256 * 1024 for k in ('formula_driver.py', 'formula_pace.py') if k in packaged)):
                agent_text = compact_dispatcher(agent_text)
                packaged['formula_driver.py'] = compact_source(packaged['formula_driver.py'])
                if 'formula_pace.py' in packaged and 'formula_pace.py' not in package_support(source_snapshot)[0]:
                    packaged['formula_pace.py'] = compact_source(packaged['formula_pace.py'])
                compact_design = json.dumps(document, separators=(',', ':'), sort_keys=True).encode()
                if len(compact_design) < len(design_bytes):
                    design_bytes = compact_design
            _write(bundle, "agent.py", agent_text.encode())
            _write(bundle, "strategy.py", strategy_bytes)
            for name, source in packaged.items():
                _write(bundle, name, source.encode())
            _write(bundle, "plan.npz", (template / 'plan.npz').read_bytes())
            _write(bundle, "mechanics.npz", (template / 'mechanics.npz').read_bytes())
            bundled = bundled_files()
            for name, path in sorted(bundled.items()):
                _write(bundle, name, profile_files.get(name, path.read_bytes()))
            for name, data in sorted(extra_weights.items()):
                if name not in bundled:
                    _write(bundle, name, data)
            _write(bundle, "design.json", design_bytes)
        else:
            agent = code.encode() if code is not None else (runtime_dir(game) / "agent.py").read_bytes()
            _write(bundle, "agent.py", agent)
            _write(bundle, "strategy.py", render(strategy).encode())
            if game == 'fps':
                for name, data in fps_assets(agent.decode(), allow_legacy=False).items():
                    _write(bundle, name, data)
    return buffer.getvalue()


def ensure_racing_template() -> Path:
    target = CACHE / "racing"
    marker = target / "plan.npz"
    if marker.is_file() and (target / "agent.py").is_file() and (target / "design.json").is_file():
        return target
    distributed = ROOT / "racing" / "assets" / "template"
    if all((distributed / name).is_file() for name in ("agent.py", "design.json", "plan.npz", "mechanics.npz")):
        return distributed
    target.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(
        "https://agx.cool/api/v1/python-submissions/templates/racing",
        headers={"User-Agent": "comp-rsi", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        payload = json.loads(response.read().decode())
    for item in payload["files"]:
        raw = item["source"].encode() if item.get("encoding") != "base64" else base64.b64decode(item["source"])
        if item.get("encoding") == "base64":
            (target / item["path"]).write_bytes(raw)
        else:
            (target / item["path"]).write_text(item["source"])
    return target
