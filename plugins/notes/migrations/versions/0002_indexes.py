"""notes 库索引优化 0002：notes(deleted_at)。

回收站列表与超期清理的 WHERE deleted_at IS NOT NULL / deleted_at < ?
"""
from alembic import op

revision = '0002_indexes'
down_revision = '0001_initial'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('CREATE INDEX IF NOT EXISTS idx_notes_deleted ON notes(deleted_at)')


def downgrade():
    op.execute('DROP INDEX IF EXISTS idx_notes_deleted')
