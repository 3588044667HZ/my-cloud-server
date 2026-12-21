"""library 插件 API：文件夹 / 分块上传 / 文件元数据 / 内容 / 搜索 / 回收站。

所有 /api/library/* 路由由 core/auth/devices.py 全局设备 token guard 保护，
请求内通过 g.user_id / g.device 获取当前身份。
"""
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import time

from flask import Blueprint, g, request, send_file

import config
from core import event_bus, file_store
from core.auth import now_iso
from core.protocol import CODE_CHUNK_CRC, error, success
from core.task_queue import enqueue
from core.trash import is_expired, remain_days
from core.util import crc32_hex, generate_id
from plugins.library.db import get_library_db

library_bp = Blueprint('library', __name__)
log = logging.getLogger('library.api')

LIBRARY_VERSION = '0.1.0'
CHUNK_SIZE = 4 * 1024 * 1024
MAX_TOTAL_SIZE = 500 * 1024 * 1024
ALLOWED_EXTS = {'.doc', '.docx', '.ppt', '.pptx', '.pdf', '.txt', '.md', '.markdown'}
_SHA_RE = re.compile(r'^[0-9a-f]{64}$')

_EXT_MIME = {
    '.doc': 'application/msword',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.ppt': 'application/vnd.ms-powerpoint',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.pdf': 'application/pdf',
    '.txt': 'text/plain',
    '.md': 'text/markdown',
    '.markdown': 'text/markdown',
}


# ---------- 通用工具 ----------

