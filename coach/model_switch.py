"""Credential-free provider requests, committed by the coach between game cycles."""
from contextlib import contextmanager
from datetime import datetime,timezone
import fcntl
import json
import uuid
from urllib.parse import urlparse
from coach import config

STORE=config.ROOT/'state'


def read(name):
    try:return json.loads((STORE/name).read_text())
    except (OSError,ValueError):return {}


def write(name,data):
    STORE.mkdir(parents=True,exist_ok=True)
    path=STORE/name;temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    temporary.write_text(json.dumps(data));temporary.replace(path)


@contextmanager
def guard():
    STORE.mkdir(parents=True,exist_ok=True)
    with (STORE/'model_provider.lock').open('a') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX)
        try:yield
        finally:fcntl.flock(handle,fcntl.LOCK_UN)


def status():
    try:active=config.load();error=None
    except ValueError as exc:active=None;error=str(exc)
    options=[]
    for slot in ('1','2'):
        try:
            cfg=config.load(selection={'profile':'qwen','model_slot':slot})
            options.append({'slot':slot,'model':cfg.omlx_model,'configured':True})
        except ValueError:options.append({'slot':slot,'model':'Qwen model '+slot,'configured':False})
    return {'active':{'profile':active.llm_provider,'model':active.omlx_model,
                      'host':urlparse(active.omlx_url).hostname} if active else {'profile':'invalid','model':'Configuration error'},'options':options,'error':error,
            'pending':read('model_provider_request.json') or None,
            'runtime':read('model_provider_runtime.json') or None,
            'boundary':'Provider changes apply between completed game cycles; active calls finish first.'}


def request(profile,model_slot='1'):
    if str(model_slot) not in ('1','2'):raise ValueError('Choose model 1 or 2')
    selection={'profile':profile,'model_slot':str(model_slot)}
    config.load(selection=selection)  # Validate server-side credentials; never serialize them.
    request={**selection,'id':uuid.uuid4().hex,'requested_at':datetime.now(timezone.utc).isoformat()}
    with guard():write('model_provider_request.json',request)
    return request


def apply_pending(cfg):
    with guard():
        pending=read('model_provider_request.json')
        if not pending:
            try:active = config.load()
            except ValueError as exc:
                error = {'status': 'error', 'error': str(exc)}
                if read('model_provider_runtime.json') != error:
                    write('model_provider_runtime.json', error)
                return config.load_service()
            runtime = read('model_provider_runtime.json')
            if runtime.get('status') == 'error' and not runtime.get('request_id'):
                write('model_provider_runtime.json',{'status':'applied','profile':active.llm_provider,
                      'model':active.omlx_model,'at':datetime.now(timezone.utc).isoformat()})
            return active
        try:replacement=config.load(selection=pending)
        except ValueError as exc:
            write('model_provider_runtime.json',{'request_id':pending.get('id'),'status':'error','error':str(exc)})
            (STORE/'model_provider_request.json').unlink(missing_ok=True)
            return cfg
        write('model_provider.json',{k:pending[k] for k in ('profile','model_slot','id')})
        write('model_provider_runtime.json',{'request_id':pending['id'],'status':'applied',
            'profile':replacement.llm_provider,'model':replacement.omlx_model,'at':datetime.now(timezone.utc).isoformat()})
        (STORE/'model_provider_request.json').unlink(missing_ok=True)
        return replacement
