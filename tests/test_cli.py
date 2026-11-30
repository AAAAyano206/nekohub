import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_cli(args, home, timeout=90):
    env = dict(os.environ)
    env["NEKOHUB_HOME"] = str(home)
    return subprocess.run(
        [sys.executable, "-m", "nekohub", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def test_init_and_status(data_dir):
    res = run_cli(["init", "--port", "8899"], data_dir)
    assert res.returncode == 0, res.stderr
    assert "nekohub.db" in res.stdout or "监听" in res.stdout
    assert (data_dir / "config.json").exists()


def test_rules_and_alerts(data_dir):
    assert run_cli(["init"], data_dir).returncode == 0
    res = run_cli(
        ["rules", "add", "--name", "磁盘快满", "--metric", "disk_used_percent",
         "--op", ">", "--threshold", "90", "--window", "30"],
        data_dir,
    )
    assert res.returncode == 0, res.stderr
    res = run_cli(["rules", "ls"], data_dir)
    assert "磁盘快满" in res.stdout


def test_snap_and_snapshots(data_dir):
    assert run_cli(["init"], data_dir).returncode == 0
    res = run_cli(["snap"], data_dir)
    assert res.returncode == 0, res.stderr
    res = run_cli(["snapshots"], data_dir)
    assert "#1" in res.stdout


def test_status(data_dir):
    assert run_cli(["init"], data_dir).returncode == 0
    res = run_cli(["status"], data_dir)
    assert res.returncode == 0, res.stderr
    assert "CPU" in res.stdout and "磁盘" in res.stdout


def test_probe_add_and_list(data_dir):
    assert run_cli(["init"], data_dir).returncode == 0
    res = run_cli(
        ["probe", "add", "--name", "坏服务", "--url", "http://127.0.0.1:1/", "--timeout", "1"],
        data_dir,
    )
    assert res.returncode == 0, res.stderr
    res = run_cli(["probe", "ls"], data_dir)
    assert "坏服务" in res.stdout


def test_notify_config(data_dir):
    assert run_cli(["init"], data_dir).returncode == 0
    res = run_cli(["notify", "desktop", "off"], data_dir)
    assert res.returncode == 0, res.stderr
    res = run_cli(["notify", "status"], data_dir)
    assert "关" in res.stdout
