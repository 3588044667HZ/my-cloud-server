"""云服务 Web 前端服务端接口测试（SPEC-WEB-FRONTEND.md）：portal apps / photos list / drive 可选鉴权。"""
import io

from PIL import Image


def _make_jpeg():
    buf = io.BytesIO()
    Image.new('RGB', (60, 40), (0, 200, 100)).save(buf, 'JPEG')
    return buf.getvalue()


class TestPortalApps:
    def test_requires_device_auth(self, client):
        r = client.get('/api/portal/apps')
        assert r.status_code == 401

    def test_returns_apps(self, client, auth_headers):
        r = client.get('/api/portal/apps', headers=auth_headers)
        assert r.status_code == 200
        data = r.json['data']
        assert len(data) >= 3
        ids = [a['id'] for a in data]
        assert 'album' in ids and 'drive' in ids and 'note' in ids


class TestPhotosList:
    def test_pagination_shape(self, client, auth_headers):
        r = client.get('/api/photos/list?page=1&size=5', headers=auth_headers)
        assert r.status_code == 200
        assert 'pagination' in r.json
        assert r.json['pagination']['page'] == 1
        assert r.json['pagination']['size'] == 5
        assert 'thumbUrl' in r.json['data'][0] if r.json['data'] else True

    def test_list_after_upload(self, client, auth_headers):
        client_id = 'list-' + io.BytesIO().read().__str__()
        r = client.post('/api/photos/register', json={'clientId': 'list1', 'md5': ''},
                        headers=auth_headers)
        pid = r.json['data']['id']
        client.put(f'/api/photos/{pid}/file', data=_make_jpeg(), headers=auth_headers)
        r = client.get('/api/photos/list', headers=auth_headers)
        assert any(p['id'] == pid for p in r.json['data'])


class TestDriveOptionalAuth:
    def _setup(self, client, admin_headers, auth_headers, tmp_path):
        import config
        share = tmp_path / 'share'
        share.mkdir(parents=True, exist_ok=True)
        with open(share / 'pic.jpg', 'wb') as f:
            f.write(_make_jpeg())
        config.DRIVE_SHARES = {'WEBT': str(share)}
        client.put('/api/admin/drive/enabled', json={'enabled': True}, headers=admin_headers)

    def test_thumb_optional_auth(self, client, admin_headers, auth_headers, tmp_path):
        """缩略图匿名可读（<img> 预览场景）。"""
        self._setup(client, admin_headers, auth_headers, tmp_path)
        r = client.get('/api/drive/thumb?share=WEBT&path=/pic.jpg')
        assert r.status_code == 200
        assert r.mimetype == 'image/webp'
        r.close()

    def test_download_anonymous_requires_sig(self, client, admin_headers, auth_headers, tmp_path):
        """匿名下载：无签名 → 401；有效签名 → 200（ARCHITECTURE §6.8）。"""
        self._setup(client, admin_headers, auth_headers, tmp_path)
        r = client.get('/api/drive/download?share=WEBT&path=/pic.jpg')
        assert r.status_code == 401

        # 设备签发签名 URL → 匿名可下载
        r = client.get('/api/drive/sign?share=WEBT&path=/pic.jpg&expires=60', headers=auth_headers)
        assert r.status_code == 200
        url = r.json['data']['url']
        assert 'sig=' in url
        r = client.get(url)
        assert r.status_code == 200
        assert r.data == _make_jpeg()
        r.close()

    def test_download_tampered_sig_rejected(self, client, admin_headers, auth_headers, tmp_path):
        self._setup(client, admin_headers, auth_headers, tmp_path)
        r = client.get('/api/drive/sign?share=WEBT&path=/pic.jpg', headers=auth_headers)
        url = r.json['data']['url']
        r = client.get(url.replace('sig=', 'sig=deadbeef'))
        assert r.status_code == 401

    def test_sign_requires_device(self, client, admin_headers, tmp_path):
        import config
        share = tmp_path / 'share'
        share.mkdir(parents=True, exist_ok=True)
        with open(share / 'a.bin', 'wb') as f:
            f.write(b'x')
        config.DRIVE_SHARES = {'WEBT2': str(share)}
        client.put('/api/admin/drive/enabled', json={'enabled': True}, headers=admin_headers)
        r = client.get('/api/drive/sign?share=WEBT2&path=/a.bin')
        assert r.status_code == 401

    def test_list_still_requires_auth(self, client, admin_headers, auth_headers, tmp_path):
        self._setup(client, admin_headers, auth_headers, tmp_path)
        r = client.get('/api/drive/list?share=WEBT&path=/')
        assert r.status_code == 401


