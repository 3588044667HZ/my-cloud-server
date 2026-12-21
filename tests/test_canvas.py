"""canvas 插件测试：鉴权 / 树 CRUD / ops 同步 / LWW / 快照 / 资产 / 回收站 / 备份。"""
import hashlib
import importlib.util
import os
import sqlite3
import time
import uuid

import pytest

from core.util import crc32_hex


def _uid(prefix='t'):
    return f'{prefix}-{uuid.uuid4().hex[:10]}'


def _db():
    from core.db import connect
    from plugins.canvas.db import canvas_db_path
    return connect(canvas_db_path())


def _pair(client, admin_headers, device_id, name='canvas-dev'):
    r = client.post('/api/admin/devices/pair-code', headers=admin_headers)
    code = r.json['data']['code']
    r = client.post('/api/devices/pair',
                    json={'code': code, 'deviceId': device_id, 'name': name})
    assert r.status_code == 200, r.json
    return {'Authorization': f"Bearer {r.json['data']['token']}"}, r.json['data']['deviceId']


def _create_canvas(client, headers, title='test canvas', cid=None):
    body = {'title': title}
    if cid:
        body['id'] = cid
    r = client.post('/api/canvas/canvases', json=body, headers=headers)
    assert r.status_code == 200, r.json
    return r.json['data']['id']


def _create_section(client, headers, canvas_id, title='sec', sid=None):
    body = {'canvasId': canvas_id, 'title': title}
    if sid:
        body['id'] = sid
    r = client.post('/api/canvas/sections', json=body, headers=headers)
    assert r.status_code == 200, r.json
    return r.json['data']['id']


def _create_page(client, headers, section_id, title='page', pid=None, **kwargs):
    body = {'sectionId': section_id, 'title': title, **kwargs}
    if pid:
        body['id'] = pid
    r = client.post('/api/canvas/pages', json=body, headers=headers)
    assert r.status_code == 200, r.json
    return r.json['data']['id']


class TestPingAuth:
    def test_ping_with_auth(self, client, auth_headers):
        r = client.get('/api/canvas/ping', headers=auth_headers)
        assert r.status_code == 200
        assert r.json['code'] == 0
        assert r.json['data'] == {'plugin': 'canvas', 'version': '0.1.0'}

    def test_auth_required(self, client):
        r = client.get('/api/canvas/ping')
        assert r.status_code == 401
        assert r.json['code'] == 10401
        r = client.get('/api/canvas/tree')
        assert r.status_code == 401
        assert r.json['code'] == 10401

    def test_bad_token(self, client):
        r = client.get('/api/canvas/tree', headers={'Authorization': 'Bearer nope'})
        assert r.status_code == 401
        assert r.json['code'] == 10401


