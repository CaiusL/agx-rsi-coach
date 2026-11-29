"""Run CPU simulation below interactive priority and yield to host pressure."""
import os
import subprocess
import sys
import time


def environment():
    return {**os.environ, **dict.fromkeys(('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS',
                                          'VECLIB_MAXIMUM_THREADS','BLIS_NUM_THREADS','NUMEXPR_NUM_THREADS'),'1')}


def busy():
    if sys.platform == 'darwin':
        proc = subprocess.run(['/usr/sbin/sysctl','-n','kern.memorystatus_vm_pressure_level'],
                              text=True,capture_output=True)
        if proc.returncode == 0 and proc.stdout.strip() in ('2','4'):
            return 'macOS memory pressure'
    if os.getloadavg()[0] > .85 * (os.cpu_count() or 1):
        return 'sustained CPU load'
    return None


def wait_for_capacity(deadline=None):
    while busy():
        delay = 10 if deadline is None else min(10, deadline - time.monotonic())
        if delay <= 0:
            raise TimeoutError('Simulation capacity was unavailable during the evaluation budget')
        time.sleep(delay)
