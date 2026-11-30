-- Banking Agent System schema (MySQL 8.0.16+ / MariaDB 10.5+). All money columns are DECIMAL(18,2).

CREATE TABLE IF NOT EXISTS customers (
    customer_id  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    full_name    VARCHAR(150) NOT NULL,
    email        VARCHAR(255) NOT NULL,
    phone        VARCHAR(20)  NOT NULL,
    created_at   TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (customer_id),
    UNIQUE KEY uq_customers_email (email),
    UNIQUE KEY uq_customers_phone (phone)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- NOTE: users.customer_id (nullable) is an addition to the base spec: it links a login to the
-- customer it represents, which is required to verify account ownership.
CREATE TABLE IF NOT EXISTS users (
    user_id        BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    username       VARCHAR(50)  NOT NULL,
    password_hash  VARCHAR(255) NOT NULL,
    role           ENUM('CUSTOMER','MANAGER','ADMIN') NOT NULL DEFAULT 'CUSTOMER',
    customer_id    BIGINT UNSIGNED NULL,
    is_active      TINYINT(1)   NOT NULL DEFAULT 1,
    created_at     TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id),
    UNIQUE KEY uq_users_username (username),
    UNIQUE KEY uq_users_customer (customer_id),
    CONSTRAINT fk_users_customer FOREIGN KEY (customer_id) REFERENCES customers (customer_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS accounts (
    account_id      BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    account_number  VARCHAR(12) NOT NULL,
    customer_id     BIGINT UNSIGNED NOT NULL,
    account_type    ENUM('SAVINGS','CURRENT') NOT NULL,
    balance         DECIMAL(18,2) NOT NULL DEFAULT 0.00,
    account_status  ENUM('ACTIVE','CLOSED','FROZEN') NOT NULL DEFAULT 'ACTIVE',
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (account_id),
    UNIQUE KEY uq_accounts_number (account_number),
    KEY idx_accounts_customer (customer_id),
    CONSTRAINT fk_accounts_customer FOREIGN KEY (customer_id) REFERENCES customers (customer_id),
    CONSTRAINT chk_accounts_balance CHECK (balance >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- details_hash = SHA-256 of (transaction_id|account_number|type|amount). Approvals must echo it.
CREATE TABLE IF NOT EXISTS transactions (
    transaction_id      VARCHAR(40) NOT NULL,
    account_id          BIGINT UNSIGNED NOT NULL,
    transaction_type    ENUM('CREDIT','DEBIT') NOT NULL,
    amount              DECIMAL(18,2) NOT NULL,
    previous_balance    DECIMAL(18,2) NULL,
    new_balance         DECIMAL(18,2) NULL,
    transaction_status  ENUM('PENDING','CUSTOMER_APPROVED','MANAGER_APPROVED','COMPLETED','REJECTED','FAILED')
                        NOT NULL DEFAULT 'PENDING',
    details_hash        CHAR(64) NOT NULL,
    initiated_by        BIGINT UNSIGNED NOT NULL,
    remarks             VARCHAR(255) NULL,
    created_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at        TIMESTAMP NULL,
    PRIMARY KEY (transaction_id),
    KEY idx_txn_account_created (account_id, created_at),
    KEY idx_txn_status (transaction_status),
    CONSTRAINT fk_txn_account FOREIGN KEY (account_id) REFERENCES accounts (account_id),
    CONSTRAINT fk_txn_user FOREIGN KEY (initiated_by) REFERENCES users (user_id),
    CONSTRAINT chk_txn_amount CHECK (amount > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- One decision per approval level per transaction (unique key) => an approval can never be replayed.
CREATE TABLE IF NOT EXISTS approvals (
    approval_id      BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    transaction_id   VARCHAR(40) NOT NULL,
    approver_id      BIGINT UNSIGNED NOT NULL,
    approver_role    ENUM('CUSTOMER','MANAGER') NOT NULL,
    approval_status  ENUM('APPROVED','REJECTED') NOT NULL,
    details_hash     CHAR(64) NOT NULL,
    remarks          VARCHAR(255) NULL,
    approved_at      TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (approval_id),
    UNIQUE KEY uq_approval_level (transaction_id, approver_role),
    KEY idx_approvals_approver (approver_id),
    CONSTRAINT fk_approvals_txn FOREIGN KEY (transaction_id) REFERENCES transactions (transaction_id),
    CONSTRAINT fk_approvals_user FOREIGN KEY (approver_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Addition to the base spec: account closure needs its own manager-approval record.
CREATE TABLE IF NOT EXISTS closure_requests (
    closure_id        VARCHAR(40) NOT NULL,
    account_id        BIGINT UNSIGNED NOT NULL,
    requested_by      BIGINT UNSIGNED NOT NULL,
    status            ENUM('PENDING','APPROVED','REJECTED','COMPLETED','FAILED') NOT NULL DEFAULT 'PENDING',
    reason            VARCHAR(255) NULL,
    decided_by        BIGINT UNSIGNED NULL,
    decision_remarks  VARCHAR(255) NULL,
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    decided_at        TIMESTAMP(6) NULL,
    completed_at      TIMESTAMP NULL,
    PRIMARY KEY (closure_id),
    KEY idx_closure_account (account_id, status),
    CONSTRAINT fk_closure_account FOREIGN KEY (account_id) REFERENCES accounts (account_id),
    CONSTRAINT fk_closure_requester FOREIGN KEY (requested_by) REFERENCES users (user_id),
    CONSTRAINT fk_closure_decider FOREIGN KEY (decided_by) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS audit_logs (
    audit_id     BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    user_id      BIGINT UNSIGNED NULL,
    action       VARCHAR(60)  NOT NULL,
    entity_type  VARCHAR(40)  NOT NULL,
    entity_id    VARCHAR(60)  NULL,
    details      JSON NULL,
    created_at   TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (audit_id),
    KEY idx_audit_entity (entity_type, entity_id),
    KEY idx_audit_user (user_id),
    KEY idx_audit_created (created_at),
    CONSTRAINT fk_audit_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ============================ Event automation (webhook -> queue -> workflow) ============================
-- Durable queue. UNIQUE(source, event_id) is the idempotency key for webhook redelivery.
CREATE TABLE IF NOT EXISTS event_queue (
    event_pk         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    source           VARCHAR(50)  NOT NULL,
    event_id         VARCHAR(100) NOT NULL,
    event_type       VARCHAR(80)  NOT NULL,
    payload          JSON NOT NULL,
    payload_hash     CHAR(64) NOT NULL,
    status           ENUM('PENDING','PROCESSING','COMPLETED','DEAD') NOT NULL DEFAULT 'PENDING',
    attempts         INT UNSIGNED NOT NULL DEFAULT 0,
    max_attempts     INT UNSIGNED NOT NULL DEFAULT 5,
    next_attempt_at  TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    locked_by        VARCHAR(64) NULL,
    locked_at        TIMESTAMP(3) NULL,
    last_error       VARCHAR(1000) NULL,
    received_at      TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    completed_at     TIMESTAMP(3) NULL,
    PRIMARY KEY (event_pk),
    UNIQUE KEY uq_event_source_id (source, event_id),
    KEY idx_event_ready (status, next_attempt_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- One row per execution attempt (full retry history).
CREATE TABLE IF NOT EXISTS workflow_runs (
    run_id       BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    event_pk     BIGINT UNSIGNED NOT NULL,
    attempt      INT UNSIGNED NOT NULL,
    worker_id    VARCHAR(64) NOT NULL,
    status       ENUM('RUNNING','SUCCEEDED','FAILED') NOT NULL DEFAULT 'RUNNING',
    error        VARCHAR(1000) NULL,
    result       JSON NULL,
    started_at   TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    finished_at  TIMESTAMP(3) NULL,
    PRIMARY KEY (run_id),
    KEY idx_runs_event (event_pk, attempt),
    CONSTRAINT fk_runs_event FOREIGN KEY (event_pk) REFERENCES event_queue (event_pk)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Dead-letter queue: events that failed permanently or exhausted their retries. Needs a human decision.
CREATE TABLE IF NOT EXISTS dead_letter_events (
    dlq_id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    event_pk         BIGINT UNSIGNED NOT NULL,
    source           VARCHAR(50)  NOT NULL,
    event_id         VARCHAR(100) NOT NULL,
    event_type       VARCHAR(80)  NOT NULL,
    payload          JSON NOT NULL,
    attempts         INT UNSIGNED NOT NULL,
    last_error       VARCHAR(1000) NULL,
    status           ENUM('OPEN','REPLAYED','DISCARDED') NOT NULL DEFAULT 'OPEN',
    failed_at        TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    resolved_by      BIGINT UNSIGNED NULL,
    resolved_at      TIMESTAMP(3) NULL,
    resolution_note  VARCHAR(255) NULL,
    PRIMARY KEY (dlq_id),
    KEY idx_dlq_status (status, failed_at),
    CONSTRAINT fk_dlq_event FOREIGN KEY (event_pk) REFERENCES event_queue (event_pk),
    CONSTRAINT fk_dlq_user FOREIGN KEY (resolved_by) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- UNIQUE(user_id, dedupe_key) makes "notify" idempotent when an event is retried.
CREATE TABLE IF NOT EXISTS notifications (
    notification_id  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    user_id          BIGINT UNSIGNED NOT NULL,
    title            VARCHAR(150) NOT NULL,
    body             VARCHAR(500) NOT NULL,
    dedupe_key       VARCHAR(100) NULL,
    created_at       TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    read_at          TIMESTAMP(3) NULL,
    PRIMARY KEY (notification_id),
    UNIQUE KEY uq_notification_dedupe (user_id, dedupe_key),
    KEY idx_notif_user (user_id, created_at),
    CONSTRAINT fk_notif_user FOREIGN KEY (user_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
