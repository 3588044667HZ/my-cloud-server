"""canvas 插件清单（greenfield）。

独立 data/canvas.db + 独立 alembic 迁移 + /api/canvas/* 路由。
"""
import os

import config
from core.plugin_registry import Plugin
from plugins.canvas.api import canvas_bp


class CanvasPlugin(Plugin):
    name = 'canvas'
    version = '0.1.0'
    stage = 'greenfield'
    db_file = os.path.join(config.DATA_DIR, 'canvas.db')
    migrations = 'migrations'
    tables = (
        'canvases',
        'canvas_sections',
        'canvas_pages',
        'canvas_blocks',
        'canvas_assets',
        'canvas_ops',
        'canvas_snapshots',
        'device_cursors',
    )
    routes = canvas_bp

    def on_enable(self, core):
        pass

    def on_disable(self, core):
        pass

    def sweep_expired(self):
        """回收站超期自动清理（90 天保留，core/trash 分派）。"""
        from plugins.canvas.api import sweep_expired as _sweep
        return _sweep()


PLUGIN = CanvasPlugin()
