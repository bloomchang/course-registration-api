import os

import httpx
import pytest
from fastapi.testclient import TestClient

from main import app


@pytest.fixture
def client():
    live_url = os.environ.get("CI_API_BASE_URL")
    if live_url:
        with httpx.Client(base_url=live_url, trust_env=False) as live_client:
            yield live_client
    else:
        with TestClient(app) as test_client:
            yield test_client


@pytest.fixture
def authorize():
    def login_as(client, student_id, set_default=True):
        credentials = {"username": student_id, "password": "test-password"}
        response = client.post("/api/v1/auth/register", json=credentials)
        assert response.status_code == 201
        response = client.post("/api/v1/auth/login", json=credentials)
        assert response.status_code == 200
        headers = {"Authorization": "Bearer " + response.json()["access_token"]}
        if set_default:
            client.headers.update(headers)
        return headers

    return login_as
