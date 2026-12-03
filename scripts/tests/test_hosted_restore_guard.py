"""Tiny offline harness admission controls; no application imports or sockets."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT/'scripts/acceptance/hosted_restore_guard'


class HostedRestoreGuardTests(unittest.TestCase):
    def child(self, code, directory, *, missing_parent=False):
        path = Path(directory)/('missing/guard.jsonl' if missing_parent else 'guard.jsonl')
        env = {'PATH':os.environ['PATH'], 'PYTHONPATH':str(GUARD),
               'PYTHONNOUSERSITE':'1', 'PYTHONDONTWRITEBYTECODE':'1',
               'ATOM_RESTORE_GUARD_FILE':str(path)}
        return subprocess.run([sys.executable,'-c',code],env=env,capture_output=True,text=True,timeout=10)

    def test_loopback_delegates_and_external_requests_refuse_without_transport(self):
        with tempfile.TemporaryDirectory(prefix='atom-guard-unit-') as directory:
            result=self.child('''
import os,socket,sitecustomize as guard
from types import SimpleNamespace
assert os.environ.get('ATOM_RESTORE_GUARD_ACTIVE')=='loopback-python-v1'
calls=[]
guard.lookup=lambda host,*args,**kwargs: calls.append(host) or 'delegated'
for host in ['localhost','127.0.0.1','127.0.0.2','::1',None]:
    assert socket.getaddrinfo(host,5432)=='delegated'
assert len(calls)==5
for host in ['example.invalid','192.0.2.1','0.0.0.0','2001:db8::1']:
    try: socket.getaddrinfo(host,443)
    except OSError: pass
    else: raise AssertionError('External DNS was admitted')
assert len(calls)==5
for connect in [guard.guarded_connect,guard.guarded_connect_ex]:
    try: connect(SimpleNamespace(family=socket.AF_INET),('192.0.2.1',443))
    except OSError: pass
    else: raise AssertionError('External connection was admitted')
print('offline guard controls passed')
''',directory)
            self.assertEqual(result.returncode,0,result.stderr)
            loads=[json.loads(line) for line in (Path(directory)/'guard-loads.jsonl').read_text().splitlines()]
            self.assertEqual(len(loads),1)
            blocked=[json.loads(line) for line in (Path(directory)/'guard.jsonl').read_text().splitlines()]
            self.assertEqual(len(blocked),6)

    def test_missing_guard_proof_path_does_not_certify_loaded_guard(self):
        with tempfile.TemporaryDirectory(prefix='atom-guard-unit-') as directory:
            result=self.child("import os; assert os.environ.get('ATOM_RESTORE_GUARD_ACTIVE')=='loopback-python-v1'",directory,missing_parent=True)
            self.assertNotEqual(result.returncode,0)

    def test_failure_diagnostics_keep_only_fixed_labels(self):
        import runpy
        summarize = runpy.run_path(str(ROOT/'scripts/acceptance/current_schema_pg_restore.py'))['command_failure_summary']
        private = b'ERROR: could not resize shared memory segment "private-row": No space left on device; confidential-row-marker'
        result = summarize('pg_restore', 1, private)
        self.assertEqual(result['categories'], ['disk_limit', 'shared_memory_limit'])
        self.assertEqual(result['stderr_bytes'], len(private))
        encoded = json.dumps(result)
        self.assertNotIn('private-row', encoded)
        self.assertNotIn('confidential-row-marker', encoded)
        self.assertEqual(summarize('untrusted-tool', 1, b'unknown secret')['categories'], [])
        self.assertEqual(summarize('untrusted-tool', 1, b'unknown secret')['tool'], 'other')

    def test_catalog_diagnostics_keep_definitions_private_and_stable(self):
        import runpy
        fingerprint = runpy.run_path(str(ROOT/'scripts/acceptance/current_schema_pg_restore.py'))['catalog_fingerprints']
        a = {'object_key':['fixture','one'], 'attributes':{'not_null':True}, 'definition':'private-default-marker', 'extra':'discard-me'}
        b = {'object_key':['fixture','two'], 'attributes':{}, 'definition':None}
        result = fingerprint([a,b])
        self.assertEqual(result, fingerprint([b,a]))
        encoded = json.dumps(result)
        self.assertNotIn('private-default-marker', encoded)
        self.assertNotIn('discard-me', encoded)
        changed = dict(a, definition='different-private-marker')
        self.assertNotEqual(fingerprint([a]), fingerprint([changed]))
        self.assertNotEqual(fingerprint([b]), fingerprint([dict(b, definition='')]))

    def test_check_reconstruction_stabilizes_without_collapsing_changes(self):
        import runpy
        stable = runpy.run_path(str(ROOT/'scripts/acceptance/current_schema_pg_restore.py'))['stable_check_definition']
        original = 'CHECK (status IN (\'pending\'))'
        canonical = 'CHECK (status = \'pending\')'
        result, rounds = stable(original, lambda value: canonical)
        self.assertEqual((result, rounds), (canonical, 2))
        changed = 'CHECK (status = \'different\')'
        self.assertNotEqual(result, stable(changed, lambda value: value)[0])

    def test_check_reconstruction_fails_closed_on_cycles_and_limits(self):
        import runpy
        stable = runpy.run_path(str(ROOT/'scripts/acceptance/current_schema_pg_restore.py'))['stable_check_definition']
        with self.assertRaises(RuntimeError):
            stable('CHECK (a)', lambda value: 'CHECK (b)' if value == 'CHECK (a)' else 'CHECK (a)')
        with self.assertRaises(RuntimeError):
            stable('CHECK (a)', lambda value: value + ' ')
        with self.assertRaises(RuntimeError):
            stable('CHECK (a)', lambda value: None)

    def test_main_harness_refuses_non_hosted_before_creating_paths(self):
        result=subprocess.run([sys.executable,str(ROOT/'scripts/acceptance/current_schema_pg_restore.py')],
            env={'PATH':os.environ['PATH'],'GITHUB_ACTIONS':'false','PYTHONDONTWRITEBYTECODE':'1'},capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,1)
        self.assertEqual(json.loads(result.stdout)['stage'],'preflight')


if __name__=='__main__':
    unittest.main()
