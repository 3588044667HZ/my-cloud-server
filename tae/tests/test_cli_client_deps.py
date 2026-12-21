"""客户端命令不依赖开发机端依赖（PyYAML / Flask）的回归测试。"""
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_client_commands_importable_without_server_deps():
    code = r"""
import builtins
real_import = builtins.__import__
BLOCKED = {"yaml", "flask", "werkzeug", "jinja2"}
def guard(name, *args, **kwargs):
    if name.split(".")[0] in BLOCKED:
        raise ModuleNotFoundError("blocked server dependency: " + name)
    return real_import(name, *args, **kwargs)
builtins.__import__ = guard

import tae.cli.main as cli
parser = cli.build_parser()
a = parser.parse_args(["watch", "--server", "http://127.0.0.1:8000", "--token", "t", "--interval", "3"])
assert a.command == "watch" and a.interval == 3.0
b = parser.parse_args(["deploy", "--server", "http://127.0.0.1:8000", "--token", "t"])
assert b.command == "deploy"
c = parser.parse_args(["check"])
assert c.command == "check"
assert cli.main(["check"]) == 0
rc = cli.main(["serve", "--config", "nonexistent.yaml"])
assert rc == 2, rc
print("OK")
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(PROJECT_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout
    assert "pip install pyyaml flask" in (proc.stdout + proc.stderr)
