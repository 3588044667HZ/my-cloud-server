"""canvas 库 0002：canvas_snapshots 表 + canvas_ops.clock 列。

snapshotSeq 用于新设备先拉最新快照再补拉 seq > snapshotSeq 的 ops。
"""
from alembic import op
import sqlalchemy as sa

revision = '0002_snapshots'
down_revision = '0001_initial'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    cols = [r[1] for r in conn.execute(sa.text('PRAGMA table_info(canvas_ops)')).fetchall()]
    if 'clock' not in cols:
        op.execute('ALTER TABLE canvas_ops ADD COLUMN clock INTEGER NOT NULL DEFAULT 0')

    op.execute('''
        CREATE TABLE IF NOT EXISTS canvas_snapshots (
            id TEXT PRIMARY KEY,
            canvas_id TEXT NOT NULL,
            device_id TEXT NOT NULL DEFAULT '',
            snapshot_seq INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )
    ''')
    op.execute('CREATE INDEX IF NOT EXISTS idx_canvas_snapshots_canvas_seq '
               'ON canvas_snapshots(canvas_id, snapshot_seq)')


def downgrade():
    op.execute('DROP INDEX IF EXISTS idx_canvas_snapshots_canvas_seq')
    op.execute('DROP TABLE IF EXISTS canvas_snapshots')
