from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import bcrypt
import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from main import app
from rate_limit import SlidingWindowLimiter
from recommendations import build_recommendations
from security import hash_password, password_bytes
from students import HistoryCourse, StudentRecord


def test_password_hashes_are_salted_and_never_plaintext():
    first, second = hash_password("secret"), hash_password("secret")
    assert first != second
    assert bcrypt.checkpw(password_bytes("secret"), first)
    assert not bcrypt.checkpw(password_bytes("other"), first)
    assert app.state.users["admin"]["password_hash"] != b"admin"


@pytest.mark.parametrize(
    "claims,secret,algorithm",
    [
        ({"sub": "admin", "role": "admin", "iat": 0, "exp": 1}, None, "HS256"),
        (
            {"sub": "admin", "role": "admin", "iat": 0, "exp": 9999999999},
            "wrong-secret-that-is-at-least-32-bytes",
            "HS256",
        ),
        ({"sub": "admin", "role": "admin", "iat": 0}, None, "HS256"),
        (
            {"sub": "admin", "role": "student", "iat": 0, "exp": 9999999999},
            None,
            "HS256",
        ),
        (
            {"sub": "nobody", "role": "student", "iat": 0, "exp": 9999999999},
            None,
            "HS256",
        ),
        ({"sub": "admin", "role": "admin", "iat": 0, "exp": 9999999999}, None, "HS384"),
    ],
)
def test_invalid_expired_or_forged_tokens_are_rejected(claims, secret, algorithm):
    token = jwt.encode(claims, secret or app.state.jwt_secret, algorithm=algorithm)
    with TestClient(app) as client:
        for route in ["profile", "plan", "recommendations", "history/import"]:
            method = client.post if route == "history/import" else client.get
            response = method(
                f"/api/v1/students/admin/{route}",
                headers={"Authorization": "Bearer " + token},
            )
            assert response.status_code == 401


def test_sliding_window_expires_individual_requests_and_is_thread_safe():
    now = [0.0]
    limiter = SlidingWindowLimiter(clock=lambda: now[0])
    for _ in range(5):
        limiter.check("a")
    now[0] = 30
    for _ in range(5):
        limiter.check("a")
    with pytest.raises(HTTPException) as error:
        limiter.check("a")
    assert error.value.status_code == 429
    now[0] = 60
    for _ in range(5):
        limiter.check("a")
    with pytest.raises(HTTPException):
        limiter.check("a")
    limiter.check("other")
    now[0] = 120

    def request(_):
        try:
            limiter.check("burst")
            return 200
        except HTTPException as error:
            return error.status_code

    with ThreadPoolExecutor(max_workers=16) as pool:
        statuses = list(pool.map(request, range(30)))
    assert statuses.count(200) == 10
    assert statuses.count(429) == 20
    assert "a" not in limiter.requests


def test_recommendations_completed_filter_chronology_and_invalid_graphs():
    completed = HistoryCourse(
        course_code="TEST-1000", term="28F", credits_earned=3, status="Completed"
    )
    failed = HistoryCourse(
        course_code="TEST-2000", term="28F", credits_earned=0, status="Attempted"
    )
    student = StudentRecord([completed, failed])
    catalog = {
        "TEST1000": {"prerequisites": []},
        "TEST2000": {"prerequisites": ["TEST 1000"]},
        "TEST3000": {"prerequisites": ["TEST2000"]},
    }
    report = build_recommendations(
        "s", student, catalog, datetime(2026, 1, 1, tzinfo=timezone.utc)
    )
    assert report["recommended_pathway"] == [
        {"term": "29W", "courses": ["TEST 2000"]},
        {"term": "29SP", "courses": ["TEST 3000"]},
    ]
    assert (
        build_recommendations("s", student, {}, datetime(2026, 5, 1))[
            "recommended_pathway"
        ]
        == []
    )
    assert (
        build_recommendations(
            "s", student, {"TEST1000": {"prerequisites": []}}, datetime(2026, 8, 1)
        )["recommended_pathway"]
        == []
    )
    for invalid in [
        {
            "TEST2000": {"prerequisites": ["TEST3000"]},
            "TEST3000": {"prerequisites": ["TEST2000"]},
        },
        {"TEST2000": {"prerequisites": ["TEST9999"]}},
    ]:
        with pytest.raises(ValueError):
            build_recommendations("s", student, invalid)