def _parse_int(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    try:
        if isinstance(value, float) and not value.is_integer():
            return default
        return int(value)
    except (ValueError, TypeError):
        return default


def _mime_for_ext(ext):
    return _EXT_MIME.get(ext, 'application/octet-stream')


def _preview_kind(ext):
    ext = (ext or '').lower()
    if ext == '.pdf':
        return 'pdf'
    if ext == '.txt':
        return 'text'
    if ext in ('.md', '.markdown'):
        return 'markdown'
    return 'download'


def _name_norm(name):
    return (name or '').strip().casefold()


def _validate_name(raw):
    """校验名称：非空、≤255、不含 / \\ 或控制字符、非 . / ..。返回 (name, err)。"""
    if not isinstance(raw, str):
        return None, 'name must be a string'
    name = raw.strip()
    if not name:
        return None, 'name is required'
    if name in ('.', '..'):
        return None, 'invalid name'
    if len(name) > 255:
        return None, 'name too long'
    for ch in name:
        if ch in ('/', '\\') or ord(ch) < 32 or ord(ch) == 127:
            return None, 'name contains forbidden characters'
    return name, None


def _normalize_folder_id(value):
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _like_pattern(q):
    escaped = q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f'%{escaped}%'


# ---------- DTO ----------

def _row_to_folder(row):
    return {
        'id': row['id'],
        'parentId': row['parent_id'],
        'name': row['name'],
        'createdAt': row['created_at'],
        'updatedAt': row['updated_at'],
        'deletedAt': row['deleted_at'],
    }


def _row_to_file(row):
    ext = row['ext'] or ''
    return {
        'id': row['id'],
        'folderId': row['folder_id'],
        'name': row['name'],
        'ext': ext,
        'mime': row['mime'],
        'size': row['size'],
        'sha256': row['sha256'],
        'fileRef': row['file_ref'],
        'originalName': row['original_name'],
        'pageCount': row['page_count'] or 0,
        'textStatus': row['text_status'],
        'favorite': bool(row['favorite']),
        'openedAt': row['opened_at'],
        'rev': row['rev'],
        'previewKind': _preview_kind(ext),
        'createdAt': row['created_at'],
        'updatedAt': row['updated_at'],
        'deletedAt': row['deleted_at'],
    }


# ---------- 名称冲突 / 唯一化 ----------

def _folder_in_parent(db, parent_id, norm, exclude_id=None):
    sql = "SELECT id FROM library_folders WHERE deleted_at IS NULL AND name_norm = ?"
    params = [norm]
    if parent_id is None:
        sql += ' AND parent_id IS NULL'
    else:
        sql += ' AND parent_id = ?'
        params.append(parent_id)
    if exclude_id:
        sql += ' AND id != ?'
        params.append(exclude_id)
    return db.execute(sql, params).fetchone() is not None


def _file_in_folder(db, folder_id, norm, exclude_id=None):
    sql = "SELECT id FROM library_files WHERE deleted_at IS NULL AND name_norm = ?"
    params = [norm]
    if folder_id is None:
        sql += ' AND folder_id IS NULL'
    else:
        sql += ' AND folder_id = ?'
        params.append(folder_id)
    if exclude_id:
        sql += ' AND id != ?'
        params.append(exclude_id)
    return db.execute(sql, params).fetchone() is not None


def _name_conflict(db, folder_id, norm, exclude_file_id=None, exclude_folder_id=None):
    if _file_in_folder(db, folder_id, norm, exclude_file_id):
        return True
    if _folder_in_parent(db, folder_id, norm, exclude_folder_id):
        return True
    return False


def _unique_file_name(db, folder_id, name):
    stem, ext = os.path.splitext(name)
    candidate = name
    idx = 0
    while _name_conflict(db, folder_id, _name_norm(candidate)):
        idx += 1
        candidate = f'{stem} ({idx}){ext}'
    return candidate


def _unique_folder_name(db, parent_id, name):
    candidate = name
    idx = 0
    while _name_conflict(db, parent_id, _name_norm(candidate)):
        idx += 1
        candidate = f'{name} ({idx})'
    return candidate


# ---------- 路径 ----------

def _breadcrumb(db, folder_id):
    out = []
    seen = set()
    cur = folder_id
    while cur and cur not in seen:
        seen.add(cur)
        row = db.execute(
            'SELECT id, parent_id, name FROM library_folders WHERE id = ?', (cur,)
        ).fetchone()
        if not row:
            break
        out.append({'id': row['id'], 'name': row['name']})
        cur = row['parent_id']
    out.reverse()
    return out


def _build_folder_path_fn(db):
    rows = db.execute('SELECT id, parent_id, name FROM library_folders').fetchall()
    by_id = {r['id']: r for r in rows}
    cache = {}

    def path_of(fid):
        if not fid:
            return '/'
        if fid in cache:
            return cache[fid]
        names = []
        seen = set()
        cur = fid
        while cur and cur in by_id and cur not in seen:
            seen.add(cur)
            row = by_id[cur]
            names.append(row['name'])
            cur = row['parent_id']
        res = ' / '.join(reversed(names)) if names else '/'
        cache[fid] = res
        return res

    return path_of


def _sync_fts_name(db, file_id, name):
    from plugins.library.indexer import sync_fts_name
    sync_fts_name(db, file_id, name)


# ---------- ping ----------

@library_bp.route('/api/library/ping', methods=['GET'])
def ping():
    return success({'plugin': 'library', 'version': LIBRARY_VERSION})


# ---------- 文件夹 ----------

@library_bp.route('/api/library/list', methods=['GET'])
def list_folder():
    folder_id = _normalize_folder_id(request.args.get('folderId'))
    db = get_library_db()

    folder_row = None
    if folder_id:
        folder_row = db.execute(
            'SELECT * FROM library_folders WHERE id = ? AND deleted_at IS NULL', (folder_id,)
        ).fetchone()
        if not folder_row:
            return error('Folder not found', code=10404, status=404)

    if folder_row:
        folder_rows = db.execute(
            'SELECT * FROM library_folders WHERE parent_id = ? AND deleted_at IS NULL '
            'ORDER BY name_norm ASC, id ASC',
            (folder_id,)
        ).fetchall()
        file_rows = db.execute(
            'SELECT * FROM library_files WHERE folder_id = ? AND deleted_at IS NULL '
            'ORDER BY name_norm ASC, id ASC',
            (folder_id,)
        ).fetchall()
    else:
        folder_rows = db.execute(
            'SELECT * FROM library_folders WHERE parent_id IS NULL AND deleted_at IS NULL '
            'ORDER BY name_norm ASC, id ASC'
        ).fetchall()
        file_rows = db.execute(
            'SELECT * FROM library_files WHERE folder_id IS NULL AND deleted_at IS NULL '
            'ORDER BY name_norm ASC, id ASC'
        ).fetchall()

    folders = []
    for fr in folder_rows:
        item = _row_to_folder(fr)
        item['fileCount'] = db.execute(
            "SELECT COUNT(*) AS c FROM library_files WHERE folder_id = ? AND deleted_at IS NULL",
            (fr['id'],)
        ).fetchone()['c']
        item['folderCount'] = db.execute(
            "SELECT COUNT(*) AS c FROM library_folders WHERE parent_id = ? AND deleted_at IS NULL",
            (fr['id'],)
        ).fetchone()['c']
        folders.append(item)

    return success({
        'folder': _row_to_folder(folder_row) if folder_row else None,
        'breadcrumb': _breadcrumb(db, folder_id) if folder_row else [],
        'folders': folders,
        'files': [_row_to_file(fr) for fr in file_rows],
    })


@library_bp.route('/api/library/folders', methods=['GET'])
def list_folders_flat():
    db = get_library_db()
    rows = db.execute(
        'SELECT * FROM library_folders WHERE deleted_at IS NULL ORDER BY name_norm ASC, id ASC'
    ).fetchall()
    return success({'folders': [_row_to_folder(r) for r in rows]})


@library_bp.route('/api/library/folders', methods=['POST'])
def create_folder():
    data = request.get_json(silent=True) or {}
    name, err = _validate_name(data.get('name'))
    if err:
        return error(err, code=10400, status=400)
    parent_id = _normalize_folder_id(data.get('parentId')) if 'parentId' in data else None
    db = get_library_db()
    if parent_id:
        parent = db.execute(
            'SELECT id FROM library_folders WHERE id = ? AND deleted_at IS NULL', (parent_id,)
        ).fetchone()
        if not parent:
            return error('Parent folder not found', code=10404, status=404)
    norm = _name_norm(name)
    if _name_conflict(db, parent_id, norm):
        return error('Name already exists', code=409, status=409)

    folder_id = generate_id('lf')
    now = now_iso()
    db.execute(
        '''INSERT INTO library_folders
           (id, parent_id, name, name_norm, owner_id, created_at, updated_at,
            deleted_at, trash_group_id, trash_root)
           VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, 0)''',
        (folder_id, parent_id, name, norm, g.user_id, now, now)
    )
    db.commit()
    row = db.execute('SELECT * FROM library_folders WHERE id = ?', (folder_id,)).fetchone()
    return success(_row_to_folder(row))


@library_bp.route('/api/library/folders/<folder_id>', methods=['PUT'])
def update_folder(folder_id):
    data = request.get_json(silent=True) or {}
    db = get_library_db()
    row = db.execute(
        'SELECT * FROM library_folders WHERE id = ? AND deleted_at IS NULL', (folder_id,)
    ).fetchone()
    if not row:
        return error('Folder not found', code=10404, status=404)

    name = row['name']
    if 'name' in data and data.get('name') is not None:
        name, err = _validate_name(data.get('name'))
        if err:
            return error(err, code=10400, status=400)

    parent_id = row['parent_id']
    if 'parentId' in data:
        parent_id = _normalize_folder_id(data.get('parentId'))
        if parent_id == folder_id:
            return error('Cannot move folder into itself', code=10400, status=400)
        if parent_id:
            target = db.execute(
                'SELECT id FROM library_folders WHERE id = ? AND deleted_at IS NULL', (parent_id,)
            ).fetchone()
            if not target:
                return error('Parent folder not found', code=10404, status=404)
            # 防环：沿目标父级向上查找是否包含自身
            cur = parent_id
            seen = set()
            while cur and cur not in seen:
                if cur == folder_id:
                    return error('Cannot move folder into its descendant', code=10400, status=400)
                seen.add(cur)
                p = db.execute(
                    'SELECT parent_id FROM library_folders WHERE id = ?', (cur,)
                ).fetchone()
                cur = p['parent_id'] if p else None

    norm = _name_norm(name)
    if _name_conflict(db, parent_id, norm, exclude_folder_id=folder_id):
        return error('Name already exists', code=409, status=409)

    now = now_iso()
    db.execute(
        'UPDATE library_folders SET name = ?, name_norm = ?, parent_id = ?, updated_at = ? '
        'WHERE id = ?',
        (name, norm, parent_id, now, folder_id)
    )
    db.commit()
    row = db.execute('SELECT * FROM library_folders WHERE id = ?', (folder_id,)).fetchone()
    return success(_row_to_folder(row))


def _descendant_folder_ids(db, root_id):
    ids = [root_id]
    queue = [root_id]
    while queue:
        pid = queue.pop()
        children = db.execute(
            'SELECT id FROM library_folders WHERE parent_id = ? AND deleted_at IS NULL',
            (pid,)
        ).fetchall()
        for c in children:
            if c['id'] not in ids:
                ids.append(c['id'])
                queue.append(c['id'])
    return ids


@library_bp.route('/api/library/folders/<folder_id>', methods=['DELETE'])
def delete_folder(folder_id):
    db = get_library_db()
    row = db.execute(
        'SELECT * FROM library_folders WHERE id = ? AND deleted_at IS NULL', (folder_id,)
    ).fetchone()
    if not row:
        return error('Folder not found', code=10404, status=404)
    now = now_iso()
    group = generate_id('tg')
    folder_ids = _descendant_folder_ids(db, folder_id)
    placeholders = ','.join('?' for _ in folder_ids)
    db.execute(
        f'UPDATE library_folders SET deleted_at = ?, trash_group_id = ?, trash_root = 0, '
        f'updated_at = ? WHERE id IN ({placeholders})',
        [now, group, now, *folder_ids]
    )
    db.execute(
        'UPDATE library_folders SET trash_root = 1 WHERE id = ?', (folder_id,)
    )
    db.execute(
        f'UPDATE library_files SET deleted_at = ?, trash_group_id = ?, trash_root = 0, '
        f'updated_at = ? WHERE deleted_at IS NULL AND folder_id IN ({placeholders})',
        [now, group, now, *folder_ids]
    )
    db.commit()
    return success({'id': folder_id, 'deletedAt': now, 'trashGroupId': group})


# ---------- 上传 ----------

def _uploads_root():
    return os.path.join(config.DATA_DIR, 'library_uploads')


def _chunk_dir(upload_id):
    return os.path.join(_uploads_root(), upload_id)


def _chunk_path(upload_id, seq):
    return os.path.join(_chunk_dir(upload_id), f'{seq:06d}.part')


def _cleanup_upload_files(upload_id):
    shutil.rmtree(_chunk_dir(upload_id), ignore_errors=True)
    merged = os.path.join(_uploads_root(), f'{upload_id}.merged')
    if os.path.isfile(merged):
        try:
            os.remove(merged)
        except OSError:
            pass


def _find_instant_match(db, sha256, size):
    rows = db.execute(
        "SELECT * FROM library_files WHERE deleted_at IS NULL AND sha256 = ? AND size = ? "
        'ORDER BY created_at ASC, id ASC',
        (sha256, size)
    ).fetchall()
    for r in rows:
        if r['file_ref'] and file_store.exists(r['file_ref'], 'library'):
            return r
    return None


@library_bp.route('/api/library/upload/init', methods=['POST'])
def upload_init():
    data = request.get_json(silent=True) or {}
    db = get_library_db()

    # 续传
    resume_id = (data.get('uploadId') or '').strip() if isinstance(data.get('uploadId'), str) else ''
    if resume_id:
        cur = db.execute(
            'SELECT * FROM library_uploads WHERE upload_id = ?', (resume_id,)
        ).fetchone()
        if not cur:
            return error('Upload session not found', code=10404, status=404)
        if cur['status'] != 'open':
            return error('Upload session is not open', code=10400, status=400)
        seqs = json.loads(cur['seqs'] or '[]')
        return success({
            'exists': False,
            'uploadId': resume_id,
            'chunkSize': cur['chunk_size'],
            'totalChunks': cur['total_chunks'],
            'haveBlocks': seqs,
        })

    mode = data.get('mode') or 'create'
    if mode not in ('create', 'replace'):
        return error('Invalid mode', code=10400, status=400)

    total_size = _parse_int(data.get('totalSize'), None)
    if total_size is None or total_size <= 0:
        return error('Invalid totalSize', code=10400, status=400)
    if total_size > MAX_TOTAL_SIZE:
        return error('File too large', code=10413, status=413)

    sha_raw = data.get('sha256')
    sha256 = None
    if sha_raw is not None and str(sha_raw).strip():
        sha256 = str(sha_raw).strip().lower()
        if not _SHA_RE.match(sha256):
            return error('Invalid sha256', code=10400, status=400)

    now = now_iso()

    if mode == 'replace':
        file_id = str(data.get('fileId') or '').strip()
        if not file_id:
            return error('fileId is required', code=10400, status=400)
        target = db.execute(
            'SELECT * FROM library_files WHERE id = ? AND deleted_at IS NULL', (file_id,)
        ).fetchone()
        if not target:
            return error('File not found', code=10404, status=404)

        if data.get('rev') is not None:
            rev = _parse_int(data.get('rev'), None)
            if rev is None:
                return error('Invalid rev', code=10400, status=400)
            if rev != target['rev']:
                return error('Conflict: file rev mismatch', code=409, status=409)

        original_name = target['original_name'] or target['name']
        if data.get('name') is not None and str(data.get('name')).strip():
            new_name, err = _validate_name(data.get('name'))
            if err:
                return error(err, code=10400, status=400)
            new_ext = os.path.splitext(new_name)[1].lower()
            if new_ext != (target['ext'] or '').lower():
                return error('Extension mismatch', code=10400, status=400)
            original_name = new_name

        ext = (target['ext'] or '').lower()
        mime = target['mime'] or _mime_for_ext(ext)

        # 秒传（替换）
        if sha256:
            match = _find_instant_match(db, sha256, total_size)
            if match:
                new_ref = match['file_ref']
                file_store.ref(new_ref)
                old_ref = target['file_ref']
                if old_ref == new_ref:
                    file_store.unref(new_ref)
                elif old_ref:
                    file_store.unref(old_ref)
                try:
                    db.execute(
                        '''UPDATE library_files SET sha256 = ?, size = ?, file_ref = ?, mime = ?,
                           ext = ?, original_name = ?, page_count = 0, text_status = 'pending',
                           rev = rev + 1, updated_at = ? WHERE id = ?''',
                        (sha256, total_size, new_ref, mime, ext, original_name, now, file_id)
                    )
                    db.execute('DELETE FROM library_texts WHERE file_id = ?', (file_id,))
                    db.execute('DELETE FROM library_fts WHERE file_id = ?', (file_id,))
                    db.commit()
                except Exception:
                    db.rollback()
                    file_store.unref(new_ref)
                    raise
                enqueue('library.index', {'fileId': file_id, 'sha256': sha256})
                event_bus.publish('library.file.replaced', {
                    'id': file_id, 'sha256': sha256, 'instant': True,
                })
                fresh = db.execute(
                    'SELECT * FROM library_files WHERE id = ?', (file_id,)
                ).fetchone()
                return success({'exists': True, 'instant': True, 'file': _row_to_file(fresh)})

        upload_id = generate_id('up')
        total_chunks = (total_size + CHUNK_SIZE - 1) // CHUNK_SIZE
        db.execute(
            '''INSERT INTO library_uploads
               (upload_id, mode, target_file_id, folder_id, name, original_name, ext, mime,
                total_size, expected_sha256, expected_rev, chunk_size, total_chunks, seqs,
                status, result_file_id, created_at, updated_at)
               VALUES (?, 'replace', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', 'open', NULL, ?, ?)''',
            (upload_id, file_id, target['folder_id'], target['name'], original_name,
             ext, mime, total_size, sha256, target['rev'], CHUNK_SIZE, total_chunks, now, now)
        )
        db.commit()
        return success({
            'exists': False, 'uploadId': upload_id, 'chunkSize': CHUNK_SIZE,
            'totalChunks': total_chunks, 'haveBlocks': [],
        })

    # create
    name, err = _validate_name(data.get('name'))
    if err:
        return error(err, code=10400, status=400)
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_EXTS:
        return error('File type not supported', code=10415, status=415)
    folder_id = _normalize_folder_id(data.get('folderId')) if 'folderId' in data else None
    if folder_id:
        folder = db.execute(
            'SELECT id FROM library_folders WHERE id = ? AND deleted_at IS NULL', (folder_id,)
        ).fetchone()
        if not folder:
            return error('Folder not found', code=10404, status=404)
    mime = _mime_for_ext(ext)

    # 秒传（新建）
    if sha256:
        match = _find_instant_match(db, sha256, total_size)
        if match:
            file_store.ref(match['file_ref'])
            try:
                unique_name = _unique_file_name(db, folder_id, name)
                file_id = generate_id('li')
                db.execute(
                    '''INSERT INTO library_files
                       (id, folder_id, name, name_norm, ext, mime, size, sha256, file_ref,
                        original_name, page_count, text_status, favorite, opened_at, rev,
                        owner_id, created_at, updated_at, deleted_at, trash_group_id, trash_root)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'pending', 0, NULL, 1,
                               ?, ?, ?, NULL, NULL, 0)''',
                    (file_id, folder_id, unique_name, _name_norm(unique_name), ext, mime,
                     total_size, sha256, match['file_ref'], name, g.user_id, now, now)
                )
                db.commit()
            except Exception:
                db.rollback()
                file_store.unref(match['file_ref'])
                raise
            enqueue('library.index', {'fileId': file_id, 'sha256': sha256})
            event_bus.publish('library.file.uploaded', {
                'id': file_id, 'sha256': sha256, 'instant': True,
            })
            fresh = db.execute(
                'SELECT * FROM library_files WHERE id = ?', (file_id,)
            ).fetchone()
            return success({'exists': True, 'instant': True, 'file': _row_to_file(fresh)})

    upload_id = generate_id('up')
    total_chunks = (total_size + CHUNK_SIZE - 1) // CHUNK_SIZE
    db.execute(
        '''INSERT INTO library_uploads
           (upload_id, mode, target_file_id, folder_id, name, original_name, ext, mime,
            total_size, expected_sha256, expected_rev, chunk_size, total_chunks, seqs,
            status, result_file_id, created_at, updated_at)
           VALUES (?, 'create', NULL, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, '[]', 'open', NULL, ?, ?)''',
        (upload_id, folder_id, name, name, ext, mime, total_size, sha256,
         CHUNK_SIZE, total_chunks, now, now)
    )
    db.commit()
    return success({
        'exists': False, 'uploadId': upload_id, 'chunkSize': CHUNK_SIZE,
        'totalChunks': total_chunks, 'haveBlocks': [],
    })


@library_bp.route('/api/library/upload/<upload_id>/<int:seq>', methods=['PUT'])
def upload_chunk(upload_id, seq):
    db = get_library_db()
    row = db.execute(
        'SELECT * FROM library_uploads WHERE upload_id = ?', (upload_id,)
    ).fetchone()
    if not row:
        return error('Upload session not found', code=10404, status=404)
    if row['status'] != 'open':
        return error('Upload session is not open', code=10400, status=400)
    if seq < 0 or seq >= row['total_chunks']:
        return error('Chunk seq out of range', code=10400, status=400)

    content = request.get_data()
    if not content:
        return error('Empty chunk', code=10400, status=400)
    if len(content) > row['chunk_size']:
        return error('Chunk too large', code=10413, status=413)

    expected_crc = request.headers.get('X-Chunk-CRC32', '').strip()
    if expected_crc and expected_crc.lower() != crc32_hex(content):
        return error('Chunk CRC32 mismatch', code=CODE_CHUNK_CRC, status=400)

    os.makedirs(_chunk_dir(upload_id), exist_ok=True)
    with open(_chunk_path(upload_id, seq), 'wb') as f:
        f.write(content)
    seqs = json.loads(row['seqs'] or '[]')
    if seq not in seqs:
        seqs.append(seq)
        seqs.sort()
    db.execute(
        'UPDATE library_uploads SET seqs = ?, updated_at = ? WHERE upload_id = ?',
        (json.dumps(seqs), now_iso(), upload_id)
    )
    db.commit()
    return success({'uploadId': upload_id, 'seq': seq, 'received': len(seqs)})


def _discard_session(db, upload_id):
    db.execute('DELETE FROM library_uploads WHERE upload_id = ?', (upload_id,))
    db.commit()
    _cleanup_upload_files(upload_id)


@library_bp.route('/api/library/upload/complete', methods=['POST'])
def upload_complete():
    data = request.get_json(silent=True) or {}
    upload_id = (data.get('uploadId') or request.args.get('uploadId') or '')
    upload_id = str(upload_id).strip()
    if not upload_id:
        return error('uploadId is required', code=10400, status=400)

    db = get_library_db()
    row = db.execute(
        'SELECT * FROM library_uploads WHERE upload_id = ?', (upload_id,)
    ).fetchone()
    if not row:
        return error('Upload session not found', code=10404, status=404)

    if row['status'] == 'done':
        if row['result_file_id']:
            target = db.execute(
                'SELECT * FROM library_files WHERE id = ?', (row['result_file_id'],)
            ).fetchone()
            if target:
                return success(_row_to_file(target))
        return error('Upload result not found', code=10404, status=404)

    total_chunks = row['total_chunks']
    chunk_dir = _chunk_dir(upload_id)
    for seq in range(total_chunks):
        if not os.path.isfile(os.path.join(chunk_dir, f'{seq:06d}.part')):
            return error(f'Missing chunk {seq}', code=10400, status=400)

    os.makedirs(_uploads_root(), exist_ok=True)
    merged_path = os.path.join(_uploads_root(), f'{upload_id}.merged')
    hasher = hashlib.sha256()
    actual_size = 0
    with open(merged_path, 'wb') as out:
        for seq in range(total_chunks):
            part = os.path.join(chunk_dir, f'{seq:06d}.part')
            with open(part, 'rb') as f:
                while True:
                    buf = f.read(1024 * 1024)
                    if not buf:
                        break
                    out.write(buf)
                    hasher.update(buf)
                    actual_size += len(buf)

    if actual_size != row['total_size']:
        os.remove(merged_path)
        _discard_session(db, upload_id)
        return error('Size mismatch after merge', code=10405, status=400)
    actual_sha = hasher.hexdigest()
    if row['expected_sha256'] and actual_sha != row['expected_sha256']:
        os.remove(merged_path)
        _discard_session(db, upload_id)
        return error('SHA-256 mismatch after merge', code=10405, status=400)

    now = now_iso()

    # complete 前再次校验目标状态 / rev，避免 put_from_path 后回滚产生孤儿引用
    if row['mode'] == 'replace':
        target = db.execute(
            'SELECT * FROM library_files WHERE id = ? AND deleted_at IS NULL',
            (row['target_file_id'],)
        ).fetchone()
        if not target:
            if os.path.isfile(merged_path):
                os.remove(merged_path)
            return error('Target file not found', code=10404, status=404)
        if row['expected_rev'] and target['rev'] != row['expected_rev']:
            if os.path.isfile(merged_path):
                os.remove(merged_path)
            return error('Conflict: file rev mismatch', code=409, status=409)
        folder_id = target['folder_id']
    else:
        folder_id = row['folder_id']
        if folder_id:
            folder = db.execute(
                'SELECT id FROM library_folders WHERE id = ? AND deleted_at IS NULL', (folder_id,)
            ).fetchone()
            if not folder:
                if os.path.isfile(merged_path):
                    os.remove(merged_path)
                _discard_session(db, upload_id)
                return error('Folder not found', code=10404, status=404)
        target = None

    new_ref = file_store.put_from_path(merged_path, bucket='library')

    try:
        if row['mode'] == 'replace':
            old_ref = target['file_ref']
            if old_ref == new_ref:
                file_store.unref(new_ref)
            elif old_ref:
                file_store.unref(old_ref)
            original_name = row['original_name'] or target['original_name'] or target['name']
            db.execute(
                '''UPDATE library_files SET sha256 = ?, size = ?, file_ref = ?, mime = ?,
                   ext = ?, original_name = ?, page_count = 0, text_status = 'pending',
                   rev = rev + 1, updated_at = ? WHERE id = ?''',
                (actual_sha, row['total_size'], new_ref, row['mime'] or target['mime'],
                 row['ext'], original_name, now, target['id'])
            )
            db.execute('DELETE FROM library_texts WHERE file_id = ?', (target['id'],))
            db.execute('DELETE FROM library_fts WHERE file_id = ?', (target['id'],))
            file_id = target['id']
        else:
            unique_name = _unique_file_name(db, folder_id, row['name'])
            file_id = generate_id('li')
            db.execute(
                '''INSERT INTO library_files
                   (id, folder_id, name, name_norm, ext, mime, size, sha256, file_ref,
                    original_name, page_count, text_status, favorite, opened_at, rev,
                    owner_id, created_at, updated_at, deleted_at, trash_group_id, trash_root)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'pending', 0, NULL, 1,
                           ?, ?, ?, NULL, NULL, 0)''',
                (file_id, folder_id, unique_name, _name_norm(unique_name), row['ext'],
                 row['mime'], row['total_size'], actual_sha, new_ref,
                 row['original_name'] or row['name'], g.user_id, now, now)
            )
        db.execute(
            "UPDATE library_uploads SET status = 'done', result_file_id = ?, updated_at = ? "
            'WHERE upload_id = ?',
            (file_id, now, upload_id)
        )
        db.commit()
    except Exception:
        db.rollback()
        file_store.unref(new_ref)
        if os.path.isfile(merged_path):
            try:
                os.remove(merged_path)
            except OSError:
                pass
        raise

    _cleanup_upload_files(upload_id)
    enqueue('library.index', {'fileId': file_id, 'sha256': actual_sha})
    if row['mode'] == 'replace':
        event_bus.publish('library.file.replaced', {
            'id': file_id, 'sha256': actual_sha, 'instant': False,
        })
    else:
        event_bus.publish('library.file.uploaded', {
            'id': file_id, 'sha256': actual_sha, 'instant': False,
        })
    fresh = db.execute('SELECT * FROM library_files WHERE id = ?', (file_id,)).fetchone()
    return success(_row_to_file(fresh))


def sweep_uploads():
    """清理超过 UPLOAD_SESSION_TTL 的上传会话与暂存目录，返回清理数量。"""
    cutoff = time.time() - config.UPLOAD_SESSION_TTL
    cutoff_iso = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(cutoff))
    db = get_library_db()
    rows = db.execute(
        'SELECT upload_id FROM library_uploads WHERE updated_at < ?', (cutoff_iso,)
    ).fetchall()
    for r in rows:
        _cleanup_upload_files(r['upload_id'])
        db.execute('DELETE FROM library_uploads WHERE upload_id = ?', (r['upload_id'],))
    if rows:
        db.commit()
    return len(rows)


