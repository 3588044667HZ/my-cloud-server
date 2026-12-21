"""canvas 插件 API：树 CRUD / ops 同步 / 快照 / 内容寻址资产 / 回收站。

所有 /api/canvas/* 路由由 core/auth/devices.py 全局设备 token guard 保护，
请求内通过 g.device / g.user_id 获取当前设备与单用户身份。
"""
import calendar
import hashlib
import json
import os
import re
import shutil
import time

from flask import Blueprint, Response, g, request

import config
from core.protocol import CODE_CHUNK_CRC, CODE_DISK_FULL, error, success
from core.util import crc32_hex, generate_id, now_iso, utc_ts
from plugins.canvas.db import get_canvas_db

canvas_bp = Blueprint('canvas', __name__)

CANVAS_VERSION = '0.1.0'
CANVAS_TRASH_RETAIN_DAYS = 90
ASSET_CHUNK_SIZE = 4 * 1024 * 1024
MAX_OPS_PER_PUSH = 200
DEFAULT_OPS_LIMIT = 500
MIN_OPS_LIMIT = 1
MAX_OPS_LIMIT = 1000
_SHA_RE = re.compile(r'^[0-9a-f]{64}$')


# ---------- 通用工具 ----------

def _parse_iso(iso):
    try:
        return calendar.timegm(time.strptime(iso, '%Y-%m-%dT%H:%M:%SZ'))
    except (ValueError, TypeError):
        return 0


def _remain_days(deleted_at):
    if not deleted_at:
        return None
    days = CANVAS_TRASH_RETAIN_DAYS - (utc_ts() - _parse_iso(deleted_at)) / 86400.0
    return max(0, int(days))


def _is_expired(deleted_at):
    if not deleted_at:
        return False
    return _parse_iso(deleted_at) < utc_ts() - CANVAS_TRASH_RETAIN_DAYS * 86400


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _loads(text, default=None):
    if text is None:
        return default
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return default


def _normalize_payload(payload):
    if payload is None:
        return {}
    if isinstance(payload, str):
        parsed = _loads(payload, None)
        return parsed if parsed is not None else payload
    return payload


