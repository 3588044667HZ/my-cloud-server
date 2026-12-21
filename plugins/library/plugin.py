"""library 插件清单（greenfield）。

独立 data/library.db + 独立 alembic 迁移 + /api/library/* 路由。
"""
import os
import logging

import config
from core.plugin_registry import Plugin
from plugins.library.annotations import annotations_bp
from plugins.library.api import library_bp
from plugins.library.indexer import index_task_handler

log = logging.getLogger('library.plugin')


class LibraryPlugin(Plugin):
    name = 'library'
    version = '0.1.0'
    stage = 'greenfield'
    db_file = os.path.join(config.DATA_DIR, 'library.db')
    migrations = 'migrations'
    tables = (
        'library_folders',
        'library_files',
        'library_uploads',
        'library_texts',
        'library_fts',
        'library_annotations',
    )
    routes = [library_bp, annotations_bp]
    task_handlers = {'library.index': index_task_handler}

    def on_enable(self, core):
        try:
            from plugins.library.indexer import schedule_reindex_pending
            count = schedule_reindex_pending()
            if count:
                log.info('library: scheduled %d pending/failed files for reindex', count)
        except Exception:  # noqa: BLE001 启动自愈失败不阻断插件加载
            log.exception('library: schedule_reindex_pending failed')

    def on_disable(self, core):
        pass

    def sweep_expired(self):
        """回收站超期自动清理（core/trash 分派）。"""
        from plugins.library.api import sweep_expired as _sweep
        return _sweep()

    def sweep_uploads(self):
        """孤儿上传会话 TTL 清理（core/trash 分派）。"""
        from plugins.library.api import sweep_uploads as _sweep
        return _sweep()


PLUGIN = LibraryPlugin()
