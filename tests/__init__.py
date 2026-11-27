"""Keep unit-test model calls away from real providers and the live dashboard."""
import atexit
from pathlib import Path
import tempfile
import urllib.request

from coach import omlx

_model_trace=tempfile.TemporaryDirectory(prefix='comp-unit-model-trace-')
atexit.register(_model_trace.cleanup)
omlx.TRACE=Path(_model_trace.name)/'reasoning.jsonl'
_real_urlopen=urllib.request.urlopen


def _unit_model_request(request,timeout):
    if urllib.request.urlopen is _real_urlopen:
        raise AssertionError('Unit tests must mock model transport; live model requests are disabled')
    return urllib.request.urlopen(request,timeout=timeout)


omlx._open_model_request=_unit_model_request