def _parse_int(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    try:
        if isinstance(value, float) and not value.is_integer():
            return default
        return int(value)
    except (ValueError, TypeError):
        return default


def _parse_nonneg_int(value, default=None):
    n = _parse_int(value, default)
    if n is None or n < 0:
        return default
    return n


# ---------- 行 → dict ----------

def _canvas_dict(row):
    return {
        'id': row['id'],
        'title': row['title'],
        'createdAt': row['created_at'],
        'updatedAt': row['updated_at'],
        'deletedAt': row['deleted_at'],
    }


def _section_dict(row):
    return {
        'id': row['id'],
        'canvasId': row['canvas_id'],
        'title': row['title'],
        'orderKey': row['order_key'],
        'createdAt': row['created_at'],
        'updatedAt': row['updated_at'],
        'deletedAt': row['deleted_at'],
    }


def _page_dict(row):
    return {
        'id': row['id'],
        'sectionId': row['section_id'],
        'title': row['title'],
        'orderKey': row['order_key'],
        'width': row['width'],
        'height': row['height'],
        'backgroundAssetId': row['background_asset_id'],
        'createdAt': row['created_at'],
        'updatedAt': row['updated_at'],
        'deletedAt': row['deleted_at'],
    }


def _snapshot_dict(row):
    return {
        'id': row['id'],
        'canvasId': row['canvas_id'],
        'deviceId': row['device_id'],
        'snapshotSeq': row['snapshot_seq'],
        'state': _loads(row['state'], {}),
        'createdAt': row['created_at'],
    }


# ---------- ping ----------

@canvas_bp.route('/api/canvas/ping', methods=['GET'])
def ping():
    return success({'plugin': 'canvas', 'version': CANVAS_VERSION})


# ---------- 树 ----------

@canvas_bp.route('/api/canvas/tree', methods=['GET'])
def tree():
    include_deleted = request.args.get('includeDeleted', '').lower() in ('1', 'true', 'yes')
    db = get_canvas_db()

    sql = 'SELECT * FROM canvases WHERE user_id = ?'
    params = [g.user_id]
    if not include_deleted:
        sql += ' AND deleted_at IS NULL'
    sql += ' ORDER BY created_at ASC, id ASC'
    canvas_rows = db.execute(sql, params).fetchall()

    out = []
    for c in canvas_rows:
        csql = 'SELECT * FROM canvas_sections WHERE canvas_id = ?'
        cparams = [c['id']]
        if not include_deleted:
            csql += ' AND deleted_at IS NULL'
        csql += ' ORDER BY order_key ASC, created_at ASC, id ASC'
        section_rows = db.execute(csql, cparams).fetchall()
        sections = []
        for s in section_rows:
            psql = 'SELECT * FROM canvas_pages WHERE section_id = ?'
            pparams = [s['id']]
            if not include_deleted:
                psql += ' AND deleted_at IS NULL'
            psql += ' ORDER BY order_key ASC, created_at ASC, id ASC'
            page_rows = db.execute(psql, pparams).fetchall()
            pages = []
            for p in page_rows:
                page = _page_dict(p)
                page['canvasId'] = c['id']
                pages.append(page)
            sec = _section_dict(s)
            sec['pages'] = pages
            sections.append(sec)
        canvas = _canvas_dict(c)
        canvas['sections'] = sections
        out.append(canvas)
    return success({'canvases': out})


# ---------- notebooks / canvases ----------

@canvas_bp.route('/api/canvas/canvases', methods=['POST'])
def create_canvas():
    data = request.get_json(silent=True) or {}
    canvas_id = str(data.get('id') or '').strip() or generate_id('cv')
    title = str(data.get('title') or '')
    db = get_canvas_db()
    if db.execute('SELECT 1 FROM canvases WHERE id = ?', (canvas_id,)).fetchone():
        return error('Canvas already exists', code=409, status=409)
    now = now_iso()
    db.execute(
        'INSERT INTO canvases (id, user_id, title, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?)',
        (canvas_id, g.user_id, title, now, now)
    )
    db.commit()
    row = db.execute('SELECT * FROM canvases WHERE id = ?', (canvas_id,)).fetchone()
    return success(_canvas_dict(row))


@canvas_bp.route('/api/canvas/canvases/<canvas_id>', methods=['PUT'])
def update_canvas(canvas_id):
    data = request.get_json(silent=True) or {}
    db = get_canvas_db()
    row = db.execute(
        'SELECT * FROM canvases WHERE id = ? AND deleted_at IS NULL', (canvas_id,)
    ).fetchone()
    if not row:
        return error('Canvas not found', code=10404, status=404)
    title = str(data.get('title')) if 'title' in data else row['title']
    db.execute('UPDATE canvases SET title = ?, updated_at = ? WHERE id = ?',
               (title, now_iso(), canvas_id))
    db.commit()
    row = db.execute('SELECT * FROM canvases WHERE id = ?', (canvas_id,)).fetchone()
    return success(_canvas_dict(row))


@canvas_bp.route('/api/canvas/canvases/<canvas_id>', methods=['DELETE'])
def delete_canvas(canvas_id):
    db = get_canvas_db()
    row = db.execute(
        'SELECT * FROM canvases WHERE id = ? AND deleted_at IS NULL', (canvas_id,)
    ).fetchone()
    if not row:
        return error('Canvas not found', code=10404, status=404)
    now = now_iso()
    db.execute('UPDATE canvases SET deleted_at = ?, updated_at = ? WHERE id = ?',
               (now, now, canvas_id))
    db.commit()
    return success({'id': canvas_id, 'deletedAt': now})


# ---------- sections ----------

@canvas_bp.route('/api/canvas/sections', methods=['POST'])
def create_section():
    data = request.get_json(silent=True) or {}
    canvas_id = str(data.get('canvasId') or '').strip()
    if not canvas_id:
        return error('canvasId is required', code=10400, status=400)
    db = get_canvas_db()
    canvas = db.execute(
        'SELECT * FROM canvases WHERE id = ? AND deleted_at IS NULL', (canvas_id,)
    ).fetchone()
    if not canvas:
        return error('Canvas not found', code=10404, status=404)
    section_id = str(data.get('id') or '').strip() or generate_id('cs')
    if db.execute('SELECT 1 FROM canvas_sections WHERE id = ?', (section_id,)).fetchone():
        return error('Section already exists', code=409, status=409)
    title = str(data.get('title') or '')
    order_key = str(data.get('orderKey')) if data.get('orderKey') is not None else ''
    now = now_iso()
    db.execute(
        'INSERT INTO canvas_sections (id, canvas_id, title, order_key, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (section_id, canvas_id, title, order_key, now, now)
    )
    db.commit()
    row = db.execute('SELECT * FROM canvas_sections WHERE id = ?', (section_id,)).fetchone()
    return success(_section_dict(row))


@canvas_bp.route('/api/canvas/sections/<section_id>', methods=['PUT'])
def update_section(section_id):
    data = request.get_json(silent=True) or {}
    db = get_canvas_db()
    row = db.execute(
        'SELECT * FROM canvas_sections WHERE id = ? AND deleted_at IS NULL', (section_id,)
    ).fetchone()
    if not row:
        return error('Section not found', code=10404, status=404)
    title = str(data.get('title')) if 'title' in data else row['title']
    order_key = (str(data.get('orderKey')) if data.get('orderKey') is not None
                 else row['order_key'])
    db.execute('UPDATE canvas_sections SET title = ?, order_key = ?, updated_at = ? WHERE id = ?',
               (title, order_key, now_iso(), section_id))
    db.commit()
    row = db.execute('SELECT * FROM canvas_sections WHERE id = ?', (section_id,)).fetchone()
    return success(_section_dict(row))


@canvas_bp.route('/api/canvas/sections/<section_id>', methods=['DELETE'])
def delete_section(section_id):
    db = get_canvas_db()
    row = db.execute(
        'SELECT * FROM canvas_sections WHERE id = ? AND deleted_at IS NULL', (section_id,)
    ).fetchone()
    if not row:
        return error('Section not found', code=10404, status=404)
    now = now_iso()
    db.execute('UPDATE canvas_sections SET deleted_at = ?, updated_at = ? WHERE id = ?',
               (now, now, section_id))
    db.commit()
    return success({'id': section_id, 'deletedAt': now})


# ---------- pages ----------

@canvas_bp.route('/api/canvas/pages', methods=['POST'])
def create_page():
    data = request.get_json(silent=True) or {}
    section_id = str(data.get('sectionId') or '').strip()
    if not section_id:
        return error('sectionId is required', code=10400, status=400)
    db = get_canvas_db()
    section = db.execute(
        '''SELECT s.* FROM canvas_sections s JOIN canvases c ON c.id = s.canvas_id
           WHERE s.id = ? AND s.deleted_at IS NULL AND c.deleted_at IS NULL''',
        (section_id,)
    ).fetchone()
    if not section:
        return error('Section not found', code=10404, status=404)
    page_id = str(data.get('id') or '').strip() or generate_id('cp')
    if db.execute('SELECT 1 FROM canvas_pages WHERE id = ?', (page_id,)).fetchone():
        return error('Page already exists', code=409, status=409)
    width = _parse_nonneg_int(data.get('width'), 0)
    height = _parse_nonneg_int(data.get('height'), 0)
    if 'width' in data and data.get('width') is not None and _parse_int(data.get('width')) is None:
        return error('Invalid width', code=10400, status=400)
    if 'height' in data and data.get('height') is not None and _parse_int(data.get('height')) is None:
        return error('Invalid height', code=10400, status=400)
    title = str(data.get('title') or '')
    order_key = str(data.get('orderKey')) if data.get('orderKey') is not None else ''
    bg = data.get('backgroundAssetId')
    background_asset_id = str(bg) if bg is not None else None
    now = now_iso()
    db.execute(
        '''INSERT INTO canvas_pages
           (id, section_id, title, order_key, background_asset_id, width, height,
            created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        (page_id, section_id, title, order_key, background_asset_id,
         width, height, now, now)
    )
    db.commit()
    row = db.execute('SELECT * FROM canvas_pages WHERE id = ?', (page_id,)).fetchone()
    return success(_page_dict(row))


@canvas_bp.route('/api/canvas/pages/<page_id>', methods=['PUT'])
def update_page(page_id):
    data = request.get_json(silent=True) or {}
    db = get_canvas_db()
    row = db.execute(
        'SELECT * FROM canvas_pages WHERE id = ? AND deleted_at IS NULL', (page_id,)
    ).fetchone()
    if not row:
        return error('Page not found', code=10404, status=404)
    title = str(data.get('title')) if 'title' in data else row['title']
    order_key = (str(data.get('orderKey')) if data.get('orderKey') is not None
                 else row['order_key'])
    width = row['width']
    height = row['height']
    if 'width' in data and data.get('width') is not None:
        parsed = _parse_int(data.get('width'))
        if parsed is None or parsed < 0:
            return error('Invalid width', code=10400, status=400)
        width = parsed
    if 'height' in data and data.get('height') is not None:
        parsed = _parse_int(data.get('height'))
        if parsed is None or parsed < 0:
            return error('Invalid height', code=10400, status=400)
        height = parsed
    if 'backgroundAssetId' in data:
        bg = data.get('backgroundAssetId')
        background_asset_id = str(bg) if bg is not None else None
    else:
        background_asset_id = row['background_asset_id']
    db.execute(
        '''UPDATE canvas_pages SET title = ?, order_key = ?, width = ?, height = ?,
           background_asset_id = ?, updated_at = ? WHERE id = ?''',
        (title, order_key, width, height, background_asset_id, now_iso(), page_id)
    )
    db.commit()
    row = db.execute('SELECT * FROM canvas_pages WHERE id = ?', (page_id,)).fetchone()
    return success(_page_dict(row))


@canvas_bp.route('/api/canvas/pages/<page_id>', methods=['DELETE'])
def delete_page(page_id):
    db = get_canvas_db()
    row = db.execute(
        'SELECT * FROM canvas_pages WHERE id = ? AND deleted_at IS NULL', (page_id,)
    ).fetchone()
    if not row:
        return error('Page not found', code=10404, status=404)
    now = now_iso()
    db.execute('UPDATE canvas_pages SET deleted_at = ?, updated_at = ? WHERE id = ?',
               (now, now, page_id))
    db.commit()
    return success({'id': page_id, 'deletedAt': now})


# ---------- ops ----------

def _lww_wins(new_clock, new_device, old_clock, old_device):
    if new_clock != old_clock:
        return new_clock > old_clock
    return (new_device or '') > (old_device or '')


def _extract_block(op_payload, op_page_id):
    """兼容平铺 {id,kind,z,payload} 与嵌套 {block:{...}} / {object:{...}} 形状。"""
    if not isinstance(op_payload, dict):
        return None
    nested = None
    for key in ('block', 'object'):
        if isinstance(op_payload.get(key), dict):
            nested = op_payload.get(key)
            break
    src = nested if nested is not None else op_payload
    block_id = (src.get('id') or src.get('blockId') or src.get('objectId')
                or op_payload.get('id') or op_payload.get('blockId')
                or op_payload.get('objectId'))
    if not block_id:
        return None
    block_id = str(block_id)
    page_id = op_page_id or src.get('pageId') or op_payload.get('pageId')
    kind = str(src.get('kind') or src.get('type') or op_payload.get('kind')
               or op_payload.get('type') or 'unknown')
    z = src.get('z', op_payload.get('z', '0'))
    z = str(z) if z is not None else '0'
    if 'payloadJson' in src:
        inner = src.get('payloadJson')
    elif 'payload' in src:
        inner = src.get('payload')
    else:
        inner = src
    if isinstance(inner, str):
        parsed = _loads(inner, None)
        payload_json = _dumps(parsed) if parsed is not None else inner
    else:
        payload_json = _dumps(inner)
    return block_id, page_id, kind, z, payload_json


def _materialize_put(db, op, device_id, now):
    extracted = _extract_block(op['payload'], op['pageId'])
    if not extracted:
        return
    block_id, page_id, kind, z, payload_json = extracted
    existing = db.execute('SELECT * FROM canvas_blocks WHERE id = ?', (block_id,)).fetchone()
    if existing and not _lww_wins(op['clock'], device_id,
                                  existing['rev_clock'], existing['rev_device']):
        return
    if existing:
        if not page_id:
            page_id = existing['page_id']
        db.execute(
            '''UPDATE canvas_blocks SET page_id = ?, kind = ?, z = ?, payload = ?,
               rev_clock = ?, rev_device = ?, updated_at = ?, deleted_at = NULL
               WHERE id = ?''',
            (page_id or '', kind, z, payload_json, op['clock'], device_id, now, block_id)
        )
    else:
        db.execute(
            '''INSERT INTO canvas_blocks
               (id, page_id, kind, z, payload, rev_clock, rev_device, updated_at, deleted_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)''',
            (block_id, page_id or '', kind, z, payload_json,
             op['clock'], device_id, now)
        )


def _materialize_delete(db, op, device_id, now):
    extracted = _extract_block(op['payload'], op['pageId'])
    if not extracted:
        return
    block_id, page_id, _kind, _z, _payload_json = extracted
    existing = db.execute('SELECT * FROM canvas_blocks WHERE id = ?', (block_id,)).fetchone()
    if existing and not _lww_wins(op['clock'], device_id,
                                  existing['rev_clock'], existing['rev_device']):
        return
    if existing:
        if page_id:
            db.execute(
                '''UPDATE canvas_blocks SET page_id = ?, rev_clock = ?, rev_device = ?,
                   updated_at = ?, deleted_at = ? WHERE id = ?''',
                (page_id, op['clock'], device_id, now, now, block_id)
            )
        else:
            db.execute(
                '''UPDATE canvas_blocks SET rev_clock = ?, rev_device = ?,
                   updated_at = ?, deleted_at = ? WHERE id = ?''',
                (op['clock'], device_id, now, now, block_id)
            )
    else:
        db.execute(
            '''INSERT INTO canvas_blocks
               (id, page_id, kind, z, payload, rev_clock, rev_device, updated_at, deleted_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (block_id, page_id or '', 'unknown', '0', '{}',
             op['clock'], device_id, now, now)
        )


@canvas_bp.route('/api/canvas/ops', methods=['POST'])
def push_ops():
    data = request.get_json(silent=True) or {}
    ops = data.get('ops')
    if not isinstance(ops, list):
        return error('ops must be a list', code=10400, status=400)
    if len(ops) > MAX_OPS_PER_PUSH:
        return error(f'Too many ops (max {MAX_OPS_PER_PUSH})', code=10400, status=400)

    device_id = g.device['device_id']
    validated = []
    for raw in ops:
        if not isinstance(raw, dict):
            return error('Each op must be an object', code=10400, status=400)
        client_op_id = str(raw.get('clientOpId') or '').strip()
        canvas_id = str(raw.get('canvasId') or '').strip()
        op_type = str(raw.get('type') or '').strip()
        if not client_op_id:
            return error('clientOpId is required', code=10400, status=400)
        if not canvas_id:
            return error('canvasId is required', code=10400, status=400)
        if not op_type:
            return error('type is required', code=10400, status=400)
        clock = _parse_int(raw.get('clock', 0), None)
        if clock is None:
            return error('clock must be an integer', code=10400, status=400)
        payload = _normalize_payload(raw.get('payload'))
        page_id = raw.get('pageId')
        if page_id is not None:
            page_id = str(page_id)
        if op_type in ('put_block', 'delete_block'):
            if _extract_block(payload, page_id) is None:
                return error(f'{op_type} requires a block id', code=10400, status=400)
        validated.append({
            'clientOpId': client_op_id,
            'canvasId': canvas_id,
            'pageId': page_id,
            'type': op_type,
            'clock': clock,
            'payload': payload,
        })

    db = get_canvas_db()
    accepted = []
    try:
        for op in validated:
            existing = db.execute(
                'SELECT seq FROM canvas_ops WHERE client_op_id = ?', (op['clientOpId'],)
            ).fetchone()
            if existing:
                accepted.append({'clientOpId': op['clientOpId'], 'seq': existing['seq']})
                continue
            now = now_iso()
            cur = db.execute(
                '''INSERT INTO canvas_ops
                   (canvas_id, page_id, device_id, client_op_id, op_type, payload, clock, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                (op['canvasId'], op['pageId'], device_id, op['clientOpId'],
                 op['type'], _dumps(op['payload']), op['clock'], now)
            )
            seq = cur.lastrowid
            if op['type'] == 'put_block':
                _materialize_put(db, op, device_id, now)
            elif op['type'] == 'delete_block':
                _materialize_delete(db, op, device_id, now)
            db.execute(
                '''INSERT INTO device_cursors (device_id, canvas_id, last_seq)
                   VALUES (?, ?, ?)
                   ON CONFLICT(device_id, canvas_id) DO UPDATE SET last_seq =
                   CASE WHEN excluded.last_seq > device_cursors.last_seq
                        THEN excluded.last_seq ELSE device_cursors.last_seq END''',
                (device_id, op['canvasId'], seq)
            )
            accepted.append({'clientOpId': op['clientOpId'], 'seq': seq})
        db.commit()
    except Exception:
        db.rollback()
        raise

    row = db.execute('SELECT COALESCE(MAX(seq), 0) AS m FROM canvas_ops').fetchone()
    server_seq = int(row['m'] or 0)
    return success({'accepted': accepted, 'serverSeq': server_seq})


@canvas_bp.route('/api/canvas/ops', methods=['GET'])
def pull_ops():
    canvas_id = request.args.get('canvasId', '').strip()
    since_seq = _parse_nonneg_int(request.args.get('sinceSeq', 0), 0)
    limit = _parse_nonneg_int(request.args.get('limit', DEFAULT_OPS_LIMIT), DEFAULT_OPS_LIMIT)
    limit = max(MIN_OPS_LIMIT, min(MAX_OPS_LIMIT, limit or DEFAULT_OPS_LIMIT))

    db = get_canvas_db()
    conditions = ['seq > ?']
    params = [since_seq]
    if canvas_id:
        conditions.append('canvas_id = ?')
        params.append(canvas_id)
    sql = (f"SELECT * FROM canvas_ops WHERE {' AND '.join(conditions)} "
           'ORDER BY seq ASC LIMIT ?')
    params.append(limit + 1)
    rows = db.execute(sql, params).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = []
    for r in rows:
        payload = _loads(r['payload'], {})
        items.append({
            'seq': r['seq'],
            'canvasId': r['canvas_id'],
            'pageId': r['page_id'],
            'deviceId': r['device_id'],
            'clientOpId': r['client_op_id'],
            'type': r['op_type'],
            'clock': r['clock'],
            'payload': payload if payload is not None else {},
            'createdAt': r['created_at'],
        })
    next_seq = items[-1]['seq'] if items else since_seq
    return success({'ops': items, 'nextSeq': next_seq, 'hasMore': has_more})


# ---------- snapshots ----------

@canvas_bp.route('/api/canvas/snapshots', methods=['POST'])
def create_snapshot():
    data = request.get_json(silent=True) or {}
    canvas_id = str(data.get('canvasId') or '').strip()
    if not canvas_id:
        return error('canvasId is required', code=10400, status=400)
    if 'state' not in data:
        return error('state is required', code=10400, status=400)
    state = _normalize_payload(data.get('state'))
    snapshot_seq = data.get('snapshotSeq')
    if snapshot_seq is None:
        row = get_canvas_db().execute(
            'SELECT COALESCE(MAX(seq), 0) AS m FROM canvas_ops WHERE canvas_id = ?',
            (canvas_id,)
        ).fetchone()
        snapshot_seq = int(row['m'] or 0)
    else:
        snapshot_seq = _parse_nonneg_int(snapshot_seq, None)
        if snapshot_seq is None:
            return error('snapshotSeq must be a non-negative integer', code=10400, status=400)
    snapshot_id = str(data.get('id') or '').strip() or generate_id('snap')
    now = now_iso()
    db = get_canvas_db()
    if db.execute('SELECT 1 FROM canvas_snapshots WHERE id = ?', (snapshot_id,)).fetchone():
        return error('Snapshot already exists', code=409, status=409)
    db.execute(
        '''INSERT INTO canvas_snapshots
           (id, canvas_id, device_id, snapshot_seq, state, created_at)
           VALUES (?, ?, ?, ?, ?, ?)''',
        (snapshot_id, canvas_id, g.device['device_id'], snapshot_seq,
         _dumps(state), now)
    )
    db.commit()
    row = db.execute('SELECT * FROM canvas_snapshots WHERE id = ?', (snapshot_id,)).fetchone()
    return success(_snapshot_dict(row))


@canvas_bp.route('/api/canvas/snapshots', methods=['GET'])
def list_snapshots():
    canvas_id = request.args.get('canvasId', '').strip()
    since_seq = _parse_nonneg_int(request.args.get('sinceSeq', 0), 0)
    conditions = []
    params = []
    if canvas_id:
        conditions.append('canvas_id = ?')
        params.append(canvas_id)
    if since_seq > 0:
        conditions.append('snapshot_seq > ?')
        params.append(since_seq)
    sql = 'SELECT rowid AS _rid, * FROM canvas_snapshots'
    if conditions:
        sql += ' WHERE ' + ' AND '.join(conditions)
    sql += ' ORDER BY created_at DESC, _rid DESC'
    rows = get_canvas_db().execute(sql, params).fetchall()
    return success([_snapshot_dict(r) for r in rows])


# ---------- assets ----------

def _asset_root():
    return os.path.join(config.DATA_DIR, 'canvas_assets')


def _asset_path(sha):
    return os.path.join(_asset_root(), sha[:2], sha)


def _chunk_root(sha):
    return os.path.join(_asset_root(), '.chunks', sha)


def _validate_sha(sha):
    sha = (sha or '').strip().lower()
    if not _SHA_RE.match(sha):
        return None
    return sha


def _disk_full_response():
    try:
        root = _asset_root()
        os.makedirs(root, exist_ok=True)
        free = shutil.disk_usage(root).free
        threshold = getattr(config, 'DISK_FREE_THRESHOLD', 0)
        if free < threshold:
            return error('Insufficient disk space', code=CODE_DISK_FULL, status=507)
    except OSError:
        pass
    return None


def _chunk_seqs(chunk_dir):
    seqs = []
    if os.path.isdir(chunk_dir):
        for name in os.listdir(chunk_dir):
            if name.endswith('.part'):
                try:
                    seqs.append(int(name[:-len('.part')]))
                except ValueError:
                    pass
    return sorted(seqs)


@canvas_bp.route('/api/canvas/assets/init', methods=['POST'])
def asset_init():
    data = request.get_json(silent=True) or {}
    sha = _validate_sha(data.get('sha256'))
    if not sha:
        return error('Invalid sha256', code=10400, status=400)
    size = _parse_nonneg_int(data.get('size'), None)
    if size is None:
        return error('Invalid size', code=10400, status=400)
    mime = str(data.get('mime') or 'application/octet-stream')
    db = get_canvas_db()
    row = db.execute('SELECT * FROM canvas_assets WHERE sha256 = ?', (sha,)).fetchone()
    final_path = _asset_path(sha)
    if row and os.path.isfile(final_path):
        return success({
            'exists': True,
            'sha256': sha,
            'size': row['size'],
            'mime': row['mime'],
            'chunkSize': ASSET_CHUNK_SIZE,
        })
    chunk_dir = _chunk_root(sha)
    os.makedirs(chunk_dir, exist_ok=True)
    meta = {
        'sha256': sha,
        'size': size,
        'mime': mime,
        'width': _parse_nonneg_int(data.get('width'), 0) or 0,
        'height': _parse_nonneg_int(data.get('height'), 0) or 0,
    }
    with open(os.path.join(chunk_dir, 'meta.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False)
    return success({
        'exists': False,
        'sha256': sha,
        'size': size,
        'mime': mime,
        'chunkSize': ASSET_CHUNK_SIZE,
    })


@canvas_bp.route('/api/canvas/assets/<sha>/chunks/<int:seq>', methods=['PUT'])
def asset_upload_chunk(sha, seq):
    sha = _validate_sha(sha)
    if not sha:
        return error('Invalid sha256', code=10400, status=400)
    if seq < 0:
        return error('Invalid chunk seq', code=10400, status=400)
    content = request.get_data()
    if not content:
        return error('Empty chunk', code=10400, status=400)
    expected_crc = request.headers.get('X-Chunk-CRC32', '').strip()
    if expected_crc and expected_crc.lower() != crc32_hex(content):
        return error('Chunk CRC32 mismatch', code=CODE_CHUNK_CRC, status=400)
    disk_err = _disk_full_response()
    if disk_err:
        return disk_err
    chunk_dir = _chunk_root(sha)
    os.makedirs(chunk_dir, exist_ok=True)
    with open(os.path.join(chunk_dir, f'{seq:08d}.part'), 'wb') as f:
        f.write(content)
    return success({
        'sha256': sha,
        'seq': seq,
        'received': len(_chunk_seqs(chunk_dir)),
    })


@canvas_bp.route('/api/canvas/assets/<sha>/complete', methods=['POST'])
def asset_complete(sha):
    sha = _validate_sha(sha)
    if not sha:
        return error('Invalid sha256', code=10400, status=400)
    data = request.get_json(silent=True) or {}
    body_sha = _validate_sha(data.get('sha256'))
    if not body_sha or body_sha != sha:
        return error('sha256 mismatch', code=10400, status=400)
    size = _parse_nonneg_int(data.get('size'), None)
    if size is None:
        return error('Invalid size', code=10400, status=400)

    db = get_canvas_db()
    row = db.execute('SELECT * FROM canvas_assets WHERE sha256 = ?', (sha,)).fetchone()
    final_path = _asset_path(sha)
    chunk_dir = _chunk_root(sha)
    meta = {}
    meta_path = os.path.join(chunk_dir, 'meta.json')
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f) or {}
        except (ValueError, OSError):
            meta = {}

    # 秒传 / 重复 complete：已落库且 blob 存在，直接清理分片返回成功
    if row and os.path.isfile(final_path):
        shutil.rmtree(chunk_dir, ignore_errors=True)
        return success({
            'id': row['id'],
            'sha256': sha,
            'size': row['size'],
            'mime': row['mime'],
            'exists': True,
            'deduplicated': True,
        })

    seqs = _chunk_seqs(chunk_dir)
    if not seqs and size != 0:
        return error('No chunks uploaded', code=10400, status=400)
    os.makedirs(chunk_dir, exist_ok=True)
    tmp_path = os.path.join(chunk_dir, 'merged.tmp')
    hasher = hashlib.sha256()
    actual_size = 0
    try:
        with open(tmp_path, 'wb') as out:
            for seq in seqs:
                part = os.path.join(chunk_dir, f'{seq:08d}.part')
                with open(part, 'rb') as f:
                    while True:
                        buf = f.read(1024 * 1024)
                        if not buf:
                            break
                        out.write(buf)
                        hasher.update(buf)
                        actual_size += len(buf)
    except OSError:
        if os.path.isfile(tmp_path):
            os.remove(tmp_path)
        raise

    if actual_size != size:
        os.remove(tmp_path)
        return error('Asset size mismatch', code=10405, status=400)
    digest = hasher.hexdigest()
    if digest != sha:
        os.remove(tmp_path)
        return error('Asset sha256 mismatch', code=10405, status=400)

    disk_err = _disk_full_response()
    if disk_err:
        os.remove(tmp_path)
        return disk_err

    os.makedirs(os.path.dirname(final_path), exist_ok=True)
    if os.path.isfile(final_path):
        os.remove(tmp_path)
    else:
        os.replace(tmp_path, final_path)

    mime = (row['mime'] if row else None) or data.get('mime') or meta.get('mime') \
        or 'application/octet-stream'
    width = _parse_nonneg_int(data.get('width'), meta.get('width', 0)) or 0
    height = _parse_nonneg_int(data.get('height'), meta.get('height', 0)) or 0
    now = now_iso()
    if row:
        db.execute(
            'UPDATE canvas_assets SET mime = ?, size = ?, width = ?, height = ? WHERE sha256 = ?',
            (mime, size, width, height, sha)
        )
        asset_id = row['id']
    else:
        asset_id = sha
        db.execute(
            '''INSERT INTO canvas_assets
               (id, sha256, mime, size, width, height, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (asset_id, sha, mime, size, width, height, now)
        )
    db.commit()
    shutil.rmtree(chunk_dir, ignore_errors=True)
    return success({
        'id': asset_id,
        'sha256': sha,
        'size': size,
        'mime': mime,
        'exists': True,
        'deduplicated': False,
    })


def _file_stream(path, start, length):
    with open(path, 'rb') as f:
        f.seek(start)
        remaining = length
        while remaining > 0:
            buf = f.read(min(65536, remaining))
            if not buf:
                break
            remaining -= len(buf)
            yield buf


@canvas_bp.route('/api/canvas/assets/<sha>', methods=['GET'])
def asset_download(sha):
    sha = _validate_sha(sha)
    if not sha:
        return error('Invalid sha256', code=10400, status=400)
    db = get_canvas_db()
    row = db.execute('SELECT * FROM canvas_assets WHERE sha256 = ?', (sha,)).fetchone()
    final_path = _asset_path(sha)
    if not row or not os.path.isfile(final_path):
        return error('Asset not found', code=10404, status=404)

    total = os.path.getsize(final_path)
    mime = row['mime'] or 'application/octet-stream'
    range_header = request.headers.get('Range', '').strip()
    start, end, status = 0, total - 1, 200
    if range_header:
        if not range_header.startswith('bytes='):
            return Response(status=416, headers={'Content-Range': f'bytes */{total}'})
        spec = range_header[6:].split(',', 1)[0].strip()
        if '-' not in spec:
            return Response(status=416, headers={'Content-Range': f'bytes */{total}'})
        start_s, end_s = spec.split('-', 1)
        try:
            if start_s == '':
                suffix = int(end_s)
                if suffix <= 0:
                    raise ValueError
                start = max(0, total - suffix)
                end = total - 1
            else:
                start = int(start_s)
                end = int(end_s) if end_s != '' else total - 1
        except ValueError:
            return Response(status=416, headers={'Content-Range': f'bytes */{total}'})
        if total == 0 or start < 0 or start >= total or end < start:
            return Response(status=416, headers={'Content-Range': f'bytes */{total}'})
        end = min(end, total - 1)
        status = 206

    length = max(0, end - start + 1)
    body = _file_stream(final_path, start, length) if length > 0 else b''
    resp = Response(body, status=status, mimetype=mime)
    resp.headers['Accept-Ranges'] = 'bytes'
    resp.headers['Content-Length'] = str(length)
    if status == 206:
        resp.headers['Content-Range'] = f'bytes {start}-{end}/{total}'
    return resp


# ---------- trash ----------

def _trash_items(db):
    items = []
    canvases = db.execute(
        'SELECT * FROM canvases WHERE user_id = ? AND deleted_at IS NOT NULL',
        (g.user_id,)
    ).fetchall()
    for r in canvases:
        items.append({
            'type': 'canvas', 'id': r['id'], 'title': r['title'],
            'deletedAt': r['deleted_at'], 'remainDays': _remain_days(r['deleted_at']),
        })
    sections = db.execute(
        '''SELECT s.* FROM canvas_sections s JOIN canvases c ON c.id = s.canvas_id
           WHERE c.user_id = ? AND s.deleted_at IS NOT NULL''',
        (g.user_id,)
    ).fetchall()
    for r in sections:
        items.append({
            'type': 'section', 'id': r['id'], 'title': r['title'],
            'deletedAt': r['deleted_at'], 'remainDays': _remain_days(r['deleted_at']),
        })
    pages = db.execute(
        '''SELECT p.* FROM canvas_pages p
           JOIN canvas_sections s ON s.id = p.section_id
           JOIN canvases c ON c.id = s.canvas_id
           WHERE c.user_id = ? AND p.deleted_at IS NOT NULL''',
        (g.user_id,)
    ).fetchall()
    for r in pages:
        items.append({
            'type': 'page', 'id': r['id'], 'title': r['title'],
            'deletedAt': r['deleted_at'], 'remainDays': _remain_days(r['deleted_at']),
        })
    items.sort(key=lambda x: x['deletedAt'] or '', reverse=True)
    return items


@canvas_bp.route('/api/canvas/trash', methods=['GET'])
def list_trash():
    return success(_trash_items(get_canvas_db()))


def _hard_delete_canvas(db, canvas_id):
    db.execute(
        '''DELETE FROM canvas_blocks WHERE page_id IN (
               SELECT p.id FROM canvas_pages p
               JOIN canvas_sections s ON s.id = p.section_id
               WHERE s.canvas_id = ?)''',
        (canvas_id,)
    )
    db.execute(
        'DELETE FROM canvas_pages WHERE section_id IN '
        '(SELECT id FROM canvas_sections WHERE canvas_id = ?)',
        (canvas_id,)
    )
    db.execute('DELETE FROM canvas_sections WHERE canvas_id = ?', (canvas_id,))
    db.execute('DELETE FROM canvas_snapshots WHERE canvas_id = ?', (canvas_id,))
    db.execute('DELETE FROM canvas_ops WHERE canvas_id = ?', (canvas_id,))
    db.execute('DELETE FROM device_cursors WHERE canvas_id = ?', (canvas_id,))
    db.execute('DELETE FROM canvases WHERE id = ?', (canvas_id,))


def _hard_delete_section(db, section_id):
    db.execute(
        '''DELETE FROM canvas_blocks WHERE page_id IN (
               SELECT id FROM canvas_pages WHERE section_id = ?)''',
        (section_id,)
    )
    db.execute('DELETE FROM canvas_pages WHERE section_id = ?', (section_id,))
    db.execute('DELETE FROM canvas_sections WHERE id = ?', (section_id,))


def _hard_delete_page(db, page_id):
    db.execute('DELETE FROM canvas_blocks WHERE page_id = ?', (page_id,))
    db.execute('DELETE FROM canvas_pages WHERE id = ?', (page_id,))


def _find_trashed(db, item_id):
    row = db.execute(
        'SELECT * FROM canvases WHERE id = ? AND deleted_at IS NOT NULL', (item_id,)
    ).fetchone()
    if row:
        return 'canvas', row
    row = db.execute(
        'SELECT * FROM canvas_sections WHERE id = ? AND deleted_at IS NOT NULL', (item_id,)
    ).fetchone()
    if row:
        return 'section', row
    row = db.execute(
        'SELECT * FROM canvas_pages WHERE id = ? AND deleted_at IS NOT NULL', (item_id,)
    ).fetchone()
    if row:
        return 'page', row
    return None, None


@canvas_bp.route('/api/canvas/trash/restore', methods=['POST'])
def restore_trash():
    data = request.get_json(silent=True) or {}
    item_id = str(data.get('id') or '').strip()
    if not item_id:
        return error('id is required', code=10400, status=400)
    db = get_canvas_db()
    item_type, row = _find_trashed(db, item_id)
    if not item_type:
        return error('Trash item not found', code=10404, status=404)
    table = {'canvas': 'canvases', 'section': 'canvas_sections', 'page': 'canvas_pages'}[item_type]
    db.execute(f'UPDATE {table} SET deleted_at = NULL, updated_at = ? WHERE id = ?',
               (now_iso(), item_id))
    db.commit()
    return success({'type': item_type, 'id': item_id, 'title': row['title']})


@canvas_bp.route('/api/canvas/trash/<item_id>', methods=['DELETE'])
def purge_trash_item(item_id):
    db = get_canvas_db()
    item_type, row = _find_trashed(db, item_id)
    if not item_type:
        return error('Trash item not found', code=10404, status=404)
    if item_type == 'canvas':
        _hard_delete_canvas(db, item_id)
    elif item_type == 'section':
        _hard_delete_section(db, item_id)
    else:
        _hard_delete_page(db, item_id)
    db.commit()
    return success({'type': item_type, 'id': item_id})


def sweep_expired():
    """清除超过 90 天保留期的回收站 tombstone，返回清除数量。"""
    db = get_canvas_db()
    cleared = 0
    canvases = db.execute('SELECT id, deleted_at FROM canvases WHERE deleted_at IS NOT NULL').fetchall()
    for r in canvases:
        if _is_expired(r['deleted_at']):
            _hard_delete_canvas(db, r['id'])
            cleared += 1
    sections = db.execute(
        'SELECT id, deleted_at FROM canvas_sections WHERE deleted_at IS NOT NULL'
    ).fetchall()
    for r in sections:
        if _is_expired(r['deleted_at']):
            exists = db.execute('SELECT 1 FROM canvas_sections WHERE id = ?', (r['id'],)).fetchone()
            if exists:
                _hard_delete_section(db, r['id'])
            cleared += 1
    pages = db.execute(
        'SELECT id, deleted_at FROM canvas_pages WHERE deleted_at IS NOT NULL'
    ).fetchall()
    for r in pages:
        if _is_expired(r['deleted_at']):
            exists = db.execute('SELECT 1 FROM canvas_pages WHERE id = ?', (r['id'],)).fetchone()
            if exists:
                _hard_delete_page(db, r['id'])
            cleared += 1
    if cleared:
        db.commit()
    return cleared