# ---------- 文件元数据 / 内容 ----------

def _sync_fts_for_rename(db, file_id, name):
    _sync_fts_name(db, file_id, name)


@library_bp.route('/api/library/files/<file_id>', methods=['PUT'])
def update_file(file_id):
    data = request.get_json(silent=True) or {}
    db = get_library_db()
    row = db.execute(
        'SELECT * FROM library_files WHERE id = ? AND deleted_at IS NULL', (file_id,)
    ).fetchone()
    if not row:
        return error('File not found', code=10404, status=404)

    if 'rev' in data and data.get('rev') is not None:
        rev = _parse_int(data.get('rev'), None)
        if rev is None:
            return error('Invalid rev', code=10400, status=400)
        if rev != row['rev']:
            return error('Conflict: file rev mismatch', code=409, status=409)

    name = row['name']
    renamed = False
    if 'name' in data and data.get('name') is not None:
        new_name, err = _validate_name(data.get('name'))
        if err:
            return error(err, code=10400, status=400)
        old_ext = (row['ext'] or '').lower()
        new_ext = os.path.splitext(new_name)[1].lower()
        if not new_ext:
            new_name = new_name + row['ext']
        elif new_ext != old_ext:
            return error('Must keep the original extension', code=10400, status=400)
        if new_name != row['name']:
            name = new_name
            renamed = True

    folder_id = row['folder_id']
    if 'folderId' in data:
        folder_id = _normalize_folder_id(data.get('folderId'))
        if folder_id:
            folder = db.execute(
                'SELECT id FROM library_folders WHERE id = ? AND deleted_at IS NULL', (folder_id,)
            ).fetchone()
            if not folder:
                return error('Folder not found', code=10404, status=404)

    norm = _name_norm(name)
    if _name_conflict(db, folder_id, norm, exclude_file_id=file_id):
        return error('Name already exists', code=409, status=409)

    favorite = row['favorite']
    if 'favorite' in data and data.get('favorite') is not None:
        favorite = 1 if bool(data.get('favorite')) else 0

    changed = (
        name != row['name']
        or folder_id != row['folder_id']
        or favorite != row['favorite']
    )
    now = now_iso()
    if changed:
        db.execute(
            '''UPDATE library_files SET name = ?, name_norm = ?, folder_id = ?, favorite = ?,
               rev = rev + 1, updated_at = ? WHERE id = ?''',
            (name, norm, folder_id, favorite, now, file_id)
        )
        if renamed:
            _sync_fts_for_rename(db, file_id, name)
        db.commit()
    fresh = db.execute('SELECT * FROM library_files WHERE id = ?', (file_id,)).fetchone()
    return success(_row_to_file(fresh))


