"""photos 库索引优化 0002：回收站/上传会话扫描走索引。

- photos(deleted_at)：回收站列表与超期清理的 WHERE deleted_at IS NOT NULL
- uploads(updated_at)：孤儿上传会话清理的 WHERE updated_at < ?
"""
from alembic import op

revision = '0002_indexes'
down_revision = '0001_initial'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('CREATE INDEX IF NOT EXISTS idx_photos_deleted ON photos(deleted_at)')
    op.execute('CREATE INDEX IF NOT EXISTS idx_uploads_updated ON uploads(updated_at)')


def downgrade():
    op.execute('DROP INDEX IF EXISTS idx_uploads_updated')
    op.execute('DROP INDEX IF EXISTS idx_photos_deleted')
