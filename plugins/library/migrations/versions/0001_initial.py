"""library 库初始迁移：folders / files / uploads / texts / fts。"""
from alembic import op

revision = '0001_initial'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute('''
        CREATE TABLE IF NOT EXISTS library_folders (
            id TEXT PRIMARY KEY,
            parent_id TEXT,
            name TEXT NOT NULL,
            name_norm TEXT NOT NULL DEFAULT '',
            owner_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT,
            trash_group_id TEXT,
            trash_root INTEGER NOT NULL DEFAULT 0
        )
    ''')
    op.execute(
        'CREATE INDEX IF NOT EXISTS idx_library_folders_parent '
        'ON library_folders(parent_id, deleted_at)'
    )
    op.execute(
        'CREATE INDEX IF NOT EXISTS idx_library_folders_trash_group '
        'ON library_folders(trash_group_id)'
    )

    op.execute('''
        CREATE TABLE IF NOT EXISTS library_files (
            id TEXT PRIMARY KEY,
            folder_id TEXT,
            name TEXT NOT NULL,
            name_norm TEXT NOT NULL DEFAULT '',
            ext TEXT NOT NULL DEFAULT '',
            mime TEXT NOT NULL DEFAULT '',
            size INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL DEFAULT '',
            file_ref TEXT NOT NULL DEFAULT '',
            original_name TEXT NOT NULL DEFAULT '',
            page_count INTEGER NOT NULL DEFAULT 0,
            text_status TEXT NOT NULL DEFAULT 'pending',
            favorite INTEGER NOT NULL DEFAULT 0,
            opened_at TEXT,
            rev INTEGER NOT NULL DEFAULT 1,
            owner_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT,
            trash_group_id TEXT,
            trash_root INTEGER NOT NULL DEFAULT 0
        )
    ''')
    op.execute(
        'CREATE INDEX IF NOT EXISTS idx_library_files_folder '
        'ON library_files(folder_id, deleted_at)'
    )
    op.execute(
        'CREATE INDEX IF NOT EXISTS idx_library_files_sha '
        'ON library_files(sha256)'
    )
    op.execute(
        'CREATE INDEX IF NOT EXISTS idx_library_files_favorite '
        'ON library_files(favorite)'
    )
    op.execute(
        'CREATE INDEX IF NOT EXISTS idx_library_files_trash_group '
        'ON library_files(trash_group_id)'
    )

    op.execute('''
        CREATE TABLE IF NOT EXISTS library_uploads (
            upload_id TEXT PRIMARY KEY,
            mode TEXT NOT NULL DEFAULT 'create',
            target_file_id TEXT,
            folder_id TEXT,
            name TEXT NOT NULL DEFAULT '',
            original_name TEXT NOT NULL DEFAULT '',
            ext TEXT NOT NULL DEFAULT '',
            mime TEXT NOT NULL DEFAULT '',
            total_size INTEGER NOT NULL DEFAULT 0,
            expected_sha256 TEXT,
            expected_rev INTEGER DEFAULT 0,
            chunk_size INTEGER NOT NULL DEFAULT 0,
            total_chunks INTEGER NOT NULL DEFAULT 0,
            seqs TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'open',
            result_file_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    ''')

    op.execute('''
        CREATE TABLE IF NOT EXISTS library_texts (
            file_id TEXT PRIMARY KEY,
            body TEXT NOT NULL DEFAULT ''
        )
    ''')

    op.execute('''
        CREATE VIRTUAL TABLE IF NOT EXISTS library_fts USING fts5(
            file_id UNINDEXED,
            name,
            body,
            tokenize='trigram'
        )
    ''')


def downgrade():
    op.execute('DROP TABLE IF EXISTS library_fts')
    op.execute('DROP TABLE IF EXISTS library_texts')
    op.execute('DROP TABLE IF EXISTS library_uploads')
    op.execute('DROP TABLE IF EXISTS library_files')
    op.execute('DROP TABLE IF EXISTS library_folders')
