"""客户端常驻热更新（目标服务器端）。

与一次性部署（tae.client.deploy）的区别：
- 常驻轮询：默认每 10s 拉取一次签名动作清单；
- 版本比对：用部署包哈希（revision）与本地已应用版本比较，没有新版本时
  不做任何下载、解压或服务重启；
- 先验签后下载：清单验签与时效检查通过后才下载部署包；
- 失败重试：更新失败不推进 revision，下一轮自动重试；
- 持久状态：默认工作目录 ~/.tae/watch，复用下载缓存与 SQLite 状态库；
- 互斥：同一工作目录用锁文件防止并发部署。

典型用法（目标服务器）：
    python -m tae watch --server http://192.168.1.10:8000 --token TOKEN
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from typing import Optional, Tuple

import requests

from ..downloader import DownloadManager
from ..exceptions import AuthenticationError, TAEError
from ..executor import Executor
from ..hooks import MockHooks
from ..models import ActionList, ArchiveExtractAction
from ..reporter import Reporter
from ..security import load_public_key
from ..state import StateStore
from .deploy import _CLIENT_VERSION, _predownload_package

logger = logging.getLogger("tae.watch")

_REVISION_FILE = "applied_revision.json"
_LOCK_FILE = ".tae-watch.lock"
_DEFAULT_INTERVAL = 10.0


class UpdateApplyError(TAEError):
    """部署包已下载并执行但应用失败（已按策略回滚）。

    携带失败版本号，供监听循环暂停重试该版本，避免坏包反复重启服务。
    """

    def __init__(self, message: str, revision: str, update_id: str):
        self.revision = revision
        self.update_id = update_id
        super().__init__(message)


def watch(
    server_url: str,
    token: str,
    workspace: Optional[str] = None,
    interval: float = _DEFAULT_INTERVAL,
    timeout: int = 60,
    force: bool = False,
) -> int:
    """常驻轮询并自动应用新版本；Ctrl+C 退出。返回进程退出码。"""
    workspace = os.path.abspath(workspace or default_workspace())
    os.makedirs(workspace, exist_ok=True)
    base = server_url.rstrip("/")
    interval = max(1.0, float(interval))

    try:
        lock_path = _acquire_lock(workspace, force=force)
    except TAEError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 2

    print(f"TAE 热更新监听已启动: server={base} interval={interval:g}s")
    print(f"工作目录: {workspace}")
    applied = _read_applied_revision(workspace)
    if applied:
        print(f"当前已应用版本: {applied.get('revision', '-')[:24]}")
    print("按 Ctrl+C 退出")
    failures = 0
    failed_revision: Optional[str] = None
    try:
        while True:
            delay = interval
            try:
                result = poll_once(
                    base, token, workspace, timeout, skip_revision=failed_revision
                )
                failures = 0
                if result == "updated":
                    failed_revision = None
            except AuthenticationError as e:
                print(f"错误: {e}", file=sys.stderr)
                return 2
            except UpdateApplyError as e:
                # 坏版本已回滚：暂停自动重试，直至开发机发布新的包
                failed_revision = e.revision
                logger.error(
                    "版本 %s 应用失败，已回滚；暂停重试该版本，等待新版本发布",
                    e.revision[:24],
                )
            except requests.RequestException as e:
                failures += 1
                delay = _backoff_delay(interval, failures)
                logger.warning("轮询失败（连续 %d 次）: %s", failures, e)
            except TAEError as e:
                failures += 1
                delay = _backoff_delay(interval, failures)
                logger.error("热更新失败（连续 %d 次）: %s", failures, e)
            except Exception:
                failures += 1
                delay = _backoff_delay(interval, failures)
                logger.exception("热更新异常（连续 %d 次）", failures)
            time.sleep(delay)
    except KeyboardInterrupt:
        print("\n已停止 TAE 热更新监听")
        return 0
    finally:
        _release_lock(lock_path)


def _backoff_delay(interval: float, failures: int) -> float:
    """连续失败时指数退避（封顶 300s；间隔本身更大时保持原间隔）。"""
    return min(interval * (2 ** min(failures, 4)), max(interval, 300.0))


def poll_once(
    server_url: str,
    token: str,
    workspace: str,
    timeout: int = 60,
    skip_revision: Optional[str] = None,
) -> str:
    """检查并应用一次更新。

    返回 ``"updated"``（已部署新版本）、``"unchanged"``（已是最新）或
    ``"skipped"``（该版本此前应用失败，等待新版本）。
    网络/部署失败抛异常，由 :func:`watch` 记录并在下一轮重试。
    """
    base = server_url.rstrip("/")
    public_key = _fetch_public_key(base, token, timeout)
    action_list = _fetch_action_list(base, token, timeout)

    # 先验签 + 时效检查，再决定是否下载（避免执行未经认证的包）
    action_list.validate_signature(public_key)
    if action_list.is_expired():
        raise TAEError(f"动作清单已过期: {action_list.expires_at}")

    target, revision = _deploy_revision(action_list)
    applied = _read_applied_revision(workspace)
    if (
        applied
        and applied.get("target") == target
        and applied.get("revision") == revision
    ):
        logger.debug("已是最新版本: %s（target=%s）", revision[:24], target)
        return "unchanged"

    if skip_revision and revision == skip_revision:
        logger.debug("跳过此前应用失败的版本: %s", revision[:24])
        return "skipped"

    logger.info(
        "发现新版本: %s -> %s (update=%s)",
        (applied or {}).get("revision", "-")[:24],
        revision[:24],
        action_list.update_id,
    )
    _predownload_package(action_list, workspace, timeout, token)
    if not _execute(action_list, public_key, workspace):
        raise UpdateApplyError(
            f"部署失败 (update={action_list.update_id})，已按策略回滚/中止",
            revision=revision,
            update_id=action_list.update_id,
        )
    _write_applied_revision(workspace, target, revision, action_list.update_id)
    return "updated"


def default_workspace() -> str:
    """默认持久工作目录：~/.tae/watch。"""
    return os.path.join(os.path.expanduser("~"), ".tae", "watch")


def _execute(action_list: ActionList, public_key: bytes, workspace: str) -> bool:
    hooks = MockHooks(
        device_uuid="tae-watch-client",
        current_version=_CLIENT_VERSION,
        public_key=public_key,
    )
    state = StateStore(os.path.join(workspace, "state.db"))
    downloader = DownloadManager(os.path.join(workspace, "cache"))
    reporter = Reporter(async_enabled=False)
    executor = Executor(hooks, state, downloader, reporter, public_key)
    try:
        ok = executor.run_action_list(action_list)
    finally:
        reporter.close()
        state.close()
    if ok:
        print(f"[TAE] 热更新成功: update={action_list.update_id}")
    else:
        print(f"[TAE] 热更新失败: update={action_list.update_id}", file=sys.stderr)
    return ok


def _deploy_revision(action_list: ActionList) -> Tuple[str, str]:
    """从动作清单提取部署目标与包版本（algo:hash）。"""
    for action in action_list.actions:
        if not isinstance(action, ArchiveExtractAction):
            continue
        if not action.download:
            raise TAEError(f"部署动作 {action.id} 缺少下载信息")
        info = action.download.primary_hash
        if not info or not info.value:
            raise TAEError(f"部署动作 {action.id} 缺少包哈希，无法判断版本")
        return action.target.path, f"{info.algo}:{info.value}"
    raise TAEError("动作清单中没有 archive.extract 部署动作，无法热更新")


# ---------- HTTP ----------

def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _fetch_public_key(base: str, token: str, timeout: int) -> bytes:
    try:
        resp = requests.get(
            f"{base}/public_key", headers=_auth_headers(token), timeout=timeout
        )
    except requests.RequestException as e:
        raise TAEError(f"无法连接服务端 {base}: {e}") from e
    if resp.status_code == 403:
        raise AuthenticationError("token 无效（服务端拒绝）")
    resp.raise_for_status()
    if not resp.content:
        raise TAEError("服务端返回空公钥")
    return resp.content


def _fetch_action_list(base: str, token: str, timeout: int) -> ActionList:
    try:
        resp = requests.get(
            f"{base}/action_list", headers=_auth_headers(token), timeout=timeout
        )
    except requests.RequestException as e:
        raise TAEError(f"无法获取动作清单: {e}") from e
    if resp.status_code == 403:
        raise AuthenticationError("token 无效（服务端拒绝）")
    resp.raise_for_status()
    action_list = ActionList.from_json(resp.content.decode("utf-8"))
    logger.debug(
        "已获取动作清单 update=%s target=%s actions=%d",
        action_list.update_id, action_list.target_version, len(action_list.actions),
    )
    return action_list


# ---------- 已应用版本持久化 ----------

def _read_applied_revision(workspace: str) -> Optional[dict]:
    path = os.path.join(workspace, _REVISION_FILE)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_applied_revision(
    workspace: str, target: str, revision: str, update_id: str
) -> None:
    path = os.path.join(workspace, _REVISION_FILE)
    tmp = f"{path}.tmp"
    payload = {
        "target": target,
        "revision": revision,
        "updateId": update_id,
        "appliedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------- 进程互斥 ----------

def _acquire_lock(workspace: str, force: bool = False) -> str:
    path = os.path.join(workspace, _LOCK_FILE)
    if os.path.exists(path):
        pid = _read_lock_pid(path)
        if pid and _pid_alive(pid) and not force:
            raise TAEError(
                f"工作目录已被另一个 watch 进程使用 (pid={pid})；"
                f"确认其已退出后可加 --force 清理锁文件"
            )
        _remove_path(path)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as e:
        raise TAEError(f"无法获取锁文件（可能刚被其他进程创建）: {path}") from e
    try:
        os.write(fd, str(os.getpid()).encode("ascii"))
    finally:
        os.close(fd)
    return path


def _release_lock(path: str) -> None:
    _remove_path(path)


def _read_lock_pid(path: str) -> int:
    try:
        with open(path, "r", encoding="ascii") as f:
            return int(f.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        process_query_limited_information = 0x1000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(
            process_query_limited_information, False, pid
        )
        if not handle:
            # 拒绝访问（5）说明进程存在但无权查询；其余错误视为不存在
            return kernel32.GetLastError() == 5
        kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _remove_path(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def main(argv: Optional[list] = None) -> int:
    """独立入口：python -m tae.client.watch --server URL --token TOKEN。"""
    import argparse

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(prog="tae watch", description="TAE 客户端热更新监听")
    parser.add_argument("--server", required=True, help="服务端地址，如 http://192.168.1.10:8000")
    parser.add_argument("--token", required=True, help="部署凭证 token")
    parser.add_argument(
        "--workspace", default=None,
        help="持久工作目录（默认 ~/.tae/watch，用于版本比对与崩溃恢复）",
    )
    parser.add_argument("--interval", type=float, default=_DEFAULT_INTERVAL, help="轮询间隔秒")
    parser.add_argument("--force", action="store_true", help="强制忽略遗留的锁文件")
    args = parser.parse_args(argv)
    return watch(
        args.server,
        args.token,
        workspace=args.workspace,
        interval=args.interval,
        force=args.force,
    )


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["watch", "poll_once", "default_workspace", "main", "UpdateApplyError"]
