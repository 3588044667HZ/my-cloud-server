"""canvas 库初始迁移：canvases / sections / pages / blocks / assets / ops / cursors。"""
from alembic import op

revision = '0001_initial'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute('''
        CREATE TABLE IF NOT EXISTS canvases (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT
        )
    ''')
    op.execute('CREATE INDEX IF NOT EXISTS idx_canvases_user ON canvases(user_id)')

    op.execute('''
        CREATE TABLE IF NOT EXISTS canvas_sections (
            id TEXT PRIMARY KEY,
            canvas_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            order_key TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT
        )
    ''')
    op.execute('CREATE INDEX IF NOT EXISTS idx_canvas_sections_canvas ON canvas_sections(canvas_id)')

    op.execute('''
        CREATE TABLE IF NOT EXISTS canvas_pages (
            id TEXT PRIMARY KEY,
            section_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            order_key TEXT NOT NULL DEFAULT '',
            background_asset_id TEXT,
            width INTEGER NOT NULL DEFAULT 0,
            height INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT
        )
    ''')
    op.execute('CREATE INDEX IF NOT EXISTS idx_canvas_pages_section ON canvas_pages(section_id)')

    op.execute('''
        CREATE TABLE IF NOT EXISTS canvas_blocks (
            id TEXT PRIMARY KEY,
            page_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            z TEXT NOT NULL DEFAULT '0',
            payload TEXT NOT NULL DEFAULT '{}',
            rev_clock INTEGER NOT NULL DEFAULT 0,
            rev_device TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            deleted_at TEXT
        )
    ''')
    op.execute('CREATE INDEX IF NOT EXISTS idx_canvas_blocks_page ON canvas_blocks(page_id)')

    op.execute('''
        CREATE TABLE IF NOT EXISTS canvas_assets (
            id TEXT PRIMARY KEY,
            sha256 TEXT NOT NULL UNIQUE,
            mime TEXT NOT NULL DEFAULT '',
            size INTEGER NOT NULL DEFAULT 0,
            width INTEGER NOT NULL DEFAULT 0,
            height INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
    ''')
    op.execute('CREATE INDEX IF NOT EXISTS idx_canvas_assets_sha ON canvas_assets(sha256)')

    op.execute('''
        CREATE TABLE IF NOT EXISTS canvas_ops (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            canvas_id TEXT NOT NULL,
            page_id TEXT,
            device_id TEXT NOT NULL,
            client_op_id TEXT NOT NULL UNIQUE,
            op_type TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )
    ''')
    op.execute('CREATE INDEX IF NOT EXISTS idx_canvas_ops_canvas_seq ON canvas_ops(canvas_id, seq)')

    op.execute('''
        CREATE TABLE IF NOT EXISTS device_cursors (
            device_id TEXT NOT NULL,
            canvas_id TEXT NOT NULL,
            last_seq INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, canvas_id)
        )
    ''')


def downgrade():
    op.execute('DROP TABLE IF EXISTS device_cursors')
    op.execute('DROP TABLE IF EXISTS canvas_ops')
    op.execute('DROP TABLE IF EXISTS canvas_assets')
    op.execute('DROP TABLE IF EXISTS canvas_blocks')
    op.execute('DROP TABLE IF EXISTS canvas_pages')
    op.execute('DROP TABLE IF EXISTS canvas_sections')
    op.execute('DROP TABLE IF EXISTS canvases')
