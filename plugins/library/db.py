"""library 插件共享：独立库连接（路径动态读取 config.DATA_DIR）。"""
import os

import config
from core.db import get_conn


def library_db_path():
    """当前数据目录下的 library.db 路径（测试可重定向 config.DATA_DIR）。"""
    return os.path.join(config.DATA_DIR, 'library.db')


# 兼容常量（导入时的路径；请求内请用 get_library_db()/library_db_path()）
LIBRARY_DB = library_db_path()


def get_library_db():
    return get_conn(library_db_path())
