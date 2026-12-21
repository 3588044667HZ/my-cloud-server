"""library 插件 PDF 标注测试：鉴权 / CRUD / 校验 / 冲突 / 回收站级联。"""
import hashlib
import json
import uuid

from core.util import crc32_hex


def _uid(prefix='t'):
    return f'{prefix}-{uuid.uuid4().hex[:10]}'


def _db():
    from core.db import connect
    from plugins.library.db import library_db_path
    return connect(library_db_path())


def _upload_file(client, headers, name, data, folder_id=None, sha256=None,
                 mode='create', **extra):
    body = {'name': name, 'totalSize': len(data), 'mode': mode}
    if folder_id is not None:
        body['folderId'] = folder_id
    if sha256 is not None:
        body['sha256'] = sha256
    body.update(extra)
    r = client.post('/api/library/upload/init', json=body, headers=headers)
    assert r.status_code == 200, r.json
    d = r.json['data']
    if d.get('exists') and d.get('file'):
        return d['file']
    upload_id = d['uploadId']
    chunk_size = d['chunkSize']
    total_chunks = d['totalChunks']
    for seq in range(total_chunks):
        part = data[seq * chunk_size:(seq + 1) * chunk_size]
        r = client.put(
            f'/api/library/upload/{upload_id}/{seq}', data=part,
            headers={**headers, 'X-Chunk-CRC32': crc32_hex(part)}
        )
        assert r.status_code == 200, r.json
    r = client.post('/api/library/upload/complete', json={'uploadId': upload_id},
                    headers=headers)
    assert r.status_code == 200, r.json
    return r.json['data']


def _put_annotation(client, headers, ann_id, body):
    return client.put(f'/api/library/annotations/{ann_id}', json=body, headers=headers)


def _base_body(file_obj, **overrides):
    body = {
        'fileId': file_obj['id'],
        'sha256': file_obj['sha256'],
        'kind': 'highlight',
        'pageIndex': 0,
        'anchor': {'rects': [[0.1, 0.2, 0.5, 0.3]]},
        'quote': 'hello',
        'note': '',
        'color': '#FFD85A',
        'opacity': 0.4,
        'width': 2.5,
    }
    body.update(overrides)
    return body


def _get_annotations(client, headers, file_id):
    return client.get(f'/api/library/files/{file_id}/annotations', headers=headers)


def _create_annotation(client, headers, file_obj, ann_id=None, **overrides):
    ann_id = ann_id or _uid('an')
    r = _put_annotation(client, headers, ann_id, _base_body(file_obj, **overrides))
    assert r.status_code == 200, r.json
    return r.json['data']


def _count_rows(file_id):
    conn = _db()
    try:
        return conn.execute(
            'SELECT COUNT(*) AS c FROM library_annotations WHERE file_id = ?', (file_id,)
        ).fetchone()['c']
    finally:
        conn.close()


class TestAnnotationAuth:
    def test_all_endpoints_require_auth(self, client):
        for method, path in (
            ('GET', '/api/library/files/li_x/annotations'),
            ('PUT', '/api/library/annotations/an1234'),
            ('DELETE', '/api/library/annotations/an1234'),
            ('DELETE', '/api/library/files/li_x/annotations'),
        ):
            r = client.open(path, method=method)
            assert r.status_code == 401 and r.json['code'] == 10401, (method, path)


