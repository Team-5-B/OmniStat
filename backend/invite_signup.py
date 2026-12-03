"""Nicholas - Sprint 2 leftover, Task 4.7: employees sign up with an invite link and join the owner's business."""
import psycopg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr, Field, field_validator

from backend.database import get_connection
from backend.schemas import AuthResponse
from backend.security import create_access_token, hash_password, jwt_secret

router = APIRouter(tags=["Sprint 2 - Invite signup"])


# Task 4.7: same rules as RegisterRequest, but an invite code instead of a business name
class InviteRegisterRequest(BaseModel):
    invite_code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    password: str = Field(min_length=8)

    @field_validator("name")
    @classmethod
    def nonblank_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Cannot be blank")
        return value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.lower()

    @field_validator("password")
    @classmethod
    def bcrypt_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must be 72 bytes or fewer")
        return value


class InviteUnavailable(Exception):
    """The invite doesn't exist, already got used, or expired."""


def _register_with_invite(data):
    """Returns (user_id, business_id). Everything happens in one transaction, so a failure undoes all of it."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            # Claiming the invite and checking it in one UPDATE means two people can't use the same link.
            cur.execute(
                """UPDATE invites SET used_at = CURRENT_TIMESTAMP
                   WHERE code = %s AND used_at IS NULL AND expires_at > CURRENT_TIMESTAMP
                   RETURNING id, business_id, role""",
                (data.invite_code,),
            )
            invite = cur.fetchone()
            if invite is None:
                raise InviteUnavailable()
            invite_id, business_id, role = invite

            # Never insert plaintext passwords into the users table.
            cur.execute(
                """INSERT INTO users (name, email, password_hash)
                   VALUES (%s, %s, %s) RETURNING id""",
                (data.name, data.email, hash_password(data.password)),
            )
            user_id = cur.fetchone()[0]

            cur.execute(
                "INSERT INTO memberships (user_id, business_id, role) VALUES (%s, %s, %s)",
                (user_id, business_id, role),
            )
            cur.execute("UPDATE invites SET used_by = %s WHERE id = %s", (user_id, invite_id))
            return user_id, business_id


"""Nicholas - Task 4.7: create an employee account from an invite link"""
@router.post("/api/auth/register-invite", response_model=AuthResponse, status_code=201)
def register_with_invite(data: InviteRegisterRequest):
    jwt_secret()  # Check configuration before modifying the database.
    try:
        user_id, business_id = _register_with_invite(data)
    except InviteUnavailable:
        raise HTTPException(status_code=410, detail="Invitation expired or already used")
    except psycopg.errors.UniqueViolation:
        # The whole transaction rolled back, so the invite is still unused.
        raise HTTPException(status_code=409, detail="Email already registered")
    return AuthResponse(
        access_token=create_access_token(str(user_id), str(business_id)),
        user_id=str(user_id),
        business_id=str(business_id),
    )