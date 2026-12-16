"""管理后台前端托管：/admin 及子路径 → static/admin（Vue3 SPA，hash 路由）。

前端构建输出：npm run build（admin-frontend/）→ ../static/admin
产物缺失时 /admin 返回 200 中文构建指引页（不影响 /api/admin/*）。
"""
import os
from flask import Response, send_from_directory

STATIC_ADMIN = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'static', 'admin')

_GUIDE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>管理后台前端尚未构建 - my-cloud-server</title>
<style>
  body { margin: 0; padding: 32px 16px; background: #f5f7fa; color: #303133;
         font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; }
  .card { max-width: 640px; margin: 0 auto; background: #fff; border-radius: 10px;
          padding: 28px 32px; box-shadow: 0 2px 12px rgba(0,0,0,.08); }
  h1 { margin: 0 0 12px; font-size: 22px; }
  p { line-height: 1.7; margin: 8px 0; }
  code { background: #f0f2f5; padding: 1px 5px; border-radius: 3px; }
  pre { background: #1f2329; color: #e6e6e6; padding: 12px 14px; border-radius: 6px;
        overflow-x: auto; font-size: 13px; line-height: 1.6; }
</style>
</head>
<body>
<main class="card">
  <h1>管理后台前端尚未构建</h1>
  <p>未找到 <code>static/admin</code> 构建产物。请在服务器项目根目录执行一键脚本
  <code>scripts/deploy.ps1</code>：</p>
  <pre>powershell -ExecutionPolicy Bypass -File scripts\\deploy.ps1</pre>
  <p>或手动构建：</p>
  <pre>cd admin-frontend
npm install
npm run build
cd ..
python app.py</pre>
  <p>构建产物会输出到 <code>static/admin</code>，完成后刷新本页即可。管理后台 API（/api/admin/*）不受影响。</p>
</main>
</body>
</html>"""


def _guide_response():
    return Response(_GUIDE_HTML, status=200, mimetype='text/html')


def register_admin_frontend(app):
    """注册 /admin SPA 路由；前端未构建时返回 200 构建指引页（不影响 API）。"""
    @app.route('/admin', defaults={'path': ''}, strict_slashes=False)
    @app.route('/admin/<path:path>')
    def serve_admin(path):
        if not os.path.isdir(STATIC_ADMIN) or not os.path.isfile(
                os.path.join(STATIC_ADMIN, 'index.html')):
            return _guide_response()
        if not path:
            return send_from_directory(STATIC_ADMIN, 'index.html')
        full = os.path.join(STATIC_ADMIN, path)
        if os.path.isfile(full):
            return send_from_directory(STATIC_ADMIN, path)
        # SPA fallback：非静态资源请求一律回 index.html
        return send_from_directory(STATIC_ADMIN, 'index.html')
