"""Console-independent Context Link recovery, invoked once per minute by Windows."""
from __future__ import annotations

import argparse
import json
import msvcrt
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parent
DEFAULT_SERVER = Path('C:/Users/<user>/context-link')
DETACHED = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    temporary = path.with_suffix(f'.{os.getpid()}.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, path)


def read(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def event(directory, **fields):
    # A separate per-process journal avoids concurrent writer interleaving.
    with (directory / f'events-{os.getpid()}.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'time': now(), **fields}, ensure_ascii=False) + '\n')


class Lock:
    def __init__(self, path):
        self.file = path.open('a+b')
        self.file.seek(0, 2)
        if not self.file.tell():
            self.file.write(b'0')
            self.file.flush()
        self.file.seek(0)
        try:
            msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.file.close()
            raise BlockingIOError('already running')

    def close(self):
        self.file.seek(0)
        msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        self.file.close()


def probe(url):
    try:
        # Windows loopback refusal can take just over two seconds; a shorter
        # deadline mistakes an absent listener for an unresponsive server.
        with build_opener(ProxyHandler({})).open(url, timeout=5) as response:
            data = json.loads(response.read(65536))
        if data.get('ok') is True and data.get('chain', {}).get('ok') is True:
            return {'status': 'healthy', 'record_count': data['chain'].get('record_count')}
        return {'status': 'degraded', 'error': 'health or chain check failed'}
    except URLError as exc:
        reason = exc.reason
        refused = isinstance(reason, ConnectionRefusedError) or getattr(reason, 'winerror', None) == 10061
        return {'status': 'offline' if refused else 'unresponsive', 'error': type(reason).__name__}
    except (TimeoutError, OSError, ValueError) as exc:
        return {'status': 'unresponsive', 'error': type(exc).__name__}


def run_server(server_root, directory):
    try:
        lock = Lock(directory / 'runner.lock')
    except BlockingIOError:
        return 0
    try:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')
        log = directory / f'server-{stamp}-{os.getpid()}.log'
        env = os.environ.copy()
        env['PYTHONIOENCODING'] = 'utf-8'
        # Start Python directly. No inherited shell/console and no user window.
        python = Path(sys.executable).with_name('python.exe')
        with log.open('ab', buffering=0) as stream:
            child = subprocess.Popen([str(python), '-u', '-m', 'context_link', 'serve'],
                                     cwd=server_root, env=env, stdin=subprocess.DEVNULL,
                                     stdout=stream, stderr=stream, creationflags=DETACHED)
            state = {'runner_pid': os.getpid(), 'server_pid': child.pid, 'started_at': now(),
                     'log': str(log), 'status': 'running'}
            save(directory / 'runner-state.json', state)
            event(directory, event='server_started', **state)
            code = child.wait()
        state.update(status='exited', returncode=code, exit_hex=f'0x{code & 0xffffffff:08X}', exited_at=now())
        save(directory / 'runner-state.json', state)
        event(directory, event='server_exited', **state)
        return code
    except Exception as exc:
        event(directory, event='runner_error', error=type(exc).__name__)
        return 1
    finally:
        lock.close()


def check(server_root, directory, url, startup_wait=20, retry_seconds=60):
    directory.mkdir(parents=True, exist_ok=True)
    try:
        lock = Lock(directory / 'watchdog.lock')
    except BlockingIOError:
        return {'status': 'already_running'}
    try:
        state_path = directory / 'status.json'
        prior = read(state_path)
        result = probe(url)
        result['checked_at'] = now()
        if result['status'] != 'offline':
            if result['status'] == 'healthy':
                result['failures'] = 0
            if result['status'] != prior.get('status'):
                event(directory, event='health_changed', **result)
            save(state_path, result)
            return result
        # Only a refused connection allows launch. Never kill a listener, a hung
        # server, or a service whose chain validation failed.
        if time.time() < prior.get('retry_after', 0):
            return {**prior, 'status': 'cooldown', 'checked_at': now()}
        failures = prior.get('failures', 0) + 1
        backoff = min(900, retry_seconds * (2 ** min(failures - 1, 4)))
        result.update(failures=failures, retry_after=time.time() + backoff)
        save(state_path, result)
        # Recheck immediately before launching, under the actor-independent lock.
        if probe(url)['status'] != 'offline':
            return check_result(directory, state_path, probe(url))
        pythonw = Path(sys.executable).with_name('pythonw.exe')
        runner = subprocess.Popen([str(pythonw), str(Path(__file__).resolve()), '--run-server',
                                   '--server-root', str(server_root), '--state-dir', str(directory), '--url', url],
                                  cwd=server_root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, creationflags=DETACHED)
        event(directory, event='recovery_requested', runner_pid=runner.pid, attempt=failures)
        deadline = time.monotonic() + startup_wait
        while time.monotonic() < deadline:
            observed = probe(url)
            if observed['status'] == 'healthy':
                observed.update(status='recovered', failures=0, checked_at=now(), runner_pid=runner.pid)
                save(state_path, observed)
                event(directory, event='recovery_completed', **observed)
                return observed
            if runner.poll() is not None:
                break
            time.sleep(.25)
        result.update(status='recovery_failed', runner_pid=runner.pid)
        save(state_path, result)
        event(directory, event='recovery_failed', **result)
        return result
    finally:
        lock.close()


def check_result(directory, path, result):
    result['checked_at'] = now()
    save(path, result)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--server-root', type=Path, default=DEFAULT_SERVER)
    parser.add_argument('--state-dir', type=Path, default=ROOT / 'runs' / 'server-watchdog')
    parser.add_argument('--url', default='http://127.0.0.1:8765/health')
    parser.add_argument('--run-server', action='store_true')
    args = parser.parse_args()
    parsed = urlparse(args.url)
    if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port:
        parser.error('Only explicit loopback HTTP ports are allowed')
    args.state_dir.mkdir(parents=True, exist_ok=True)
    if args.run_server:
        return run_server(args.server_root, args.state_dir)
    try:
        result = check(args.server_root, args.state_dir, args.url)
    except Exception as exc:
        event(args.state_dir, event='watchdog_error', error=type(exc).__name__)
        return 1
    if sys.stdout is not None:
        print(json.dumps(result, ensure_ascii=False))
    return 0 if result['status'] in {'healthy', 'recovered', 'already_running'} else 1


if __name__ == '__main__':
    raise SystemExit(main())
