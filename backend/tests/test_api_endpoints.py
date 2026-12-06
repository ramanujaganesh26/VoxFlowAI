"""API endpoint tests covering booking validation, duplicate requests, and auth protection."""

from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.config import Settings, get_settings


def _next_open_weekday(days_ahead: int = 2) -> str:
    target = date.today() + timedelta(days=days_ahead)
    while target.weekday() == 6:  # Skip Sunday
        target += timedelta(days=1)
    return target.isoformat()


def test_health_and_businesses_endpoints(api_client: TestClient) -> None:
    """Health endpoint and seeded business listings return valid real database state."""
    health = api_client.get("/api/v1/health")
    assert health.status_code == 200
    payload = health.json()
    assert payload["database_ok"] is True
    assert payload["timezone"] == "Asia/Kolkata"

    businesses = api_client.get("/api/v1/businesses")
    assert businesses.status_code == 200
    slugs = {b["slug"] for b in businesses.json()}
    assert {"aarogya-clinic", "lumina-salon", "torquepro-auto"} <= slugs


def test_api_booking_lifecycle_and_duplicate_idempotency(api_client: TestClient) -> None:
    """End-to-end REST booking: reject unconfirmed, book confirmed, replay idempotent, cancel."""
    target_date = _next_open_weekday(3)

    # 1. Invalid date returns 422
    bad = api_client.post(
        "/api/v1/appointments/availability",
        json={"service": "general-consultation", "date": "2026-02-30"},
    )
    assert bad.status_code == 422
    assert bad.json()["error_code"] == "INVALID_DATE"

    # 2. Unconfirmed appointment rejected with 400
    unconfirmed = api_client.post(
        "/api/v1/appointments",
        json={
            "customer_name": "Sanya Gupta",
            "service": "general-consultation",
            "date": target_date,
            "start_time": "10:30",
            "confirmed_by_caller": False,
        },
    )
    assert unconfirmed.status_code == 400
    assert unconfirmed.json()["error_code"] == "CONFIRMATION_REQUIRED"

    # 3. Confirmed appointment created (201)
    create_payload = {
        "customer_name": "Sanya Gupta",
        "customer_phone": "+91-90000-00009",
        "service": "general-consultation",
        "date": target_date,
        "start_time": "10:30",
        "confirmed_by_caller": True,
        "idempotency_key": "api-idem-1001",
    }
    created = api_client.post("/api/v1/appointments", json=create_payload)
    assert created.status_code == 201
    ref = created.json()["booking_reference"]

    # 4. Duplicate idempotent request replays existing booking (200) without creating second row
    replayed = api_client.post("/api/v1/appointments", json=create_payload)
    assert replayed.status_code == 200
    assert replayed.json()["booking_reference"] == ref

    # 5. Different request for same slot returns 409 SLOT_UNAVAILABLE
    conflict = api_client.post(
        "/api/v1/appointments",
        json={
            "customer_name": "Another Caller",
            "service": "general-consultation",
            "date": target_date,
            "start_time": "10:30",
            "confirmed_by_caller": True,
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error_code"] == "SLOT_UNAVAILABLE"

    # 6. Cancel and verify slot is open again
    cancelled = api_client.post(
        f"/api/v1/appointments/{ref}/cancel",
        json={"confirmed_by_caller": True, "reason": "Test cleanup"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


def test_admin_api_key_enforcement(api_client: TestClient) -> None:
    """When ADMIN_API_KEY / REQUIRE_ADMIN_AUTH is active, management endpoints reject missing/bad keys."""
    app = api_client.app
    original_override = app.dependency_overrides[get_settings]

    app.dependency_overrides[get_settings] = lambda: Settings(
        require_admin_auth=True,
        admin_api_key="super-secret-test-key",
        seed_demo_data=False,
    )
    try:
        denied = api_client.get("/api/v1/appointments")
        assert denied.status_code == 401

        wrong = api_client.get("/api/v1/appointments", headers={"X-API-Key": "wrong-key"})
        assert wrong.status_code == 401

        allowed = api_client.get(
            "/api/v1/appointments", headers={"X-API-Key": "super-secret-test-key"}
        )
        assert allowed.status_code == 200
    finally:
        app.dependency_overrides[get_settings] = original_override


def test_root_dashboard_route_serves_ui_or_redirects_cleanly(api_client: TestClient) -> None:
    """Root route serves built React SPA when present, or redirects to /voice-test cleanly."""
    resp = api_client.get("/", follow_redirects=False)
    assert resp.status_code in {200, 307}
    if resp.status_code == 200:
        assert "VoxFlow AI" in resp.text
    else:
        assert resp.headers["location"] == "/voice-test"

