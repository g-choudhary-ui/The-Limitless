from collections.abc import Generator
from datetime import datetime, timedelta, timezone
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy.orm import Session

from app.api.v1.auth import router as auth_router
from app.core.config import get_settings
from app.core.security import (
    TokenValidationError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.db.session import engine, get_db
from app.models import LearnerProfile, User


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate each auth test inside a rolled-back outer transaction."""
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


@pytest.fixture
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """Mount auth router on an isolated FastAPI app backed by db_session."""
    test_app = FastAPI()
    test_app.include_router(auth_router, prefix="/api/v1")
    test_app.dependency_overrides[get_db] = lambda: db_session

    with TestClient(test_app) as test_client:
        yield test_client

    test_app.dependency_overrides.clear()


def test_password_hashing_salted_and_verified() -> None:
    """bcrypt salts every hash uniquely and enforces the 72 UTF-8 byte limit."""
    raw = "LimitlessPass123!"
    h1 = hash_password(raw)
    h2 = hash_password(raw)

    assert h1 != h2
    assert h1.startswith("$2")
    assert verify_password(raw, h1) is True
    assert verify_password(raw, h2) is True
    assert verify_password("WrongPassword!", h1) is False

    # 73 ASCII bytes and 80 multi-byte emoji UTF-8 bytes must be rejected
    with pytest.raises(ValueError):
        hash_password("a" * 73)
    with pytest.raises(ValueError):
        hash_password("🔑" * 20)

    assert verify_password("a" * 73, h1) is False


def test_jwt_round_trip_and_invalid_tokens() -> None:
    """JWT encode/decode round-trips sub and rejects expired, tampered, or claimless tokens."""
    user_id = str(uuid.uuid4())
    token = create_access_token(subject=user_id)
    payload = decode_access_token(token)
    assert payload["sub"] == user_id
    assert "iat" in payload and "exp" in payload

    expired = create_access_token(subject=user_id, expires_delta=timedelta(seconds=-1))
    with pytest.raises(TokenValidationError):
        decode_access_token(expired)

    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(TokenValidationError):
        decode_access_token(tampered)

    settings = get_settings()
    no_sub = jwt.encode(
        {"exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    with pytest.raises(TokenValidationError):
        decode_access_token(no_sub)


def test_register_creates_user_and_profile_and_rejects_duplicate(
    client: TestClient,
    db_session: Session,
) -> None:
    """Registering creates User + LearnerProfile, hides password hash, and enforces 409."""
    email_tag = uuid.uuid4().hex[:8]
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"  Alex.{email_tag}@Example.COM  ",
            "password": "StrongPassword99!",
            "full_name": "Alex Chen",
        },
    )

    assert resp.status_code == 201
    data = resp.json()
    expected_email = f"alex.{email_tag}@example.com"
    assert data["email"] == expected_email
    assert data["full_name"] == "Alex Chen"
    assert data["is_active"] is True
    assert "hashed_password" not in data

    created_user = db_session.query(User).filter(User.email == expected_email).one()
    profile = db_session.query(LearnerProfile).filter(LearnerProfile.user_id == created_user.id).one()
    assert profile.current_cycle_stage == 1

    duplicate = client.post(
        "/api/v1/auth/register",
        json={
            "email": expected_email.upper(),
            "password": "AnotherPassword99!",
            "full_name": "Alex Duplicate",
        },
    )
    assert duplicate.status_code == 409


def test_login_returns_jwt_and_prevents_user_enumeration(client: TestClient) -> None:
    """Login succeeds with valid credentials and returns identical 401 on bad email/password."""
    email = f"priya.{uuid.uuid4().hex[:8]}@limitless.test"
    password = "PriyaPassword123!"
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": "Priya Nair"},
    )
    assert reg.status_code == 201

    ok = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert ok.status_code == 200
    body = ok.json()
    assert body["token_type"] == "bearer"
    decoded = decode_access_token(body["access_token"])
    assert decoded["sub"] == reg.json()["id"]

    wrong_pw = client.post("/api/v1/auth/login", json={"email": email, "password": "WrongPassword!"})
    unknown_email = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@limitless.test", "password": password},
    )
    assert wrong_pw.status_code == 401
    assert unknown_email.status_code == 401
    assert wrong_pw.json()["detail"] == unknown_email.json()["detail"] == "Invalid email or password"


def test_me_auth_guards_and_multi_user_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    """/me enforces Bearer JWT validation and strictly isolates User A vs User B."""
    # 1. Missing token
    no_auth = client.get("/api/v1/auth/me")
    assert no_auth.status_code == 401
    assert no_auth.headers.get("www-authenticate") == "Bearer"

    # 2. Malformed & expired tokens
    bad_auth = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not.a.valid.jwt"})
    assert bad_auth.status_code == 401

    expired_token = create_access_token(
        subject=str(uuid.uuid4()),
        expires_delta=timedelta(seconds=-5),
    )
    expired_auth = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert expired_auth.status_code == 401

    # 3. Register and authenticate User A & User B
    users = []
    for name in ("Student Alpha", "Student Beta"):
        email = f"{name.lower().replace(' ', '.')}.{uuid.uuid4().hex[:6]}@limitless.test"
        pw = "SecureStudentPass1!"
        reg = client.post("/api/v1/auth/register", json={"email": email, "password": pw, "full_name": name})
        assert reg.status_code == 201
        login = client.post("/api/v1/auth/login", json={"email": email, "password": pw})
        assert login.status_code == 200
        users.append((reg.json(), login.json()["access_token"]))

    (user_a, token_a), (user_b, token_b) = users

    me_a = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_a}"})
    me_b = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_b}"})

    assert me_a.status_code == 200
    assert me_b.status_code == 200
    assert me_a.json()["id"] == user_a["id"]
    assert me_a.json()["email"] == user_a["email"]
    assert me_b.json()["id"] == user_b["id"]
    assert me_b.json()["email"] == user_b["email"]
    assert me_a.json()["id"] != me_b.json()["id"]

    # 4. Deactivated user cannot access /me with existing token
    db_user_a = db_session.get(User, uuid.UUID(user_a["id"]))
    assert db_user_a is not None
    db_user_a.is_active = False
    db_session.commit()

    inactive_me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_a}"})
    assert inactive_me.status_code == 401
