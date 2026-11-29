"""Per-round local improvement sessions with one scheduled release."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import signal
import uuid

LEAD_SECONDS = 12 * 60
MODEL_BUFFER = 60
MATCHES_PER_UPLOAD = 2


class Deadline(BaseException):
    """Bypass model repair/retry catches when the release deadline arrives."""


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None: raise ValueError('Round time requires a timezone')
    return dt


def matches_until_upload(state):
    """Count completed competition matches since the last bundle request."""
    slot = 'B' if state.get('phase') == 'play_B' else 'A'
    record = state.get(slot) or {}
    attempt = state.get('release_attempt') or {}
    # Keep the existing two-match cadence after a different account receives a
    # submission, using the same observed match stream as the current harness.
    from coach import upload_control
    target_receipt = (state.get('target_uploads') or {}).get(upload_control.target()) or {}
    if target_receipt.get('started_at'):
        values = (target_receipt['started_at'],)
    else:
        # Admission can be retried under the daily cap if no agent is live.
        if not (record.get('active_from') or record.get('live_hash') or attempt.get('stage') == 'published'):
            return 0
        values = (attempt.get('started_at'), record.get('active_from'))
    for value in values:
        try:
            after = timestamp(value)
            break
        except (TypeError, ValueError):
            continue
    else:
        # A first submission can enter the competition without prior games.
        return 0
    completed = set()
    for result in state.get('match_outcomes', []):
        match_id = result.get('match_id')
        if not match_id or result.get('status') != 'succeeded':
            continue
        try:
            if timestamp(result.get('created_at') or result.get('finished_at')) >= after:
                completed.add(match_id)
        except (TypeError, ValueError):
            continue
        if len(completed) == MATCHES_PER_UPLOAD:
            return 0
    return MATCHES_PER_UPLOAD - len(completed)


def new(round_info, now=None):
    now = now or datetime.now(timezone.utc)
    target = timestamp(round_info['start_at'])
    # Never fabricate a future schedule from a stale response.
    if target <= now: raise ValueError('AGX has not published a future round')
    return {'id': uuid.uuid4().hex, 'enabled': True, 'status': 'improving',
            'round_at': target.isoformat(),
            'upload_at': (target-timedelta(seconds=LEAD_SECONDS)).isoformat(),
            'model_stop_at': (target-timedelta(seconds=LEAD_SECONDS+MODEL_BUFFER)).isoformat(),
            'attempts': 0, 'accepted': 0, 'no_progress': 0, 'candidates': []}


def stage(session, now=None):
    now = now or datetime.now(timezone.utc)
    if not session.get('enabled'): return 'off'
    if session.get('upload_started') or session.get('status') in ('uploaded','upload_failed','confirmation_required','no_candidate','missed_window','cadence_skipped'):
        return 'complete'
    if now >= timestamp(session['round_at'])-timedelta(minutes=10): return 'missed'
    if now >= timestamp(session['upload_at']): return 'upload'
    if now >= timestamp(session['model_stop_at']): return 'settling'
    if session.get('readiness_locked'):return 'ready'
    if session.get('no_progress',0) >= 3: return 'stalled'
    return 'improve'


@contextmanager
def until(deadline):
    """Wall-clock cap for the whole cycle, including retries and network reads."""
    seconds = (timestamp(deadline)-datetime.now(timezone.utc)).total_seconds()
    if seconds <= 0: raise Deadline()
    previous = signal.getsignal(signal.SIGALRM)
    old_timer = signal.getitimer(signal.ITIMER_REAL)
    def expire(*_): raise Deadline()
    signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try: yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, *old_timer)
        signal.signal(signal.SIGALRM, previous)
