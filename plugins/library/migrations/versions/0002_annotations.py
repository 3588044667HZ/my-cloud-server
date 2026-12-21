"""library 库标注迁移：library_annotations。"""
from alembic import op

revision = '0002_annotations'
down_revision = '0001_initial'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('''
        CREATE TABLE IF NOT EXISTS library_annotations (
            id TEXT PRIMARY KEY,
            file_id TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            kind TEXT NOT NULL,
            page_index INTEGER NOT NULL DEFAULT 0,
            anchor_json TEXT NOT NULL DEFAULT '{}',
            quote TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            color TEXT NOT NULL DEFAULT '#FFD85A',
            opacity REAL NOT NULL DEFAULT 1.0,
            width REAL NOT NULL DEFAULT 2.5,
            rev INTEGER NOT NULL DEFAULT 1,
            owner_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT
        )
    ''')
    op.execute(
        'CREATE INDEX IF NOT EXISTS idx_library_annotations_file '
        'ON library_annotations(file_id, sha256, deleted_at)'
    )


def downgrade():
    op.execute('DROP TABLE IF EXISTS library_annotations')
