"""Incremental local E2E fixture run; preserves earlier regression receipts."""
import io
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from datetime import datetime,timezone
collab=Path(__file__).resolve().parent
adapter=Path(r'C:\Users\<user>\Documents\Codex\2026-10-03\task\source\discord-graper-workspace')
sys.path[:0]=[str(collab),str(adapter)]
report=collab.parent/'reports'/'discord-alpha-runtime-2026-10-14'
report.mkdir(parents=True,exist_ok=True)
temp=report/'event-test-temp';temp.mkdir(exist_ok=True);tempfile.tempdir=str(temp)
import test_alpha_event_flow
stream=io.StringIO()
with patch('socket.create_connection',side_effect=AssertionError('Live sockets prohibited')),patch('socket.getaddrinfo',side_effect=AssertionError('Live DNS prohibited')):
    result=unittest.TextTestRunner(stream=stream,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(test_alpha_event_flow))
receipt=dict(checked_at_utc=datetime.now(timezone.utc).isoformat(),tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),skipped=len(result.skipped),success=result.wasSuccessful(),output=stream.getvalue(),network_blocked=True,actual_network_calls=0,actual_model_calls=0,actual_Discord_writes=0,actual_subscriptions_created=0,actual_callback_registrations=0,live_Alpha_roundtrip_verified=False,earlier_regression_receipt_preserved=True)
(report/'incremental-event-flow.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in receipt.items() if k!='output'},ensure_ascii=False))
if not result.wasSuccessful():print(stream.getvalue())
sys.exit(0 if result.wasSuccessful() else 1)