@library_bp.route('/api/library/files/<file_id>/open', methods=['POST'])
def open_file(file_id):
    db = get_library_db()
    row = db.execute(
        'SELECT * FROM library_files WHERE id = ? AND deleted_at IS NULL', (file_id,)
    ).fetchone()
    if not row:
        return error('File not found', code=10404, status=404)
    now = now_iso()
    db.execute('UPDATE library_files SET opened_at = ? WHERE id = ?', (now, file_id))
    db.commit()
    return success({'id': file_id, 'openedAt': now})


@library_bp.route('/api/library/files/<file_id>/reindex', methods=['POST'])
def reindex_file(file_id):
    db = get_library_db()
    row = db.execute(
        'SELECT * FROM library_files WHERE id = ? AND deleted_at IS NULL', (file_id,)
    ).fetchone()
    if not row:
        return error('File not found', code=10404, status=404)
    db.execute(
        "UPDATE library_files SET text_status = 'pending' WHERE id = ?", (file_id,)
    )
    db.commit()
    enqueue('library.index', {'fileId': file_id, 'sha256': row['sha256']})
    fresh = db.execute('SELECT * FROM library_files WHERE id = ?', (file_id,)).fetchone()
    return success(_row_to_file(fresh))


@library_bp.route('/api/library/files/<file_id>', methods=['DELETE'])
def delete_file(file_id):
    db = get_library_db()
    row = db.execute(
        'SELECT * FROM library_files WHERE id = ? AND deleted_at IS NULL', (file_id,)
    ).fetchone()
    if not row:
        return error('File not found', code=10404, status=404)
    now = now_iso()
    group = generate_id('tg')
    db.execute(
        'UPDATE library_files SET deleted_at = ?, trash_group_id = ?, trash_root = 1, '
        'updated_at = ? WHERE id = ?',
        (now, group, now, file_id)
    )
    db.commit()
    return success({'id': file_id, 'deletedAt': now, 'trashGroupId': group})


