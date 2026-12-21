"""library 插件测试：鉴权 / 文件夹 / 上传 / 替换 / 搜索 / 索引 / 回收站 / 清理。"""
import hashlib
import io
import os
import subprocess
import sys
import time
import uuid
import zipfile

from core.util import crc32_hex


def _uid(prefix='t'):
    return f'{prefix}-{uuid.uuid4().hex[:10]}'


def _db():
    from core.db import connect
    from plugins.library.db import library_db_path
    return connect(library_db_path())


def _core_ref_count(fid):
    from config import CORE_DB
    from core.db import get_conn
    conn = get_conn(CORE_DB)
    row = conn.execute('SELECT ref_count FROM file_refs WHERE file_id = ?', (fid,)).fetchone()
    return row['ref_count'] if row else 0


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


def _index(file_id):
    from plugins.library.indexer import index_file
    return index_file(file_id)


def _backdate(table, item_id, iso):
    conn = _db()
    try:
        conn.execute(f'UPDATE {table} SET deleted_at = ? WHERE id = ?', (iso, item_id))
        conn.commit()
    finally:
        conn.close()


def _docx_bytes(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('[Content_Types].xml', '<Types/>')
        zf.writestr(
            'word/document.xml',
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>second para</w:t></w:r></w:p></w:body></w:document>'
        )
    return buf.getvalue()


def _pptx_bytes(slide_texts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('[Content_Types].xml', '<Types/>')
        for idx, text in enumerate(slide_texts, start=1):
            zf.writestr(
                f'ppt/slides/slide{idx}.xml',
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f'<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p>'
                '</p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
            )
    return buf.getvalue()


def _minimal_pdf(text):
    content = f'BT /F1 18 Tf 72 720 Td ({text}) Tj ET'.encode('latin-1')
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] '
        b'/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>',
        b'<< /Length ' + str(len(content)).encode() + b' >>\nstream\n'
        + content + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    out = b'%PDF-1.4\n'
    offsets = []
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f'{idx} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref_pos = len(out)
    out += f'xref\n0 {len(objects) + 1}\n'.encode()
    out += b'0000000000 65535 f \n'
    for off in offsets:
        out += f'{off:010d} 00000 n \n'.encode()
    out += (
        f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n'
        f'startxref\n{xref_pos}\n%%EOF\n'
    ).encode()
    return out, text


class TestPingAuth:
    def test_ping_requires_auth_and_returns_version(self, client, auth_headers):
        r = client.get('/api/library/ping')
        assert r.status_code == 401 and r.json['code'] == 10401
        r = client.get('/api/library/ping', headers={'Authorization': 'Bearer nope'})
        assert r.status_code == 401 and r.json['code'] == 10401
        r = client.get('/api/library/ping', headers=auth_headers)
        assert r.status_code == 200 and r.json['code'] == 0
        assert r.json['data'] == {'plugin': 'library', 'version': '0.1.0'}
        r = client.get('/api/library/list')
        assert r.status_code == 401 and r.json['code'] == 10401


class TestFolders:
    def test_folder_crud_list_and_conflict(self, client, auth_headers):
        root_name = _uid('folder')
        r = client.post('/api/library/folders', json={'name': root_name}, headers=auth_headers)
        assert r.status_code == 200, r.json
        root = r.json['data']
        assert root['id'].startswith('lf') and root['parentId'] is None
        assert root['name'] == root_name

        r = client.post('/api/library/folders', json={'name': root_name}, headers=auth_headers)
        assert r.status_code == 409 and r.json['code'] == 409

        child_name = _uid('child')
        r = client.post('/api/library/folders',
                        json={'name': child_name, 'parentId': root['id']}, headers=auth_headers)
        assert r.status_code == 200
        child = r.json['data']
        assert child['parentId'] == root['id']

        # 同父重名 409（文件夹 vs 文件同名也算冲突）
        r = client.post('/api/library/folders',
                        json={'name': child_name, 'parentId': root['id']}, headers=auth_headers)
        assert r.status_code == 409
        fname = _uid('same') + '.txt'
        _upload_file(client, auth_headers, fname,
                     b'body ' + fname.encode(), folder_id=root['id'])
        r = client.post('/api/library/folders',
                        json={'name': fname, 'parentId': root['id']}, headers=auth_headers)
        assert r.status_code == 409

        # 非法名称 / 父级不存在
        for bad in ('', '   ', '.', '..', 'a/b', 'a\\b', 'a\nb', 'x' * 256):
            r = client.post('/api/library/folders', json={'name': bad}, headers=auth_headers)
            assert r.status_code == 400, bad
        r = client.post('/api/library/folders',
                        json={'name': _uid('x'), 'parentId': 'lf_missing'}, headers=auth_headers)
        assert r.status_code == 404

        # list
        r = client.get(f'/api/library/list?folderId={root["id"]}', headers=auth_headers)
        assert r.status_code == 200
        data = r.json['data']
        assert data['folder']['id'] == root['id']
        assert data['breadcrumb'] == [{'id': root['id'], 'name': root_name}]
        assert [x['name'] for x in data['folders']] == [child_name]
        assert [x['name'] for x in data['files']] == [fname]
        child_item = data['folders'][0]
        assert child_item['fileCount'] == 0 and child_item['folderCount'] == 0

        r = client.get('/api/library/list', headers=auth_headers)
        assert r.status_code == 200
        assert r.json['data']['folder'] is None
        assert r.json['data']['breadcrumb'] == []
        root_item = [x for x in r.json['data']['folders'] if x['id'] == root['id']][0]
        assert root_item['fileCount'] == 1 and root_item['folderCount'] == 1

        r = client.get('/api/library/list?folderId=lf_missing', headers=auth_headers)
        assert r.status_code == 404

        # 平铺文件夹
        r = client.get('/api/library/folders', headers=auth_headers)
        ids = {x['id'] for x in r.json['data']['folders']}
        assert {root['id'], child['id']} <= ids

    def test_folder_rename_move_cycle_and_conflict(self, client, auth_headers):
        a = client.post('/api/library/folders', json={'name': _uid('A')},
                        headers=auth_headers).json['data']
        b = client.post('/api/library/folders', json={'name': _uid('A1'), 'parentId': a['id']},
                        headers=auth_headers).json['data']
        c = client.post('/api/library/folders', json={'name': _uid('A2'), 'parentId': b['id']},
                        headers=auth_headers).json['data']

        # 重命名
        new_name = _uid('renamed')
        r = client.put(f'/api/library/folders/{a["id"]}', json={'name': new_name},
                       headers=auth_headers)
        assert r.status_code == 200 and r.json['data']['name'] == new_name

        # 移入自身 / 后代 / 不存在
        r = client.put(f'/api/library/folders/{a["id"]}',
                       json={'parentId': a['id']}, headers=auth_headers)
        assert r.status_code == 400
        r = client.put(f'/api/library/folders/{a["id"]}',
                       json={'parentId': c['id']}, headers=auth_headers)
        assert r.status_code == 400
        r = client.put(f'/api/library/folders/{a["id"]}',
                       json={'parentId': 'lf_missing'}, headers=auth_headers)
        assert r.status_code == 404

        # 目标重名 409
        q = client.post('/api/library/folders', json={'name': _uid('Q')},
                        headers=auth_headers).json['data']
        dup_name = _uid('dup')
        p = client.post('/api/library/folders', json={'name': dup_name},
                        headers=auth_headers).json['data']
        client.post('/api/library/folders', json={'name': dup_name, 'parentId': q['id']},
                    headers=auth_headers)
        r = client.put(f'/api/library/folders/{p["id"]}',
                       json={'parentId': q['id']}, headers=auth_headers)
        assert r.status_code == 409

        # 合法移动
        r = client.put(f'/api/library/folders/{b["id"]}',
                       json={'parentId': q['id']}, headers=auth_headers)
        assert r.status_code == 200 and r.json['data']['parentId'] == q['id']

    def test_delete_folder_group_trash_and_restore(self, client, auth_headers):
        a_name = _uid('grp')
        a = client.post('/api/library/folders', json={'name': a_name},
                        headers=auth_headers).json['data']
        b = client.post('/api/library/folders',
                        json={'name': _uid('sub'), 'parentId': a['id']},
                        headers=auth_headers).json['data']
        f1 = _upload_file(client, auth_headers, 'one.txt', b'one', folder_id=a['id'])
        f2 = _upload_file(client, auth_headers, 'two.txt', b'two-two', folder_id=b['id'])

        r = client.delete(f'/api/library/folders/{a["id"]}', headers=auth_headers)
        assert r.status_code == 200
        d = r.json['data']
        assert d['id'] == a['id'] and d['trashGroupId']

        # 均不再 active
        ids_root = [x['id'] for x in client.get('/api/library/list', headers=auth_headers)
                    .json['data']['folders']]
        assert a['id'] not in ids_root
        assert client.get(f'/api/library/list?folderId={a["id"]}',
                          headers=auth_headers).status_code == 404
        assert client.get(f'/api/library/files/{f1["id"]}/content',
                          headers=auth_headers).status_code == 404

        # 回收站根项
        r = client.get('/api/library/trash', headers=auth_headers)
        item = [x for x in r.json['data']['items'] if x['id'] == a['id']][0]
        assert item['type'] == 'folder' and item['name'] == a_name
        assert item['fileCount'] == 2 and item['folderCount'] == 1
        assert item['itemCount'] == 3
        assert item['size'] == len(b'one') + len(b'two-two')
        assert item['remainDays'] >= 0 and item['remainDays'] <= 30

        # 组内子项不作为根项出现
        root_ids = {x['id'] for x in r.json['data']['items']}
        assert b['id'] not in root_ids and f1['id'] not in root_ids and f2['id'] not in root_ids

        # 恢复整组
        r = client.post('/api/library/trash/restore', json={'id': a['id']}, headers=auth_headers)
        assert r.status_code == 200, r.json
        assert r.json['data']['type'] == 'folder' and r.json['data']['parentId'] is None
        data = client.get(f'/api/library/list?folderId={b["id"]}', headers=auth_headers).json['data']
        assert [x['id'] for x in data['files']] == [f2['id']]
        data = client.get(f'/api/library/list?folderId={a["id"]}', headers=auth_headers).json['data']
        assert f1['id'] in [x['id'] for x in data['files']]

        # 恢复时原父级已删 → 回根并自动唯一命名
        p = client.post('/api/library/folders', json={'name': _uid('P')},
                        headers=auth_headers).json['data']
        s_name = _uid('S')
        s = client.post('/api/library/folders', json={'name': s_name, 'parentId': p['id']},
                        headers=auth_headers).json['data']
        client.delete(f'/api/library/folders/{s["id"]}', headers=auth_headers)
        client.delete(f'/api/library/folders/{p["id"]}', headers=auth_headers)
        # 在根目录占一个同名
        client.post('/api/library/folders', json={'name': s_name}, headers=auth_headers)
        r = client.post('/api/library/trash/restore', json={'id': s['id']}, headers=auth_headers)
        assert r.status_code == 200
        assert r.json['data']['parentId'] is None
        assert r.json['data']['name'] == f'{s_name} (1)'


class TestUpload:
    def test_upload_init_validations(self, client, auth_headers):
        r = client.post('/api/library/upload/init',
                        json={'name': 'bad.exe', 'totalSize': 10}, headers=auth_headers)
        assert r.status_code == 415 and r.json['code'] == 10415
        r = client.post('/api/library/upload/init',
                        json={'name': '', 'totalSize': 10}, headers=auth_headers)
        assert r.status_code == 400
        r = client.post('/api/library/upload/init',
                        json={'name': 'a.txt', 'totalSize': 0}, headers=auth_headers)
        assert r.status_code == 400
        r = client.post('/api/library/upload/init',
                        json={'name': 'a.txt', 'totalSize': 500 * 1024 * 1024 + 1},
                        headers=auth_headers)
        assert r.status_code == 413 and r.json['code'] == 10413
        r = client.post('/api/library/upload/init',
                        json={'name': 'a.txt', 'totalSize': 5, 'folderId': 'lf_missing'},
                        headers=auth_headers)
        assert r.status_code == 404
        r = client.post('/api/library/upload/init',
                        json={'name': 'a.txt', 'totalSize': 5, 'sha256': 'xyz'},
                        headers=auth_headers)
        assert r.status_code == 400
        r = client.post('/api/library/upload/init',
                        json={'name': 'a.txt', 'totalSize': 5, 'mode': 'bogus'},
                        headers=auth_headers)
        assert r.status_code == 400
        r = client.post('/api/library/upload/init',
                        json={'uploadId': 'up_missing'}, headers=auth_headers)
        assert r.status_code == 404

    def test_upload_chunk_crc_size_sha_and_missing_chunks(self, client, auth_headers):
        data = b'abcdefghij' * 3
        r = client.post('/api/library/upload/init',
                        json={'name': _uid('crc') + '.txt', 'totalSize': len(data)},
                        headers=auth_headers)
        upload_id = r.json['data']['uploadId']
        assert r.json['data']['totalChunks'] == 1 and r.json['data']['chunkSize'] == 4 * 1024 * 1024
        r = client.put(f'/api/library/upload/{upload_id}/0', data=data,
                       headers={**auth_headers, 'X-Chunk-CRC32': '00000000'})
        assert r.status_code == 400 and r.json['code'] == 10418
        r = client.put(f'/api/library/upload/{upload_id}/5', data=data, headers=auth_headers)
        assert r.status_code == 400
        r = client.put(f'/api/library/upload/{upload_id}/0', data=b'',
                       headers=auth_headers)
        assert r.status_code == 400
        # 正常分片
        r = client.put(f'/api/library/upload/{upload_id}/0', data=data,
                       headers={**auth_headers, 'X-Chunk-CRC32': crc32_hex(data)})
        assert r.status_code == 200 and r.json['data']['received'] == 1
        # 续传
        r = client.post('/api/library/upload/init', json={'uploadId': upload_id},
                        headers=auth_headers)
        assert r.status_code == 200
        assert r.json['data']['haveBlocks'] == [0]
        assert r.json['data']['totalChunks'] == 1

        # 期望 sha 不匹配 → 400 且清理会话与分片
        wrong_name = _uid('badsha') + '.txt'
        r = client.post('/api/library/upload/init',
                        json={'name': wrong_name, 'totalSize': len(data),
                              'sha256': hashlib.sha256(b'other').hexdigest()},
                        headers=auth_headers)
        uid2 = r.json['data']['uploadId']
        client.put(f'/api/library/upload/{uid2}/0', data=data, headers=auth_headers)
        r = client.post('/api/library/upload/complete', json={'uploadId': uid2},
                        headers=auth_headers)
        assert r.status_code == 400 and r.json['code'] == 10405
        r = client.post('/api/library/upload/complete', json={'uploadId': uid2},
                        headers=auth_headers)
        assert r.status_code == 404

        # 总大小不匹配 → 400 且清理
        uid3 = client.post('/api/library/upload/init',
                           json={'name': _uid('badsize') + '.txt', 'totalSize': len(data) + 5},
                           headers=auth_headers).json['data']['uploadId']
        client.put(f'/api/library/upload/{uid3}/0', data=data, headers=auth_headers)
        r = client.post('/api/library/upload/complete', json={'uploadId': uid3},
                        headers=auth_headers)
        assert r.status_code == 400

        # 缺分片 → 400
        uid4 = client.post('/api/library/upload/init',
                           json={'name': _uid('missing') + '.txt',
                                 'totalSize': 4 * 1024 * 1024 + 10},
                           headers=auth_headers).json['data']['uploadId']
        client.put(f'/api/library/upload/{uid4}/0', data=b'abc', headers=auth_headers)
        r = client.post('/api/library/upload/complete', json={'uploadId': uid4},
                        headers=auth_headers)
        assert r.status_code == 400 and r.json['code'] == 10400

    def test_multichunk_complete_idempotent_and_unique_name(self, client, auth_headers):
        base = _uid('multi').encode()
        data = (base * ((4 * 1024 * 1024) // len(base) + 2))[:4 * 1024 * 1024 + 123]
        sha = hashlib.sha256(data).hexdigest()
        name = _uid('big') + '.txt'
        r = client.post('/api/library/upload/init',
                        json={'name': name, 'totalSize': len(data)},
                        headers=auth_headers)
        assert r.status_code == 200
        init = r.json['data']
        assert init['totalChunks'] == 2 and init['haveBlocks'] == []
        upload_id = init['uploadId']
        part0 = data[:4 * 1024 * 1024]
        part1 = data[4 * 1024 * 1024:]
        r = client.put(f'/api/library/upload/{upload_id}/0', data=part0,
                       headers={**auth_headers, 'X-Chunk-CRC32': crc32_hex(part0)})
        assert r.json['data']['received'] == 1
        r = client.post('/api/library/upload/init', json={'uploadId': upload_id},
                        headers=auth_headers)
        assert r.json['data']['haveBlocks'] == [0]
        r = client.put(f'/api/library/upload/{upload_id}/1', data=part1,
                       headers={**auth_headers, 'X-Chunk-CRC32': crc32_hex(part1)})
        assert r.json['data']['received'] == 2
        r = client.post('/api/library/upload/complete', json={'uploadId': upload_id},
                        headers=auth_headers)
        assert r.status_code == 200, r.json
        f = r.json['data']
        assert f['name'] == name and f['size'] == len(data) and f['sha256'] == sha
        assert f['textStatus'] == 'pending' and f['rev'] == 1 and f['favorite'] is False
        assert f['previewKind'] == 'text' and f['fileRef']

        # 幂等 complete
        r2 = client.post('/api/library/upload/complete', json={'uploadId': upload_id},
                         headers=auth_headers)
        assert r2.status_code == 200 and r2.json['data']['id'] == f['id']
        # done 后继续上传分片被拒绝
        r = client.put(f'/api/library/upload/{upload_id}/0', data=b'x', headers=auth_headers)
        assert r.status_code == 400

        # 同名再传 → 自动编号
        f2 = _upload_file(client, auth_headers, name, base + b'-v2')
        assert f2['name'] == os.path.splitext(name)[0] + ' (1)' + os.path.splitext(name)[1]
        # 不同扩展名与 previewKind
        f3 = _upload_file(client, auth_headers, _uid('doc') + '.docx', b'docx-content')
        assert f3['previewKind'] == 'download'
        f4 = _upload_file(client, auth_headers, _uid('pdf') + '.pdf', b'%PDF-1.4 minimal')
        assert f4['previewKind'] == 'pdf'

    def test_file_metadata_rename_favorite_open_recent_move(self, client, auth_headers):
        name = _uid('meta') + '.txt'
        f = _upload_file(client, auth_headers, name, b'meta content')
        new_stem = _uid('renamed')

        # 未写扩展名自动补
        r = client.put(f'/api/library/files/{f["id"]}', json={'name': new_stem},
                       headers=auth_headers)
        assert r.status_code == 200, r.json
        d = r.json['data']
        assert d['name'] == new_stem + '.txt' and d['ext'] == '.txt' and d['rev'] == 2

        # 改扩展名拒绝
        r = client.put(f'/api/library/files/{f["id"]}', json={'name': new_stem + '.pdf'},
                       headers=auth_headers)
        assert r.status_code == 400
        # rev 冲突
        r = client.put(f'/api/library/files/{f["id"]}', json={'favorite': True, 'rev': 1},
                       headers=auth_headers)
        assert r.status_code == 409 and r.json['code'] == 409

        # 收藏
        r = client.put(f'/api/library/files/{f["id"]}',
                       json={'favorite': True, 'rev': 2}, headers=auth_headers)
        assert r.status_code == 200 and r.json['data']['favorite'] is True
        r = client.get('/api/library/favorites', headers=auth_headers)
        assert f['id'] in [x['id'] for x in r.json['data']['files']]

        # 打开 / 最近
        r = client.post(f'/api/library/files/{f["id"]}/open', headers=auth_headers)
        assert r.status_code == 200 and r.json['data']['openedAt']
        r = client.get('/api/library/recent', headers=auth_headers)
        assert f['id'] in [x['id'] for x in r.json['data']['files']]

        # 移动
        folder = client.post('/api/library/folders', json={'name': _uid('dest')},
                             headers=auth_headers).json['data']
        r = client.put(f'/api/library/files/{f["id"]}', json={'folderId': folder['id']},
                       headers=auth_headers)
        assert r.status_code == 200 and r.json['data']['folderId'] == folder['id']
        r = client.put(f'/api/library/files/{f["id"]}', json={'folderId': 'lf_missing'},
                       headers=auth_headers)
        assert r.status_code == 404

        # 同目录重名 409
        _upload_file(client, auth_headers, new_stem + '.txt', b'other', folder_id=folder['id'])
        r2 = client.put(f'/api/library/files/{f["id"]}', json={'name': new_stem},
                        headers=auth_headers)
        # 自身已叫 new_stem.txt，重名校验排除自身，改名同值无冲突
        assert r2.status_code == 200
        other = _upload_file(client, auth_headers, _uid('o') + '.txt', b'other2',
                             folder_id=folder['id'])
        r = client.put(f'/api/library/files/{other["id"]}',
                       json={'name': new_stem}, headers=auth_headers)
        assert r.status_code == 409

    def test_content_range_download_and_office_attachment(self, client, auth_headers):
        data = b'0123456789abcdef'
        f = _upload_file(client, auth_headers, _uid('range') + '.txt', data)
        r = client.get(f'/api/library/files/{f["id"]}/content', headers=auth_headers)
        assert r.status_code == 200 and r.data == data
        assert r.headers.get('Accept-Ranges') == 'bytes'
        r.close()

        r = client.get(f'/api/library/files/{f["id"]}/content',
                       headers={**auth_headers, 'Range': 'bytes=2-6'})
        assert r.status_code == 206 and r.data == data[2:7]
        assert r.headers.get('Content-Range') == f'bytes 2-6/{len(data)}'
        r.close()

        r = client.get(f'/api/library/files/{f["id"]}/content?download=1',
                       headers=auth_headers)
        assert r.status_code == 200
        assert 'attachment' in r.headers.get('Content-Disposition', '')
        r.close()

        off = _upload_file(client, auth_headers, _uid('office') + '.doc', b'fake-doc')
        r = client.get(f'/api/library/files/{off["id"]}/content', headers=auth_headers)
        assert r.status_code == 200
        assert 'attachment' in r.headers.get('Content-Disposition', '')
        r.close()

        r = client.get(f'/api/library/files/{f["id"]}/content')
        assert r.status_code == 401 and r.json['code'] == 10401
        r = client.get('/api/library/files/li_missing/content', headers=auth_headers)
        assert r.status_code == 404


class TestReplaceAndInstant:
    def test_replace_upload_rev_ext_ref_and_fts(self, client, auth_headers):
        folder = client.post('/api/library/folders', json={'name': _uid('rep')},
                             headers=auth_headers).json['data']
        old_data = b'old replace body token_old_xyz'
        f = _upload_file(client, auth_headers, _uid('orig') + '.txt', old_data,
                         folder_id=folder['id'])
        _index(f['id'])
        old_ref = f['fileRef']
        assert _core_ref_count(old_ref) == 1

        # rev 冲突
        r = client.post('/api/library/upload/init',
                        json={'mode': 'replace', 'fileId': f['id'],
                              'totalSize': 5, 'rev': f['rev'] + 5},
                        headers=auth_headers)
        assert r.status_code == 409 and r.json['code'] == 409
        # 扩展名不一致
        r = client.post('/api/library/upload/init',
                        json={'mode': 'replace', 'fileId': f['id'],
                              'totalSize': 5, 'name': 'x.pdf'},
                        headers=auth_headers)
        assert r.status_code == 400

        new_data = b'new replace body token_new_abc'
        r = client.post('/api/library/upload/init',
                        json={'mode': 'replace', 'fileId': f['id'],
                              'totalSize': len(new_data), 'rev': f['rev']},
                        headers=auth_headers)
        assert r.status_code == 200, r.json
        upload_id = r.json['data']['uploadId']
        r = client.put(f'/api/library/upload/{upload_id}/0', data=new_data,
                       headers=auth_headers)
        assert r.status_code == 200
        r = client.post('/api/library/upload/complete', json={'uploadId': upload_id},
                        headers=auth_headers)
        assert r.status_code == 200, r.json
        d = r.json['data']
        assert d['id'] == f['id'] and d['rev'] == 2
        assert d['name'] == f['name'] and d['folderId'] == folder['id']
        assert d['sha256'] == hashlib.sha256(new_data).hexdigest()
        assert d['size'] == len(new_data) and d['textStatus'] == 'pending'
        assert d['fileRef'] != old_ref
        assert _core_ref_count(old_ref) == 0
        assert _core_ref_count(d['fileRef']) == 1

        # 旧文本/FTS 已清理
        conn = _db()
        try:
            assert conn.execute('SELECT 1 FROM library_texts WHERE file_id = ?',
                                (f['id'],)).fetchone() is None
            assert conn.execute('SELECT COUNT(*) AS c FROM library_fts WHERE file_id = ?',
                                (f['id'],)).fetchone()['c'] == 0
        finally:
            conn.close()

        # 再索引后新内容可搜、旧内容不可搜
        _index(f['id'])
        r = client.get('/api/library/search?q=token_new_abc', headers=auth_headers)
        assert any(x['id'] == f['id'] for x in r.json['data']['files'])
        r = client.get('/api/library/search?q=token_old_xyz', headers=auth_headers)
        assert all(x['id'] != f['id'] for x in r.json['data']['files'])

        # 相同内容替换：new_ref == old_ref，引用计数净 0
        cur_ref = d['fileRef']
        assert _core_ref_count(cur_ref) == 1
        r = client.post('/api/library/upload/init',
                        json={'mode': 'replace', 'fileId': f['id'],
                              'totalSize': len(new_data), 'rev': d['rev']},
                        headers=auth_headers)
        uid2 = r.json['data']['uploadId']
        client.put(f'/api/library/upload/{uid2}/0', data=new_data, headers=auth_headers)
        r = client.post('/api/library/upload/complete', json={'uploadId': uid2},
                        headers=auth_headers)
        assert r.status_code == 200, r.json
        d2 = r.json['data']
        assert d2['rev'] == 3 and d2['fileRef'] == cur_ref
        assert _core_ref_count(cur_ref) == 1

        # complete 时 rev 再次校验：init 后改元数据再 complete 应 409
        r = client.post('/api/library/upload/init',
                        json={'mode': 'replace', 'fileId': f['id'],
                              'totalSize': len(new_data), 'rev': d2['rev']},
                        headers=auth_headers)
        uid3 = r.json['data']['uploadId']
        client.put(f'/api/library/upload/{uid3}/0', data=new_data, headers=auth_headers)
        client.put(f'/api/library/files/{f["id"]}', json={'favorite': True},
                   headers=auth_headers)
        r = client.post('/api/library/upload/complete', json={'uploadId': uid3},
                        headers=auth_headers)
        assert r.status_code == 409

        # 目标软删后 replace init 404
        client.delete(f'/api/library/files/{f["id"]}', headers=auth_headers)
        r = client.post('/api/library/upload/init',
                        json={'mode': 'replace', 'fileId': f['id'], 'totalSize': 3},
                        headers=auth_headers)
        assert r.status_code == 404

    def test_instant_upload_and_instant_replace(self, client, auth_headers):
        content = (_uid('instant') * 10).encode()
        sha = hashlib.sha256(content).hexdigest()
        a = _upload_file(client, auth_headers, _uid('ia') + '.txt', content, sha256=sha)
        assert _core_ref_count(a['fileRef']) == 1

        # 秒传新建
        r = client.post('/api/library/upload/init',
                        json={'name': _uid('ib') + '.txt', 'totalSize': len(content),
                              'sha256': sha},
                        headers=auth_headers)
        assert r.status_code == 200, r.json
        d = r.json['data']
        assert d['exists'] is True and d['instant'] is True
        b = d['file']
        assert b['id'] != a['id'] and b['fileRef'] == a['fileRef']
        assert b['sha256'] == sha and b['size'] == len(content)
        assert _core_ref_count(a['fileRef']) == 2

        # 秒传替换（不同内容 → 新 ref，旧 ref unref）
        other = (_uid('other') * 8).encode()
        target = _upload_file(client, auth_headers, _uid('tc') + '.txt', other)
        other_ref = target['fileRef']
        assert _core_ref_count(other_ref) == 1
        r = client.post('/api/library/upload/init',
                        json={'mode': 'replace', 'fileId': target['id'],
                              'totalSize': len(content), 'sha256': sha,
                              'rev': target['rev']},
                        headers=auth_headers)
        assert r.status_code == 200, r.json
        d = r.json['data']
        assert d['exists'] is True and d['instant'] is True
        rep = d['file']
        assert rep['id'] == target['id'] and rep['rev'] == 2
        assert rep['fileRef'] == a['fileRef']
        assert _core_ref_count(a['fileRef']) == 3
        assert _core_ref_count(other_ref) == 0

        # 秒传替换为相同内容（ref 净 0）
        r = client.post('/api/library/upload/init',
                        json={'mode': 'replace', 'fileId': target['id'],
                              'totalSize': len(content), 'sha256': sha,
                              'rev': rep['rev']},
                        headers=auth_headers)
        assert r.status_code == 200 and r.json['data']['instant'] is True
        assert r.json['data']['file']['rev'] == 3
        assert _core_ref_count(a['fileRef']) == 3


class TestTrash:
    def test_file_trash_restore_search_filter_and_permanent_purge(self, client, auth_headers):
        folder = client.post('/api/library/folders', json={'name': _uid('tf')},
                             headers=auth_headers).json['data']
        token = 'trash_token_' + uuid.uuid4().hex[:8]
        f = _upload_file(client, auth_headers, _uid('trash') + '.txt',
                         f'content {token} body'.encode(), folder_id=folder['id'])
        client.put(f'/api/library/files/{f["id"]}', json={'favorite': True}, headers=auth_headers)
        client.post(f'/api/library/files/{f["id"]}/open', headers=auth_headers)
        _index(f['id'])
        blob = f['fileRef']

        # 软删
        r = client.delete(f'/api/library/files/{f["id"]}', headers=auth_headers)
        assert r.status_code == 200
        assert r.json['data']['trashGroupId'] and r.json['data']['deletedAt']
        assert _core_ref_count(blob) == 1  # 软删不释放引用

        # 列表 / 收藏 / 最近 / 搜索 / 内容 均过滤
        data = client.get(f'/api/library/list?folderId={folder["id"]}',
                          headers=auth_headers).json['data']
        assert f['id'] not in [x['id'] for x in data['files']]
        assert f['id'] not in [x['id'] for x in client.get(
            '/api/library/favorites', headers=auth_headers).json['data']['files']]
        assert f['id'] not in [x['id'] for x in client.get(
            '/api/library/recent', headers=auth_headers).json['data']['files']]
        r = client.get('/api/library/search', query_string={'q': token}, headers=auth_headers)
        assert all(x['id'] != f['id'] for x in r.json['data']['files'])
        r = client.get('/api/library/search', query_string={'q': f['name'][:-4]},
                       headers=auth_headers)
        assert all(x['id'] != f['id'] for x in r.json['data']['files'])
        assert client.get(f'/api/library/files/{f["id"]}/content',
                          headers=auth_headers).status_code == 404

        # 回收站列表
        items = client.get('/api/library/trash', headers=auth_headers).json['data']['items']
        item = [x for x in items if x['id'] == f['id']][0]
        assert item['type'] == 'file' and item['size'] == f['size']
        assert item['remainDays'] is not None

        # 恢复 → 回原目录且可搜
        r = client.post('/api/library/trash/restore', json={'id': f['id']}, headers=auth_headers)
        assert r.status_code == 200
        assert r.json['data']['parentId'] == folder['id']
        r = client.get('/api/library/search', query_string={'q': token}, headers=auth_headers)
        assert any(x['id'] == f['id'] for x in r.json['data']['files'])
        assert _core_ref_count(blob) == 1

        # 再删 → 彻底删除：记录/文本/FTS 清理 + ref 0 + gc
        client.delete(f'/api/library/files/{f["id"]}', headers=auth_headers)
        r = client.delete(f'/api/library/trash/{f["id"]}', headers=auth_headers)
        assert r.status_code == 200
        assert r.json['data'] == {'id': f['id'], 'type': 'file', 'releasedFiles': 0}
        conn = _db()
        try:
            assert conn.execute('SELECT 1 FROM library_files WHERE id = ?',
                                (f['id'],)).fetchone() is None
            assert conn.execute('SELECT 1 FROM library_texts WHERE file_id = ?',
                                (f['id'],)).fetchone() is None
            assert conn.execute('SELECT COUNT(*) AS c FROM library_fts WHERE file_id = ?',
                                (f['id'],)).fetchone()['c'] == 0
        finally:
            conn.close()
        assert _core_ref_count(blob) == 0
        from core import file_store
        path = file_store.path_for(blob, 'library')
        assert os.path.isfile(path)
        file_store.gc()
        assert not os.path.isfile(path)
        assert client.delete(f'/api/library/trash/{f["id"]}',
                             headers=auth_headers).status_code == 404

    def test_file_restore_when_folder_deleted_and_name_conflict(self, client, auth_headers):
        folder = client.post('/api/library/folders', json={'name': _uid('gone')},
                             headers=auth_headers).json['data']
        name = _uid('solo') + '.txt'
        f = _upload_file(client, auth_headers, name, b'solo data', folder_id=folder['id'])
        client.delete(f'/api/library/files/{f["id"]}', headers=auth_headers)
        client.delete(f'/api/library/folders/{folder["id"]}', headers=auth_headers)
        # 根目录创建同名文件
        _upload_file(client, auth_headers, name, b'blocker')
        r = client.post('/api/library/trash/restore', json={'id': f['id']}, headers=auth_headers)
        assert r.status_code == 200
        assert r.json['data']['parentId'] is None
        assert r.json['data']['name'] == os.path.splitext(name)[0] + ' (1).txt'
        r = client.get('/api/library/search', query_string={'q': name[:-4]}, headers=auth_headers)
        ids = [x['id'] for x in r.json['data']['files']]
        assert f['id'] in ids

    def test_folder_permanent_delete_releases_files_unarchived(self, client, auth_headers):
        a = client.post('/api/library/folders', json={'name': _uid('perm')},
                        headers=auth_headers).json['data']
        b = client.post('/api/library/folders', json={'name': _uid('permsub'), 'parentId': a['id']},
                        headers=auth_headers).json['data']
        name = _uid('same') + '.txt'
        f1 = _upload_file(client, auth_headers, name, b'first', folder_id=a['id'])
        f2 = _upload_file(client, auth_headers, name, b'second', folder_id=b['id'])
        _index(f1['id'])
        ref1, ref2 = f1['fileRef'], f2['fileRef']
        assert _core_ref_count(ref1) == 1 and _core_ref_count(ref2) == 1

        client.delete(f'/api/library/folders/{a["id"]}', headers=auth_headers)
        r = client.delete(f'/api/library/trash/{a["id"]}', headers=auth_headers)
        assert r.status_code == 200
        d = r.json['data']
        assert d['type'] == 'folder' and d['releasedFiles'] == 2

        conn = _db()
        try:
            rows = {r['id']: r for r in conn.execute(
                'SELECT * FROM library_files WHERE id IN (?, ?)', (f1['id'], f2['id'])).fetchall()}
        finally:
            conn.close()
        assert set(rows.keys()) == {f1['id'], f2['id']}
        names = {rows[f1['id']]['name'], rows[f2['id']]['name']}
        assert len(names) == 2 and name in names
        for row in rows.values():
            assert row['deleted_at'] is None
            assert row['folder_id'] is None
            assert row['trash_group_id'] is None and row['trash_root'] == 0

        # 文件夹记录已删除
        conn = _db()
        try:
            assert conn.execute('SELECT COUNT(*) AS c FROM library_folders WHERE id IN (?, ?)',
                                (a['id'], b['id'])).fetchone()['c'] == 0
            # 被自动改名的文件 FTS name 已同步
            fts_name = conn.execute('SELECT name FROM library_fts WHERE file_id = ?',
                                    (f1['id'],)).fetchone()
        finally:
            conn.close()
        assert fts_name['name'] == rows[f1['id']]['name']

        # 文件仍引用原 blob
        assert _core_ref_count(ref1) == 1 and _core_ref_count(ref2) == 1
        root_files = client.get('/api/library/list', headers=auth_headers).json['data']['files']
        root_ids = {x['id'] for x in root_files}
        assert {f1['id'], f2['id']} <= root_ids

    def test_trash_empty(self, client, auth_headers):
        a = client.post('/api/library/folders', json={'name': _uid('empty')},
                        headers=auth_headers).json['data']
        f1 = _upload_file(client, auth_headers, _uid('ef') + '.txt', b'ef', folder_id=a['id'])
        f2 = _upload_file(client, auth_headers, _uid('eg') + '.txt', b'eg')
        client.delete(f'/api/library/folders/{a["id"]}', headers=auth_headers)
        client.delete(f'/api/library/files/{f2["id"]}', headers=auth_headers)

        r = client.post('/api/library/trash/empty', headers=auth_headers)
        assert r.status_code == 200
        assert r.json['data']['removed'] >= 2
        r = client.get('/api/library/trash', headers=auth_headers)
        assert r.json['data']['items'] == []
        # 文件夹内子文件被释放为未归档
        conn = _db()
        try:
            row = conn.execute('SELECT * FROM library_files WHERE id = ?',
                               (f1['id'],)).fetchone()
            assert row is not None and row['deleted_at'] is None and row['folder_id'] is None
            assert conn.execute('SELECT 1 FROM library_files WHERE id = ?',
                                (f2['id'],)).fetchone() is None
        finally:
            conn.close()


class TestIndexerAndSearch:
    def test_index_txt_md_gb18030_doc_ppt_pdf_and_errors(self, client, auth_headers):
        token = 'index_token_' + uuid.uuid4().hex[:8]
        f_txt = _upload_file(client, auth_headers, _uid('t') + '.txt',
                             f'资料库测试内容 {token}'.encode('utf-8'))
        res = _index(f_txt['id'])
        assert res['textStatus'] == 'ready'
        d = client.get('/api/library/list', headers=auth_headers).json['data']
        listed = {x['id']: x for x in d['files']}
        assert listed[f_txt['id']]['textStatus'] == 'ready'

        f_md = _upload_file(client, auth_headers, _uid('m') + '.md',
                            b'# Title\n\nmarkdown body ' + token.encode())
        assert _index(f_md['id'])['textStatus'] == 'ready'

        f_gb = _upload_file(client, auth_headers, _uid('gb') + '.txt',
                            '中文编码测试内容'.encode('gb18030'))
        assert _index(f_gb['id'])['textStatus'] == 'ready'
        conn = _db()
        try:
            body = conn.execute('SELECT body FROM library_texts WHERE file_id = ?',
                                (f_gb['id'],)).fetchone()['body']
        finally:
            conn.close()
        assert '中文编码测试内容' in body

        # doc/ppt 不支持抽取 → empty
        for ext in ('.doc', '.ppt'):
            f = _upload_file(client, auth_headers, _uid('o') + ext, b'binary-office')
            assert _index(f['id'])['textStatus'] == 'empty'

        # 损坏的 pdf 不抛出，置 failed
        f_bad = _upload_file(client, auth_headers, _uid('badpdf') + '.pdf', b'not a pdf')
        res = _index(f_bad['id'])
        assert res['textStatus'] == 'failed'

        # 有效空页 pdf（pypdf）
        import pypdf
        buf = io.BytesIO()
        writer = pypdf.PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.write(buf)
        f_pdf = _upload_file(client, auth_headers, _uid('pdf') + '.pdf', buf.getvalue())
        res = _index(f_pdf['id'])
        assert res['textStatus'] == 'empty'
        conn = _db()
        try:
            row = conn.execute('SELECT page_count FROM library_files WHERE id = ?',
                               (f_pdf['id'],)).fetchone()
        finally:
            conn.close()
        assert row['page_count'] == 1

    def test_index_docx_pptx_expected_sha_skip_missing_and_soft_deleted(self, client, auth_headers):
        f_docx = _upload_file(client, auth_headers, _uid('d') + '.docx',
                              _docx_bytes('docx_hello_token'))
        # expected sha 不符 → 跳过
        from plugins.library.plugin import PLUGIN
        res = PLUGIN.task_handlers['library.index']({
            'fileId': f_docx['id'], 'sha256': '0' * 64,
        })
        assert res['skipped'] is True
        conn = _db()
        try:
            assert conn.execute('SELECT text_status FROM library_files WHERE id = ?',
                                (f_docx['id'],)).fetchone()['text_status'] == 'pending'
        finally:
            conn.close()
        # 正确 sha 通过任务处理器
        res = PLUGIN.task_handlers['library.index']({
            'fileId': f_docx['id'], 'sha256': f_docx['sha256'],
        })
        assert res['textStatus'] == 'ready'
        conn = _db()
        try:
            body = conn.execute('SELECT body FROM library_texts WHERE file_id = ?',
                                (f_docx['id'],)).fetchone()['body']
        finally:
            conn.close()
        assert 'docx_hello_token' in body and 'second para' in body

        f_pptx = _upload_file(client, auth_headers, _uid('p') + '.pptx',
                              _pptx_bytes(['SlideOne text', 'SlideTwo text']))
        assert _index(f_pptx['id'])['textStatus'] == 'ready'
        conn = _db()
        try:
            body = conn.execute('SELECT body FROM library_texts WHERE file_id = ?',
                                (f_pptx['id'],)).fetchone()['body']
        finally:
            conn.close()
        assert body.find('SlideOne') < body.find('SlideTwo') and 'SlideTwo' in body

        # 已软删跳过
        client.delete(f'/api/library/files/{f_pptx["id"]}', headers=auth_headers)
        res = _index(f_pptx['id'])
        assert res['skipped'] is True

        # 已永久删除的文件清理遗留文本/FTS
        conn = _db()
        try:
            conn.execute("INSERT OR REPLACE INTO library_texts (file_id, body) VALUES ('li_missing', 'x')")
            conn.execute("INSERT INTO library_fts (file_id, name, body) VALUES ('li_missing', 'n', 'x')")
            conn.commit()
        finally:
            conn.close()
        res = _index('li_missing')
        assert res['skipped'] is True
        conn = _db()
        try:
            assert conn.execute("SELECT 1 FROM library_texts WHERE file_id = 'li_missing'").fetchone() is None
            assert conn.execute("SELECT COUNT(*) AS c FROM library_fts WHERE file_id = 'li_missing'").fetchone()['c'] == 0
        finally:
            conn.close()

    def test_index_truncates_at_max_chars(self, client, auth_headers):
        big = ('A' * 300100).encode()
        f = _upload_file(client, auth_headers, _uid('big') + '.txt', big)
        assert _index(f['id'])['textStatus'] == 'ready'
        conn = _db()
        try:
            body = conn.execute('SELECT body FROM library_texts WHERE file_id = ?',
                                (f['id'],)).fetchone()['body']
        finally:
            conn.close()
        assert len(body) == 300000

    def test_search_long_short_chinese_paths_excerpt_folders_and_rename(self, client, auth_headers):
        parent_name = _uid('资料目录')
        sub_name = _uid('子目录')
        parent = client.post('/api/library/folders', json={'name': parent_name},
                             headers=auth_headers).json['data']
        sub = client.post('/api/library/folders',
                          json={'name': sub_name, 'parentId': parent['id']},
                          headers=auth_headers).json['data']
        body_token = 'bodytok' + uuid.uuid4().hex[:8]
        title_token = 'titletok' + uuid.uuid4().hex[:8]
        f1 = _upload_file(client, auth_headers, _uid('rep') + '.txt',
                          f'alpha beta 中文检索内容 {body_token}'.encode(),
                          folder_id=sub['id'])
        f2 = _upload_file(client, auth_headers, title_token + '.txt',
                          b'nothing to see here')
        assert _index(f1['id'])['textStatus'] == 'ready'
        assert _index(f2['id'])['textStatus'] == 'ready'

        # 长查询 FTS：标题命中优先
        r = client.get('/api/library/search', query_string={'q': title_token},
                       headers=auth_headers)
        files = r.json['data']['files']
        assert [x['id'] for x in files][0] == f2['id'] and f2['id'] in [x['id'] for x in files]
        assert files[0]['folderPath'] == '/'

        # 正文命中：excerpt + folderPath
        r = client.get('/api/library/search', query_string={'q': body_token},
                       headers=auth_headers)
        files = r.json['data']['files']
        hit = [x for x in files if x['id'] == f1['id']][0]
        assert hit['folderPath'] == f'{parent_name} / {sub_name}'
        assert body_token in hit.get('excerpt', '')

        # 中文长查询（>=3 走 FTS）
        r = client.get('/api/library/search', query_string={'q': '中文检索内容'},
                       headers=auth_headers)
        assert any(x['id'] == f1['id'] for x in r.json['data']['files'])
        # 短查询（<3 走 LIKE）
        r = client.get('/api/library/search', query_string={'q': '中文'},
                       headers=auth_headers)
        assert any(x['id'] == f1['id'] for x in r.json['data']['files'])
        r = client.get('/api/library/search', query_string={'q': 'al'},
                       headers=auth_headers)
        assert any(x['id'] == f1['id'] for x in r.json['data']['files'])

        # 文件夹搜索 + path
        r = client.get('/api/library/search', query_string={'q': sub_name},
                       headers=auth_headers)
        folders = r.json['data']['folders']
        folder_hit = [x for x in folders if x['id'] == sub['id']][0]
        assert folder_hit['path'] == f'{parent_name} / {sub_name}'

        # LIKE 通配符转义：% 不作为通配符
        pct_folder = client.post('/api/library/folders',
                                 json={'name': '100%_literal'}, headers=auth_headers).json['data']
        r = client.get('/api/library/search', query_string={'q': '%'}, headers=auth_headers)
        names = [x['name'] for x in r.json['data']['folders']]
        assert '100%_literal' in names
        assert all('%' in n for n in names)
        assert pct_folder['id'] in [x['id'] for x in r.json['data']['folders']]

        # limit 限制
        r = client.get('/api/library/search',
                       query_string={'q': 'bodytok', 'limit': 1}, headers=auth_headers)
        assert len(r.json['data']['files']) <= 1
        r = client.get('/api/library/search', query_string={'q': ''}, headers=auth_headers)
        assert r.json['data']['files'] == [] and r.json['data']['folders'] == []

        # 重命名同步 FTS name
        new_stem = _uid('renamed')
        r = client.put(f'/api/library/files/{f1["id"]}', json={'name': new_stem},
                       headers=auth_headers)
        assert r.status_code == 200
        new_name = r.json['data']['name']
        conn = _db()
        try:
            fts = conn.execute('SELECT name, body FROM library_fts WHERE file_id = ?',
                               (f1['id'],)).fetchone()
        finally:
            conn.close()
        assert fts['name'] == new_name and body_token in fts['body']
        r = client.get('/api/library/search', query_string={'q': new_name[:-4]},
                       headers=auth_headers)
        assert f1['id'] in [x['id'] for x in r.json['data']['files']]
        r = client.get('/api/library/search', query_string={'q': body_token},
                       headers=auth_headers)
        assert f1['id'] in [x['id'] for x in r.json['data']['files']]

    def test_sweep_uploads(self, client, auth_headers):
        from plugins.library.api import sweep_uploads, _chunk_dir
        old = client.post('/api/library/upload/init',
                          json={'name': _uid('old') + '.txt', 'totalSize': 5},
                          headers=auth_headers).json['data']
        fresh = client.post('/api/library/upload/init',
                            json={'name': _uid('fresh') + '.txt', 'totalSize': 5},
                            headers=auth_headers).json['data']
        client.put(f'/api/library/upload/{old["uploadId"]}/0', data=b'hello',
                   headers=auth_headers)
        assert os.path.isdir(_chunk_dir(old['uploadId']))
        conn = _db()
        try:
            conn.execute("UPDATE library_uploads SET updated_at = '2000-01-01T00:00:00Z' "
                         'WHERE upload_id = ?', (old['uploadId'],))
            conn.commit()
        finally:
            conn.close()
        assert sweep_uploads() >= 1
        conn = _db()
        try:
            assert conn.execute('SELECT 1 FROM library_uploads WHERE upload_id = ?',
                                (old['uploadId'],)).fetchone() is None
            assert conn.execute('SELECT 1 FROM library_uploads WHERE upload_id = ?',
                                (fresh['uploadId'],)).fetchone() is not None
        finally:
            conn.close()
        assert not os.path.isdir(_chunk_dir(old['uploadId']))

    def test_sweep_expired_trash(self, client, auth_headers):
        from plugins.library.api import sweep_expired
        from core import file_store
        token = 'sweep_token_' + uuid.uuid4().hex[:8]
        old_file = _upload_file(client, auth_headers, _uid('sf') + '.txt',
                                f'old {token}'.encode())
        _index(old_file['id'])
        client.delete(f'/api/library/files/{old_file["id"]}', headers=auth_headers)
        _backdate('library_files', old_file['id'], '2000-01-01T00:00:00Z')

        folder = client.post('/api/library/folders', json={'name': _uid('sfo')},
                             headers=auth_headers).json['data']
        child = _upload_file(client, auth_headers, _uid('sfc') + '.txt', b'child sweep',
                             folder_id=folder['id'])
        client.delete(f'/api/library/folders/{folder["id"]}', headers=auth_headers)
        _backdate('library_folders', folder['id'], '2000-01-01T00:00:00Z')

        fresh = _upload_file(client, auth_headers, _uid('sfr') + '.txt', b'fresh sweep')
        client.delete(f'/api/library/files/{fresh["id"]}', headers=auth_headers)

        assert sweep_expired() >= 2

        conn = _db()
        try:
            assert conn.execute('SELECT 1 FROM library_files WHERE id = ?',
                                (old_file['id'],)).fetchone() is None
            assert conn.execute('SELECT 1 FROM library_texts WHERE file_id = ?',
                                (old_file['id'],)).fetchone() is None
            assert conn.execute('SELECT COUNT(*) AS c FROM library_fts WHERE file_id = ?',
                                (old_file['id'],)).fetchone()['c'] == 0
            assert conn.execute('SELECT 1 FROM library_folders WHERE id = ?',
                                (folder['id'],)).fetchone() is None
            crow = conn.execute('SELECT * FROM library_files WHERE id = ?',
                                (child['id'],)).fetchone()
            assert crow is not None and crow['deleted_at'] is None and crow['folder_id'] is None
            assert conn.execute('SELECT 1 FROM library_files WHERE id = ?',
                                (fresh['id'],)).fetchone() is not None
        finally:
            conn.close()
        assert _core_ref_count(old_file['fileRef']) == 0
        path = file_store.path_for(old_file['fileRef'], 'library')
        file_store.gc()
        assert not os.path.isfile(path)


class TestPdfVendorAndReindex:
    def test_vendor_pdf_loader_used_and_pdf_index_ready(self, client, auth_headers):
        from plugins.library import indexer
        PdfReader = indexer._load_pdf_reader()
        assert PdfReader.__module__.startswith('pypdf')
        vendor_pkg = os.path.abspath(os.path.join(
            os.path.dirname(indexer.__file__), '_vendor', 'pypdf'))
        loaded = os.path.abspath(sys.modules['pypdf'].__file__)
        assert loaded.startswith(vendor_pkg), loaded

        token = 'VendorPdfToken' + uuid.uuid4().hex[:6]
        pdf, _ = _minimal_pdf(token)
        f = _upload_file(client, auth_headers, _uid('vendorpdf') + '.pdf', pdf)
        res = _index(f['id'])
        assert res['textStatus'] == 'ready', res
        conn = _db()
        try:
            row = conn.execute(
                'SELECT text_status, page_count FROM library_files WHERE id = ?',
                (f['id'],)
            ).fetchone()
            body = conn.execute(
                'SELECT body FROM library_texts WHERE file_id = ?', (f['id'],)
            ).fetchone()['body']
        finally:
            conn.close()
        assert row['text_status'] == 'ready' and row['page_count'] == 1
        assert token in body
        r = client.get('/api/library/search', query_string={'q': token}, headers=auth_headers)
        hit = [x for x in r.json['data']['files'] if x['id'] == f['id']]
        assert hit and token in hit[0].get('excerpt', '')

    def test_vendor_pypdf_works_without_site_packages(self, tmp_path):
        token = 'NoSiteToken' + uuid.uuid4().hex[:6]
        pdf, _ = _minimal_pdf(token)
        pdf_path = tmp_path / 'sample.pdf'
        pdf_path.write_bytes(pdf)
        project = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        vendor = os.path.join(project, 'plugins', 'library', '_vendor')
        script = (
            "import sys\n"
            "vendor, pdf = sys.argv[1], sys.argv[2]\n"
            "sys.path.insert(0, vendor)\n"
            "assert not any('site-packages' in p for p in sys.path), sys.path\n"
            "import pypdf\n"
            "from pypdf import PdfReader\n"
            "r = PdfReader(pdf)\n"
            "print(pypdf.__version__)\n"
            "print(len(r.pages))\n"
            "print(r.pages[0].extract_text() or '')\n"
        )
        proc = subprocess.run(
            [sys.executable, '-S', '-c', script, vendor, str(pdf_path)],
            capture_output=True, text=True, encoding='utf-8', errors='replace'
        )
        assert proc.returncode == 0, proc.stderr
        assert token in proc.stdout

    def test_reindex_endpoint_resets_and_enqueues(self, client, auth_headers):
        from plugins.library.plugin import PLUGIN
        from config import CORE_DB
        from core.db import get_conn

        token = 'ReindexPdfToken' + uuid.uuid4().hex[:6]
        pdf, _ = _minimal_pdf(token)
        f = _upload_file(client, auth_headers, _uid('reidx') + '.pdf', pdf)
        conn = _db()
        try:
            conn.execute("UPDATE library_files SET text_status = 'failed' WHERE id = ?",
                         (f['id'],))
            conn.commit()
        finally:
            conn.close()

        r = client.post(f'/api/library/files/{f["id"]}/reindex', headers=auth_headers)
        assert r.status_code == 200, r.json
        d = r.json['data']
        assert d['id'] == f['id'] and d['textStatus'] == 'pending'

        cdb = get_conn(CORE_DB)
        rows = cdb.execute(
            "SELECT payload FROM tasks WHERE kind = 'library.index' ORDER BY id DESC LIMIT 10"
        ).fetchall()
        assert any(f['id'] in (row['payload'] or '') for row in rows)

        res = PLUGIN.task_handlers['library.index']({
            'fileId': f['id'], 'sha256': f['sha256'],
        })
        assert res['textStatus'] == 'ready', res
        r = client.get('/api/library/search', query_string={'q': token}, headers=auth_headers)
        assert f['id'] in [x['id'] for x in r.json['data']['files']]

        # 404 / 已删除 / 未鉴权
        assert client.post('/api/library/files/li_missing/reindex',
                           headers=auth_headers).status_code == 404
        client.delete(f'/api/library/files/{f["id"]}', headers=auth_headers)
        assert client.post(f'/api/library/files/{f["id"]}/reindex',
                           headers=auth_headers).status_code == 404
        assert client.post('/api/library/files/li_missing/reindex').status_code == 401

    def test_schedule_reindex_pending_and_on_enable(self, client, auth_headers):
        from plugins.library.indexer import schedule_reindex_pending
        from plugins.library.plugin import PLUGIN
        from config import CORE_DB
        from core.db import get_conn

        f_pending = _upload_file(client, auth_headers, _uid('sp') + '.txt',
                                 b'pending schedule text')
        f_failed = _upload_file(client, auth_headers, _uid('sf') + '.pdf',
                                _minimal_pdf('failed schedule pdf')[0])
        f_empty = _upload_file(client, auth_headers, _uid('se') + '.doc', b'doc binary')
        conn = _db()
        try:
            conn.execute("UPDATE library_files SET text_status = 'failed' WHERE id = ?",
                         (f_failed['id'],))
            conn.execute("UPDATE library_files SET text_status = 'empty' WHERE id = ?",
                         (f_empty['id'],))
            conn.commit()
        finally:
            conn.close()

        cdb = get_conn(CORE_DB)
        last_task_id = cdb.execute(
            'SELECT COALESCE(MAX(id), 0) AS m FROM tasks'
        ).fetchone()['m']
        count = schedule_reindex_pending()
        assert count >= 2
        rows = cdb.execute(
            "SELECT payload FROM tasks WHERE kind = 'library.index' AND id > ?",
            (last_task_id,)
        ).fetchall()
        payloads = '\n'.join(row['payload'] or '' for row in rows)
        assert f_pending['id'] in payloads
        assert f_failed['id'] in payloads
        assert f_empty['id'] not in payloads
        # on_enable 启动自愈容错
        PLUGIN.on_enable(None)
