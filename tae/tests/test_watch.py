"""TAE 热更新（watch / serve --watch）测试。

覆盖：
1. 客户端 poll_once：首次应用、无新版本跳过、服务端热切换包后自动再更新；
2. 清单先验签再下载（错误 token 直接拒绝）；
3. 工作目录锁防并发；
4. serve --watch：源文件变更触发重新打包并热切换服务端包。
"""

from __future__ import annotations

import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tae.cli.main import _start_project_watch  # noqa: E402
from tae.cli.packager import create_package  # noqa: E402
from tae.client import watch as watch_mod  # noqa: E402
from tae.exceptions import AuthenticationError, TAEError  # noqa: E402
from tae.models import ActionList, ArchiveExtractAction  # noqa: E402
from tae.tests.test_deploy import _DeployServerTestBase  # noqa: E402


class WatchTest(_DeployServerTestBase):
    def _workspace(self, name: str = "watch-ws") -> str:
        return os.path.join(self.tmp, name)

    def test_applies_then_skips_unchanged(self) -> None:
        ws = self._workspace()
        self.assertEqual(
            watch_mod.poll_once(self.server.base_url, self.token, ws), "updated"
        )
        with open(os.path.join(self.target_dir, "src", "app.py")) as f:
            self.assertIn("v2", f.read())
        self.assertTrue(os.path.exists(os.path.join(ws, "applied_revision.json")))

        marker = os.path.join(self.tmp, "started.flag")
        mtime = os.stat(marker).st_mtime_ns
        # 无新版本：不应再下载/解压/重启服务
        self.assertEqual(
            watch_mod.poll_once(self.server.base_url, self.token, ws), "unchanged"
        )
        self.assertEqual(os.stat(marker).st_mtime_ns, mtime)

    def test_applies_new_package_after_swap(self) -> None:
        ws = self._workspace("watch-ws2")
        self.assertEqual(
            watch_mod.poll_once(self.server.base_url, self.token, ws), "updated"
        )

        with open(os.path.join(self.project, "src", "app.py"), "w") as f:
            f.write("# v3 - watch deploy\n")
        new_pkg, new_hash = create_package(self.project)
        self.addCleanup(
            lambda: os.remove(new_pkg) if os.path.exists(new_pkg) else None
        )
        self.server.swap_package(new_pkg, new_hash)

        self.assertEqual(
            watch_mod.poll_once(self.server.base_url, self.token, ws), "updated"
        )
        with open(os.path.join(self.target_dir, "src", "app.py")) as f:
            self.assertIn("v3", f.read())

    def test_wrong_token_raises_auth_error(self) -> None:
        with self.assertRaises(AuthenticationError):
            watch_mod.poll_once(
                self.server.base_url, "wrong-token", self._workspace("ws-bad")
            )

    def test_skip_revision_does_not_deploy(self) -> None:
        ws = self._workspace("ws-skip")
        revision = f"sha256:{self.package_hash}"
        self.assertEqual(
            watch_mod.poll_once(
                self.server.base_url, self.token, ws, skip_revision=revision
            ),
            "skipped",
        )
        # 目标文件保持部署前状态（未执行动作链）
        with open(os.path.join(self.target_dir, "app.py")) as f:
            self.assertIn("v1", f.read())

    def test_lock_prevents_concurrent_watch(self) -> None:
        ws = self._workspace("ws-lock")
        os.makedirs(ws, exist_ok=True)
        lock_path = watch_mod._acquire_lock(ws)
        try:
            with self.assertRaises(TAEError):
                watch_mod._acquire_lock(ws)
        finally:
            watch_mod._release_lock(lock_path)
        # 释放后可重新获取
        lock_path = watch_mod._acquire_lock(ws)
        watch_mod._release_lock(lock_path)


class ServeWatchTest(_DeployServerTestBase):
    def _current_package_hash(self) -> str:
        resp = self._get("/action_list", token=self.token)
        action_list = ActionList.from_json(resp.content)
        action = next(
            a for a in action_list.actions if isinstance(a, ArchiveExtractAction)
        )
        return action.download.primary_hash.value

    def test_source_change_triggers_rebuild(self) -> None:
        self.config.watch_interval = 1
        stop_event = threading.Event()
        old_hash = self._current_package_hash()
        watcher = _start_project_watch(self.config, self.server, stop_event)
        self.addCleanup(self.server.cleanup_packages)
        try:
            with open(os.path.join(self.project, "src", "app.py"), "w") as f:
                f.write("# v4 - serve watch\n")
            deadline = time.time() + 15
            new_hash = old_hash
            while time.time() < deadline:
                new_hash = self._current_package_hash()
                if new_hash != old_hash:
                    break
                time.sleep(0.3)
            self.assertNotEqual(new_hash, old_hash)
        finally:
            stop_event.set()
            watcher.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
