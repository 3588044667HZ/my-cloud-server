"""TAE CLI 入口：python -m tae.cli.main <子命令>。

子命令：
- serve   读取 tae-config.yaml → 打包 → 启动临时 HTTP 服务 → 打印客户端命令
          （--watch 时监听源文件变更并自动重新打包）
- package 仅打包项目并打印包路径与哈希（不启动服务）
- deploy  客户端部署：从服务端拉取清单与包并执行（委托 tae.client.deploy）
- watch   客户端热更新：常驻轮询服务端，发现新包哈希自动部署
          （委托 tae.client.watch）
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import time
from typing import Optional

from ..exceptions import TAEError

logger = logging.getLogger("tae.cli")


def _import_server_deps():
    """延迟导入开发机端依赖（PyYAML / Flask），保证客户端 deploy/watch 只需 requests+cryptography。"""
    try:
        from .config import DeployConfig
        from .packager import create_package, source_fingerprint
        from .server import DeployServer
    except ImportError as exc:
        raise TAEError(
            "serve/package 需要开发机端依赖（PyYAML、Flask 等）："
            "请先执行 pip install pyyaml flask"
        ) from exc
    return DeployConfig, create_package, source_fingerprint, DeployServer


def _local_ip() -> str:
    """尽力获取本机局域网 IP，失败时回退到 localhost。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))  # 仅触发路由，不真正发包
            return s.getsockname()[0]
    except OSError:
        return "localhost"


def cmd_serve(args: argparse.Namespace) -> int:
    DeployConfig, create_package, source_fingerprint, DeployServer = _import_server_deps()
    config = DeployConfig.from_file(args.config)
    watch_enabled = args.watch or config.watch_project
    # 先取指纹再打包：若打包期间文件又变化，下一轮指纹比对会触发重新打包
    initial_fingerprint = None
    if watch_enabled:
        try:
            initial_fingerprint = source_fingerprint(
                config.project_dir, config.ignore_file
            )
        except OSError as e:
            logger.warning("初始化源文件指纹失败: %s", e)

    package_path, package_hash = create_package(
        config.project_dir, config.ignore_file
    )
    server = DeployServer(config, package_path, package_hash, port=config.port)
    server.start()
    stop_event = threading.Event()
    watch_thread = None
    if watch_enabled:
        watch_thread = _start_project_watch(
            config, server, stop_event, args.watch_interval, initial_fingerprint
        )
    try:
        display_host = args.advertise or _local_ip()
        print("=" * 60)
        print("TAE 热部署服务已启动")
        print(f"  服务端: http://{display_host}:{server.port}")
        print(f"  公钥指纹: {server.public_key_fingerprint()}")
        print(f"  部署包: {os.path.basename(package_path)} (sha256={package_hash[:16]}…)")
        print(f"  目标目录: {config.target_dir}")
        if watch_enabled:
            interval = max(1, args.watch_interval or config.watch_interval)
            print(f"  源文件监听: 已开启（每 {interval}s 检查，变更后自动重新打包）")
        else:
            print("  源文件监听: 未开启（加 --watch 或配置 watch_project: true 启用热更新）")
        print()
        print("在目标服务器上运行客户端一次性部署命令：")
        if config.client_command:
            # 允许项目自定义命令模板（{url}/{token} 占位符），适配独立 venv 等环境
            cmd = (config.client_command
                   .replace("{url}", f"http://{display_host}:{server.port}")
                   .replace("{token}", config.token))
            print(f"  {cmd}")
        else:
            print(f"  python -m tae.client.deploy --server http://{display_host}:{server.port}"
                  f" --token {config.token}")
        print("或运行常驻热更新监听命令（自动应用后续新版本）：")
        print(f"  python -m tae watch --server http://{display_host}:{server.port}"
              f" --token {config.token} --workspace <持久工作目录>")
        print("=" * 60)
        # 阻塞等待 Ctrl+C（无需常驻系统服务）
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，正在停止部署服务…")
    finally:
        stop_event.set()
        if watch_thread is not None:
            watch_thread.join(timeout=10)
        server.stop()
        server.cleanup_packages()
    return 0


