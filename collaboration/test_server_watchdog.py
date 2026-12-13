"""Real process recovery on an isolated loopback port, without the production DB."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import server_watchdog as watchdog


class RecoveryTest(unittest.TestCase):
    def test_exit_recovery_logs_and_healthy_idempotence(self):
        with tempfile.TemporaryDirectory(prefix='context-link-recovery-') as temporary:
            root = Path(temporary)
            package = root / 'context_link'
            package.mkdir()
            (package / '__init__.py').write_text('')
            with socket.socket() as reserve:
                reserve.bind(('127.0.0.1', 0))
                port = reserve.getsockname()[1]
            # This isolated package has no access to production modules or database.
            (package / '__main__.py').write_text(f'''
from http.server import HTTPServer, BaseHTTPRequestHandler
import os, json
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/stop':
            os._exit(23)
        self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps({{"ok":True,"chain":{{"ok":True,"record_count":0}}}}).encode())
HTTPServer(('127.0.0.1', {port}), Handler).serve_forever()
''', encoding='utf-8')
            state_dir = root / 'state'
            url = f'http://127.0.0.1:{port}/health'
            spawned = []
            try:
                first = watchdog.check(root, state_dir, url, startup_wait=8, retry_seconds=0)
                self.assertEqual(first['status'], 'recovered')
                original = watchdog.read(state_dir / 'runner-state.json')
                spawned.append(original['server_pid'])
                second = watchdog.check(root, state_dir, url, startup_wait=8, retry_seconds=0)
                self.assertEqual(second['status'], 'healthy')
                self.assertEqual(watchdog.read(state_dir / 'runner-state.json')['server_pid'], original['server_pid'])
                try:
                    watchdog.build_opener(watchdog.ProxyHandler({})).open(url.replace('/health', '/stop'), timeout=2)
                except Exception:
                    pass
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and watchdog.read(state_dir / 'runner-state.json')['status'] != 'exited':
                    time.sleep(.1)
                ended = watchdog.read(state_dir / 'runner-state.json')
                self.assertEqual(ended['returncode'], 23)
                self.assertTrue(Path(ended['log']).exists())
                recovered = watchdog.check(root, state_dir, url, startup_wait=8, retry_seconds=0)
                self.assertEqual(recovered['status'], 'recovered')
                latest = watchdog.read(state_dir / 'runner-state.json')
                spawned.append(latest['server_pid'])
                self.assertNotEqual(latest['server_pid'], original['server_pid'])
            finally:
                try:
                    watchdog.build_opener(watchdog.ProxyHandler({})).open(url.replace('/health', '/stop'), timeout=2)
                except Exception:
                    pass
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    try:
                        lock = watchdog.Lock(state_dir / 'runner.lock')
                        lock.close()
                        break
                    except BlockingIOError:
                        time.sleep(.1)

    def test_unhealthy_listener_is_preserved(self):
        from http.server import HTTPServer, BaseHTTPRequestHandler
        import threading
        class BadHealth(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200); self.end_headers()
                self.wfile.write(b'{"ok":true,"chain":{"ok":false}}')
        server = HTTPServer(('127.0.0.1', 0), BadHealth)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                result = watchdog.check(Path(directory), Path(directory), f'http://127.0.0.1:{server.server_port}/health')
                self.assertEqual(result['status'], 'degraded')
                self.assertFalse((Path(directory) / 'runner-state.json').exists())
        finally:
            server.shutdown(); server.server_close(); thread.join()


if __name__ == '__main__':
    unittest.main()