@library_bp.route('/api/library/files/<file_id>/content', methods=['GET'])
def file_content(file_id):
    db = get_library_db()
    row = db.execute(
        'SELECT * FROM library_files WHERE id = ? AND deleted_at IS NULL', (file_id,)
    ).fetchone()
    if not row:
        return error('File not found', code=10404, status=404)
    path = file_store.find_path(row['file_ref'], 'library')
    if not path:
        return error('File content not found', code=10404, status=404)
    download = request.args.get('download', '').lower() in ('1', 'true', 'yes')
    as_attachment = download or _preview_kind(row['ext']) == 'download'
    return send_file(
        path,
        mimetype=row['mime'] or _mime_for_ext(row['ext']) or 'application/octet-stream',
        as_attachment=as_attachment,
        download_name=row['name'],
        conditional=True,
    )


@library_bp.route('/api/library/favorites', methods=['GET'])
def list_favorites():
    db = get_library_db()
    rows = db.execute(
        'SELECT * FROM library_files WHERE deleted_at IS NULL AND favorite = 1 '
        'ORDER BY updated_at DESC, opened_at DESC, id DESC'
    ).fetchall()
    return success({'files': [_row_to_file(r) for r in rows]})


@library_bp.route('/api/library/recent', methods=['GET'])
def list_recent():
    db = get_library_db()
    rows = db.execute(
        'SELECT * FROM library_files WHERE deleted_at IS NULL AND opened_at IS NOT NULL '
        'ORDER BY opened_at DESC, updated_at DESC, id DESC LIMIT 50'
    ).fetchall()
    return success({'files': [_row_to_file(r) for r in rows]})


