"""Chat Completions client for oMLX and configurable hosted API providers.

The historical module/function names remain compatible with existing callers.
"""

from __future__ import annotations

import json
import errno
from http.client import IncompleteRead
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from coach.config import load

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)
_BLOCK = re.compile(r"```([A-Za-z0-9_+-]*)[ \t]*\n(.*?)```", re.DOTALL)
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)

TRACE = Path(__file__).resolve().parents[1] / "state" / "reasoning.jsonl"
_TRACE_CHARS = 60_000
RACING_PROMPT_BYTE_LIMIT = 24_000


def _trace(record: dict) -> None:
    """The console reads this file. A logging failure must never break a model call."""
    try:
        TRACE.parent.mkdir(parents=True, exist_ok=True)
        with TRACE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({'pid':os.getpid(),**record}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _open_model_request(request,timeout):
    """Model-only transport boundary; unit tests replace it without touching AGX."""
    return urllib.request.urlopen(request,timeout=timeout)


def close_stale_calls(reason: str = "interrupted by coach restart") -> int:
    """Close trace calls left 'running' by a previous (killed) process.

    A restart mid-call leaves a 'start' record with no 'done', which the console
    would otherwise show as an ever-growing 'call in flight'. On startup every
    open call belongs to a dead process, so mark it ended. Only event/id/at/error
    are written so the original label and sampling stay intact.
    """
    try:
        lines = TRACE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    latest: dict = {}
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("id"):
            latest[row["id"]] = row.get("event")
    now = time.time()
    closed = 0
    for cid, event in latest.items():
        if event == "start":
            _trace({"event": "error", "id": cid, "at": now, "error": reason})
            closed += 1
    return closed


def split_thinking(content: str) -> tuple[str, str]:
    body = _THINK.search(content or "")
    thought = body.group(0)[7:-8].strip() if body else ""
    return thought, _THINK.sub("", content or "").strip()


class OmlxError(RuntimeError):
    pass


class OmlxJsonConflict(OmlxError):
    def __init__(self, fragments=(), separator='', suffix=''):
        super().__init__('oMLX returned multiple conflicting JSON objects')
        self.fragments = fragments
        self.separator = separator
        self.suffix = suffix


class OmlxTransportError(OmlxError):
    """Transient model-service connectivity/quota failure, not candidate quality."""


class OmlxOutputBudgetError(OmlxTransportError):
    """A thinking call reached its budget with a recoverable analysis artifact."""
    def __init__(self, reasoning, *, call_id=None, finish_reason=None, usage=None):
        super().__init__("Model exhausted its output budget before producing a visible answer")
        self.reasoning = reasoning
        self.call_id = call_id
        self.finish_reason = finish_reason
        self.usage = usage or {}


def request_payload(cfg, model, messages, max_tokens, sampling=None, think=False, stream=False):
    """Send local extensions only to oMLX; use the provider's token field."""
    payload = {'model':model, 'messages':messages}
    if max_tokens is not None:payload[cfg.llm_token_field]=max_tokens
    if stream: payload['stream'] = True
    if cfg.llm_provider == 'omlx':
        template = {'enable_thinking': think}
        model_name = model.rsplit('/', 1)[-1].rsplit('--', 1)[-1].casefold()
        if not think and model_name.startswith('inkling-'):
            # Inkling's template uses reasoning_effort instead of enable_thinking.
            template = {'reasoning_effort': 'minimal'}
        payload['chat_template_kwargs'] = template
    elif cfg.llm_provider=='qwen' and model.lower().startswith(('qwen','deepseek')):
        payload['enable_thinking']=think
    if cfg.llm_send_sampling:
        allowed = {'temperature','top_p'} | ({'top_k'} if cfg.llm_provider == 'omlx' else set())
        payload.update({k:v for k,v in (sampling or {'temperature':.3}).items() if k in allowed and v is not None})
    return payload


def chat_json(
    base_url: str, model: str, messages: list[dict], api_key: str = "",
    timeout: int = 240, max_tokens: int | None = 1800, sampling: dict | None = None,
    think: bool = False, label: str = "", repair_format: bool = False,
) -> dict:
    content = chat_text(
        base_url, model, messages, api_key, timeout, max_tokens, sampling, think, label,
    )
    try:
        return _parse_json(content)
    except OmlxError as exc:
        if not repair_format or not str(exc).startswith('oMLX JSON failed:'):
            raise
        # Ask the author to escape its artifact. Never guess edits to source
        # strings, accept conflicting objects, or retry a transport failure.
        corrected = chat_text(base_url, model, [
            {'role':'system','content':
                'Correct JSON syntax only. Preserve every field and its meaning, including quoted source code. '
                'Escape double quotes, backslashes and newlines inside strings correctly. '
                'Return exactly one valid JSON object. Do not add a new hypothesis, source edit or explanation.'},
            {'role':'user','content':str(exc).split(':',2)[0]+ '\nOriginal artifact:\n'+content},
        ], api_key, min(timeout,90), max_tokens, sampling, False,
            (label+' · JSON format correction').strip())
        return _parse_json(corrected)


def chat_text(
    base_url: str, model: str, messages: list[dict], api_key: str = "",
    timeout: int = 240, max_tokens: int | None = 1800, sampling: dict | None = None,
    think: bool = False, label: str = "",
) -> str:
    try:
        cfg = load()
    except ValueError as exc:
        raise OmlxTransportError(f"Model provider configuration unavailable: {exc}") from exc
    if not base_url or not model:
        raise OmlxTransportError("Waiting for the selected model configuration at the next cycle")
    candidates = [model] + [item for item in cfg.llm_fallback_models if item != model]
    last = None
    for candidate in candidates:
        try:
            return _complete(base_url, candidate, messages, api_key, timeout, max_tokens, sampling, think, label,cfg=cfg)
        except OmlxError as exc:
            last = exc
            if "failed to load" not in str(exc):
                raise
            print(f"Model {candidate} failed to load, trying the configured fallback", flush=True)
    raise last


def _complete(
    base_url: str, model: str, messages: list[dict], api_key: str, timeout: int, max_tokens: int | None,
    sampling: dict | None = None, think: bool = False, label: str = "",cfg=None,
) -> str:
    cfg=cfg or load()
    payload = request_payload(cfg, model, messages, max_tokens, sampling, think)
    call_id = uuid.uuid4().hex[:12]
    started = time.time()
    prompt = "\n\n".join(str(m.get("content") or "") for m in messages)
    prompt_bytes = len(prompt.encode())
    _trace({
        "event": "start", "id": call_id, "at": started, "source": "coach", "label": label or "coach",
        "model": model, "think": think, "max_tokens": max_tokens, "sampling": sampling or {},
        "prompt_chars": len(prompt), "prompt_bytes":prompt_bytes, "prompt": prompt[:_TRACE_CHARS],
    })
    if cfg.llm_provider == 'omlx' and label.startswith('racing · ') and prompt_bytes > RACING_PROMPT_BYTE_LIMIT:
        detail = f'Racing prompt exceeds the local input budget ({prompt_bytes} / {RACING_PROMPT_BYTE_LIMIT} bytes).'
        _trace({'event':'error','id':call_id,'at':time.time(),'source':'coach','label':label,
                'model':model,'error':detail,'error_kind':'prompt_budget'})
        raise OmlxTransportError(detail)
    request = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            **({"Authorization": "Bearer " + api_key} if api_key else {}),
        },
        method="POST",
    )
    try:
        with _open_model_request(request, timeout=timeout) as response:
            body = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        _trace({"event": "error", "id": call_id, "at": time.time(), "source": "coach",
                "label": label or "coach", "model": model, "seconds": round(time.time() - started, 1),
                "error": f"HTTP {exc.code}: {detail}"})
        # An HTTP failure produced no model reply for the candidate evaluator.
        raise OmlxTransportError(f"Model API HTTP {exc.code}: {detail}") from exc
    except (ValueError, urllib.error.URLError, OSError, IncompleteRead) as exc:
        reason = getattr(exc, 'reason', str(exc))
        permission_denied=isinstance(reason,OSError) and reason.errno in (errno.EPERM,errno.EACCES)
        # A direct PermissionError has no URLError.reason attribute.
        permission_denied=permission_denied or isinstance(exc,OSError) and exc.errno in (errno.EPERM,errno.EACCES)
        detail=('Local OS denied access to the model endpoint: '+str(reason)) if permission_denied else str(reason)
        _trace({"event": "error", "id": call_id, "at": time.time(), "source": "coach",
                "label": label or "coach", "model": model, "seconds": round(time.time() - started, 1),
                "error": detail,"error_kind":"permission_denied" if permission_denied else "transport_error"})
        raise OmlxTransportError(f"Could not read the model API response: {detail}") from exc
    try:
        choice = body["choices"][0]
        message = choice["message"]
        finish_reason = choice.get("finish_reason")
        content = message.get("content") or ""
        reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
        if not isinstance(content, str) or not isinstance(reasoning, str):
            raise TypeError('Expected a text response')
        if reasoning and "<think>" not in content:
            content = "<think>\n" + reasoning.strip() + "\n</think>\n" + content
    except (AttributeError, KeyError, IndexError, TypeError) as exc:
        _trace({"event": "error", "id": call_id, "at": time.time(), "source": "coach",
                "label": label or "coach", "model": model, "seconds": round(time.time() - started, 1),
                "error": f"no message: {json.dumps(body)[:300]}"})
        raise OmlxTransportError("The model provider returned an invalid response envelope") from exc
    thought, visible = split_thinking(content)
    usage = body.get("usage") or {}
    if not isinstance(usage, dict):
        usage = {}
    if not visible:
        details = usage.get("completion_tokens_details") or {}
        if not isinstance(details, dict):
            details = {}
        reasoning_tokens = details.get("reasoning_tokens") or 0
        exhausted = finish_reason in ("length", "max_tokens") or (
            max_tokens is not None and type(reasoning_tokens) in (int, float) and reasoning_tokens >= max_tokens)
        error = ("Model exhausted its output budget before producing a visible answer"
                 if exhausted else "Model provider returned no visible answer")
        _trace({"event":"error", "id":call_id, "at":time.time(), "source":"coach",
                "label":label or "coach", "model":model, "think":think,
                "max_tokens":max_tokens, "finish_reason":finish_reason, "usage":usage,
                "seconds":round(time.time()-started,1), "thinking_chars":len(thought),
                "content_chars":0, "error":error,
                "reasoning_recovery_available":bool(think and exhausted and thought)})
        if think and exhausted and thought:
            raise OmlxOutputBudgetError(thought,call_id=call_id,finish_reason=finish_reason,usage=usage)
        raise OmlxTransportError(error)
    _trace({
        "event": "done", "id": call_id, "at": time.time(), "source": "coach", "label": label or "coach",
        "model": model, "think": think, "sampling": sampling or {}, "max_tokens": max_tokens,
        "seconds": round(time.time() - started, 1),
        "thinking": thought[:_TRACE_CHARS], "thinking_chars": len(thought),
        "content": visible[:_TRACE_CHARS], "content_chars": len(visible),
        "usage": usage, "finish_reason": finish_reason,
    })
    return content