class TestTreeCrudTrash:
    def test_tree_crud_and_trash_restore(self, client, auth_headers):
        cid = _create_canvas(client, auth_headers, '我的画布')
        sid = _create_section(client, auth_headers, cid, '章节', sid=f'{cid}-sec')
        pid = _create_page(client, auth_headers, sid, '第一页', pid=f'{cid}-page',
                           width=800, height=600, orderKey='a', backgroundAssetId='bg1')
        pid2 = _create_page(client, auth_headers, sid, '第二页', orderKey='b')

        r = client.get('/api/canvas/tree', headers=auth_headers)
        assert r.status_code == 200 and r.json['code'] == 0
        canvases = {c['id']: c for c in r.json['data']['canvases']}
        assert cid in canvases
        secs = {s['id']: s for s in canvases[cid]['sections']}
        assert sid in secs
        pages = {p['id']: p for p in secs[sid]['pages']}
        assert pages[pid]['title'] == '第一页'
        assert pages[pid]['width'] == 800 and pages[pid]['height'] == 600
        assert pages[pid]['orderKey'] == 'a'
        assert pages[pid]['backgroundAssetId'] == 'bg1'
        assert [p['id'] for p in secs[sid]['pages']] == [pid, pid2]

        # 更新
        r = client.put(f'/api/canvas/canvases/{cid}', json={'title': '改名'}, headers=auth_headers)
        assert r.json['data']['title'] == '改名'
        r = client.put(f'/api/canvas/sections/{sid}', json={'title': '新章节', 'orderKey': '2'},
                       headers=auth_headers)
        assert r.json['data']['title'] == '新章节' and r.json['data']['orderKey'] == '2'
        r = client.put(f'/api/canvas/pages/{pid}', json={'title': '改页', 'width': 1024},
                       headers=auth_headers)
        assert r.json['data']['title'] == '改页' and r.json['data']['width'] == 1024

        # 软删页 → 树隐藏，回收站可见
        r = client.delete(f'/api/canvas/pages/{pid}', headers=auth_headers)
        assert r.status_code == 200
        r = client.get('/api/canvas/tree', headers=auth_headers)
        canvases = {c['id']: c for c in r.json['data']['canvases']}
        page_ids = [p['id'] for s in canvases[cid]['sections'] for p in s['pages']]
        assert pid not in page_ids and pid2 in page_ids

        # includeDeleted=1 包含软删项
        r = client.get('/api/canvas/tree?includeDeleted=1', headers=auth_headers)
        canvases = {c['id']: c for c in r.json['data']['canvases']}
        all_pages = [p for s in canvases[cid]['sections'] for p in s['pages']]
        deleted_page = [p for p in all_pages if p['id'] == pid][0]
        assert deleted_page['deletedAt'] is not None

        r = client.get('/api/canvas/trash', headers=auth_headers)
        items = {(i['type'], i['id']): i for i in r.json['data']}
        assert ('page', pid) in items
        item = items[('page', pid)]
        assert item['title'] == '改页'
        assert item['deletedAt']
        assert item['remainDays'] is not None and item['remainDays'] >= 89

        # 恢复 → 回树
        r = client.post('/api/canvas/trash/restore', json={'id': pid}, headers=auth_headers)
        assert r.status_code == 200 and r.json['code'] == 0
        r = client.get('/api/canvas/tree', headers=auth_headers)
        canvases = {c['id']: c for c in r.json['data']['canvases']}
        page_ids = [p['id'] for s in canvases[cid]['sections'] for p in s['pages']]
        assert pid in page_ids

        # 再删 → 彻底删除
        client.delete(f'/api/canvas/pages/{pid}', headers=auth_headers)
        r = client.delete(f'/api/canvas/trash/{pid}', headers=auth_headers)
        assert r.status_code == 200
        r = client.get('/api/canvas/trash', headers=auth_headers)
        assert all(i['id'] != pid for i in r.json['data'])
        r = client.delete(f'/api/canvas/trash/{pid}', headers=auth_headers)
        assert r.status_code == 404

        # 删除 section / canvas → 软删 + 恢复
        client.delete(f'/api/canvas/sections/{sid}', headers=auth_headers)
        r = client.get('/api/canvas/tree', headers=auth_headers)
        canvases = {c['id']: c for c in r.json['data']['canvases']}
        assert sid not in [s['id'] for s in canvases[cid]['sections']]
        client.post('/api/canvas/trash/restore', json={'id': sid}, headers=auth_headers)

        client.delete(f'/api/canvas/canvases/{cid}', headers=auth_headers)
        r = client.get('/api/canvas/tree', headers=auth_headers)
        assert cid not in [c['id'] for c in r.json['data']['canvases']]
        r = client.get('/api/canvas/trash', headers=auth_headers)
        assert ('canvas', cid) in {(i['type'], i['id']) for i in r.json['data']}
        client.post('/api/canvas/trash/restore', json={'id': cid}, headers=auth_headers)
        r = client.get('/api/canvas/tree', headers=auth_headers)
        assert cid in [c['id'] for c in r.json['data']['canvases']]

    def test_duplicate_ids_conflict(self, client, auth_headers):
        cid = _create_canvas(client, auth_headers, cid=_uid('dup'))
        r = client.post('/api/canvas/canvases', json={'id': cid, 'title': 'x'}, headers=auth_headers)
        assert r.status_code == 409 and r.json['code'] == 409
        r = client.post('/api/canvas/sections', json={'canvasId': 'missing', 'title': 'x'},
                        headers=auth_headers)
        assert r.status_code == 404 and r.json['code'] == 10404
        r = client.post('/api/canvas/pages', json={'sectionId': 'missing', 'title': 'x'},
                        headers=auth_headers)
        assert r.status_code == 404 and r.json['code'] == 10404


