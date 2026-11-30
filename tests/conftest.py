"""Shared test environment (runs before any app import). One throw-away database per test session."""
import os
import uuid

for k, v in {
    "MYSQL_DATABASE": "banking_test_" + uuid.uuid4().hex[:6],
    "BOOTSTRAP_ADMIN_USERNAME": "admin", "BOOTSTRAP_ADMIN_PASSWORD": "AdminPass123",
    "BOOTSTRAP_MANAGER_USERNAME": "manager", "BOOTSTRAP_MANAGER_PASSWORD": "ManagerPass123",
    "WEBHOOK_SECRET": "test-webhook-secret-0123456789",
    "EVENT_WORKER_ENABLED": "false",        # tests drive the worker deterministically with run_once()
    "EVENT_MAX_ATTEMPTS": "3",
    "EVENT_RETRY_BASE_SECONDS": "0",        # no waiting between retries in tests
}.items():
    os.environ.setdefault(k, v)
