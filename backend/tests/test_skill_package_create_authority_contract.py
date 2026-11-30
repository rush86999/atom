"""Synthetic public API only; owned scratch DB/files and no provider calls."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session
from tests.test_skill_package_delete_truth import scratch
from core.models import User, AuditLog
from core.auth import get_current_user
from core.database import get_db
from api.admin import skill_routes

@pytest.mark.parametrize("change", [None, {"is_active":False}, {"role":"member"}, {"tenant_id":"moved-account"}, {"workspace_id":"moved-workspace"}, {"status":"suspended"}])
def test_public_package_creation_claims_current_actor(scratch, monkeypatch, change):
    db, admin, peer, root, engine = scratch
    monkeypatch.setenv("ATOM_SECURITY_ENABLE_LLM_SCAN", "false")
    app=FastAPI();app.include_router(skill_routes.router)
    app.dependency_overrides[get_current_user]=lambda:admin
    app.dependency_overrides[get_db]=lambda:db
    def scan(self, content):
        if change:
            with Session(engine) as other:
                other.execute(update(User).where(User.id==admin.id).values(**change));other.commit()
        return []
    monkeypatch.setattr(skill_routes.StaticAnalyzer,"__init__",lambda self:None)
    monkeypatch.setattr(skill_routes.StaticAnalyzer,"scan_content",scan)
    with TestClient(app) as client:
        response=client.post("/api/admin/skills/",json={"name":"authority-probe","description":"Synthetic bounded package","instructions":"Read supplied data.","capabilities":[],"scripts":{"read.py":"value = 1"}})
    published=root/"t-a"/"skills"/"authority-probe"
    if change:
        with Session(engine) as fresh:
            actual=fresh.get(User, admin.id)
            assert all(getattr(actual,key)==value for key,value in change.items())
        assert response.status_code in (403,409), (response.status_code,response.json(),published.exists())
        assert not published.exists()
    else:
        assert response.status_code==200,response.text
        assert published.is_dir()


from types import SimpleNamespace
import json
from pathlib import Path
from unittest.mock import patch
from core import skill_package_delete_service as lifecycle
from core import skill_builder_service as builder_module


@pytest.fixture
def public_create(scratch, monkeypatch):
    db, admin, peer, root, engine = scratch
    monkeypatch.setenv("ATOM_SECURITY_ENABLE_LLM_SCAN", "false")
    monkeypatch.setattr(skill_routes.StaticAnalyzer, "__init__", lambda self: None)
    scans = []
    monkeypatch.setattr(skill_routes.StaticAnalyzer, "scan_content", lambda self, content: scans.append(content) or [])
    app = FastAPI(); app.include_router(skill_routes.router)
    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, db=db, admin=admin, root=root, engine=engine,
            package=root/"t-a"/"skills"/"authority-probe", scans=scans,
            body={"name":"authority-probe", "description":"Synthetic package",
                  "instructions":"SYNTHETIC_SOURCE_MATERIAL", "capabilities":[],
                  "scripts":{"read.py":"value = 1"}})


def create(world, operation="one", **changes):
    return world.client.post("/api/admin/skills/", params={"operation_id":operation},
                             json={**world.body, **changes})


def test_create_receipt_and_exact_material_are_durable(public_create):
    w = public_create
    response = create(w)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["verification"]["status"] == "verified"
    assert (w.package/"read.py").read_text() == "value = 1"
    with Session(w.engine) as fresh:
        row = fresh.query(AuditLog).one()
        assert row.action == "skill_package_created" and row.success
        assert row.id == response.json()["data"]["operation_id"]
        assert "SYNTHETIC_SOURCE_MATERIAL" not in row.metadata_json
        assert "value = 1" not in row.metadata_json


def test_same_operation_replay_never_rescans_or_republishes(public_create, monkeypatch):
    w=public_create
    assert create(w).status_code == 200
    inode = w.package.stat().st_ino
    scans = list(w.scans)
    def forbidden(*args, **kwargs): raise AssertionError("Replay must not publish")
    monkeypatch.setattr(skill_routes.skill_builder_service, "create_skill_package", forbidden)
    again = create(w)
    assert again.status_code == 200, again.text
    assert again.json()["data"]["verification"]["status"] == "already_applied"
    assert w.package.stat().st_ino == inode and w.scans == scans
    with Session(w.engine) as fresh: assert fresh.query(AuditLog).count() == 1


def test_changed_material_operation_conflicts_without_overwriting(public_create):
    w=public_create; assert create(w).status_code == 200
    again=create(w, scripts={"read.py":"value = 2"})
    assert again.status_code == 409, again.text
    assert (w.package/"read.py").read_text() == "value = 1"


def test_copied_same_content_generation_is_not_original(public_create, tmp_path):
    import shutil
    w=public_create; assert create(w).status_code == 200
    retained=tmp_path/"original-generation"; w.package.rename(retained)
    shutil.copytree(retained, w.package)
    assert w.package.stat().st_ino != retained.stat().st_ino
    again=create(w)
    assert again.status_code == 503, again.text
    assert (w.package/"read.py").read_text() == "value = 1"


def test_deleted_package_is_not_recreated_by_original_operation(public_create):
    w=public_create; assert create(w).status_code == 200
    deleted=w.client.delete("/api/admin/skills/authority-probe", params={"operation_id":"remove"})
    assert deleted.status_code == 200, deleted.text
    assert not w.package.exists()
    again=create(w)
    assert again.status_code == 503, again.text
    assert not w.package.exists()


@pytest.mark.parametrize("commit_number,after", [(1, True), (2, False), (2, True)])
def test_lost_confirmation_preserves_original_and_reconciles_without_republish(public_create, monkeypatch, commit_number, after):
    w=public_create; original=Session.commit; count=[0]
    def lose(db):
        count[0]+=1
        if count[0] == commit_number:
            if after: original(db)
            raise RuntimeError("SYNTHETIC_PRIVATE_CONFIRMATION")
        return original(db)
    with monkeypatch.context() as scoped:
        scoped.setattr(Session, "commit", lose)
        response=create(w)
    assert response.status_code == 503, response.text
    assert "SYNTHETIC_PRIVATE_CONFIRMATION" not in response.text
    assert response.json()["detail"]["verification"]["replay"] == "do_not_repeat"
    if commit_number == 1:
        assert not w.package.exists()
        assert create(w).status_code == 503
        assert not w.package.exists()
    else:
        assert w.package.is_dir(); inode=w.package.stat().st_ino
        def forbidden(*args, **kwargs): raise AssertionError("Recovery must not publish")
        monkeypatch.setattr(skill_routes.skill_builder_service, "create_skill_package", forbidden)
        again=create(w)
        assert again.status_code == 200, again.text
        assert again.json()["data"]["verification"]["status"] == "already_applied"
        assert w.package.stat().st_ino == inode


def test_postcommit_readback_failure_remains_committed(public_create, monkeypatch):
    w=public_create; original=lifecycle._creation_read_receipt; count=[0]
    def fail(db, expected):
        count[0]+=1
        if count[0] == 2: raise RuntimeError("SYNTHETIC_PRIVATE_READBACK")
        return original(db, expected)
    monkeypatch.setattr(lifecycle, "_creation_read_receipt", fail)
    response=create(w)
    assert response.status_code == 503, response.text
    v=response.json()["detail"]["verification"]
    assert v["status"] == "committed_unverified" and v["effect"] == "committed"
    assert "SYNTHETIC_PRIVATE_READBACK" not in response.text
    assert w.package.is_dir()


def test_authority_changed_during_final_readback_cannot_certify(public_create, monkeypatch):
    w=public_create; original=lifecycle._creation_owned; count=[0]
    def changed(builder, expected):
        count[0]+=1
        if count[0] == 2:
            with Session(w.engine) as peer:
                peer.execute(update(User).where(User.id==w.admin.id).values(is_active=False));peer.commit()
        return original(builder, expected)
    monkeypatch.setattr(lifecycle, "_creation_owned", changed)
    response=create(w)
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["verification"]["effect"] == "committed"
    assert w.package.is_dir()


def test_authority_change_immediately_before_publication_rolls_back_intent(public_create, monkeypatch):
    w=public_create; original=skill_routes.skill_builder_service.create_skill_package
    def changed(*args, **kwargs):
        before=kwargs["publication_guard"]
        def guard(stage, destination):
            with Session(w.engine) as peer:
                peer.execute(update(User).where(User.id==w.admin.id).values(is_active=False));peer.commit()
            before(stage, destination)
        return original(*args, **{**kwargs, "publication_guard":guard})
    monkeypatch.setattr(skill_routes.skill_builder_service, "create_skill_package", changed)
    response=create(w)
    assert response.status_code == 409, response.text
    assert not w.package.exists()
    with Session(w.engine) as fresh:
        assert not fresh.get(User,w.admin.id).is_active
        assert fresh.query(AuditLog).count() == 0


def test_staging_failure_is_confirmed_no_effect_with_no_receipt(public_create, monkeypatch):
    w=public_create; original=Path.write_text
    def fail(path, *args, **kwargs):
        if path.name == "SKILL.md": raise OSError("SYNTHETIC_PRIVATE_WRITE")
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path, "write_text", fail)
    response=create(w)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["verification"]["effect"] == "none"
    assert not w.package.exists() and "SYNTHETIC_PRIVATE_WRITE" not in response.text
    with Session(w.engine) as fresh: assert fresh.query(AuditLog).count() == 0


def test_reserved_publication_marker_is_refused_before_effect(public_create):
    w=public_create; response=create(w, scripts={".ATOM-PUBLICATION.JSON":"not-proof"})
    assert response.status_code == 422, response.text
    assert not w.package.exists()
    with Session(w.engine) as fresh: assert fresh.query(AuditLog).count() == 0


def test_exclusive_publication_preserves_existing_empty_peer(tmp_path):
    source=tmp_path/"stage"; source.mkdir();(source/"SKILL.md").write_text("source")
    target=tmp_path/"peer"; target.mkdir(); inode=target.stat().st_ino
    with pytest.raises(FileExistsError): builder_module._publish_exclusive(source,target)
    assert target.stat().st_ino == inode and list(target.iterdir()) == []
    assert (source/"SKILL.md").read_text() == "source"


def test_verified_replay_is_read_only(public_create):
    from sqlalchemy import event
    w=public_create; assert create(w).status_code == 200
    writes=[]
    def observe(connection,cursor,statement,parameters,context,executemany):
        if statement.lstrip().split(None,1)[0].upper() in {"INSERT","UPDATE","DELETE","REPLACE"}: writes.append(statement)
    event.listen(w.engine,"before_cursor_execute",observe)
    try: response=create(w)
    finally: event.remove(w.engine,"before_cursor_execute",observe)
    assert response.status_code == 200,response.text
    assert writes == []


def test_internal_publication_proof_is_not_a_user_script(public_create):
    w=public_create; assert create(w).status_code == 200
    response=w.client.get("/api/admin/skills/")
    assert response.status_code == 200,response.text
    assert lifecycle._PUBLICATION_MARKER not in response.text


@pytest.mark.parametrize("flushed",[False,True])
def test_caller_edits_survive_creation_without_being_committed(public_create,flushed):
    import asyncio
    from core.skill_builder_service import SkillMetadata
    w=public_create
    w.admin.first_name="Pending caller-owned name"
    if flushed: w.db.flush()
    result=asyncio.run(lifecycle.create_skill_package_verified(w.db,actor=w.admin,
        metadata=SkillMetadata(name="caller-probe",description="Synthetic",instructions="Read data"),
        scripts={"read.py":"value = 1"},operation_id="caller"))
    if flushed:
        assert result["error_code"] == "CALLER_TRANSACTION_OWNED"
        assert not (w.root/"t-a"/"skills"/"caller-probe").exists()
    else:
        assert result["status"] == "verified",result
        assert w.admin in w.db.dirty
    with Session(w.engine) as fresh:
        assert fresh.get(User,w.admin.id).first_name != "Pending caller-owned name"
    w.db.commit()
    with Session(w.engine) as fresh: assert fresh.get(User,w.admin.id).first_name == "Pending caller-owned name"


def test_confirmed_initial_transaction_rollback_is_no_effect(public_create,monkeypatch):
    from sqlalchemy.exc import IntegrityError
    w=public_create
    def refuse(db): raise IntegrityError("synthetic",{},Exception("SYNTHETIC_PRIVATE_CONSTRAINT"))
    with monkeypatch.context() as scoped:
        scoped.setattr(Session,"commit",refuse)
        response=create(w)
    assert response.status_code == 409,response.text
    v=response.json()["detail"]["verification"]
    assert v["effect"] == "none" and v["status"] == "not_applied"
    assert not w.package.exists() and "SYNTHETIC_PRIVATE_CONSTRAINT" not in response.text
    with Session(w.engine) as fresh: assert fresh.query(AuditLog).count() == 0


def test_integrity_error_after_publication_never_claims_none(public_create,monkeypatch):
    from sqlalchemy.exc import IntegrityError
    w=public_create; original=Session.execute
    def refuse(db, statement, *args, **kwargs):
        if w.package.exists() and getattr(statement,"is_update",False) and getattr(statement,"table",None) is not None and statement.table.name == AuditLog.__tablename__:
            raise IntegrityError("synthetic",{},Exception("SYNTHETIC_PRIVATE_CONSTRAINT"))
        return original(db,statement,*args,**kwargs)
    with monkeypatch.context() as scoped:
        scoped.setattr(Session,"execute",refuse)
        response=create(w)
    assert response.status_code == 503,response.text
    v=response.json()["detail"]["verification"]
    assert v["effect"] == "committed" and v["status"] == "committed_unverified"
    assert w.package.is_dir() and "SYNTHETIC_PRIVATE_CONSTRAINT" not in response.text
    again=create(w)
    assert again.status_code == 200,again.text


def test_rename_confirmation_failure_can_be_proved_by_exact_readback(public_create,monkeypatch):
    w=public_create; original=builder_module._publish_exclusive
    def lose(source,destination):
        original(source,destination)
        raise OSError("SYNTHETIC_PRIVATE_RENAME_CONFIRMATION")
    monkeypatch.setattr(builder_module,"_publish_exclusive",lose)
    response=create(w)
    assert response.status_code == 200,response.text
    assert response.json()["data"]["verification"]["status"] == "verified"
    assert "SYNTHETIC_PRIVATE_RENAME_CONFIRMATION" not in response.text


@pytest.mark.parametrize("filename",["plain.py","café.py"])
def test_script_bytes_preserve_unicode_and_crlf(public_create,filename):
    w=public_create; source="label = 'é €'\r\n"
    response=create(w,scripts={filename:source})
    assert response.status_code == 200,response.text
    assert (w.package/filename).read_bytes() == source.encode("utf-8")


def original_operation(w, *, reconcile=False, operation="one"):
    url=f"/api/admin/skills/operations/{operation}"
    return w.client.post(url+"/reconcile") if reconcile else w.client.get(url)


def test_original_get_is_read_only_and_binds_actor_and_requested_name(public_create):
    from sqlalchemy import event
    w=public_create; assert create(w).status_code == 200
    writes=[]
    def observe(connection,cursor,statement,parameters,context,executemany):
        if statement.lstrip().split(None,1)[0].upper() in {"INSERT","UPDATE","DELETE","REPLACE"}:writes.append(statement)
    event.listen(w.engine,"before_cursor_execute",observe)
    try:response=original_operation(w)
    finally:event.remove(w.engine,"before_cursor_execute",observe)
    assert response.status_code == 200,response.text
    data=response.json()["data"]
    assert data["actor_id"] == w.admin.id
    assert data["requested_name"] == w.body["name"]
    assert data["operation_id"] == "skill-package:create:one"
    assert writes == []


def test_original_get_survives_unrelated_actor_email_change(public_create):
    w=public_create; assert create(w).status_code == 200
    with Session(w.engine) as peer:
        peer.execute(update(User).where(User.id==w.admin.id).values(email="changed@example.invalid"));peer.commit()
    response=original_operation(w)
    assert response.status_code == 200,response.text


def test_original_missing_or_foreign_is_unknown_before_disk_access(public_create,monkeypatch):
    w=public_create; assert create(w).status_code == 200
    def forbidden(*args,**kwargs):raise AssertionError("Unowned operation cannot access package paths")
    monkeypatch.setattr(skill_routes.skill_builder_service,"package_dir",forbidden)
    response=original_operation(w,operation="missing")
    assert response.status_code == 404,response.text
    assert response.json()["detail"]["verification"]["effect"] == "unknown"
    with Session(w.engine) as peer:other=peer.get(User,"u-admin-b")
    w.client.app.dependency_overrides[get_current_user]=lambda:other
    response=original_operation(w)
    assert response.status_code == 404,response.text
    assert response.json()["detail"]["verification"]["effect"] == "unknown"
    assert "authority-probe" not in response.text


def test_pending_original_can_finalize_without_scanning_or_publication(public_create,monkeypatch):
    from sqlalchemy import event
    w=public_create; original=Session.commit; count=[0]
    def lose(db):
        count[0]+=1
        if count[0]==2:raise RuntimeError("SYNTHETIC_PRIVATE_CONFIRMATION")
        return original(db)
    with monkeypatch.context() as scope:
        scope.setattr(Session,"commit",lose)
        assert create(w).status_code == 503
    inode=w.package.stat().st_ino
    def forbidden(*args,**kwargs):raise AssertionError("Recovery cannot scan or publish")
    monkeypatch.setattr(skill_routes.skill_builder_service,"create_skill_package",forbidden)
    monkeypatch.setattr(skill_routes.StaticAnalyzer,"scan_content",forbidden)
    writes=[]
    def observe(connection,cursor,statement,parameters,context,executemany):
        if statement.lstrip().split(None,1)[0].upper() in {"INSERT","UPDATE","DELETE","REPLACE"}:writes.append(statement)
    event.listen(w.engine,"before_cursor_execute",observe)
    try:pending=original_operation(w)
    finally:event.remove(w.engine,"before_cursor_execute",observe)
    assert pending.status_code == 503,pending.text
    assert pending.json()["detail"]["can_reconcile"] is True and writes == []
    response=original_operation(w,reconcile=True)
    assert response.status_code == 200,response.text
    assert response.json()["data"]["verification"]["status"] == "already_applied"
    assert w.package.stat().st_ino == inode
    with Session(w.engine) as fresh:
        rows=fresh.query(AuditLog).all();assert len(rows)==1 and rows[0].success


def test_original_tamper_is_refused_before_disk_or_receipt_writes(public_create,monkeypatch):
    w=public_create; assert create(w).status_code == 200
    with Session(w.engine) as peer:
        row=peer.query(AuditLog).one();record=json.loads(row.metadata_json)
        record["expected"]["package"]="foreign";row.metadata_json=json.dumps(record);peer.commit()
    def forbidden(*args,**kwargs):raise AssertionError("Invalid proof cannot access disk")
    monkeypatch.setattr(skill_routes.skill_builder_service,"package_dir",forbidden)
    response=original_operation(w,reconcile=True)
    assert response.status_code == 503,response.text
    assert "foreign" not in response.text


def test_expected_viewer_mismatch_refuses_before_scan(public_create):
    w=public_create; response=create(w,expected_actor_id="u-admin-b")
    assert response.status_code == 403,response.text
    assert response.json()["detail"]["error"]["code"] == "ACTOR_CHANGED"
    assert not w.package.exists() and w.scans == []
    with Session(w.engine) as fresh:assert fresh.query(AuditLog).count()==0


def test_recovery_viewer_mismatch_cannot_inspect_or_reconcile(public_create,monkeypatch):
    w=public_create; assert create(w).status_code==200
    def forbidden(*args,**kwargs):raise AssertionError("Wrong viewer cannot access package paths")
    monkeypatch.setattr(skill_routes.skill_builder_service,"package_dir",forbidden)
    path="/api/admin/skills/operations/one"
    for method,url in [(w.client.get,path),(w.client.post,path+"/reconcile")]:
        response=method(url,params={"expected_actor_id":"different-viewer"})
        assert response.status_code==403,response.text
        assert response.json()["detail"]["error"]["code"]=="ACTOR_CHANGED"


def test_security_refusal_correlates_confirmed_no_effect(public_create,monkeypatch):
    w=public_create
    finding=SimpleNamespace(severity=SimpleNamespace(value="CRITICAL"),dict=lambda:{"severity":"CRITICAL","category":"synthetic","description":"Synthetic refused material"})
    monkeypatch.setattr(skill_routes.StaticAnalyzer,"scan_content",lambda self,content:[finding])
    response=create(w)
    assert response.status_code==403,response.text
    detail=response.json()["detail"]
    assert detail["error"]["code"]=="PERMISSION_DENIED"
    assert detail["error"]["details"]["findings"][0]["severity"]=="CRITICAL"
    assert detail["operation_id"]=="skill-package:create:one"
    assert detail["verification"]["effect"]=="none" and detail["audit_id"] is None
    assert not w.package.exists()
    with Session(w.engine) as fresh:assert fresh.query(AuditLog).count()==0

@pytest.mark.parametrize('path', ['/api/admin/skills', '/api/admin/skills/'])
def test_created_package_catalogue_survives_gateway_slash_normalization(public_create, path):
    w=public_create
    assert create(w).status_code==200
    response=w.client.get(path, follow_redirects=False)
    assert response.status_code==200,response.text
    assert [row['name'] for row in response.json()['data']]==['authority-probe']
