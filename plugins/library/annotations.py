"""library 插件 PDF 标注 API。

所有 /api/library/* 路由由 core/auth/devices.py 全局设备 token guard 保护，
请求内通过 g.user_id 获取当前身份。
"""
import json
import math
import re

from flask import Blueprint, g, request

from core.auth import now_iso
from core.protocol import error, success
from plugins.library.db import get_library_db

annotations_bp = Blueprint('library_annotations', __name__)

KINDS = {'highlight', 'underline', 'strikeout', 'ink', 'note', 'bookmark'}
_ID_RE = re.compile(r'^[A-Za-z0-9_-]{4,80}$')
_COLOR_RE = re.compile(r'^#[0-9A-Fa-f]{6}$')

MAX_ANCHOR_BYTES = 300000
MAX_QUOTE_CHARS = 10000
MAX_NOTE_CHARS = 20000
DEFAULT_COLOR = '#FFD85A'
DEFAULT_OPACITY = 1.0
DEFAULT_WIDTH = 2.5
MIN_OPACITY = 0.0
MAX_OPACITY = 1.0
MIN_WIDTH = 0.5
MAX_WIDTH = 20.0


def _row_to_annotation(row):
    try:
        anchor = json.loads(row['anchor_json'] or '{}')
    except (ValueError, TypeError):
        anchor = {}
    if not isinstance(anchor, dict):
        anchor = {}
    return {
        'id': row['id'],
        'fileId': row['file_id'],
        'sha256': row['sha256'],
        'kind': row['kind'],
        'pageIndex': row['page_index'],
        'anchor': anchor,
        'quote': row['quote'],
        'note': row['note'],
        'color': row['color'],
        'opacity': row['opacity'],
        'width': row['width'],
        'rev': row['rev'],
        'createdAt': row['created_at'],
        'updatedAt': row['updated_at'],
    }


def _validate_id(annotation_id):
    if not isinstance(annotation_id, str) or not _ID_RE.match(annotation_id):
        return 'Invalid annotation id'
    return None


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_payload(data):
    """校验 PUT body，返回 (fields, err)。fields 为规范化后的列值 dict。"""
    kind = data.get('kind')
    if not isinstance(kind, str) or kind not in KINDS:
        return None, 'Invalid kind'

    page_index = data.get('pageIndex')
    if isinstance(page_index, bool) or not isinstance(page_index, int) or page_index < 0:
        return None, 'Invalid pageIndex'

    anchor = data.get('anchor')
    if not isinstance(anchor, dict):
        return None, 'anchor must be a JSON object'
    anchor_json = json.dumps(anchor, separators=(',', ':'), ensure_ascii=False)
    if len(anchor_json.encode('utf-8')) > MAX_ANCHOR_BYTES:
        return None, 'anchor too large'

    quote = data.get('quote', '')
    if quote is None:
        quote = ''
    if not isinstance(quote, str):
        return None, 'Invalid quote'
    if len(quote) > MAX_QUOTE_CHARS:
        return None, 'quote too long'

    note = data.get('note', '')
    if note is None:
        note = ''
    if not isinstance(note, str):
        return None, 'Invalid note'
    if len(note) > MAX_NOTE_CHARS:
        return None, 'note too long'

    color = data.get('color', DEFAULT_COLOR)
    if color is None:
        color = DEFAULT_COLOR
    if not isinstance(color, str) or not _COLOR_RE.match(color):
        return None, 'Invalid color'

    opacity = data.get('opacity', DEFAULT_OPACITY)
    if opacity is None:
        opacity = DEFAULT_OPACITY
    if not _is_number(opacity) or not math.isfinite(opacity):
        return None, 'Invalid opacity'
    opacity = float(opacity)
    if opacity < MIN_OPACITY or opacity > MAX_OPACITY:
        return None, 'Invalid opacity'

    width = data.get('width', DEFAULT_WIDTH)
    if width is None:
        width = DEFAULT_WIDTH
    if not _is_number(width) or not math.isfinite(width):
        return None, 'Invalid width'
    width = float(width)
    if width < MIN_WIDTH or width > MAX_WIDTH:
        return None, 'Invalid width'

    return {
        'kind': kind,
        'page_index': page_index,
        'anchor_json': anchor_json,
        'quote': quote,
        'note': note,
        'color': color,
        'opacity': opacity,
        'width': width,
    }, None


def _active_file(db, file_id):
    return db.execute(
        'SELECT * FROM library_files WHERE id = ? AND deleted_at IS NULL', (file_id,)
    ).fetchone()


@annotations_bp.route('/api/library/files/<file_id>/annotations', methods=['GET'])
def list_annotations(file_id):
    db = get_library_db()
    file_row = _active_file(db, file_id)
    if not file_row:
        return error('File not found', code=10404, status=404)
    sha256 = file_row['sha256']
    rows = db.execute(
        '''SELECT * FROM library_annotations
           WHERE file_id = ? AND sha256 = ? AND deleted_at IS NULL
           ORDER BY page_index ASC, created_at ASC, id ASC''',
        (file_id, sha256)
    ).fetchall()
    return success({
        'sha256': sha256,
        'annotations': [_row_to_annotation(r) for r in rows],
    })


