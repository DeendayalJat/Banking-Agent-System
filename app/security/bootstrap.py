"""Create the first ADMIN / MANAGER users from environment variables (staff cannot self-register)."""
import logging

from app.config.settings import get_settings
from app.repositories import audit, users
from app.security.auth import hash_password

logger = logging.getLogger(__name__)


def seed_staff_users() -> None:
    s = get_settings()
    for role, name, pwd in (("ADMIN", s.bootstrap_admin_username, s.bootstrap_admin_password),
                            ("MANAGER", s.bootstrap_manager_username, s.bootstrap_manager_password)):
        if not name or not pwd:
            continue
        if users.get_by_username(name):
            continue
        uid = users.create(name, hash_password(pwd), role)
        audit.log(None, "USER_BOOTSTRAPPED", "USER", str(uid), {"role": role})
        logger.info("Bootstrapped %s user '%s'", role, name)
