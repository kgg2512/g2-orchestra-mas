"""Exercise real Windows task recovery using a fake server, random port and no DB."""
import json
from pathlib import Path
import socket
import subprocess
import time
from datetime import datetime, timezone
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parent
stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
fixture = ROOT / 'runs' / ('scheduled-recovery-' + stamp)
fixture.mkdir(parents=True)
package = fixture / 'context_link'
package.mkdir()
(package / '__init__.py').write_text('')
with socket.socket() as reserve:
    reserve.bind(('127.0.0.1', 0))
    port = reserve.getsockname()[1]
(package / '__main__.py').write_text(f'''
from http.server import HTTPServer, BaseHTTPRequestHandler
import json,os
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/stop': os._exit(23)
        self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps({{"ok":True,"chain":{{"ok":True,"record_count":0}}}}).encode())
HTTPServer(('127.0.0.1',{port}),Handler).serve_forever()
''', encoding='utf-8')
url = f'http://127.0.0.1:{port}/health'
task_name = 'Context Link isolated recovery ' + stamp
state_dir = fixture / 'state'


def quoted(value):
    return "'" + str(value).replace("'", "''") + "'"


def ps(script):
    path = fixture / 'action.ps1'
    path.write_text(script, encoding='utf-8-sig')
    result = subprocess.run(['powershell.exe', '-NoProfile', '-WindowStyle', 'Hidden', '-File', str(path)],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout.strip()


def status():
    path = state_dir / 'runner-state.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def healthy():
    try:
        with build_opener(ProxyHandler({})).open(url, timeout=5) as response:
            return json.loads(response.read())['ok'] is True
    except Exception:
        return False


def stop():
    try:
        build_opener(ProxyHandler({})).open(url.replace('/health', '/stop'), timeout=5)
    except Exception:
        pass


receipt = {'fixture': str(fixture), 'port': port, 'task': task_name, 'production_database_used': False}
try:
    arguments = f'"{ROOT / "server_watchdog.py"}" --server-root "{fixture}" --state-dir "{state_dir}" --url "{url}"'
    ps(f"""$ErrorActionPreference='Stop'
$action=New-ScheduledTaskAction -Execute 'C:\\Python314\\pythonw.exe' -Argument {quoted(arguments)} -WorkingDirectory {quoted(fixture)}
$trigger=New-ScheduledTaskTrigger -Once -At (Get-Date).AddSeconds(35) -RepetitionInterval (New-TimeSpan -Minutes 1)
$principal=(Get-ScheduledTask -TaskName 'Context Link').Principal
$settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
Register-ScheduledTask -TaskName {quoted(task_name)} -Action $action -Trigger $trigger -Principal $principal -Settings $settings | Out-Null
Start-ScheduledTask -TaskName {quoted(task_name)}
""")
    deadline=time.monotonic()+25
    while time.monotonic()<deadline and not healthy(): time.sleep(.25)
    assert healthy(), 'initial scheduled startup failed'
    original=status()
    receipt['first_server_pid']=original['server_pid']
    # The one-shot task must finish while its detached server remains healthy.
    time.sleep(2)
    receipt['first_task_state']=ps(f"(Get-ScheduledTask -TaskName {quoted(task_name)}).State.ToString()")
    assert receipt['first_task_state']=='Ready' and healthy(), 'server did not outlive scheduled action'
    print(json.dumps({'stage':'initial_task_completed_server_survived','receipt':str(fixture/'receipt.json') }),flush=True)
    stop()
    deadline=time.monotonic()+10
    while time.monotonic()<deadline and status().get('status')!='exited': time.sleep(.1)
    receipt['exit_code']=status().get('returncode')
    assert receipt['exit_code']==23, 'runner did not capture child exit'
    # No manual second task launch: recovery must come from its time trigger.
    deadline=time.monotonic()+75
    while time.monotonic()<deadline:
        if healthy() and status().get('server_pid')!=original['server_pid']: break
        time.sleep(.5)
    assert healthy() and status()['server_pid']!=original['server_pid'], 'automatic scheduled recovery failed'
    receipt.update(second_server_pid=status()['server_pid'], automatic_recovery=True, status='passed')
    print(json.dumps(receipt),flush=True)
except Exception as exc:
    receipt.update(status='failed',error=str(exc))
    raise
finally:
    stop()
    deadline=time.monotonic()+10
    while time.monotonic()<deadline and status().get('status')=='running': time.sleep(.1)
    ps(f"Unregister-ScheduledTask -TaskName {quoted(task_name)} -Confirm:$false -ErrorAction SilentlyContinue")
    (fixture/'receipt.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