# ---------- 搜索 ----------

def _excerpt(body, q):
    if not body:
        return None
    idx = body.lower().find(q.lower())
    if idx < 0:
        return None
    start = max(0, idx - 40)
    end = min(len(body), idx + len(q) + 60)
    text = re.sub(r'\s+', ' ', body[start:end]).strip()
    if start > 0:
        text = '…' + text
    if end < len(body):
        text = text + '…'
    return text[:240]


def _body_match_ids(db, q):
    if len(q) >= 3:
        try:
            match_q = '"' + q.replace('"', '""') + '"'
            rows = db.execute(
                'SELECT f.id FROM library_fts JOIN library_files f ON f.id = library_fts.file_id '
                'WHERE library_fts MATCH ? AND f.deleted_at IS NULL',
                (match_q,)
            ).fetchall()
            return [r['id'] for r in rows], 'fts'
        except sqlite3.OperationalError:
            pass
    pattern = _like_pattern(q)
    rows = db.execute(
        'SELECT t.file_id FROM library_texts t JOIN library_files f ON f.id = t.file_id '
        "WHERE f.deleted_at IS NULL AND t.body LIKE ? ESCAPE '\\'",
        (pattern,)
    ).fetchall()
    return [r['file_id'] for r in rows], 'like'


@library_bp.route('/api/library/search', methods=['GET'])
def search():
    q = (request.args.get('q') or '').strip()
    limit = _parse_int(request.args.get('limit', 50), 50) or 50
    limit = max(1, min(100, limit))
    if not q:
        return success({'query': q, 'files': [], 'folders': []})

    db = get_library_db()
    path_of = _build_folder_path_fn(db)

    name_pattern = _like_pattern(q.casefold())
    title_rows = db.execute(
        "SELECT * FROM library_files WHERE deleted_at IS NULL AND name_norm LIKE ? ESCAPE '\\' "
        'ORDER BY name_norm ASC, id ASC',
        (name_pattern,)
    ).fetchall()
    title_ids = [r['id'] for r in title_rows]

    body_ids, _mode = _body_match_ids(db, q)
    body_set = set(body_ids)
    title_set = set(title_ids)
    body_only_ids = [fid for fid in body_ids if fid not in title_set]

    rows_by_id = {r['id']: r for r in title_rows}
    if body_only_ids:
        placeholders = ','.join('?' for _ in body_only_ids)
        for r in db.execute(
            f'SELECT * FROM library_files WHERE id IN ({placeholders}) AND deleted_at IS NULL '
            'ORDER BY name_norm ASC, id ASC',
            body_only_ids
        ).fetchall():
            rows_by_id[r['id']] = r
    ordered_ids = title_ids + [
        r['id'] for r in sorted(
            (rows_by_id[fid] for fid in body_only_ids if fid in rows_by_id),
            key=lambda x: (x['name_norm'], x['id'])
        )
    ]

    files = []
    for fid in ordered_ids[:limit]:
        frow = rows_by_id.get(fid)
        if not frow:
            continue
        item = _row_to_file(frow)
        item['folderPath'] = path_of(frow['folder_id']) if frow['folder_id'] else '/'
        if fid in body_set:
            trow = db.execute(
                'SELECT body FROM library_texts WHERE file_id = ?', (fid,)
            ).fetchone()
            if trow:
                ex = _excerpt(trow['body'], q)
                if ex:
                    item['excerpt'] = ex
        files.append(item)

    folder_pattern = _like_pattern(q.casefold())
    folder_rows = db.execute(
        "SELECT * FROM library_folders WHERE deleted_at IS NULL AND name_norm LIKE ? "
        "ESCAPE '\\' ORDER BY name_norm ASC, id ASC",
        (folder_pattern,)
    ).fetchall()
    folders = []
    for fr in folder_rows[:limit]:
        item = _row_to_folder(fr)
        item['path'] = path_of(fr['id'])
        folders.append(item)

    return success({'query': q, 'files': files, 'folders': folders})


