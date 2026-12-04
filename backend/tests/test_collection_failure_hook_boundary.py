"""Actual hook AST, real pytest nodes; no application/service import or send."""
import ast
import builtins
import platform
from pathlib import Path
from types import SimpleNamespace
import traceback

import pytest


def _hook():
    path=Path(__file__).with_name('conftest.py')
    tree=ast.parse(path.read_text())
    node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='pytest_exception_interact')
    filings=[];imports=[]
    class Service:
        def __init__(self,**kwargs):pass
        def file_bug(self,**kwargs):filings.append(kwargs)
    normal_import=builtins.__import__
    def controlled_import(name,*args,**kwargs):
        if name=='tests.bug_discovery.bug_filing_service':
            imports.append(name)
            return SimpleNamespace(BugFilingService=Service)
        return normal_import(name,*args,**kwargs)
    namespace={'pytest':pytest,'platform':platform,'traceback':traceback,
               '__builtins__':{**vars(builtins),'__import__':controlled_import}}
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),namespace)
    return namespace['pytest_exception_interact'],filings,imports


def test_collection_failure_does_not_retry_failed_module_import(tmp_path,request):
    hook,filings,imports=_hook()
    marker=tmp_path/'imported-again'
    module_path=tmp_path/'synthetic_failed_collection_module.py'
    module_path.write_text('from pathlib import Path\nimport pytest\n'
        f'Path({str(marker)!r}).write_text("unexpected collector re-import")\n'
        'pytest.fail("synthetic failed collection import",pytrace=False)\n')
    module=pytest.Module.from_parent(request.session,path=module_path)
    hook(module,SimpleNamespace(excinfo=None),SimpleNamespace(when='collect',failed=True))
    assert not marker.exists(),'The diagnostic hook must not retry importing a failed collector'
    assert filings==imports==[],'No bug-filing service is imported or called for collection'


def test_non_item_node_skips_bug_filing(request):
    hook,filings,imports=_hook()
    hook(request.session,SimpleNamespace(excinfo=None),SimpleNamespace(when='call',failed=True))
    assert filings==imports==[]


class _Item(pytest.Item):
    def runtest(self):raise AssertionError('Synthetic item must never execute')


@pytest.mark.parametrize('phase',['setup','call','teardown'])
def test_real_failed_discovery_item_keeps_bug_filing(request,monkeypatch,phase):
    hook,filings,imports=_hook()
    monkeypatch.setenv('GITHUB_TOKEN','synthetic')
    monkeypatch.setenv('GITHUB_REPOSITORY','synthetic/repo')
    def original():pass
    original.pytestmark=[SimpleNamespace(name='discovery')]
    item=_Item.from_parent(request.session,name='synthetic-discovery')
    item.obj=original;item.lineno=1
    hook(item,SimpleNamespace(excinfo=None),SimpleNamespace(when=phase,failed=True))
    assert len(imports)==len(filings)==1
    assert filings[0]['test_name']=='synthetic-discovery'
    assert filings[0]['metadata']['test_type']=='discovery'


def test_ordinary_failed_item_does_not_file_a_bug(request,monkeypatch):
    hook,filings,imports=_hook()
    monkeypatch.setenv('GITHUB_TOKEN','synthetic')
    monkeypatch.setenv('GITHUB_REPOSITORY','synthetic/repo')
    def original():pass
    item=_Item.from_parent(request.session,name='ordinary-failure');item.obj=original
    hook(item,SimpleNamespace(excinfo=None),SimpleNamespace(when='call',failed=True))
    assert filings==[]