class TestFrontendGuidePages:
    """前端构建产物缺失时返回 200 中文构建指引页，而不是 404。"""

    def test_missing_web_pages_return_guide(self, client, monkeypatch, tmp_path):
        import core.frontend as fe

        monkeypatch.setattr(fe, 'STATIC_WEB', str(tmp_path / 'no-web'))
        for path in ('/', '/portal', '/portal/pair.html', '/web/album', '/web/drive'):
            r = client.get(path)
            assert r.status_code == 200, path
            text = r.get_data(as_text=True)
            assert '前端尚未构建' in text
            assert 'scripts/deploy.ps1' in text
            assert 'npm run build' in text
            assert r.mimetype == 'text/html'

    def test_missing_note_returns_guide(self, client, monkeypatch, tmp_path):
        import core.frontend as fe

        monkeypatch.setattr(fe, 'STATIC_DESKTOP', str(tmp_path / 'no-desktop'))
        monkeypatch.setattr(fe, 'STATIC_MOBILE', str(tmp_path / 'no-mobile'))
        r = client.get('/web/note')
        assert r.status_code == 200
        assert '便签前端' in r.get_data(as_text=True)
        r = client.get('/web/note', headers={'User-Agent': 'Mozilla/5.0 (iPhone; Mobile)'})
        assert r.status_code == 200
        assert '便签前端' in r.get_data(as_text=True)
        r = client.get('/web/note/some/route', headers={'User-Agent': 'Mozilla/5.0 (iPhone; Mobile)'})
        assert r.status_code == 200
        assert 'static/mobile' in r.get_data(as_text=True)
        assert 'static/desktop' in r.get_data(as_text=True)

    def test_missing_admin_returns_guide_without_affecting_api(self, client, monkeypatch, tmp_path):
        import admin.frontend as af

        monkeypatch.setattr(af, 'STATIC_ADMIN', str(tmp_path / 'no-admin'))
        r = client.get('/admin')
        assert r.status_code == 200
        text = r.get_data(as_text=True)
        assert '管理后台前端尚未构建' in text
        assert 'scripts/deploy.ps1' in text
        r = client.get('/admin/assets/app.js')
        assert r.status_code == 200
        assert '管理后台前端尚未构建' in r.get_data(as_text=True)

        r = client.get('/api/health')
        assert r.status_code == 200
        assert r.json == {'status': 'ok'}
        r = client.post('/api/admin/login', json={'password': 'wrong-password'})
        assert r.status_code in (400, 401)
        assert r.is_json
        assert '管理后台前端尚未构建' not in r.get_data(as_text=True)


class TestStartupBanner:
    def test_default_password_warning_and_missing_frontend_hint(self, monkeypatch, tmp_path):
        import app as app_module
        import admin.frontend as af
        import config
        import core.frontend as fe

        monkeypatch.setattr(config, 'ADMIN_PASSWORD', 'admin123')
        monkeypatch.setattr(config, 'STATIC_WEB', str(tmp_path / 'no-web'))
        monkeypatch.setattr(config, 'STATIC_DESKTOP', str(tmp_path / 'no-desktop'))
        monkeypatch.setattr(config, 'STATIC_MOBILE', str(tmp_path / 'no-mobile'))
        monkeypatch.setattr(af, 'STATIC_ADMIN', str(tmp_path / 'no-admin'))
        lines = app_module.startup_banner_lines()
        text = '\n'.join(lines)
        assert 'http://127.0.0.1:5000/' in text
        assert '/admin' in text
        assert '/portal/pair.html' in text
        assert 'admin123' in text and '.env' in text and '重启' in text
        assert 'scripts\\deploy.ps1' in text

    def test_custom_password_no_warning(self, monkeypatch, tmp_path):
        import app as app_module
        import admin.frontend as af
        import config

        monkeypatch.setattr(config, 'ADMIN_PASSWORD', 'strong-password')
        for name in ('STATIC_WEB', 'STATIC_DESKTOP', 'STATIC_MOBILE'):
            d = tmp_path / name
            d.mkdir()
            monkeypatch.setattr(config, name, str(d))
        ad = tmp_path / 'admin'
        ad.mkdir()
        monkeypatch.setattr(af, 'STATIC_ADMIN', str(ad))
        text = '\n'.join(app_module.startup_banner_lines())
        assert '默认密码' not in text
        assert 'scripts\\deploy.ps1' not in text
        assert 'http://127.0.0.1:5000/' in text
