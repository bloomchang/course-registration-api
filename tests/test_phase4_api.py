from uuid import uuid4

import jwt


def sample_transcript(code="TEST-1000"):
    return (
        "<table><tr><th>Status</th><th>Course</th><th>Grade</th>"
        "<th>Term</th><th>Credits</th></tr>"
        f"<tr><td>Completed</td><td>{code}</td><td>90</td>"
        "<td>25F</td><td>3</td></tr></table>"
    )


def test_auth_lifecycle(client):
    credentials = {"username": uuid4().hex, "password": "long-ü-password" * 15}
    assert client.post("/api/v1/auth/register", json=credentials).status_code == 201
    assert client.post("/api/v1/auth/register", json=credentials).status_code == 409
    response = client.post("/api/v1/auth/login", json=credentials)
    assert response.status_code == 200
    assert response.json()["token_type"] == "bearer"
    claims = jwt.decode(
        response.json()["access_token"], options={"verify_signature": False}
    )
    assert claims["sub"] == credentials["username"]
    assert claims["role"] == "student"
    assert claims["exp"] > claims["iat"]
    assert (
        client.post(
            "/api/v1/auth/login", json={**credentials, "password": "wrong"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": uuid4().hex, "password": "wrong"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/register", json={"username": "", "password": "x"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/auth/register", json={"username": "admin", "password": "admin"}
        ).status_code
        == 409
    )
    admin = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "admin"}
    )
    assert admin.status_code == 200
    assert (
        jwt.decode(admin.json()["access_token"], options={"verify_signature": False})[
            "role"
        ]
        == "admin"
    )


def test_bola_and_rbac(client, authorize):
    student_id = uuid4().hex
    owner = authorize(client, student_id, False)
    other = authorize(client, uuid4().hex, False)
    admin_token = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "admin"}
    ).json()["access_token"]
    admin = {"Authorization": "Bearer " + admin_token}
    path = f"/api/v1/students/{student_id}"
    files = {"file": ("history.html", sample_transcript(), "text/html")}
    for headers in [
        {},
        other,
        admin,
        {"Authorization": "Bearer malformed"},
        {"Authorization": "Basic nope"},
    ]:
        assert (
            client.post(
                f"{path}/history/import", headers=headers, files=files
            ).status_code
            == 401
        )
    assert (
        client.post(f"{path}/history/import", headers=owner, files=files).status_code
        == 201
    )
    for endpoint in ["profile", "plan", "recommendations"]:
        for headers in [{}, other, {"Authorization": "Bearer malformed"}]:
            assert client.get(f"{path}/{endpoint}", headers=headers).status_code == 401
        for headers in [owner, admin]:
            assert client.get(f"{path}/{endpoint}", headers=headers).status_code == 200
    assert (
        client.post(
            f"{path}/plan",
            json={"planned_courses": [{"course_code": "TEST2000", "term": "27W"}]},
        ).status_code
        == 200
    )
    assert (
        client.get(f"{path}/plan", headers=owner).json()["planned_courses"][0][
            "course_code"
        ]
        == "TEST2000"
    )


def test_rate_limit_shared_by_subject_across_tokens_and_students(client, authorize):
    student_id = uuid4().hex
    owner = authorize(client, student_id, False)
    path = f"/api/v1/students/{student_id}"
    assert (
        client.post(
            f"{path}/history/import",
            headers=owner,
            files={"file": ("history.html", sample_transcript(), "text/html")},
        ).status_code
        == 201
    )
    statuses = [
        client.get(f"{path}/audit-report", headers=owner).status_code for _ in range(11)
    ]
    assert statuses == [200] * 10 + [429]
    response = client.get(f"{path}/audit-report", headers=owner)
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) >= 1
    refreshed = client.post(
        "/api/v1/auth/login", json={"username": student_id, "password": "test-password"}
    ).json()["access_token"]
    assert (
        client.get(
            f"{path}/audit-report", headers={"Authorization": "Bearer " + refreshed}
        ).status_code
        == 429
    )
    other = authorize(client, uuid4().hex, False)
    assert client.get(f"{path}/audit-report", headers=other).status_code == 200


def test_recommendations_use_catalog_dag(client, authorize):
    # Deliberately out of order, branching, merging, and using unfamiliar codes.
    rows = [
        ("ZZZZ4000", "ZZZZ2000 and ZZZZ3000"),
        ("ZZZZ3000", "ZZZZ1000"),
        ("ZZZZ1000", "None"),
        ("ZZZZ2000", "ZZZZ1000"),
        ("ZZZZ5000", "ZZZZ4000"),
        ("ZZZZ6000", "ZZZZ0000"),
    ]
    html = (
        "<table>"
        + "".join(
            f"<tr><td>{code}</td><td>Course</td><td>3</td><td>{prereqs}</td><td></td></tr>"
            for code, prereqs in rows
        )
        + "</table>"
    )
    assert (
        client.post(
            "/api/v1/admin/catalog/import",
            files={"file": ("catalog.html", html, "text/html")},
        ).status_code
        == 200
    )
    student_id = uuid4().hex
    owner = authorize(client, student_id, False)
    path = f"/api/v1/students/{student_id}"
    assert (
        client.post(
            f"{path}/history/import",
            headers=owner,
            files={
                "file": ("history.html", sample_transcript("ZZZZ-0000"), "text/html")
            },
        ).status_code
        == 201
    )
    response = client.get(f"{path}/recommendations", headers=owner)
    assert response.status_code == 200
    assert response.json()["student_id"] == student_id
    pathway = response.json()["recommended_pathway"]
    normalize = lambda code: code.replace(" ", "").replace("-", "")
    levels = {
        normalize(code): i for i, term in enumerate(pathway) for code in term["courses"]
    }
    assert set(levels) == {code for code, _ in rows}
    assert len(levels) == sum(len(term["courses"]) for term in pathway)
    assert levels["ZZZZ1000"] == levels["ZZZZ6000"] == 0
    assert (
        levels["ZZZZ1000"]
        < levels["ZZZZ2000"]
        < levels["ZZZZ4000"]
        < levels["ZZZZ5000"]
    )
    assert levels["ZZZZ1000"] < levels["ZZZZ3000"] < levels["ZZZZ4000"]