class TestOpsSync:
    def test_push_monotonic_seq_and_pull(self, client, auth_headers):
        cid = _create_canvas(client, auth_headers, 'ops canvas')
        op_ids = [_uid('op') for _ in range(4)]
        r = client.post('/api/canvas/ops', json={'deviceId': 'ignored', 'ops': [
            {'clientOpId': op_ids[0], 'canvasId': cid, 'pageId': 'p1',
             'type': 'rename_page', 'clock': 1, 'payload': {'title': 'a'}},
            {'clientOpId': op_ids[1], 'canvasId': cid, 'pageId': 'p1',
             'type': 'rename_page', 'clock': 2, 'payload': {'title': 'b'}},
        ]}, headers=auth_headers)
        assert r.status_code == 200 and r.json['code'] == 0
        data = r.json['data']
        assert [a['clientOpId'] for a in data['accepted']] == op_ids[:2]
        seqs = [a['seq'] for a in data['accepted']]
        assert seqs[0] < seqs[1]
        assert data['serverSeq'] >= seqs[1]

        # 第二批 seq 继续递增
        r2 = client.post('/api/canvas/ops', json={'deviceId': 'ignored', 'ops': [
            {'clientOpId': op_ids[2], 'canvasId': cid, 'pageId': 'p2',
             'type': 'move', 'clock': 3, 'payload': {'x': 1}},
            {'clientOpId': op_ids[3], 'canvasId': cid, 'pageId': 'p2',
             'type': 'move', 'clock': 4, 'payload': {'x': 2}},
        ]}, headers=auth_headers)
        seqs2 = [a['seq'] for a in r2.json['data']['accepted']]
        assert seqs2[0] > seqs[1] and seqs2[1] > seqs2[0]

        # 拉取：sinceSeq 过滤 + 升序 + 自己设备 op 也在
        r = client.get(f'/api/canvas/ops?canvasId={cid}&sinceSeq={seqs[0]}&limit=500',
                       headers=auth_headers)
        assert r.status_code == 200
        d = r.json['data']
        got = [o['seq'] for o in d['ops']]
        assert got == [seqs[1], seqs2[0], seqs2[1]]
        assert d['nextSeq'] == seqs2[1]
        assert d['hasMore'] is False
        op = d['ops'][0]
        assert op['canvasId'] == cid and op['pageId'] == 'p1'
        assert op['clientOpId'] == op_ids[1]
        assert op['type'] == 'rename_page' and op['clock'] == 2
        assert op['payload'] == {'title': 'b'}
        assert op['deviceId'] and op['createdAt']
        assert 'deviceId' in op and op['deviceId'] != 'ignored'

        # 分页 limit + hasMore
        r = client.get(f'/api/canvas/ops?canvasId={cid}&sinceSeq={seqs[0]}&limit=2',
                       headers=auth_headers)
        d = r.json['data']
        assert len(d['ops']) == 2
        assert d['hasMore'] is True
        assert d['nextSeq'] == seqs2[0]
        r = client.get(f'/api/canvas/ops?canvasId={cid}&sinceSeq={d["nextSeq"]}&limit=2',
                       headers=auth_headers)
        d2 = r.json['data']
        assert [o['seq'] for o in d2['ops']] == [seqs2[1]]
        assert d2['hasMore'] is False

        # limit clamp
        r = client.get(f'/api/canvas/ops?canvasId={cid}&limit=0', headers=auth_headers)
        assert r.status_code == 200 and len(r.json['data']['ops']) >= 1
        r = client.get(f'/api/canvas/ops?canvasId={cid}&limit=99999', headers=auth_headers)
        assert r.status_code == 200

    def test_duplicate_client_op_id_idempotent(self, client, auth_headers):
        cid = _create_canvas(client, auth_headers, 'idem canvas')
        op_id = _uid('idem')
        body = {'deviceId': 'x', 'ops': [{
            'clientOpId': op_id, 'canvasId': cid, 'pageId': None,
            'type': 'noop', 'clock': 1, 'payload': {'k': 'v'},
        }]}
        r1 = client.post('/api/canvas/ops', json=body, headers=auth_headers)
        seq1 = r1.json['data']['accepted'][0]['seq']
        # 再发一次（同一 batch 内重复也可以）
        body2 = {'deviceId': 'x', 'ops': [
            dict(body['ops'][0]),
            {'clientOpId': _uid('idem2'), 'canvasId': cid, 'type': 'noop',
             'clock': 2, 'payload': {}},
        ]}
        r2 = client.post('/api/canvas/ops', json=body2, headers=auth_headers)
        acc = r2.json['data']['accepted']
        assert acc[0]['clientOpId'] == op_id and acc[0]['seq'] == seq1
        assert acc[1]['seq'] > seq1

        conn = _db()
        try:
            cnt = conn.execute('SELECT COUNT(*) FROM canvas_ops WHERE client_op_id = ?',
                               (op_id,)).fetchone()[0]
            assert cnt == 1
        finally:
            conn.close()

    def test_ops_validation_and_batch_limit(self, client, auth_headers):
        cid = _create_canvas(client, auth_headers, 'val canvas')
        r = client.post('/api/canvas/ops', json={'ops': 'not-list'}, headers=auth_headers)
        assert r.status_code == 400 and r.json['code'] != 0
        r = client.post('/api/canvas/ops', json={'ops': [{'type': 'x'}]}, headers=auth_headers)
        assert r.status_code == 400
        ops = [{'clientOpId': _uid('many'), 'canvasId': cid, 'type': 'noop',
                'clock': i, 'payload': {}} for i in range(201)]
        r = client.post('/api/canvas/ops', json={'ops': ops}, headers=auth_headers)
        assert r.status_code == 400
        # 200 ops exactly accepted
        ops = ops[:200]
        r = client.post('/api/canvas/ops', json={'ops': ops}, headers=auth_headers)
        assert r.status_code == 200 and len(r.json['data']['accepted']) == 200

    def test_put_block_lww_materialization(self, client, admin_headers):
        dev_a = f'dev-a-{uuid.uuid4().hex[:6]}'
        dev_b = f'dev-b-{uuid.uuid4().hex[:6]}'
        assert dev_b > dev_a
        h_a, _ = _pair(client, admin_headers, dev_a)
        h_b, _ = _pair(client, admin_headers, dev_b)
        cid = _create_canvas(client, h_a, 'lww canvas')
        page_id = _uid('pg')
        block_id = _uid('blk')

        # dev_b clock 5 先写入
        r = client.post('/api/canvas/ops', json={'ops': [{
            'clientOpId': _uid('l1'), 'canvasId': cid, 'pageId': page_id,
            'type': 'put_block', 'clock': 5,
            'payload': {'id': block_id, 'kind': 'text', 'z': '5',
                        'payload': {'text': 'from-b'}},
        }]}, headers=h_b)
        assert r.status_code == 200, r.json

        # dev_a 同 clock tie：字典序较小 → 不应覆盖
        r = client.post('/api/canvas/ops', json={'ops': [{
            'clientOpId': _uid('l2'), 'canvasId': cid, 'pageId': page_id,
            'type': 'put_block', 'clock': 5,
            'payload': {'block': {'id': block_id, 'kind': 'text', 'z': '6',
                                  'payload': {'text': 'from-a-tie'}}},
        }]}, headers=h_a)
        assert r.status_code == 200, r.json

        conn = _db()
        try:
            row = conn.execute('SELECT * FROM canvas_blocks WHERE id = ?', (block_id,)).fetchone()
        finally:
            conn.close()
        assert row is not None
        assert row['kind'] == 'text' and row['z'] == '5'
        assert row['rev_clock'] == 5 and row['rev_device'] == dev_b
        assert row['deleted_at'] is None
        assert 'from-b' in row['payload']

        # dev_a clock 6 更高 → 胜出
        client.post('/api/canvas/ops', json={'ops': [{
            'clientOpId': _uid('l3'), 'canvasId': cid, 'pageId': page_id,
            'type': 'put_block', 'clock': 6,
            'payload': {'id': block_id, 'kind': 'text', 'z': '7',
                        'payload': {'text': 'from-a-6'}},
        }]}, headers=h_a)
        conn = _db()
        try:
            row = conn.execute('SELECT * FROM canvas_blocks WHERE id = ?', (block_id,)).fetchone()
        finally:
            conn.close()
        assert row['rev_clock'] == 6 and row['rev_device'] == dev_a
        assert row['z'] == '7' and 'from-a-6' in row['payload']

        # 低 clock 的 delete_block 不生效
        client.post('/api/canvas/ops', json={'ops': [{
            'clientOpId': _uid('l4'), 'canvasId': cid, 'pageId': page_id,
            'type': 'delete_block', 'clock': 3, 'payload': {'id': block_id},
        }]}, headers=h_b)
        conn = _db()
        try:
            row = conn.execute('SELECT * FROM canvas_blocks WHERE id = ?', (block_id,)).fetchone()
        finally:
            conn.close()
        assert row['deleted_at'] is None

        # 高 clock 的 delete_block 生效
        client.post('/api/canvas/ops', json={'ops': [{
            'clientOpId': _uid('l5'), 'canvasId': cid, 'pageId': page_id,
            'type': 'delete_block', 'clock': 9, 'payload': {'id': block_id},
        }]}, headers=h_b)
        conn = _db()
        try:
            row = conn.execute('SELECT * FROM canvas_blocks WHERE id = ?', (block_id,)).fetchone()
        finally:
            conn.close()
        assert row['deleted_at'] is not None
        assert row['rev_clock'] == 9 and row['rev_device'] == dev_b

    def test_put_block_core_object_shape(self, client, auth_headers):
        """core 的 put_block 载荷 {pageId, object:{type,payloadJson,...}} 应被接受并物化。"""
        cid = _create_canvas(client, auth_headers, 'core shape canvas')
        page_id = _uid('pg')
        block_id = _uid('blk')
        r = client.post('/api/canvas/ops', json={'ops': [{
            'clientOpId': _uid('core'), 'canvasId': cid, 'pageId': page_id,
            'type': 'put_block', 'clock': 12,
            'payload': {'pageId': page_id, 'object': {
                'id': block_id, 'type': 'stroke', 'layerId': 'ink', 'z': '3',
                'rect': {'x': 0, 'y': 0, 'w': 100, 'h': 100},
                'rotation': 0, 'asset': None,
                'payloadJson': '{"brush":"ballpoint","width":2500}',
                'rev': {'clock': 12, 'deviceId': 'dev'},
                'deleted': False,
            }},
        }]}, headers=auth_headers)
        assert r.status_code == 200 and r.json['code'] == 0, r.json
        conn = _db()
        try:
            row = conn.execute('SELECT * FROM canvas_blocks WHERE id = ?', (block_id,)).fetchone()
        finally:
            conn.close()
        assert row is not None
        assert row['page_id'] == page_id
        assert row['kind'] == 'stroke' and row['z'] == '3'
        assert row['rev_clock'] == 12 and row['deleted_at'] is None
        assert 'ballpoint' in row['payload']


