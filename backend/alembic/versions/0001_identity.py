"""工作台初始身份表及两个内置角色。"""

from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    common = """id uuid PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now()"""
    op.execute(f"""CREATE TABLE users (
        {common}, username varchar(48) NOT NULL UNIQUE, email varchar(254) NOT NULL UNIQUE,
        employee_id varchar(64) UNIQUE, department varchar(100), hashed_password text NOT NULL,
        is_active boolean NOT NULL DEFAULT true, last_login_at timestamptz
    )""")
    op.execute(f"""CREATE TABLE roles (
        {common}, name varchar(16) NOT NULL UNIQUE CHECK (name IN ('admin', 'user')),
        is_builtin boolean NOT NULL DEFAULT true
    )""")
    op.execute(
        """INSERT INTO roles(id, name) VALUES (gen_random_uuid(),'user'), (gen_random_uuid(),'admin')"""
    )
    op.execute("""CREATE TABLE user_roles (
        user_id uuid REFERENCES users ON DELETE CASCADE,
        role_id uuid REFERENCES roles ON DELETE CASCADE, PRIMARY KEY(user_id,role_id)
    )""")
    op.create_index("ix_user_roles_role_id", "user_roles", ["role_id"])
    op.execute(f"""CREATE TABLE refresh_tokens (
        {common}, user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
        token_hash varchar(64) NOT NULL UNIQUE, expires_at timestamptz NOT NULL,
        revoked_at timestamptz, rotated_from uuid REFERENCES refresh_tokens
    )""")
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])


def downgrade():
    for name in ("refresh_tokens", "user_roles", "roles", "users"):
        op.drop_table(name)