# ---------- 回收站 ----------

def _purge_file_row(db, row):
    fid = row['id']
    ref = row['file_ref']
    db.execute('DELETE FROM library_texts WHERE file_id = ?', (fid,))
    db.execute('DELETE FROM library_fts WHERE file_id = ?', (fid,))
    db.execute('DELETE FROM library_annotations WHERE file_id = ?', (fid,))
    db.execute('DELETE FROM library_files WHERE id = ?', (fid,))
    if ref:
        file_store.unref(ref)


def _release_group_files_to_root(db, group_id, now):
    rows = db.execute(
        'SELECT * FROM library_files WHERE trash_group_id = ? ORDER BY name_norm ASC, id ASC',
        (group_id,)
    ).fetchall()
    released = 0
    for f in rows:
        final_name = _unique_file_name(db, None, f['name'])
        db.execute(
            'UPDATE library_files SET folder_id = NULL, name = ?, name_norm = ?, deleted_at = NULL, '
            'trash_group_id = NULL, trash_root = 0, updated_at = ? WHERE id = ?',
            (final_name, _name_norm(final_name), now, f['id'])
        )
        if final_name != f['name']:
            _sync_fts_name(db, f['id'], final_name)
        released += 1
    return released


def _purge_folder_group(db, row, now):
    group_id = row['trash_group_id']
    if group_id:
        released = _release_group_files_to_root(db, group_id, now)
        db.execute('DELETE FROM library_folders WHERE trash_group_id = ?', (group_id,))
    else:
        released = 0
        db.execute('DELETE FROM library_folders WHERE id = ?', (row['id'],))
    return released


def _purge_file_group(db, row):
    _purge_file_row(db, row)


def _find_trash_root(db, item_id):
    frow = db.execute(
        'SELECT * FROM library_folders WHERE id = ? AND deleted_at IS NOT NULL AND trash_root = 1',
        (item_id,)
    ).fetchone()
    if frow:
        return 'folder', frow
    frow = db.execute(
        'SELECT * FROM library_files WHERE id = ? AND deleted_at IS NOT NULL AND trash_root = 1',
        (item_id,)
    ).fetchone()
    if frow:
        return 'file', frow
    return None, None