class TestSnapshots:
    def test_snapshot_create_and_list(self, client, auth_headers):
        cid = _create_canvas(client, auth_headers, 'snap canvas')
        client.post('/api/canvas/ops', json={'ops': [{
            'clientOpId': _uid('sop'), 'canvasId': cid, 'type': 'noop',
            'clock': 1, 'payload': {},
        }]}, headers=auth_headers)
        state1 = {'pages': [{'id': 'p1', 'objects': [1, 2]}]}
        r = client.post('/api/canvas/snapshots',
                        json={'canvasId': cid, 'state': state1}, headers=auth_headers)
        assert r.status_code == 200 and r.json['code'] == 0
        snap1 = r.json['data']
        assert snap1['canvasId'] == cid and snap1['state'] == state1
        assert snap1['snapshotSeq'] >= 1

        snap2_seq = snap1['snapshotSeq'] + 10
        r = client.post('/api/canvas/snapshots',
                        json={'canvasId': cid, 'snapshotSeq': snap2_seq, 'state': {'v': 2}},
                        headers=auth_headers)
        assert r.status_code == 200
        snap2 = r.json['data']
        assert snap2['snapshotSeq'] == snap2_seq

        r = client.get(f'/api/canvas/snapshots?canvasId={cid}', headers=auth_headers)
        assert r.status_code == 200
        snaps = r.json['data']
        assert len(snaps) == 2
        assert snaps[0]['id'] == snap2['id']  # 最新在前
        assert snaps[0]['state'] == {'v': 2}
        assert snaps[1]['state'] == state1

        r = client.get(f'/api/canvas/snapshots?canvasId={cid}&sinceSeq={snap1["snapshotSeq"]}',
                       headers=auth_headers)
        assert [s['id'] for s in r.json['data']] == [snap2['id']]


