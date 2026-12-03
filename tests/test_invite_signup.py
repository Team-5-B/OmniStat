"""Nicholas - Task 4.7 tests: POST /api/auth/register-invite."""
import psycopg
import pytest
from fastapi.testclient import TestClient

from backend import invite_signup, main
from backend.security import verify_access_token

USER_ID = "11111111-1111-1111-1111-111111111111"
BUSINESS_ID = "22222222-2222-2222-2222-222222222222"
GOOD_CODE = "good-code"


class FakeInvites:
    """pretends to be the invites, users, and memberships tables."""

    def __init__(self):
        self.unused = {GOOD_CODE}
        self.emails = {"taken@demo.com"}
        self.memberships = []

    def register(self, data):
        if data.invite_code not in self.unused:
            raise invite_signup.InviteUnavailable()
        if data.email in self.emails:
            # the real transaction rolls back, so the invite stays unused
            raise psycopg.errors.UniqueViolation("duplicate")
        self.unused.discard(data.invite_code)
        self.emails.add(data.email)
        self.memberships.append((USER_ID, BUSINESS_ID, "employee"))
        return USER_ID, BUSINESS_ID


@pytest.fixture
def fake(monkeypatch):
    db = FakeInvites()
    monkeypatch.setattr(invite_signup, "_register_with_invite", db.register)
    monkeypatch.setenv("JWT_SECRET_KEY", "k" * 40)
    return db


@pytest.fixture
def client():
    return TestClient(main.app)


def signup(client, **changes):
    body = {"invite_code": GOOD_CODE, "name": "Emp", "email": "new@demo.com", "password": "password123"}
    body.update(changes)
    return client.post("/api/auth/register-invite", json=body)


def test_invite_signup_joins_the_owners_business(client, fake):
    res = signup(client)
    assert res.status_code == 201
    assert res.json()["business_id"] == BUSINESS_ID
    assert fake.memberships == [(USER_ID, BUSINESS_ID, "employee")]


def test_invite_signup_token_is_for_the_owners_business(client, fake):
    token = signup(client).json()["access_token"]
    claims = verify_access_token(token)
    assert claims["business_id"] == BUSINESS_ID


def test_invite_can_only_be_used_once(client, fake):
    assert signup(client).status_code == 201
    res = signup(client, email="second@demo.com")
    assert res.status_code == 410


def test_unknown_invite_returns_410(client, fake):
    assert signup(client, invite_code="nope").status_code == 410


def test_taken_email_returns_409_and_invite_still_works(client, fake):
    assert signup(client, email="taken@demo.com").status_code == 409
    assert GOOD_CODE in fake.unused
    assert signup(client).status_code == 201


def test_invite_signup_validates_fields(client, fake):
    assert signup(client, name="   ").status_code == 422
    assert signup(client, password="short").status_code == 422
    assert signup(client, email="not-an-email").status_code == 422
    assert signup(client, invite_code="").status_code == 422