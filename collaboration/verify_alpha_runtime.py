"""Project-local isolated regression runner; never invokes live transports."""
import importlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone

COLLAB = Path(__file__).resolve().parent
ADAPTER = Path(r'C:\Users\<user>\Documents\Codex\2026-10-03\task\source\discord-graper-workspace')
sys.path[:0] = [str(COLLAB), str(ADAPTER), str(ADAPTER/'tests')]
REPORT = COLLAB.parent/'reports'/'discord-alpha-runtime-2026-10-14'
REPORT.mkdir(parents=True, exist_ok=True)
temporary = REPORT/'test-temp'
temporary.mkdir(exist_ok=True)
tempfile.tempdir = str(temporary)
modules = ['test_meeting_records','test_adapter','test_bridge','test_runtime_safety','test_task_threads','test_alpha_receiver','test_alpha_route']
loaded = [importlib.import_module(m) for m in modules]
artifacts = importlib.import_module('test_adapter').ToolsArtifactsTests
original = artifacts.test_attachment_scope_and_manifest
def platform_test(self):
    try: original(self)
    except OSError as error:
        if getattr(error,'winerror',None) == 1314:
            self.skipTest('Windows symlink privilege unavailable; symlink rejection unverified')
        raise
artifacts.test_attachment_scope_and_manifest = platform_test
stream = io.StringIO()
suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(m) for m in loaded)
result = unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
report = dict(verified_at_utc=datetime.now(timezone.utc).isoformat(), project=str(COLLAB.parent),
              adapter_dependency=str(ADAPTER), tests=result.testsRun, failures=len(result.failures),
              errors=len(result.errors), skipped=len(result.skipped), success=result.wasSuccessful(),
              modules=modules, output=stream.getvalue(), live_Discord_calls=0,
              live_model_calls=0, MCP_capture_calls=0, Alpha_response_verified=False)
(REPORT/'project-regression.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k != 'output'},ensure_ascii=False))
if not result.wasSuccessful(): print(stream.getvalue())
sys.exit(0 if result.wasSuccessful() else 1)
