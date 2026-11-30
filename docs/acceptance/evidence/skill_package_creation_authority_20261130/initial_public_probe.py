"""Synthetic public API only; owned scratch DB/files and no provider calls."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session
from tests.test_skill_package_delete_truth import scratch
from core.models import User, AuditLog
from core.auth import get_current_user
from api.admin import skill_routes

@pytest.mark.parametrize("change", [None, {"is_active":False}, {"role":"member"}, {"tenant_id":"moved-account"}])
def test_public_package_creation_claims_current_actor(scratch, monkeypatch, change):
    db, admin, peer, root, engine = scratch
    monkeypatch.setenv("ATOM_SECURITY_ENABLE_LLM_SCAN", "false")
    app=FastAPI();app.include_router(skill_routes.router)
    app.dependency_overrides[get_current_user]=lambda:admin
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