class TestAssets:
    def test_asset_upload_verify_dedupe_range(self, client, auth_headers):
        data = b'canvas-asset-binary-payload-' + os.urandom(64)
        sha = hashlib.sha256(data).hexdigest()

        r = client.post('/api/canvas/assets/init',
                        json={'sha256': sha, 'size': len(data), 'mime': 'application/octet-stream'},
                        headers=auth_headers)
        assert r.status_code == 200 and r.json['code'] == 0
        d = r.json['data']
        assert d['exists'] is False
        assert d['sha256'] == sha
        assert d['chunkSize'] == 4 * 1024 * 1024

        # 坏 CRC 被拒绝
        chunks = [data[:20], data[20:]]
        r = client.put(f'/api/canvas/assets/{sha}/chunks/0', data=chunks[0],
                       headers={**auth_headers, 'X-Chunk-CRC32': '00000000'})
        assert r.status_code == 400 and r.json['code'] == 10418

        # 正常分片
        for i, part in enumerate(chunks):
            r = client.put(f'/api/canvas/assets/{sha}/chunks/{i}', data=part,
                           headers={**auth_headers, 'X-Chunk-CRC32': crc32_hex(part)})
            assert r.status_code == 200, r.json

        # 错误 size / 错误 sha 被拒绝
        r = client.post(f'/api/canvas/assets/{sha}/complete',
                        json={'size': len(data) + 1, 'sha256': sha}, headers=auth_headers)
        assert r.status_code == 400
        r = client.post(f'/api/canvas/assets/{sha}/complete',
                        json={'size': len(data), 'sha256': '0' * 64}, headers=auth_headers)
        assert r.status_code == 400

        # 正确 complete
        r = client.post(f'/api/canvas/assets/{sha}/complete',
                        json={'size': len(data), 'sha256': sha}, headers=auth_headers)
        assert r.status_code == 200 and r.json['code'] == 0, r.json
        assert r.json['data']['sha256'] == sha
        assert r.json['data']['size'] == len(data)
        assert r.json['data']['deduplicated'] is False

        # 秒传 / 重复 complete
        r = client.post('/api/canvas/assets/init',
                        json={'sha256': sha, 'size': len(data), 'mime': 'application/octet-stream'},
                        headers=auth_headers)
        assert r.json['data']['exists'] is True
        r = client.post(f'/api/canvas/assets/{sha}/complete',
                        json={'size': len(data), 'sha256': sha}, headers=auth_headers)
        assert r.status_code == 200
        assert r.json['data']['deduplicated'] is True

        # 下载 + Range
        r = client.get(f'/api/canvas/assets/{sha}', headers=auth_headers)
        assert r.status_code == 200
        assert r.data == data
        assert r.headers.get('Accept-Ranges') == 'bytes'
        assert r.headers.get('Content-Length') == str(len(data))

        r = client.get(f'/api/canvas/assets/{sha}', headers={**auth_headers, 'Range': 'bytes=2-9'})
        assert r.status_code == 206
        assert r.headers.get('Content-Range') == f'bytes 2-9/{len(data)}'
        assert r.headers.get('Accept-Ranges') == 'bytes'
        assert r.data == data[2:10]

        r = client.get(f'/api/canvas/assets/{sha}', headers={**auth_headers, 'Range': 'bytes=-5'})
        assert r.status_code == 206
        assert r.data == data[-5:]

        # 缺失资产 404
        missing = hashlib.sha256(b'not-uploaded').hexdigest()
        r = client.get(f'/api/canvas/assets/{missing}', headers=auth_headers)
        assert r.status_code == 404 and r.json['code'] == 10404

        # 下载需要鉴权
        r = client.get(f'/api/canvas/assets/{sha}')
        assert r.status_code == 401 and r.json['code'] == 10401

    def test_bad_hash_and_size_inputs(self, client, auth_headers):
        r = client.post('/api/canvas/assets/init',
                        json={'sha256': 'xyz', 'size': 10, 'mime': 'x'}, headers=auth_headers)
        assert r.status_code == 400
        r = client.post('/api/canvas/assets/init',
                        json={'sha256': 'a' * 64, 'size': -1, 'mime': 'x'}, headers=auth_headers)
        assert r.status_code == 400
        r = client.put('/api/canvas/assets/not-a-hash/chunks/0', data=b'abc',
                       headers=auth_headers)
        assert r.status_code == 400
        r = client.get('/api/canvas/assets/not-a-hash', headers=auth_headers)
        assert r.status_code == 400

    def test_asset_hash_mismatch_rejected(self, client, auth_headers):
        data = b'actual-bytes'
        wrong_sha = hashlib.sha256(b'other-bytes').hexdigest()
        r = client.post('/api/canvas/assets/init',
                        json={'sha256': wrong_sha, 'size': len(data), 'mime': 'text/plain'},
                        headers=auth_headers)
        assert r.status_code == 200
        r = client.put(f'/api/canvas/assets/{wrong_sha}/chunks/0', data=data, headers=auth_headers)
        assert r.status_code == 200
        r = client.post(f'/api/canvas/assets/{wrong_sha}/complete',
                        json={'size': len(data), 'sha256': wrong_sha}, headers=auth_headers)
        assert r.status_code == 400