def _start_project_watch(
    config: DeployConfig,
    server: DeployServer,
    stop_event: threading.Event,
    interval_override: Optional[int] = None,
    initial_fingerprint: Optional[str] = None,
) -> threading.Thread:
    """后台监听源文件指纹：变化则重新打包并原子切换服务端当前包。

    指纹按路径 + 大小 + mtime 计算，避免每次轮询都完整打包；
    只有真正发生变更时才调用 create_package。
    """
    _, create_package, source_fingerprint, _ = _import_server_deps()
    interval = max(1, interval_override or config.watch_interval)
    last_fingerprint = initial_fingerprint
    if last_fingerprint is None:
        try:
            last_fingerprint = source_fingerprint(
                config.project_dir, config.ignore_file
            )
        except OSError as e:
            logger.warning("初始化源文件指纹失败（将在下一轮重试）: %s", e)

    def _loop() -> None:
        nonlocal last_fingerprint
        while not stop_event.wait(interval):
            try:
                current = source_fingerprint(config.project_dir, config.ignore_file)
            except OSError as e:
                logger.warning("计算源文件指纹失败: %s", e)
                continue
            if last_fingerprint == current:
                continue
            try:
                new_path, new_hash = create_package(
                    config.project_dir, config.ignore_file
                )
            except Exception as e:  # 打包失败不影响已发布版本，下一轮继续重试
                logger.error("源文件变更后重新打包失败: %s", e)
                continue
            server.swap_package(new_path, new_hash)
            last_fingerprint = current
            print(f"\n[TAE] 检测到源文件变更，已重新打包: sha256={new_hash[:16]}…")

    thread = threading.Thread(target=_loop, name="tae-project-watch", daemon=True)
    thread.start()
    return thread


def cmd_package(args: argparse.Namespace) -> int:
    DeployConfig, create_package, _, _ = _import_server_deps()
    config = DeployConfig.from_file(args.config)
    package_path, package_hash = create_package(
        config.project_dir, config.ignore_file
    )
    print(f"包路径: {package_path}")
    print(f"SHA256: {package_hash}")
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    from ..client.deploy import run

    return run(args.server, args.token, workspace=args.workspace)


def cmd_watch(args: argparse.Namespace) -> int:
    from ..client.watch import watch

    return watch(
        args.server,
        args.token,
        workspace=args.workspace,
        interval=args.interval,
        force=args.force,
    )


def cmd_check(_args: argparse.Namespace) -> int:
    """客户端自检：不依赖 PyYAML / Flask。"""
    try:
        import platform

        import cryptography
        import requests

        from .. import __version__
        from .. import executor as _executor  # noqa: F401
        from .. import security as _security  # noqa: F401
        from ..client import deploy as _deploy  # noqa: F401
        from ..client import watch as _watch  # noqa: F401
    except ImportError as exc:
        raise TAEError(
            f"客户端依赖不完整（{exc}）：请执行 pip install requests cryptography"
        ) from exc
    print(f"TAE client: {__version__}")
    print(f"Python: {sys.version.split()[0]} ({platform.platform()})")
    print(f"requests: {requests.__version__}")
    print(f"cryptography: {cryptography.__version__}")
    print("client self-check: OK")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tae", description="TAE 热更新工具")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="打包并启动临时部署服务")
    serve.add_argument("--config", default="tae-config.yaml", help="配置文件路径")
    serve.add_argument("--advertise", default=None, help="对外公布的 IP（默认自动探测）")
    serve.add_argument(
        "--watch", action="store_true",
        help="监听源文件变更并自动重新打包（配合客户端 watch 实现热更新）",
    )
    serve.add_argument(
        "--watch-interval", type=int, default=None,
        help="源文件检查间隔秒（默认取配置 watch_interval）",
    )
    serve.set_defaults(func=cmd_serve)

    pkg = sub.add_parser("package", help="仅打包项目")
    pkg.add_argument("--config", default="tae-config.yaml", help="配置文件路径")
    pkg.set_defaults(func=cmd_package)

    deploy = sub.add_parser("deploy", help="客户端：执行一次部署")
    deploy.add_argument("--server", required=True, help="服务端地址，如 http://192.168.1.10:8000")
    deploy.add_argument("--token", required=True, help="部署凭证 token")
    deploy.add_argument("--workspace", default=None, help="工作目录（默认系统临时目录）")
    deploy.set_defaults(func=cmd_deploy)

    watch = sub.add_parser("watch", help="客户端：常驻监听并自动热更新")
    watch.add_argument("--server", required=True, help="服务端地址，如 http://192.168.1.10:8000")
    watch.add_argument("--token", required=True, help="部署凭证 token")
    watch.add_argument(
        "--workspace", default=None,
        help="持久工作目录（默认 ~/.tae/watch，用于版本比对与崩溃恢复）",
    )
    watch.add_argument("--interval", type=float, default=10.0, help="轮询间隔秒（默认 10）")
    watch.add_argument("--force", action="store_true", help="强制忽略遗留的锁文件")
    watch.set_defaults(func=cmd_watch)

    check = sub.add_parser("check", help="客户端自检依赖与模块是否可用")
    check.set_defaults(func=cmd_check)

    return parser


def main(argv: Optional[list] = None) -> int:
    # CLI 必须有可见日志（serve 启动信息、公钥指纹等）
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except TAEError as e:
        logger.error("%s", e)
        print(f"错误: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
