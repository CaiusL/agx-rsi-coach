"""AGX account client. The key is sent as Authorization: Bearer."""

from __future__ import annotations

import json
from contextlib import nullcontext
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

TRANSIENT = {429, 502, 503, 504}


class AgxError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, body: str = "", retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.body = body
        self.retry_after = retry_after


class Agx:
    def __init__(self, base_url: str, api_key: str | None = None):
        self.base = base_url.rstrip("/")
        self.api_key = api_key or ""

    def get(self, path: str, params: dict | None = None):
        return self._request("GET", path, params=params)

    def download(self, path, params, target, timeout=180):
        """Stream large own-seat exports to an unverified temporary file."""
        url=self.base+path+'?'+urllib.parse.urlencode(params)
        headers={'Accept':'application/x-ndjson',**({'Authorization':'Bearer '+self.api_key} if self.api_key else {})}
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=timeout) as response:
                if response.status != 200:return response.status,response.headers
                target.parent.mkdir(parents=True,exist_ok=True)
                with target.open('wb') as output:
                    while chunk := response.read(1024*1024): output.write(chunk)
                return response.status,response.headers
        except urllib.error.HTTPError as exc:
            payload=exc.read(16384).decode('utf-8','replace')
            raise AgxError(f'GET {path} -> HTTP {exc.code}',exc.code,payload,_retry_after(exc.headers,60)) from exc
        except (urllib.error.URLError,OSError) as exc:
            raise AgxError(f'GET {path} download failed: {getattr(exc,"reason",str(exc))}') from exc

    def post_json(self, path: str, payload: dict, idempotency: str | None = None):
        return self._request("POST", path, json_body=payload, idempotency=idempotency)

    def post_zip(self, path: str, blob: bytes, idempotency: str):
        return self._request(
            "POST",
            path,
            data=blob,
            content_type="application/zip",
            idempotency=idempotency,
            timeout=120,
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json_body: dict | None = None,
        data: bytes | None = None,
        content_type: str | None = None,
        idempotency: str | None = None,
        timeout: int = 60,
    ):
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        url = self.base + path + query
        raw = data if data is not None else (json.dumps(json_body).encode() if json_body is not None else None)
        headers = {"Accept": "application/json, application/x-ndjson, */*"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        if content_type:
            headers["Content-Type"] = content_type
        elif json_body is not None:
            headers["Content-Type"] = "application/json"
        if idempotency:
            headers["Idempotency-Key"] = idempotency
        from coach import upload_control
        if method != 'GET' and upload_control.monitoring_only():
            raise upload_control.UploadsPaused('Monitoring-only mode allows AGX reads only.')
        protected = upload_control.protects(method, path)
        generation = upload_control.generation() if protected else None
        delay = 2
        last = None
        for _ in range(4):
            request = urllib.request.Request(url, data=raw, headers=headers, method=method)
            try:
                # Serialize the check and outbound write with changes to the pause.
                # Backoff and all evidence reads stay outside the publication lock.
                with upload_control.guard() if protected else nullcontext():
                    if protected:
                        upload_control.require_allowed(generation)
                    with urllib.request.urlopen(request, timeout=timeout) as response:
                        return response.status, response.headers, response.read()
            except urllib.error.HTTPError as exc:
                payload = exc.read()
                last = AgxError(f"{method} {path} -> HTTP {exc.code}: {payload[:300].decode('utf-8', 'replace')}", exc.code, payload.decode("utf-8", "replace"),_retry_after(exc.headers,0) or None)
                if exc.code not in TRANSIENT:
                    raise last
                time.sleep(_retry_after(exc.headers, delay))
                delay = min(delay * 2, 30)
            except (urllib.error.URLError,OSError) as exc:
                last = AgxError(f"{method} {path} failed: {getattr(exc,'reason',str(exc))}")
                time.sleep(delay)
        raise last or AgxError(f"{method} {path} failed")


def _retry_after(headers, default: int) -> int:
    value = headers.get("Retry-After", "")
    if str(value).isdigit():
        return max(1, int(value))
    return default


def loads(blob: bytes):
    if not blob:
        return {}
    try:
        return json.loads(blob.decode())
    except json.JSONDecodeError:
        return {"raw": blob.decode("utf-8", "replace")[:500]}


def new_key() -> str:
    return str(uuid.uuid4())
