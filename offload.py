#!/usr/bin/env python3
"""Put this in front of a slow command and it runs on your other computer.

  offload.py ffmpeg -i in.mov out.mp4      run it on the helper, output and exit code come back here
  offload.py --here CMD...                 run it on this computer
  offload.py --check                       test the connection and the shared folder

Settings: ~/.config/offload.json (see README). The same file works on both computers.
"""
import fcntl, json, os, re, select, shlex, shutil, signal, subprocess, sys, threading, time
from pathlib import Path

CONFIG = Path(os.environ.get("OFFLOAD_CONFIG") or Path.home() / ".config/offload.json")
STATE = Path(os.environ.get("OFFLOAD_STATE") or Path.home() / ".local/state/offload")
BEAT, SILENCE = 5, 30  # a sign of life every 5 s; after 30 s of silence the helper stops the job


def say(text):
    print(f"[offload] {text}", file=sys.stderr, flush=True)


def capped(cmd, memory):
    """Memory limit through systemd, so a hungry job is stopped before the whole computer hangs."""
    if not memory:
        return cmd
    if not shutil.which("systemd-run"):
        say("no systemd here, running without the memory limit")
        return cmd
    return ["systemd-run", "--user", "--scope", "-q", "-p", f"MemoryMax={memory}", "-p", "MemorySwapMax=0", "--", *cmd]


def stays_here(cmd, rules):
    """A rule is a list of words: the program name, then words that must all be in the command."""
    name = os.path.basename(cmd[0])
    return any(name == r[0] and all(w in cmd[1:] for w in r[1:]) for r in rules if r)


def inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def exit_code(rc):
    return 128 - rc if rc < 0 else rc


# ---------- this computer

def ssh(conf, *extra):
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=5",
            "-o", "ServerAliveCountMax=4", conf["helper"], *extra]


def reachable(conf):
    try:
        return subprocess.run(ssh(conf, shlex.join(["test", "-d", conf["shared"]])), stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=20).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def run_here(cmd, conf):
    try:
        return exit_code(subprocess.run(capped(cmd, conf.get("memory_here"))).returncode)
    except FileNotFoundError:
        say(f"{cmd[0]}: not found")
        return 127


def run_there(cmd, conf):
    # not quoted, so that ~ works in it
    remote = conf.get("helper_script", "python3 ~/offload.py") + " " + shlex.join(
        ["--worker", conf.get("memory_helper") or "-", os.environ.get("OFFLOAD_LABEL") or os.path.basename(cmd[0]), os.getcwd(), *cmd])
    p = subprocess.Popen(ssh(conf, remote), stdin=subprocess.PIPE)

    def beat():
        while p.poll() is None:
            try:
                p.stdin.write(b".")
                p.stdin.flush()
            except OSError:
                return
            time.sleep(BEAT)
    threading.Thread(target=beat, daemon=True).start()
    try:
        return exit_code(p.wait())
    except KeyboardInterrupt:
        p.terminate()  # the helper notices and stops the job
        p.wait()
        return 130


def offload(cmd, conf):
    if stays_here(cmd, conf.get("keep_here", [])):
        say("a rule keeps this one here")
    elif not inside(os.getcwd(), conf["shared"]):
        say(f"this folder is not in {conf['shared']}, running here")
    elif not reachable(conf):
        say("the helper does not answer, running here")
    else:
        say(f"running on {conf['helper']}")
        rc = run_there(cmd, conf)
        if rc != 255:  # 255 = ssh itself failed
            return rc
        say("lost the helper, checking")
        time.sleep(SILENCE + 5)  # by then it has stopped the job, so two computers never write the same file
        if reachable(conf):
            say("the helper is back, but the job was cut off. Run it again.")
            return 255
        say("starting again on this computer")
    return run_here(cmd, conf)


# ---------- the helper

def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def progress(tail):
    """The last "120/600" in the output, if it makes sense as progress."""
    found = re.findall(rb"(?<![\d/])(\d+)/(\d+)(?![\d/])", tail)
    n, total = map(int, found[-1]) if found else (0, 0)
    return (n, total) if 0 < total and n <= total else None


def worker(memory, label, cwd, cmd):
    STATE.mkdir(parents=True, exist_ok=True)
    gone = threading.Event()

    def listen():
        while select.select([0], [], [], SILENCE)[0]:
            if not os.read(0, 4096):
                break
        gone.set()
    threading.Thread(target=listen, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: gone.set())
    signal.signal(signal.SIGHUP, lambda *_: gone.set())

    lock = open(STATE / "run.lock", "w")
    told = False
    while True:  # one job at a time
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if not told:
                say("the helper is busy, waiting for its turn")
                told = True
            if gone.wait(1):
                return 143

    job = {"label": label, "start": time.time()}
    current = STATE / "current.json"
    save(current, job)
    try:
        p = subprocess.Popen(capped(cmd, None if memory == "-" else memory), cwd=cwd, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        say(str(e))
        current.unlink(missing_ok=True)
        return 127

    def stop():
        gone.wait()
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, sig)
            except ProcessLookupError:
                return
            time.sleep(5)
    threading.Thread(target=stop, daemon=True).start()

    tail, wrote = b"", 0.0
    while chunk := p.stdout.read1(65536):
        try:
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
        except OSError:
            gone.set()
        tail = (tail + chunk)[-300:]
        if time.time() - wrote > 1 and (done := progress(tail)):
            save(current, {**job, "n": done[0], "total": done[1]})
            wrote = time.time()
    rc = exit_code(p.wait())
    current.unlink(missing_ok=True)
    with open(STATE / "history.jsonl", "a") as f:
        f.write(json.dumps({**job, "end": time.time(), "rc": rc}) + "\n")
    return rc


def main():
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help"):
        sys.exit(__doc__)
    if a[0] == "--worker":
        rc = worker(a[1], a[2], a[3], a[4:])
        sys.stdout.flush()
        os._exit(rc)  # the listening thread may still wait for input
    try:
        conf = json.loads(CONFIG.read_text())
        conf["helper"], conf["shared"]
    except (OSError, ValueError, KeyError) as e:
        sys.exit(f"[offload] {CONFIG} is missing or wrong: {e!r}. The README has an example.")
    if a[0] == "--check":
        ok = reachable(conf)
        say("ready" if ok else f"no answer from {conf['helper']}, or it cannot see {conf['shared']}")
        sys.exit(not ok)
    if a[0] == "--here":
        sys.exit(run_here(a[1:], conf))
    sys.exit(offload(a, conf))


if __name__ == "__main__":
    main()
