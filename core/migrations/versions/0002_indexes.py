"""core 库索引优化 0002：file_refs(ref_count)。

GC 需要 `SELECT file_id FROM file_refs WHERE ref_count <= 0`，无索引时为全表扫描
（file_refs 每行 = 一个去重文件内容，图库大时行数可观）。
"""
from alembic import op

revision = '0002_indexes'
down_revision = '0001_core'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('CREATE INDEX IF NOT EXISTS idx_file_refs_count ON file_refs(ref_count)')


def downgrade():
    op.execute('DROP INDEX IF EXISTS idx_file_refs_count')
