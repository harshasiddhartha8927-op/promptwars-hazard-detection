from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import app


def test_unauthorized_approval_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADMIN_TOKEN", "secret-admin-token")
    with TestClient(app) as client:
        resp = client.post("/approvals/apr-1/approve")
        assert resp.status_code == 403

        ok = client.post(
            "/approvals/apr-1/approve",
            headers={"X-Admin-Token": "secret-admin-token"},
        )
        assert ok.status_code == 200


def test_oversized_field_report_rejected() -> None:
    with TestClient(app) as client:
        resp = client.post("/field-reports", json={"text": "x" * 501})
        assert resp.status_code == 422


def test_security_headers_present() -> None:
    with TestClient(app) as client:
        resp = client.get("/kpis")
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("referrer-policy") == "no-referrer"
        assert "content-security-policy" in resp.headers