@library_bp.route('/api/library/trash', methods=['GET'])
def trash_list():
    db = get_library_db()
    items = []
    folder_roots = db.execute(
        'SELECT * FROM library_folders WHERE deleted_at IS NOT NULL AND trash_root = 1'
    ).fetchall()
    for fr in folder_roots:
        group_id = fr['trash_group_id']
        if group_id:
            folder_total = db.execute(
                'SELECT COUNT(*) AS c FROM library_folders WHERE trash_group_id = ?',
                (group_id,)
            ).fetchone()['c']
            file_rows = db.execute(
                'SELECT size FROM library_files WHERE trash_group_id = ?', (group_id,)
            ).fetchall()
        else:
            folder_total = 1
            file_rows = db.execute(
                'SELECT size FROM library_files WHERE folder_id = ? AND deleted_at IS NOT NULL',
                (fr['id'],)
            ).fetchall()
        file_count = len(file_rows)
        folder_count = max(0, folder_total - 1)
        items.append({
            'id': fr['id'],
            'type': 'folder',
            'name': fr['name'],
            'deletedAt': fr['deleted_at'],
            'remainDays': remain_days(fr['deleted_at']),
            'size': sum((r['size'] or 0) for r in file_rows),
            'itemCount': file_count + folder_count,
            'fileCount': file_count,
            'folderCount': folder_count,
        })

    file_roots = db.execute(
        'SELECT * FROM library_files WHERE deleted_at IS NOT NULL AND trash_root = 1'
    ).fetchall()
    for fr in file_roots:
        items.append({
            'id': fr['id'],
            'type': 'file',
            'name': fr['name'],
            'deletedAt': fr['deleted_at'],
            'remainDays': remain_days(fr['deleted_at']),
            'size': fr['size'] or 0,
            'itemCount': 1,
            'fileCount': 1,
            'folderCount': 0,
        })

    items.sort(key=lambda x: x['deletedAt'] or '', reverse=True)
    return success({'items': items})


@library_bp.route('/api/library/trash/restore', methods=['POST'])
def trash_restore():
    data = request.get_json(silent=True) or {}
    item_id = str(data.get('id') or '').strip()
    if not item_id:
        return error('id is required', code=10400, status=400)
    db = get_library_db()
    item_type, row = _find_trash_root(db, item_id)
    if not item_type:
        return error('Trash item not found', code=10404, status=404)
    now = now_iso()

    if item_type == 'file':
        parent_id = row['folder_id']
        if parent_id:
            parent = db.execute(
                'SELECT id, deleted_at FROM library_folders WHERE id = ?', (parent_id,)
            ).fetchone()
            if not parent or parent['deleted_at'] is not None:
                parent_id = None
        final_name = _unique_file_name(db, parent_id, row['name'])
        db.execute(
            '''UPDATE library_files SET folder_id = ?, name = ?, name_norm = ?, deleted_at = NULL,
               trash_group_id = NULL, trash_root = 0, updated_at = ? WHERE id = ?''',
            (parent_id, final_name, _name_norm(final_name), now, row['id'])
        )
        if final_name != row['name']:
            _sync_fts_name(db, row['id'], final_name)
        db.commit()
        return success({
            'id': row['id'], 'type': 'file', 'name': final_name, 'parentId': parent_id,
        })

    group_id = row['trash_group_id']
    parent_id = row['parent_id']
    if parent_id:
        parent = db.execute(
            'SELECT id, deleted_at FROM library_folders WHERE id = ?', (parent_id,)
        ).fetchone()
        if not parent or parent['deleted_at'] is not None:
            parent_id = None
    final_name = _unique_folder_name(db, parent_id, row['name'])

    folder_rows = db.execute(
        'SELECT id FROM library_folders WHERE trash_group_id = ?', (group_id,)
    ).fetchall()
    for fr in folder_rows:
        db.execute(
            'UPDATE library_folders SET deleted_at = NULL, trash_group_id = NULL, '
            'trash_root = 0, updated_at = ? WHERE id = ?',
            (now, fr['id'])
        )
    db.execute(
        'UPDATE library_folders SET parent_id = ?, name = ?, name_norm = ? WHERE id = ?',
        (parent_id, final_name, _name_norm(final_name), row['id'])
    )
    file_rows = db.execute(
        'SELECT id FROM library_files WHERE trash_group_id = ?', (group_id,)
    ).fetchall()
    for fr in file_rows:
        db.execute(
            'UPDATE library_files SET deleted_at = NULL, trash_group_id = NULL, '
            'trash_root = 0, updated_at = ? WHERE id = ?',
            (now, fr['id'])
        )
    db.commit()
    return success({
        'id': row['id'], 'type': 'folder', 'name': final_name, 'parentId': parent_id,
    })


@library_bp.route('/api/library/trash/<item_id>', methods=['DELETE'])
def trash_delete(item_id):
    db = get_library_db()
    item_type, row = _find_trash_root(db, item_id)
    if not item_type:
        return error('Trash item not found', code=10404, status=404)
    now = now_iso()
    if item_type == 'folder':
        released = _purge_folder_group(db, row, now)
        db.commit()
        return success({'id': item_id, 'type': 'folder', 'releasedFiles': released})
    _purge_file_group(db, row)
    db.commit()
    file_store.schedule_gc()
    return success({'id': item_id, 'type': 'file', 'releasedFiles': 0})


@library_bp.route('/api/library/trash/empty', methods=['POST'])
def trash_empty():
    db = get_library_db()
    now = now_iso()
    removed = 0
    any_file_purged = False
    folder_roots = db.execute(
        'SELECT * FROM library_folders WHERE deleted_at IS NOT NULL AND trash_root = 1'
    ).fetchall()
    for fr in folder_roots:
        _purge_folder_group(db, fr, now)
        removed += 1
    file_roots = db.execute(
        'SELECT * FROM library_files WHERE deleted_at IS NOT NULL AND trash_root = 1'
    ).fetchall()
    for fr in file_roots:
        exists = db.execute('SELECT 1 FROM library_files WHERE id = ?', (fr['id'],)).fetchone()
        if exists:
            _purge_file_group(db, fr)
            any_file_purged = True
            removed += 1
    if removed:
        db.commit()
    if any_file_purged:
        file_store.schedule_gc()
    return success({'removed': removed})


def sweep_expired():
    """回收站超期清理：按根项整组彻底清除，返回清除的回收站根项数。"""
    db = get_library_db()
    now = now_iso()
    removed = 0
    any_file_purged = False
    folder_roots = db.execute(
        'SELECT * FROM library_folders WHERE deleted_at IS NOT NULL AND trash_root = 1'
    ).fetchall()
    for fr in folder_roots:
        if is_expired(fr['deleted_at']):
            _purge_folder_group(db, fr, now)
            removed += 1
    file_roots = db.execute(
        'SELECT * FROM library_files WHERE deleted_at IS NOT NULL AND trash_root = 1'
    ).fetchall()
    for fr in file_roots:
        if is_expired(fr['deleted_at']):
            _purge_file_group(db, fr)
            any_file_purged = True
            removed += 1
    if removed:
        db.commit()
    if any_file_purged:
        file_store.schedule_gc()
    return removed
