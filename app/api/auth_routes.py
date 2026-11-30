import logging

from fastapi import APIRouter, Depends

from app.api.deps import CurrentUser, get_optional_user
from app.models.schemas import LoginRequest, RegisterRequest
from app.repositories import audit, users
from app.security.auth import create_access_token, hash_password, verify_password
from app.utils.exceptions import AccessDenied, AuthenticationFailed
from app.utils.helpers import api_response

router = APIRouter(prefix="/auth", tags=["Authentication"])
logger = logging.getLogger(__name__)

# constant-time-ish defence against user enumeration on login
_DUMMY_HASH = hash_password("dummy-password-1")


@router.post("/register", status_code=201)
def register(body: RegisterRequest, caller: CurrentUser | None = Depends(get_optional_user)):
    """Public self-registration creates CUSTOMER users only. MANAGER / ADMIN users can only be created by an ADMIN."""
    if body.role != "CUSTOMER" and (caller is None or caller.role != "ADMIN"):
        raise AccessDenied("Only an administrator can create staff accounts")
    user_id = users.create(body.username, hash_password(body.password), body.role)
    audit.log(caller.user_id if caller else user_id, "USER_REGISTERED", "USER", str(user_id), {"role": body.role})
    logger.info("User registered: %s (%s)", body.username, body.role)
    return api_response(True, "User registered", {"user_id": user_id, "username": body.username, "role": body.role})


@router.post("/login")
def login(body: LoginRequest):
    user = users.get_by_username(body.username)
    ok = verify_password(body.password, user["password_hash"] if user else _DUMMY_HASH)
    if not user or not ok or not user["is_active"]:
        logger.warning("Failed login for username=%s", body.username)
        raise AuthenticationFailed("Invalid username or password")
    audit.log(user["user_id"], "LOGIN", "USER", str(user["user_id"]))
    return api_response(True, "Login successful", {"access_token": create_access_token(user["user_id"], user["role"]),
                                                   "token_type": "bearer", "role": user["role"]})
