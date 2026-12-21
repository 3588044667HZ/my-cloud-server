"""前端同源托管：聚合页在 index，笔记前端仅经聚合页进入。

- 聚合页：`/` 与 `/portal` 均返回 portal.html（SPEC-WEB-FRONTEND.md §1）。
- 笔记前端：仅 `/web/note`（及 /assets/* 资源）可达，按 UA 分发 desktop/mobile——
  `GET /` 不再直接分发笔记首页，笔记只能从聚合页点应用宫格进入。
- 云服务子应用：/web/album 相册 · /web/drive 云盘 · /web/note 笔记。
- 构建产物缺失时返回 200 中文构建指引页而不是 404。
- SPA fallback；排除 /api/ 与 /admin/ 前缀（避免劫持 API/管理后台路由）。
"""
import os

from flask import Response, abort, g, request, send_from_directory

from config import MOBILE_UA_KEYWORDS, STATIC_DESKTOP, STATIC_MOBILE, STATIC_WEB


def detect_device():
    ua = request.user_agent.string.lower()
    g.is_mobile = any(kw in ua for kw in MOBILE_UA_KEYWORDS)


def _send_web(file_name):
    return send_from_directory(STATIC_WEB, file_name)


def guide_page(kind='web'):
    """前端构建产物缺失时的中文构建指引页（HTTP 200）。"""
    labels = {
        'web': '门户 / 相册 / 云盘前端',
        'note': '便签前端',
        'admin': '管理后台前端',
    }
    label = labels.get(kind, '前端')
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>前端尚未构建 - my-cloud-server</title>
<style>
  body {{ margin: 0; padding: 32px 16px; background: #f5f7fa; color: #303133;
         font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }}
  .card {{ max-width: 680px; margin: 0 auto; background: #fff; border-radius: 10px;
          padding: 28px 32px; box-shadow: 0 2px 12px rgba(0,0,0,.08); }}
  h1 {{ margin: 0 0 12px; font-size: 22px; }}
  h2 {{ margin: 22px 0 8px; font-size: 16px; }}
  p {{ line-height: 1.7; margin: 8px 0; }}
  code {{ background: #f0f2f5; padding: 1px 5px; border-radius: 3px; }}
  pre {{ background: #1f2329; color: #e6e6e6; padding: 12px 14px; border-radius: 6px;
        overflow-x: auto; font-size: 13px; line-height: 1.6; }}
</style>
</head>
<body>
<main class="card">
  <h1>前端尚未构建</h1>
  <p>未找到「{label}」的构建产物，当前无法显示该页面。请先在服务器上构建前端：</p>
  <h2>方式一：一键脚本（推荐）</h2>
  <p>在服务器项目根目录运行 <code>scripts/deploy.ps1</code>：</p>
  <pre>powershell -ExecutionPolicy Bypass -File scripts\\deploy.ps1</pre>
  <p>脚本会构建管理后台（static/admin）与门户/相册/云盘（static/web）；若同级目录存在
  <code>open-note-frontend</code> / <code>open-note-mobile</code>，会分别构建桌面/手机便签并复制到
  <code>static/desktop</code>、<code>static/mobile</code>，最后启动服务。</p>
  <h2>方式二：手动构建</h2>
  <pre>cd admin-frontend
npm install
npm run build
cd ../web
npm install
npm run build
cd ..
python app.py</pre>
  <p>注意：web 构建完成后需回到 server 目录再运行 <code>python app.py</code>；便签前端
  （static/desktop、static/mobile）源码不在本仓库，需由对应项目构建后复制。</p>
</main>
</body>
</html>"""
    return Response(html, status=200, mimetype='text/html')


def _web_page(file_name, kind='web'):
    """static/web 或具体页面缺失时回退构建指引页。"""
    if not os.path.isdir(STATIC_WEB) or not os.path.isfile(os.path.join(STATIC_WEB, file_name)):
        return guide_page(kind)
    return _send_web(file_name)


def _serve_note(subpath):
    """笔记前端：按 UA 分发 static/mobile 或 static/desktop，SPA fallback。"""
    base = STATIC_MOBILE if g.get('is_mobile') else STATIC_DESKTOP
    if not os.path.isdir(base) or not os.path.isfile(os.path.join(base, 'index.html')):
        return guide_page('note')
    subpath = (subpath or '').lstrip('/')
    if not subpath:
        return send_from_directory(base, 'index.html')
    full = os.path.join(base, subpath)
    if os.path.isfile(full):
        return send_from_directory(base, subpath)
    return send_from_directory(base, 'index.html')


def register_frontend(app):
    app.before_request(detect_device)

    # ---------- 聚合页：/ 与 /portal ----------
    @app.route('/', methods=['GET'])
    def index():
        return _web_page('portal.html')

    @app.route('/portal', defaults={'path': ''})
    @app.route('/portal/<path:path>')
    def serve_portal(path):
        if not os.path.isdir(STATIC_WEB):
            return guide_page('web')
        if not path:
            return _web_page('portal.html')
        if path == 'pair.html':
            return _web_page('pair.html')
        full = os.path.join(STATIC_WEB, path)
        if os.path.isfile(full):
            return send_from_directory(STATIC_WEB, path)
        return _web_page('portal.html')

    # ---------- 云服务子应用 ----------
    @app.route('/web/', defaults={'path': 'portal.html'})
    @app.route('/web/<path:path>')
    def serve_web(path):
        if not os.path.isdir(STATIC_WEB):
            return guide_page('web')
        full = os.path.join(STATIC_WEB, path)
        if os.path.isfile(full):
            return send_from_directory(STATIC_WEB, path)
        # SPA fallback：按子应用回对应页面
        if path.startswith('album'):
            return _web_page('album.html')
        if path.startswith('drive'):
            return _web_page('drive.html')
        if path.startswith('library'):
            return _web_page('library.html')
        return _web_page('portal.html')

    # ---------- 笔记前端（仅 /web/note 进入） ----------
    @app.route('/web/note', defaults={'path': ''})
    @app.route('/web/note/<path:path>')
    def serve_note(path):
        return _serve_note(path)

    # ---------- 笔记前端静态资源（/assets/* 等真实文件） ----------
    # 未知路径一律 404：笔记只能经 /web/note 进入，不提供任意路径的 SPA 兜底
    @app.route('/<path:path>')
    def catch_all(path):
        if path.startswith(('api/', 'admin/', 'web/', 'portal/')) or path in ('admin', 'portal', 'web'):
            return abort(404)
        base = STATIC_MOBILE if g.get('is_mobile') else STATIC_DESKTOP
        if not os.path.isdir(base):
            return abort(404)
        full = os.path.join(base, path)
        if os.path.isfile(full):
            return send_from_directory(base, path)
        return abort(404)
