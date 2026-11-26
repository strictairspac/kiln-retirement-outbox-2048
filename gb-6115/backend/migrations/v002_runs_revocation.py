from sqlalchemy import text


# Version 2 adds the batch withdrawal (revocation) trail.
# ADD COLUMN IF NOT EXISTS keeps the migration idempotent on PostgreSQL 16.
def upgrade(connection):
    if connection.dialect.name != "postgresql":
        return
    connection.execute(text("ALTER TABLE runs ADD COLUMN IF NOT EXISTS revoked_at BIGINT"))
    connection.execute(text("ALTER TABLE runs ADD COLUMN IF NOT EXISTS revoked_by VARCHAR(48)"))
