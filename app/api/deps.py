"""Authentication / authorisation dependencies."""
from dataclasses import dataclass

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.repositories import users
from app.security.auth import decode_access_token
from app.utils.exceptions import AccessDenied, AuthenticationFailed

bearer = HTTPBearer(auto_error=False)


@dataclass
class CurrentUser:
    user_id: int
    username: str
    role: str
    customer_id: int | None

    def as_state(self) -> dict:
        return {"user_id": self.user_id, "username": self.username, "role": self.role,
                "customer_id": self.customer_id}


def _load(creds: HTTPAuthorizationCredentials | None) -> CurrentUser:
    if creds is None:
        raise AuthenticationFailed("Authentication required")
    claims = decode_access_token(creds.credentials)
    row = users.get_by_id(int(claims["sub"]))
    if not row or not row["is_active"]:
        raise AuthenticationFailed("Account disabled or not found")
    return CurrentUser(row["user_id"], row["username"], row["role"], row["customer_id"])  # role from DB, not token


def get_current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> CurrentUser:
    return _load(creds)


def get_optional_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> CurrentUser | None:
    return _load(creds) if creds else None


def require_roles(*roles: str):
    def dep(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if user.role not in roles:
            raise AccessDenied("You do not have permission to perform this action")
        return user
    return dep