class TestCanvasTrashSweep:
    @staticmethod
    def _backdate(table, item_id, iso):
        conn = _db()
        try:
            conn.execute(f'UPDATE {table} SET deleted_at = ? WHERE id = ?', (iso, item_id))
            conn.commit()
        finally:
            conn.close()

    def test_sweep_respects_90_days(self, client, auth_headers):
        from plugins.canvas.plugin import PLUGIN

        cid = _create_canvas(client, auth_headers, 'sweep canvas')
        client.delete(f'/api/canvas/canvases/{cid}', headers=auth_headers)

        # 45 天前：超过 config.TRASH_RETAIN_DAYS(30) 但未超过 canvas 的 90 天，不应清除
        old_45 = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - 45 * 86400))
        self._backdate('canvases', cid, old_45)
        PLUGIN.sweep_expired()
        conn = _db()
        try:
            assert conn.execute('SELECT 1 FROM canvases WHERE id = ?', (cid,)).fetchone()
        finally:
            conn.close()

        # 超过 90 天 → purged
        self._backdate('canvases', cid, '2000-01-01T00:00:00Z')
        assert PLUGIN.sweep_expired() >= 1
        conn = _db()
        try:
            assert not conn.execute('SELECT 1 FROM canvases WHERE id = ?', (cid,)).fetchone()
        finally:
            conn.close()


class TestCanvasBackup:
    def test_backup_includes_canvas_db(self, client, auth_headers, tmp_path):
        _create_canvas(client, auth_headers, 'backup canvas')
        project = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        spec = importlib.util.spec_from_file_location(
            'backup_db_canvas', os.path.join(project, 'scripts', 'backup_db.py'))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        out = mod.run(str(tmp_path / 'bk'))
        canvas_backup = os.path.join(out, 'canvas.db')
        assert os.path.isfile(canvas_backup)
        with sqlite3.connect(canvas_backup) as c:
            assert c.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
