import json, os, subprocess, sys, time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import offload


def test_rules():
    rules = [["blender", "-a"]]
    assert offload.stays_here(["/opt/blender", "-b", "x.blend", "-a"], rules)
    assert not offload.stays_here(["blender", "-b", "x.blend"], rules)
    assert not offload.stays_here(["ffmpeg", "-a"], rules)


def test_inside():
    assert offload.inside("/mnt/share/work", "/mnt/share")
    assert not offload.inside("/mnt/share2", "/mnt/share")


def test_progress():
    assert offload.progress(b"10/60 frames\r20/60 frames") == (20, 60)
    assert offload.progress(b"date 2026/12/22") is None
    assert offload.progress(b"70/60") is None
    assert offload.progress(b"nothing") is None


@pytest.fixture
def env(tmp_path):
    """A pretend ssh that runs the command on this computer."""
    b = tmp_path / "bin"
    b.mkdir()
    (b / "ssh").write_text('#!/bin/sh\nwhile [ "$1" = "-o" ]; do shift 2; done\n[ -e "$DOWN" ] && exit 255\nshift\nexec sh -c "$*"\n')
    (b / "ssh").chmod(0o755)
    share = tmp_path / "share"
    share.mkdir()
    conf = tmp_path / "c.json"
    conf.write_text(json.dumps({"helper": "me@test", "shared": str(share), "helper_script": f"{sys.executable} {ROOT}/offload.py"}))
    return {**os.environ, "PATH": f"{b}:{os.environ['PATH']}", "OFFLOAD_CONFIG": str(conf), "OFFLOAD_STATE": str(tmp_path / "state"),
            "DOWN": str(tmp_path / "down"), "SHARE": str(share)}


def run(env, *cmd, **k):
    return subprocess.run([sys.executable, str(ROOT / "offload.py"), *cmd], cwd=k.get("cwd", env["SHARE"]), env=env, capture_output=True, text=True, timeout=60)


def test_output_and_exit_code_come_back(env):
    r = run(env, "sh", "-c", "echo 'two words'; exit 3")
    assert (r.stdout, r.returncode) == ("two words\n", 3)
    assert "running on me@test" in r.stderr
    h = json.loads(Path(env["OFFLOAD_STATE"], "history.jsonl").read_text())
    assert (h["label"], h["rc"]) == ("sh", 3)
    assert not Path(env["OFFLOAD_STATE"], "current.json").exists()


def test_helper_down(env):
    Path(env["DOWN"]).touch()
    r = run(env, "echo", "hi")
    assert r.stdout == "hi\n" and "running here" in r.stderr


def test_other_folder_stays_here(env, tmp_path):
    assert "running here" in run(env, "echo", "hi", cwd=str(tmp_path)).stderr


def test_missing_program(env):
    assert run(env, "no-such-program").returncode == 127


def test_one_at_a_time(env):
    cmd = [sys.executable, str(ROOT / "offload.py"), "sh", "-c", "echo a >> log; sleep 1; echo b >> log"]
    ps = [subprocess.Popen(cmd, cwd=env["SHARE"], env=env, stderr=subprocess.DEVNULL) for _ in range(2)]
    assert [p.wait(30) for p in ps] == [0, 0]
    assert Path(env["SHARE"], "log").read_text().split() == ["a", "b", "a", "b"]


def test_job_stops_when_the_main_computer_goes_away(env):
    p = subprocess.Popen([sys.executable, str(ROOT / "offload.py"), "sh", "-c", "sleep 3; touch finished"], cwd=env["SHARE"], env=env, stderr=subprocess.DEVNULL)
    time.sleep(1)
    p.kill()
    time.sleep(4)
    assert not Path(env["SHARE"], "finished").exists()
