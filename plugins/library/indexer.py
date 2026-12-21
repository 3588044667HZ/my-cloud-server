"""library 文本抽取与索引任务：library.index。"""
import logging
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

from core import file_store
from core.auth import now_iso
from plugins.library.db import get_library_db

log = logging.getLogger('library.indexer')

MAX_TEXT_CHARS = 300000
SUPPORTED_INDEX_EXTS = ('.txt', '.md', '.markdown', '.docx', '.pptx', '.pdf')

_SLIDE_RE = re.compile(r'^ppt/slides/slide(\d+)\.xml$')
_VENDOR_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_vendor')


def _decode_text(raw):
    for enc in ('utf-8-sig', 'gb18030'):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            pass
    return raw.decode('latin-1', errors='replace')


def _xml_text(xml_bytes):
    root = ET.fromstring(xml_bytes)

    def walk(elem):
        tag = elem.tag.split('}')[-1] if isinstance(elem.tag, str) else ''
        if tag == 't':
            return elem.text or ''
        if tag == 'tab':
            return '\t'
        if tag in ('br', 'cr'):
            return '\n'
        inner = ''.join(walk(child) for child in elem)
        if tag == 'p':
            return inner + '\n'
        return inner

    return walk(root)


def _extract_txt(path):
    with open(path, 'rb') as f:
        return _decode_text(f.read())


def _extract_docx(path):
    parts = []
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        if 'word/document.xml' in names:
            parts.append(_xml_text(zf.read('word/document.xml')))
        for name in sorted(names):
            if re.match(r'^word/(header|footer)\d*\.xml$', name):
                parts.append(_xml_text(zf.read(name)))
    return '\n'.join(parts)


def _extract_pptx(path):
    slides = []
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            m = _SLIDE_RE.match(name)
            if m:
                slides.append((int(m.group(1)), name))
        slides.sort(key=lambda item: item[0])
        texts = [_xml_text(zf.read(name)) for _, name in slides]
    return '\n'.join(texts), len(slides)


def _load_pdf_reader():
    """优先加载随仓库 vendored 的纯 Python pypdf（无需远端 pip 安装）。"""
    vendor_pkg = os.path.join(_VENDOR_DIR, 'pypdf')
    if os.path.isdir(vendor_pkg):
        if _VENDOR_DIR not in sys.path:
            sys.path.insert(0, _VENDOR_DIR)
        existing = sys.modules.get('pypdf')
        if existing is not None:
            existing_file = os.path.abspath(getattr(existing, '__file__', '') or '')
            if not existing_file.startswith(os.path.abspath(vendor_pkg)):
                for name in [n for n in sys.modules if n == 'pypdf' or n.startswith('pypdf.')]:
                    del sys.modules[name]
        from pypdf import PdfReader
        return PdfReader
    from pypdf import PdfReader
    return PdfReader


def _extract_pdf(path):
    PdfReader = _load_pdf_reader()
    reader = PdfReader(path)
    pages = list(reader.pages)
    texts = []
    for page in pages:
        try:
            texts.append(page.extract_text() or '')
        except Exception:  # noqa: BLE001 单页失败不阻断整体
            texts.append('')
    return '\n'.join(texts), len(pages)


def _extract(path, ext):
    """返回 (body, page_count)。"""
    if ext in ('.txt', '.md', '.markdown'):
        return _extract_txt(path), 0
    if ext == '.docx':
        return _extract_docx(path), 0
    if ext == '.pptx':
        return _extract_pptx(path)
    if ext == '.pdf':
        return _extract_pdf(path)
    if ext in ('.doc', '.ppt'):
        return '', 0
    raise ValueError(f'unsupported extension: {ext}')


