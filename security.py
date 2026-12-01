"""In-memory accounts and signed, expiring access tokens."""

import base64
import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Annotated

import bcrypt
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/v1/auth")
bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def password_bytes(password: str) -> bytes:
    # Prehash to avoid bcrypt's 72-byte input limit without truncating passwords.
    return base64.b64encode(hashlib.sha256(password.encode("utf-8")).digest())


def hash_password(password: str) -> bytes:
    return bcrypt.hashpw(password_bytes(password), bcrypt.gensalt())


def initialize_auth(app):
    app.state.jwt_secret = os.environ.get("JWT_SECRET") or secrets.token_urlsafe(48)
    app.state.users = {
        "admin": {"password_hash": hash_password("admin"), "role": "admin"}
    }
    app.state.users_lock = Lock()


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=4096)


def unauthorized():
    return HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"})


def token_identity(request: Request, credentials: HTTPAuthorizationCredentials | None):
    if credentials is None:
        raise unauthorized()
    try:
        claims = jwt.decode(
            credentials.credentials,
            request.app.state.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "role", "exp", "iat"]},
        )
    except jwt.InvalidTokenError as error:
        raise unauthorized() from error
    account = request.app.state.users.get(claims["sub"])
    if account is None or claims["role"] != account["role"]:
        raise unauthorized()
    return claims


def require_owner(student_id: str, request: Request, credentials: Credentials):
    claims = token_identity(request, credentials)
    if claims["sub"] != student_id:
        raise unauthorized()
    return claims


def require_owner_or_admin(student_id: str, request: Request, credentials: Credentials):
    claims = token_identity(request, credentials)
    if claims["sub"] != student_id and claims["role"] != "admin":
        raise unauthorized()
    return claims


@router.post("/register", status_code=201)
def register(payload: LoginInput, request: Request):
    with request.app.state.users_lock:
        if payload.username in request.app.state.users:
            raise HTTPException(409, "Username already exists")
    password_hash = hash_password(payload.password)
    with request.app.state.users_lock:
        if payload.username in request.app.state.users:
            raise HTTPException(409, "Username already exists")
        request.app.state.users[payload.username] = {
            "password_hash": password_hash,
            "role": "student",
        }
    return {"status": "registered"}


@router.post("/login")
def login(payload: LoginInput, request: Request):
    account = request.app.state.users.get(payload.username)
    # Verify a real hash even for an unknown username.
    password_hash = (
        account["password_hash"]
        if account
        else request.app.state.users["admin"]["password_hash"]
    )
    valid = bcrypt.checkpw(password_bytes(payload.password), password_hash)
    if account is None or not valid:
        raise unauthorized()
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "sub": payload.username,
            "role": account["role"],
            "iat": now,
            "exp": now + timedelta(hours=1),
        },
        request.app.state.jwt_secret,
        algorithm="HS256",
    )
    return {"access_token": token, "token_type": "bearer"}