def parse_blocks(content: str) -> tuple[str, dict]:
    """Read one ```python agent.py block and, when present, one ```json strategy block."""
    text = _THINK.sub("", content or "")
    code = ""
    strategy = None
    for language, body in _BLOCK.findall(text):
        tag = language.lower()
        if tag in ("python", "py") and len(body) > len(code):
            code = body
        elif tag == "json" and strategy is None:
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                strategy = parsed
    if not code.strip():
        for language, body in _BLOCK.findall(text):
            if not language.strip() and "def act(" in body and len(body) > len(code):
                code = body
    if not code.strip():
        opened = re.search(r"```(?:python|py)[ \t]*\n", text, re.IGNORECASE)
        if opened:
            code = text[opened.end():]
    if not code.strip():
        raise OmlxError(
            "no ```python block was returned. Reply with the complete agent.py inside "
            "a ```python fence. The strategy ```json fence is optional."
        )
    if strategy is None:
        strategy = {}
    return code.strip("\n") + "\n", strategy


def _parse_json(content: str) -> dict:
    text = _THINK.sub("", content or "").strip()
    fenced = _FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    start = text.find("{")
    if start < 0:
        raise OmlxError("oMLX did not return a JSON object: " + text[:300])
    try:
        parsed, end = json.JSONDecoder().raw_decode(text,start)
    except json.JSONDecodeError as exc:
        raise OmlxError(f"oMLX JSON failed: {exc}: {text[:300]}") from exc
    if not isinstance(parsed, dict):
        raise OmlxError("oMLX JSON was not an object")
    # A valid object followed by prose or an identical repeated object is safe.
    # Conflicting alternatives must be resolved by the model, never guessed here.
    tail=text[end:]
    exact_pair = fenced is None and start == 0
    while '{' in tail:
        opening=tail.find('{')
        try:other,after=json.JSONDecoder().raw_decode(tail,opening)
        except json.JSONDecodeError:break
        if isinstance(other,dict) and other!=parsed:
            fragments = (parsed, other) if exact_pair else ()
            raise OmlxJsonConflict(fragments, tail[:opening].strip(), tail[after:].strip())
        exact_pair = False
        tail=tail[after:]
    return parsed