def _write_index(db, file_id, name, body, status, page_count):
    db.execute(
        'INSERT OR REPLACE INTO library_texts (file_id, body) VALUES (?, ?)',
        (file_id, body)
    )
    db.execute('DELETE FROM library_fts WHERE file_id = ?', (file_id,))
    db.execute(
        'INSERT INTO library_fts (file_id, name, body) VALUES (?, ?, ?)',
        (file_id, name, body)
    )
    db.execute(
        'UPDATE library_files SET text_status = ?, page_count = ? WHERE id = ?',
        (status, page_count, file_id)
    )


def index_file(file_id, expected_sha256=None):
    """抽取指定文件文本并写入 library_texts / library_fts，更新 text_status。"""
    db = get_library_db()
    row = db.execute('SELECT * FROM library_files WHERE id = ?', (file_id,)).fetchone()
    if not row:
        db.execute('DELETE FROM library_texts WHERE file_id = ?', (file_id,))
        db.execute('DELETE FROM library_fts WHERE file_id = ?', (file_id,))
        db.commit()
        return {'fileId': file_id, 'textStatus': None, 'skipped': True}
    if row['deleted_at'] is not None:
        return {'fileId': file_id, 'textStatus': row['text_status'], 'skipped': True}
    if expected_sha256 and expected_sha256 != row['sha256']:
        return {'fileId': file_id, 'textStatus': row['text_status'], 'skipped': True}

    ext = (row['ext'] or '').lower()
    page_count = int(row['page_count'] or 0)
    try:
        path = file_store.find_path(row['file_ref'], 'library')
        if not path:
            raise FileNotFoundError(f'blob not found: {row["file_ref"]}')
        body, pdf_pages = _extract(path, ext)
        if ext == '.pdf':
            page_count = pdf_pages
        elif ext == '.pptx':
            page_count = pdf_pages
        body = (body or '')[:MAX_TEXT_CHARS]
        status = 'ready' if body.strip() else 'empty'
        _write_index(db, file_id, row['name'], body, status, page_count)
        db.commit()
        return {'fileId': file_id, 'textStatus': status}
    except Exception as e:  # noqa: BLE001 索引失败不抛出，置 failed
        log.exception('index failed for %s: %s', file_id, e)
        try:
            db.execute(
                'UPDATE library_files SET text_status = ? WHERE id = ?',
                ('failed', file_id)
            )
            db.commit()
        except Exception:  # noqa: BLE001
            log.exception('failed to mark text_status=failed for %s', file_id)
        return {'fileId': file_id, 'textStatus': 'failed', 'error': str(e)}


def index_task_handler(payload):
    '''task_queue 处理器：library.index。'''
    if not isinstance(payload, dict):
        return None
    file_id = payload.get('fileId') or payload.get('file_id')
    if not file_id:
        return None
    return index_file(file_id, payload.get('sha256') or payload.get('expectedSha256'))


def schedule_reindex_pending():
    """将 active 且 text_status 为 failed/pending 的可抽取文件重新入队（服务启动/升级后自愈）。"""
    from core.task_queue import enqueue
    db = get_library_db()
    placeholders = ','.join('?' for _ in SUPPORTED_INDEX_EXTS)
    rows = db.execute(
        "SELECT id, sha256 FROM library_files WHERE deleted_at IS NULL "
        "AND text_status IN ('failed', 'pending') "
        f'AND ext IN ({placeholders})',
        SUPPORTED_INDEX_EXTS
    ).fetchall()
    count = 0
    for row in rows:
        enqueue('library.index', {'fileId': row['id'], 'sha256': row['sha256']})
        count += 1
    return count


def sync_fts_name(db, file_id, name):
    """重命名后同步 FTS 的 name（按 library_texts 重建，无文本则空 body）。"""
    db.execute('DELETE FROM library_fts WHERE file_id = ?', (file_id,))
    row = db.execute('SELECT body FROM library_texts WHERE file_id = ?', (file_id,)).fetchone()
    body = row['body'] if row else ''
    db.execute(
        'INSERT INTO library_fts (file_id, name, body) VALUES (?, ?, ?)',
        (file_id, name, body)
    )