@annotations_bp.route('/api/library/annotations/<annotation_id>', methods=['PUT'])
def save_annotation(annotation_id):
    id_err = _validate_id(annotation_id)
    if id_err:
        return error(id_err, code=10400, status=400)

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return error('Invalid JSON body', code=10400, status=400)

    file_id = data.get('fileId')
    if not isinstance(file_id, str) or not file_id.strip():
        return error('fileId is required', code=10400, status=400)
    file_id = file_id.strip()

    sha256 = data.get('sha256')
    if not isinstance(sha256, str) or not sha256.strip():
        return error('sha256 is required', code=10400, status=400)

    db = get_library_db()
    file_row = _active_file(db, file_id)
    if not file_row:
        return error('File not found', code=10404, status=404)

    if file_row['sha256'] != sha256:
        return error('File content changed; reload annotations', code=409, status=409)

    fields, err = _validate_payload(data)
    if err:
        return error(err, code=10400, status=400)

    rev_raw = data.get('rev')
    rev_arg = None
    if rev_raw is not None:
        if isinstance(rev_raw, bool):
            return error('Invalid rev', code=10400, status=400)
        try:
            rev_arg = int(rev_raw)
        except (ValueError, TypeError):
            return error('Invalid rev', code=10400, status=400)

    now = now_iso()
    existing = db.execute(
        'SELECT * FROM library_annotations WHERE id = ?', (annotation_id,)
    ).fetchone()

    if existing is not None:
        if existing['file_id'] != file_id or existing['sha256'] != sha256:
            return error('Conflict: annotation belongs to different file content',
                         code=409, status=409)
        if rev_arg is not None and rev_arg != existing['rev']:
            return error('Conflict: annotation rev mismatch', code=409, status=409)
        new_rev = existing['rev'] + 1
        db.execute(
            '''UPDATE library_annotations SET
                 kind = ?, page_index = ?, anchor_json = ?, quote = ?, note = ?,
                 color = ?, opacity = ?, width = ?, rev = ?, updated_at = ?, deleted_at = NULL
               WHERE id = ?''',
            (fields['kind'], fields['page_index'], fields['anchor_json'],
             fields['quote'], fields['note'], fields['color'], fields['opacity'],
             fields['width'], new_rev, now, annotation_id)
        )
        db.commit()
        row = db.execute(
            'SELECT * FROM library_annotations WHERE id = ?', (annotation_id,)
        ).fetchone()
        return success(_row_to_annotation(row))

    db.execute(
        '''INSERT INTO library_annotations
           (id, file_id, sha256, kind, page_index, anchor_json, quote, note,
            color, opacity, width, rev, owner_id, created_at, updated_at, deleted_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, NULL)''',
        (annotation_id, file_id, sha256, fields['kind'], fields['page_index'],
         fields['anchor_json'], fields['quote'], fields['note'], fields['color'],
         fields['opacity'], fields['width'], g.user_id, now, now)
    )
    db.commit()
    row = db.execute(
        'SELECT * FROM library_annotations WHERE id = ?', (annotation_id,)
    ).fetchone()
    return success(_row_to_annotation(row))


@annotations_bp.route('/api/library/annotations/<annotation_id>', methods=['DELETE'])
def delete_annotation(annotation_id):
    id_err = _validate_id(annotation_id)
    if id_err:
        return error(id_err, code=10400, status=400)

    db = get_library_db()
    row = db.execute(
        'SELECT * FROM library_annotations WHERE id = ?', (annotation_id,)
    ).fetchone()
    if row is None:
        return error('Annotation not found', code=10404, status=404)
    if row['deleted_at'] is not None:
        return success({
            'id': row['id'],
            'deletedAt': row['deleted_at'],
            'rev': row['rev'],
        })
    now = now_iso()
    new_rev = row['rev'] + 1
    db.execute(
        'UPDATE library_annotations SET deleted_at = ?, updated_at = ?, rev = ? WHERE id = ?',
        (now, now, new_rev, annotation_id)
    )
    db.commit()
    return success({'id': annotation_id, 'deletedAt': now, 'rev': new_rev})


@annotations_bp.route('/api/library/files/<file_id>/annotations', methods=['DELETE'])
def clear_annotations(file_id):
    db = get_library_db()
    file_row = _active_file(db, file_id)
    if not file_row:
        return error('File not found', code=10404, status=404)
    now = now_iso()
    cur = db.execute(
        '''UPDATE library_annotations
           SET deleted_at = ?, updated_at = ?, rev = rev + 1
           WHERE file_id = ? AND sha256 = ? AND deleted_at IS NULL''',
        (now, now, file_id, file_row['sha256'])
    )
    removed = cur.rowcount
    db.commit()
    return success({'removed': removed})
