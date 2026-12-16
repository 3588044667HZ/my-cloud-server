"""I/O 优化项测试：索引 / 缩略图缓存头 / 云盘搜索扫盘边界。"""
import io
import os
import sqlite3

from PIL import Image


def _jpg():
    buf = io.BytesIO()
    Image.new('RGB', (120, 80), (40, 80, 160)).save(buf, 'JPEG')
    return buf.getvalue()


def _indexes(db_path):
    conn = sqlite3.connect(db_path)
    try:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    finally:
        conn.close()


class TestIndexes:
    def test_deleted_and_gc_indexes_exist(self):
        from config import CORE_DB
        from plugins.notes.db import NOTES_DB
        from plugins.photos.db import PHOTOS_DB
        photos_idx = _indexes(PHOTOS_DB)
        notes_idx = _indexes(NOTES_DB)
        core_idx = _indexes(CORE_DB)
        assert 'idx_photos_deleted' in photos_idx
        assert 'idx_uploads_updated' in photos_idx
        assert 'idx_notes_deleted' in notes_idx
        assert 'idx_file_refs_count' in core_idx


class TestThumbCacheHeaders:
    def test_photo_thumb_cacheable(self, client, auth_headers):
        import uuid
        r = client.post('/api/photos/register',
                        json={'clientId': 'cc-' + uuid.uuid4().hex, 'filename': 'p.jpg'},
                        headers=auth_headers)
        pid = r.json['data']['id']
        client.put(f'/api/photos/{pid}/file', data=_jpg(), headers=auth_headers)
        r = client.get(f'/api/photos/{pid}/download?size=thumb')
        cc = r.headers.get('Cache-Control', '')
        assert 'max-age=' in cc and 'no-store' not in cc
        r.close()

    def test_drive_thumb_cacheable(self, client, admin_headers, auth_headers,
                                   tmp_path, monkeypatch):
        import config
        share = tmp_path / 'share'
        share.mkdir(parents=True, exist_ok=True)
        (share / 'p.jpg').write_bytes(_jpg())
        monkeypatch.setattr(config, 'DRIVE_SHARES', {'CC': str(share)})
        client.put('/api/admin/drive/enabled', json={'enabled': True}, headers=admin_headers)
        r = client.get('/api/drive/thumb?share=CC&path=/p.jpg', headers=auth_headers)
        assert r.status_code == 200
        assert 'max-age=' in r.headers.get('Cache-Control', '')
        r.close()


class TestSearchBounds:
    def _setup(self, client, admin_headers, tmp_path, monkeypatch):
        import config
        share = tmp_path / 'share'
        deep = share / 'a' / 'b' / 'c'
        deep.mkdir(parents=True, exist_ok=True)
        (deep / 'target.txt').write_text('x')
        (share / 'top.txt').write_text('y')
        trash = share / '回收站'
        trash.mkdir(exist_ok=True)
        (trash / 'hidden_target.txt').write_text('z')
        monkeypatch.setattr(config, 'DRIVE_SHARES', {'SE': str(share)})
        client.put('/api/admin/drive/enabled', json={'enabled': True}, headers=admin_headers)

    def test_max_depth_limits_walk(self, client, admin_headers, auth_headers,
                                   tmp_path, monkeypatch):
        self._setup(client, admin_headers, tmp_path, monkeypatch)
        # 深度 2：足够到 top，但到不了 a/b/c
        r = client.get('/api/drive/search?share=SE&q=target&maxDepth=2', headers=auth_headers)
        assert r.status_code == 200
        assert r.json['data'] == []
        # 深度放宽 → 找到深层文件
        r = client.get('/api/drive/search?share=SE&q=target&maxDepth=8', headers=auth_headers)
        assert any('target.txt' in x['name'] for x in r.json['data'])

    def test_matches_can_truncate(self, client, admin_headers, auth_headers,
                                  tmp_path, monkeypatch):
        self._setup(client, admin_headers, tmp_path, monkeypatch)
        r = client.get('/api/drive/search?share=SE&q=.txt&limit=1&maxDepth=8',
                       headers=auth_headers)
        assert len(r.json['data']) == 1
        assert r.headers.get('X-Search-Truncated') == '1'

    def test_skips_trash(self, client, admin_headers, auth_headers, tmp_path, monkeypatch):
        self._setup(client, admin_headers, tmp_path, monkeypatch)
        r = client.get('/api/drive/search?share=SE&q=hidden_target', headers=auth_headers)
        assert r.json['data'] == []
