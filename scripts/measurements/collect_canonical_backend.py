"""Hosted opt-in collection measurement; preserves canonical config and failures."""
import datetime
import faulthandler
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


def main():
    assert os.environ.get('ATOM_RUN_CANONICAL_COLLECTION') == '1'
    assert os.environ.get('TESTING') == '1'
    assert os.environ.get('PYTHON_DOTENV_DISABLED') == '1'
    repo = Path(__file__).resolve().parents[2]
    assert Path.cwd() == repo / 'backend'
    scratch = Path(os.environ['ATOM_COLLECTION_SCRATCH']).resolve()
    temp = Path(os.environ.get('RUNNER_TEMP', tempfile.gettempdir())).resolve()
    assert scratch.is_relative_to(temp) and scratch != temp
    assert scratch.name.startswith('atom-canonical-collection-')
    assert os.environ['DATABASE_URL'] == f"sqlite:///{scratch / 'startup.db'}"
    for key in ('ATOM_DATA_DIR', 'ATOM_LANCEDB_PATH', 'ATOM_OFFICE_DIR'):
        assert Path(os.environ[key]).resolve().is_relative_to(scratch)
    assert os.environ['LANCEDB_URI'] == os.environ['ATOM_LANCEDB_PATH']
    output = Path(os.environ['ATOM_COLLECTION_OUTPUT'])
    assert output.resolve().is_relative_to(temp) and not output.exists()
    output.parent.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(repo / 'backend'))
    import pytest
    source = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True).strip()
    args = ['--collect-only', '-q', '-p', 'no:cacheprovider', '-p', 'tests.controlled_network_guard', '-p', 'pytest_asyncio.plugin', '-p', 'pytest_timeout',
            '-p', 'anyio.pytest_plugin', '-p', 'pytest_freezegun', '-p', 'pytest_repeat',
            '--basetemp', str(scratch / 'cases')]
    result = {'schema': 'canonical-backend-collection-v1', 'source_prefix': source[:12],
              'python': platform.python_version(), 'platform': platform.platform(),
              'command': ['python', 'scripts/measurements/collect_canonical_backend.py'],
              'requested_pytest_args': list(args), 'pytest_args': args, 'config_path': 'backend/pytest.ini',
              'configured_addopts': None, 'configured_testpaths': None,
              'collection_finished': False, 'session_finished': False, 'test_bodies_started': 0,
              'collection_errors': [], 'internal_errors': [], 'deselected_nodeids': [], 'items': [],
              'exit_code': None, 'complete_without_errors': False,
              'claim_85000_functions_verified': False,
              'scope': 'Canonical backend config with all existing ignores/deselections preserved; Python transport guard and plugin autoload disabled; collection, not test execution/performance/whole-app proof.'}
    def persist():
        pending = output.with_suffix('.tmp')
        pending.write_text(json.dumps(result, indent=2) + '\n')
        pending.replace(output)
    class Observe:
        def pytest_configure(self, config):
            assert config.option.collectonly is True
            result['configured_addopts'] = config.getini('addopts')
            result['configured_testpaths'] = config.getini('testpaths')
            result['loaded_plugin_names'] = sorted(str(name) for name, plugin in config.pluginmanager.list_name_plugin() if plugin is not None)
            persist()
        def pytest_collectstart(self, collector):
            # Retain import progress independently of pytest output capture.
            # A terminal timeout can happen before a collection report exists.
            if isinstance(collector, pytest.Module):
                progress = output.with_name('collection-progress.jsonl')
                with progress.open('a', encoding='utf-8') as log:
                    log.write(json.dumps({
                        'at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        'module': collector.nodeid,
                    }) + '\n')

        def pytest_collectreport(self, report):
            if report.failed:
                result['collection_errors'].append({'nodeid': report.nodeid, 'diagnostic': str(report.longrepr)})
                persist()
        def pytest_internalerror(self, excrepr, excinfo):
            result['internal_errors'].append(str(excrepr))
            persist()
        def pytest_deselected(self, items):
            result['deselected_nodeids'].extend(item.nodeid for item in items)
        def pytest_collection_finish(self, session):
            result['collection_finished'] = True
            for item in session.items:
                try: path = str(Path(item.path).resolve().relative_to(repo))
                except ValueError: path = str(item.path)
                original = getattr(item, 'originalname', None)
                cls = getattr(item, 'cls', None)
                result['items'].append({'nodeid': item.nodeid, 'path': path,
                    'item_type': type(item).__name__, 'original_function_name': original,
                    'class_qualname': getattr(cls, '__qualname__', None)})
            persist()
        def pytest_runtest_setup(self, item):
            result['test_bodies_started'] += 1
            persist()
            raise AssertionError('Collection-only measurement must never run test bodies')
        def pytest_sessionfinish(self, session, exitstatus):
            result['session_finished'] = True
            result['exit_code'] = int(exitstatus)
            persist()
    persist()
    # Record where discovery is spending time before the hosted job limit.
    with output.with_name('collection-watchdog.log').open('x') as watchdog:
        faulthandler.dump_traceback_later(600, repeat=True, file=watchdog)
        try:
            exit_code = int(pytest.main(args, plugins=[Observe()]))
            result['exit_code'] = exit_code
            unique_functions = {(i['path'], i['class_qualname'], i['original_function_name'])
                                for i in result['items'] if i['original_function_name']}
            result['collected_items'] = len(result['items'])
            result['unique_function_identities'] = len(unique_functions)
            result['complete_without_errors'] = (exit_code == 0 and result['collection_finished']
                and result['session_finished'] and not result['collection_errors'] and not result['internal_errors']
                and result['test_bodies_started'] == 0)
            result['claim_85000_functions_verified'] = (result['complete_without_errors']
                and len(unique_functions) >= 85000)
            return exit_code
        finally:
            faulthandler.cancel_dump_traceback_later()
            result['finished_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            persist()


if __name__ == '__main__':
    raise SystemExit(main())
