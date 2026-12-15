from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.database import get_session
from app.models.tenancy import Company
from app.routers.planning import router
from app.security import get_current_company, require_company_editor
from app.services import planning


@pytest.fixture
def plan_api(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Company(id=1, name="Test company", slug="test"))
        session.commit()

    def session_override():
        with Session(engine) as session:
            yield session

    ai = Mock()
    monkeypatch.setattr(planning, "chat_json", ai)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides.update({
        get_session: session_override,
        get_current_company: lambda: Company(id=1, name="Test company", slug="test"),
        require_company_editor: lambda: None,
    })
    with TestClient(app) as client:
        yield client, ai
    engine.dispose()


def _upload(client, ai, rules, name="Uploaded plan"):
    ai.return_value = SimpleNamespace(content={
        "name": name, "goals": "Build awareness", "pillars": [], "posting_rules": rules,
    })
    return client.post(
        "/api/v1/companies/1/marketing-plans/import",
        files={"file": (
            "plan.txt",
            b"Build awareness. LinkedIn professional Thursday 09:00; personal Friday 14:15.",
            "text/plain",
        )},
        data={"replace_existing": "true"},
    )


def _weekly_slots(client):
    response = client.get("/api/v1/companies/1/marketing-plans/week-slots?week=2026-12-14")
    assert response.status_code == 200, response.text
    return response.json()["slots"]


def _rules():
    return [
        {"platform": "linkedin", "weekday": 3, "post_time": "09:00", "post_type": "professional"},
        {"platform": "linkedin", "weekday": 4, "post_time": "14:15", "post_type": "personal"},
    ]


def test_import_and_weekly_calendar_preserve_explicit_times(plan_api):
    client, ai = plan_api
    response = _upload(client, ai, _rules())
    assert response.status_code == 200, response.text
    assert [r["post_time"] for r in response.json()["posting_rules"]] == ["09:00", "14:15"]
    assert [(s["target_date"], s["post_time"], s["post_type"], s["filled"])
            for s in _weekly_slots(client)] == [
        ("2026-12-17", "09:00", "professional", False),
        ("2026-12-18", "14:15", "personal", False),
    ]
    assert "never choose defaults" in ai.call_args.kwargs["system_prompt"]
    assert "14:15" in ai.call_args.kwargs["user_prompt"]


@pytest.mark.parametrize("changes", [
    {"post_time": None},
    {"post_time": "09:00-11:00"},
    {"post_time": "24:00"},
    {"weekday": None},
    {"weekday": 7},
])
def test_bad_schedule_does_not_replace_active_plan(plan_api, changes):
    client, ai = plan_api
    assert _upload(client, ai, _rules(), "Original").status_code == 200
    invalid = _rules()
    invalid[1].update(changes)
    response = _upload(client, ai, invalid, "Replacement")
    assert response.status_code == 422
    assert "posting rule 2" in response.json()["detail"]
    assert [s["post_time"] for s in _weekly_slots(client)] == ["09:00", "14:15"]
    assert client.get("/api/v1/companies/1/marketing-plans/active").json()["name"] == "Original"


def test_empty_extraction_cannot_replace_existing_schedule(plan_api):
    client, ai = plan_api
    assert _upload(client, ai, _rules(), "Original").status_code == 200
    assert _upload(client, ai, [], "Replacement").status_code == 422
    assert [s["post_time"] for s in _weekly_slots(client)] == ["09:00", "14:15"]


def test_generated_plan_still_uses_suggested_times(plan_api, monkeypatch):
    client, ai = plan_api
    monkeypatch.setattr(planning, "build_marketing_plan_system", lambda session: "Generate a plan")
    ai.return_value = SimpleNamespace(content={
        "name": "Generated", "goals": "Build awareness", "posting_rules": _rules(),
    })
    response = client.post(
        "/api/v1/companies/1/marketing-plans/generate",
        json={"keywords": "awareness", "posts_per_week": 2, "platforms": ["linkedin"]},
    )
    assert response.status_code == 200, response.text
    assert [r["post_time"] for r in response.json()["posting_rules"]] == ["10:00", "09:00"]
