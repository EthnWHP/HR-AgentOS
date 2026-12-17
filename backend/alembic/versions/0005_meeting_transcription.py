"""腾讯预约、改期占位和待校对逐字稿。现有本地面试无需补数据。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("meeting", "draft"):
        op.add_column("interviews", sa.Column(name, JSONB(), nullable=True))
    for name in ("reserved_start", "reserved_end"):
        op.add_column("interviews", sa.Column(name, sa.DateTime(timezone=True), nullable=True))


def downgrade():
    for name in ("reserved_end", "reserved_start", "draft", "meeting"):
        op.drop_column("interviews", name)