class TestAnnotationCrud:
    def test_empty_list_create_kinds_sort_and_anchor_object(self, client, auth_headers):
        f = _upload_file(client, auth_headers, _uid('pdf') + '.pdf', b'%PDF-1.4 content')

        r = _get_annotations(client, auth_headers, f['id'])
        assert r.status_code == 200, r.json
        assert r.json['data'] == {'sha256': f['sha256'], 'annotations': []}

        # highlight
        hl_id = _uid('an')
        hl_anchor = {'rects': [[0.1, 0.2, 0.5, 0.3], [0.1, 0.3, 0.4, 0.4]]}
        r = _put_annotation(client, auth_headers, hl_id, _base_body(
            f, pageIndex=2, anchor=hl_anchor, quote='line one\nline two'))
        assert r.status_code == 200, r.json
        d = r.json['data']
        assert d['id'] == hl_id and d['fileId'] == f['id'] and d['sha256'] == f['sha256']
        assert d['kind'] == 'highlight' and d['pageIndex'] == 2
        assert d['anchor'] == hl_anchor and isinstance(d['anchor'], dict)
        assert d['quote'] == 'line one\nline two'
        assert d['color'] == '#FFD85A' and d['opacity'] == 0.4 and d['width'] == 2.5
        assert d['rev'] == 1 and d['createdAt'] and d['createdAt'] == d['updatedAt']

        # ink
        ink_anchor = {'strokes': [[[0.1, 0.1], [0.2, 0.2]], [[0.3, 0.3], [0.4, 0.4]]]}
        ink = _create_annotation(
            client, auth_headers, f, kind='ink', anchor=ink_anchor, quote='',
            color='#9CCBFF', opacity=1.0, width=3.0, pageIndex=0)
        assert ink['kind'] == 'ink' and ink['anchor'] == ink_anchor
        assert ink['width'] == 3.0 and ink['color'] == '#9CCBFF'

        # note
        note_anchor = {'x': 0.5, 'y': 0.2}
        note = _create_annotation(
            client, auth_headers, f, kind='note', anchor=note_anchor, quote='',
            note='my note text', pageIndex=1)
        assert note['kind'] == 'note' and note['anchor'] == note_anchor
        assert note['note'] == 'my note text'

        # bookmark
        bm = _create_annotation(
            client, auth_headers, f, kind='bookmark', anchor={}, quote='', pageIndex=0)
        assert bm['kind'] == 'bookmark' and bm['anchor'] == {}

        # 列表排序：page_index ASC, created_at ASC, id ASC
        r = _get_annotations(client, auth_headers, f['id'])
        data = r.json['data']
        assert data['sha256'] == f['sha256']
        anns = data['annotations']
        expected_order = sorted(
            [ink, bm, note, d],
            key=lambda x: (x['pageIndex'], x['createdAt'], x['id'])
        )
        assert [a['id'] for a in anns] == [a['id'] for a in expected_order]
        assert anns[-1]['id'] == hl_id
        assert {a['id'] for a in anns} == {ink['id'], bm['id'], note['id'], hl_id}
        for a in anns:
            assert isinstance(a['anchor'], dict)

        # DB 存紧凑 JSON
        conn = _db()
        try:
            row = conn.execute(
                'SELECT anchor_json, owner_id FROM library_annotations WHERE id = ?',
                (hl_id,)
            ).fetchone()
        finally:
            conn.close()
        assert row['anchor_json'] == json.dumps(hl_anchor, separators=(',', ':'))
        assert row['owner_id']

    def test_update_rev_conflict_and_resurrect(self, client, auth_headers):
        f = _upload_file(client, auth_headers, _uid('upd') + '.pdf', b'%PDF update')

        ann_id = _uid('an')
        created = _create_annotation(client, auth_headers, f, ann_id=ann_id)
        assert created['rev'] == 1

        # 更新（带正确 rev）
        body = _base_body(
            f, kind='underline', pageIndex=3,
            anchor={'rects': [[0.0, 0.0, 1.0, 0.1]]}, quote='updated quote',
            note='updated note', color='#A8E6A3', opacity=1.0, width=1.5, rev=1)
        r = _put_annotation(client, auth_headers, ann_id, body)
        assert r.status_code == 200, r.json
        d = r.json['data']
        assert d['kind'] == 'underline' and d['pageIndex'] == 3
        assert d['quote'] == 'updated quote' and d['note'] == 'updated note'
        assert d['color'] == '#A8E6A3' and d['width'] == 1.5
        assert d['rev'] == 2 and d['createdAt'] == created['createdAt']

        # rev 冲突 409
        r = _put_annotation(client, auth_headers, ann_id, _base_body(f, rev=1))
        assert r.status_code == 409 and r.json['code'] == 409
        assert 'rev' in r.json['msg'].lower()

        # 无 rev 直接覆盖
        r = _put_annotation(client, auth_headers, ann_id,
                            _base_body(f, kind='strikeout', quote='no rev'))
        assert r.status_code == 200
        d = r.json['data']
        assert d['kind'] == 'strikeout' and d['rev'] == 3
        assert d['createdAt'] == created['createdAt']

        # 软删后同 id 复活（rev 约束）
        r = client.delete(f'/api/library/annotations/{ann_id}', headers=auth_headers)
        assert r.status_code == 200 and r.json['data']['rev'] == 4
        r = _put_annotation(client, auth_headers, ann_id,
                            _base_body(f, note='revived', rev=3))
        assert r.status_code == 409
        r = _put_annotation(client, auth_headers, ann_id,
                            _base_body(f, note='revived', rev=4))
        assert r.status_code == 200, r.json
        d = r.json['data']
        assert d['rev'] == 5 and d['note'] == 'revived'
        assert d['createdAt'] == created['createdAt']
        r = _get_annotations(client, auth_headers, f['id'])
        assert [a['id'] for a in r.json['data']['annotations']] == [ann_id]

    def test_existing_id_different_file_or_sha_conflict(self, client, auth_headers):
        f1 = _upload_file(client, auth_headers, _uid('f1') + '.pdf', b'%PDF one')
        f2 = _upload_file(client, auth_headers, _uid('f2') + '.pdf', b'%PDF two')
        ann_id = _uid('an')
        _create_annotation(client, auth_headers, f1, ann_id=ann_id)

        # 同 id 指到另一文件 → 409
        r = _put_annotation(client, auth_headers, ann_id, _base_body(f2))
        assert r.status_code == 409 and r.json['code'] == 409

        # 同 id 同文件但 sha 不同（不存在该文件 sha 的当前内容）先命中文件 sha 不匹配 409
        r = _put_annotation(client, auth_headers, ann_id,
                            _base_body(f1, sha256='0' * 64))
        assert r.status_code == 409 and r.json['code'] == 409
        assert 'content changed' in r.json['msg'].lower()

    def test_sha_mismatch_file_missing_and_soft_deleted(self, client, auth_headers):
        f = _upload_file(client, auth_headers, _uid('sha') + '.pdf', b'%PDF sha')

        # sha 不匹配 409
        r = _put_annotation(client, auth_headers, _uid('an'),
                            _base_body(f, sha256=hashlib.sha256(b'other').hexdigest()))
        assert r.status_code == 409 and r.json['code'] == 409
        assert r.json['msg'] == 'File content changed; reload annotations'

        # 文件不存在 404
        missing = {'id': 'li_missing_' + uuid.uuid4().hex[:8], 'sha256': f['sha256']}
        r = _get_annotations(client, auth_headers, missing['id'])
        assert r.status_code == 404 and r.json['code'] == 10404
        r = _put_annotation(client, auth_headers, _uid('an'), _base_body(missing))
        assert r.status_code == 404 and r.json['code'] == 10404
        r = client.delete(f'/api/library/files/{missing["id"]}/annotations',
                          headers=auth_headers)
        assert r.status_code == 404 and r.json['code'] == 10404

        # 软删文件 → GET/PUT/clear 404；恢复后标注仍在
        ann = _create_annotation(client, auth_headers, f, ann_id=_uid('an'), note='keep')
        client.delete(f'/api/library/files/{f["id"]}', headers=auth_headers)

        r = _get_annotations(client, auth_headers, f['id'])
        assert r.status_code == 404 and r.json['code'] == 10404
        r = _put_annotation(client, auth_headers, _uid('an'), _base_body(f))
        assert r.status_code == 404 and r.json['code'] == 10404
        r = client.delete(f'/api/library/files/{f["id"]}/annotations',
                          headers=auth_headers)
        assert r.status_code == 404 and r.json['code'] == 10404

        r = client.post('/api/library/trash/restore', json={'id': f['id']},
                        headers=auth_headers)
        assert r.status_code == 200, r.json
        r = _get_annotations(client, auth_headers, f['id'])
        assert r.status_code == 200
        anns = r.json['data']['annotations']
        assert [a['id'] for a in anns] == [ann['id']] and anns[0]['note'] == 'keep'

    def test_validation_failures(self, client, auth_headers):
        f = _upload_file(client, auth_headers, _uid('val') + '.pdf', b'%PDF val')
        ann_id = _uid('an')

        bad_bodies = [
            _base_body(f, kind='bogus'),
            _base_body(f, kind=None),
            _base_body(f, kind=123),
            _base_body(f, pageIndex=-1),
            _base_body(f, pageIndex='0'),
            _base_body(f, pageIndex=1.5),
            _base_body(f, pageIndex=True),
            _base_body(f, pageIndex=None),
            _base_body(f, anchor=[]),
            _base_body(f, anchor='not-object'),
            _base_body(f, anchor=None),
            _base_body(f, anchor=123),
            _base_body(f, quote='q' * 10001),
            _base_body(f, quote=123),
            _base_body(f, note='n' * 20001),
            _base_body(f, note=123),
            _base_body(f, color='red'),
            _base_body(f, color='#FFF'),
            _base_body(f, color='#GGGGGG'),
            _base_body(f, color=123),
            _base_body(f, opacity=-0.1),
            _base_body(f, opacity=1.1),
            _base_body(f, opacity='0.5'),
            _base_body(f, opacity=True),
            _base_body(f, width=0.4),
            _base_body(f, width=20.1),
            _base_body(f, width='2.5'),
            _base_body(f, width=False),
            _base_body(f, anchor={'blob': 'x' * 300001}),
        ]
        for body in bad_bodies:
            r = _put_annotation(client, auth_headers, ann_id, body)
            assert r.status_code == 400, (body.get('kind'), body.get('pageIndex'), r.json)
            assert r.json['code'] == 10400

        # 边界合法值
        ok_body = _base_body(
            f, quote='q' * 10000, note='n' * 20000,
            color='#aabbcc', opacity=1.0, width=20.0, pageIndex=0)
        r = _put_annotation(client, auth_headers, ann_id, ok_body)
        assert r.status_code == 200, r.json
        ok_body2 = _base_body(
            f, quote='', note='', color='#000000', opacity=0.0, width=0.5)
        r = _put_annotation(client, auth_headers, ann_id, ok_body2)
        assert r.status_code == 200, r.json

        # 缺少必填
        for key in ('fileId', 'sha256', 'kind', 'pageIndex', 'anchor'):
            body = _base_body(f)
            body.pop(key)
            r = _put_annotation(client, auth_headers, ann_id, body)
            assert r.status_code == 400 and r.json['code'] == 10400, key

        # 非 JSON / 缺 rev 非法
        r = client.put(f'/api/library/annotations/{ann_id}', data='{bad',
                       content_type='application/json', headers=auth_headers)
        assert r.status_code == 400
        r = _put_annotation(client, auth_headers, ann_id, _base_body(f, rev='abc'))
        assert r.status_code == 400

        # 非法路径 id（PUT / DELETE）
        for bad_id in ('ab', 'x' * 81, 'bad.id', 'bad$id'):
            r = _put_annotation(client, auth_headers, bad_id, _base_body(f))
            assert r.status_code == 400 and r.json['code'] == 10400, bad_id
            r = client.delete(f'/api/library/annotations/{bad_id}', headers=auth_headers)
            assert r.status_code == 400 and r.json['code'] == 10400, bad_id

    def test_delete_idempotent_and_not_found(self, client, auth_headers):
        f = _upload_file(client, auth_headers, _uid('del') + '.pdf', b'%PDF del')
        ann = _create_annotation(client, auth_headers, f, ann_id=_uid('an'))

        r = client.delete('/api/library/annotations/' + _uid('an_missing'),
                          headers=auth_headers)
        assert r.status_code == 404 and r.json['code'] == 10404

        r = client.delete(f'/api/library/annotations/{ann["id"]}', headers=auth_headers)
        assert r.status_code == 200, r.json
        d1 = r.json['data']
        assert d1['id'] == ann['id'] and d1['deletedAt'] and d1['rev'] == ann['rev'] + 1

        # 已软删 → 幂等成功返回同一结果
        r = client.delete(f'/api/library/annotations/{ann["id"]}', headers=auth_headers)
        assert r.status_code == 200, r.json
        assert r.json['data'] == d1

        r = _get_annotations(client, auth_headers, f['id'])
        assert r.json['data']['annotations'] == []

    def test_clear_all_only_current_sha_active(self, client, auth_headers):
        f = _upload_file(client, auth_headers, _uid('clr') + '.pdf', b'%PDF clear')
        a1 = _create_annotation(client, auth_headers, f, ann_id=_uid('an'), pageIndex=0)
        a2 = _create_annotation(client, auth_headers, f, ann_id=_uid('an'), pageIndex=1)
        a3 = _create_annotation(client, auth_headers, f, ann_id=_uid('an'), pageIndex=2)
        client.delete(f'/api/library/annotations/{a3["id"]}', headers=auth_headers)

        r = client.delete(f'/api/library/files/{f["id"]}/annotations', headers=auth_headers)
        assert r.status_code == 200, r.json
        assert r.json['data'] == {'removed': 2}

        r = _get_annotations(client, auth_headers, f['id'])
        assert r.json['data']['annotations'] == []

        # 再次清空 → 0
        r = client.delete(f'/api/library/files/{f["id"]}/annotations', headers=auth_headers)
        assert r.status_code == 200 and r.json['data'] == {'removed': 0}

        conn = _db()
        try:
            rows = {r['id']: r for r in conn.execute(
                'SELECT * FROM library_annotations WHERE file_id = ?', (f['id'],)
            ).fetchall()}
        finally:
            conn.close()
        assert set(rows.keys()) == {a1['id'], a2['id'], a3['id']}
        for row in rows.values():
            assert row['deleted_at'] is not None
        assert rows[a1['id']]['rev'] == 2

    def test_replace_upload_isolates_old_sha_annotations(self, client, auth_headers):
        old_data = b'%PDF old content ' + uuid.uuid4().hex.encode()
        f = _upload_file(client, auth_headers, _uid('rep') + '.pdf', old_data)
        old_sha = f['sha256']
        ann = _create_annotation(client, auth_headers, f, ann_id=_uid('an'), note='old')

        new_data = b'%PDF new content ' + uuid.uuid4().hex.encode()
        f2 = _upload_file(client, auth_headers, f['name'], new_data,
                          mode='replace', fileId=f['id'], rev=f['rev'])
        assert f2['id'] == f['id'] and f2['sha256'] != old_sha

        # 旧标注不再返回
        r = _get_annotations(client, auth_headers, f['id'])
        assert r.status_code == 200
        assert r.json['data']['sha256'] == f2['sha256']
        assert r.json['data']['annotations'] == []

        # 用旧 sha 保存 → 409
        r = _put_annotation(client, auth_headers, _uid('an'),
                            _base_body(f, sha256=old_sha))
        assert r.status_code == 409 and r.json['code'] == 409

        # 用新 sha 可正常创建（新 id）
        new_ann = _create_annotation(client, auth_headers, f2, ann_id=_uid('an'))
        r = _get_annotations(client, auth_headers, f['id'])
        assert [a['id'] for a in r.json['data']['annotations']] == [new_ann['id']]

        # 旧行仍保留在 DB（未硬删）
        conn = _db()
        try:
            row = conn.execute(
                'SELECT * FROM library_annotations WHERE id = ?', (ann['id'],)
            ).fetchone()
        finally:
            conn.close()
        assert row is not None and row['sha256'] == old_sha and row['deleted_at'] is None

        # 清空只清当前 sha，不动旧 sha 行
        r = client.delete(f'/api/library/files/{f["id"]}/annotations', headers=auth_headers)
        assert r.status_code == 200 and r.json['data'] == {'removed': 1}
        conn = _db()
        try:
            row = conn.execute(
                'SELECT deleted_at FROM library_annotations WHERE id = ?', (ann['id'],)
            ).fetchone()
        finally:
            conn.close()
        assert row is not None and row['deleted_at'] is None

    def test_permanent_file_delete_cascades_annotations(self, client, auth_headers):
        f = _upload_file(client, auth_headers, _uid('purge') + '.pdf', b'%PDF purge')
        a1 = _create_annotation(client, auth_headers, f, ann_id=_uid('an'))
        a2 = _create_annotation(client, auth_headers, f, ann_id=_uid('an'), pageIndex=1)
        assert _count_rows(f['id']) == 2

        client.delete(f'/api/library/files/{f["id"]}', headers=auth_headers)
        # 软删保留标注行
        assert _count_rows(f['id']) == 2

        r = client.delete(f'/api/library/trash/{f["id"]}', headers=auth_headers)
        assert r.status_code == 200, r.json
        assert _count_rows(f['id']) == 0
        r = _get_annotations(client, auth_headers, f['id'])
        assert r.status_code == 404

    def test_folder_delete_and_restore_keep_annotations(self, client, auth_headers):
        folder = client.post('/api/library/folders', json={'name': _uid('annfolder')},
                             headers=auth_headers).json['data']
        f = _upload_file(client, auth_headers, _uid('in') + '.pdf', b'%PDF folder',
                         folder_id=folder['id'])
        ann = _create_annotation(client, auth_headers, f, ann_id=_uid('an'), note='in folder')

        # 删除文件夹 → 文件软删，标注 GET 404，标注行保留
        client.delete(f'/api/library/folders/{folder["id"]}', headers=auth_headers)
        assert _get_annotations(client, auth_headers, f['id']).status_code == 404
        assert _count_rows(f['id']) == 1

        # 恢复整组 → 标注仍在
        r = client.post('/api/library/trash/restore', json={'id': folder['id']},
                        headers=auth_headers)
        assert r.status_code == 200, r.json
        r = _get_annotations(client, auth_headers, f['id'])
        assert r.status_code == 200
        anns = r.json['data']['annotations']
        assert [a['id'] for a in anns] == [ann['id']] and anns[0]['note'] == 'in folder'

        # 删除文件夹并彻底清除 → 文件释放为未归档，标注保留
        client.delete(f'/api/library/folders/{folder["id"]}', headers=auth_headers)
        r = client.delete(f'/api/library/trash/{folder["id"]}', headers=auth_headers)
        assert r.status_code == 200, r.json
        assert r.json['data']['releasedFiles'] == 1
        assert _count_rows(f['id']) == 1
        r = _get_annotations(client, auth_headers, f['id'])
        assert r.status_code == 200
        assert [a['id'] for a in r.json['data']['annotations']] == [ann['id']]
