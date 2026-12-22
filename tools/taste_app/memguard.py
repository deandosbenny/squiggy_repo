#!/usr/bin/env python3
"""Memory safeguard for local image generation (built 2026-12-21 after a
memory-overload crash).

Why: this machine has ~16 GB RAM. One sd-cli (Z-Image CPU) run peaks around
4.4 GB RSS; two concurrent runs plus a resident LLM server exhaust RAM and
have repeatedly frozen the device / triggered kernel OOM kills.

Rules enforced for EVERY generation entry point (Squiggy app, bulk queue,
eye_fix.py and other CLI tools that import this module):

1. ONE generation at a time, device-wide: an advisory flock
   (~/.local/share/deandos/squiggy-generate.lock) is held for the whole run.
   A second starter is refused immediately, naming the holder.
2. Free-RAM gate: generation is refused when MemAvailable is below
   MIN_FREE_GB (default 5 GB; override DEANDOS_MIN_FREE_GB for tests only).
3. No parallel generators: refuses if another sd-cli is already running
   (started outside the lock). A resident Ollama/llama-server is allowed
   when free RAM clears a higher headroom floor (6.5 GB) - it is not by
   itself a refusal. Override only via DEANDOS_ALLOW_PARALLEL_MODELS=1.

CLI:  python3 memguard.py            -> JSON status, exit 0 = safe, 1 = refuse
      python3 memguard.py --check    -> same, human-readable one-liner
      python3 memguard.py run -- CMD -> run CMD under the lock/RAM gate (device-wide)
"""
import fcntl
import json
import os
import re
import subprocess
import time
import sys
from contextlib import contextmanager
from pathlib import Path

LOCK_FILE = Path.home() / ".local/share/deandos/squiggy-generate.lock"
MIN_FREE_GB = float(os.environ.get("DEANDOS_MIN_FREE_GB", "5.0"))
BIG_MODEL_RSS_GB = 1.5
BIG_MODEL_FREE_GB = 6.5  # headroom required when a big LLM server is resident
ALLOW_PARALLEL = os.environ.get("DEANDOS_ALLOW_PARALLEL_MODELS") == "1"
# GPU safeguards (added 2026-12-22). The NVIDIA driver's out-of-memory errors are host-memory
# allocations that need contiguous 2 MB blocks (buddy order 9) when a CUDA process starts.
MIN_ORDER9_BLOCKS = int(os.environ.get("DEANDOS_MIN_ORDER9_BLOCKS", "16"))  # 16 x 2 MB = 32 MB
MIN_VRAM_FREE_GB = float(os.environ.get("DEANDOS_MIN_VRAM_FREE_GB", "3.5"))


class MemoryRefusal(ValueError):
    """Raised when a generation must not start (subclass of ValueError so
    existing Squiggy/bulk error handling surfaces the message unchanged)."""


def free_ram_gb(meminfo=None):
    text = meminfo if meminfo is not None else Path("/proc/meminfo").read_text()
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / (1024 * 1024)
    raise RuntimeError("MemAvailable not found in /proc/meminfo")


def _proc_cmdline(pid):
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        return raw.replace(b"\0", b" ").decode(errors="ignore")
    except OSError:
        return ""


def _proc_rss_gb(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / (1024 * 1024)
    except OSError:
        pass
    return 0.0


def _proc_parts(pid):
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [t.decode(errors="ignore") for t in raw.split(b"\0") if t]


def _ancestor_pids():
    """Our own process ancestry (memguard run -- sd-cli must not detect itself)."""
    out, pid = set(), os.getpid()
    for _ in range(32):
        try:
            ppid = None
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("PPid:"):
                    ppid = int(line.split()[1]); break
        except (OSError, ValueError, IndexError):
            break
        if not ppid or ppid in out:
            break
        out.add(ppid)
        pid = ppid
    return out


_MODEL_CMDS = {"sd-cli", "ollama", "llama-server"}


def _classify(parts):
    """Model kind from the effective program name (argv0), never from argument text.

    Substring matching false-positived on this guard's own `memguard run -- .../sd-cli`
    parent process and on any shell whose command merely mentioned sd-cli.
    """
    if not parts:
        return None
    i = 0
    # skip simple launch wrappers: env [VAR=val...] prog, setsid/nohup prog, timeout [opts] DUR prog
    while i < len(parts):
        base = os.path.basename(parts[i])
        if base == "env":
            i += 1
            while i < len(parts) and ("=" in parts[i] and not parts[i].startswith("-")):
                i += 1
            continue
        if base in ("setsid", "nohup", "stdbuf"):
            i += 1
            continue
        if base == "timeout":
            i += 1
            while i < len(parts) and (parts[i].startswith("-") or re.fullmatch(r"[0-9.]+[smhd]?", parts[i] or "")):
                i += 1
            continue
        break
    if i >= len(parts):
        return None
    base = os.path.basename(parts[i])
    return base if base in _MODEL_CMDS else None


def other_model_processes(exclude_pids=None):
    """sd-cli / ollama / llama-server processes other than our own tree."""
    exclude = set(exclude_pids or ()) | {os.getpid()} | _ancestor_pids()
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in exclude:
            continue
        kind = _classify(_proc_parts(pid))
        if kind:
            found.append({"pid": pid, "kind": kind, "rss_gb": round(_proc_rss_gb(pid), 2)})
    return found


def model_process_start(pid):
    """Start-time field (clock ticks) identifying one process instance, or None."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
        return int(raw.rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return None


def stoppable_blockers():
    """Resident local model servers Squiggy can offer to stop (verified, by pid+start)."""
    out = []
    for proc in other_model_processes():
        if proc["kind"] not in ("llama-server", "ollama"):
            continue
        parts = _proc_parts(proc["pid"])
        port = None
        for i, tok in enumerate(parts):
            if tok == "--port" and i + 1 < len(parts):
                try: port = int(parts[i + 1])
                except ValueError: pass
            elif tok.startswith("--port="):
                try: port = int(tok.split("=", 1)[1])
                except ValueError: pass
        labels = {8793: "the shared local model server (port 8793)",
                  8794: "Lenny Local LLM (port 8794)"}
        out.append({"pid": proc["pid"], "start": model_process_start(proc["pid"]),
                    "kind": proc["kind"], "port": port, "rss_gb": proc["rss_gb"],
                    "label": labels.get(port, f"a local model server (pid {proc['pid']})")})
    return out


def stop_model_process(pid, start, grace_s=6.0):
    """Stop one verified local model server. Raises ValueError when it is not provably that process."""
    import time as _time
    if pid == os.getpid() or pid in _ancestor_pids():
        raise ValueError("refusing to stop this process tree")
    if model_process_start(pid) is None or model_process_start(pid) != int(start):
        raise ValueError("that process has changed or already exited; refresh and try again")
    try:
        if Path(f"/proc/{pid}").stat().st_uid != os.getuid():
            raise ValueError("not your process")
    except OSError:
        raise ValueError("that process has already exited")
    if _classify(_proc_parts(pid)) not in ("llama-server", "ollama"):
        raise ValueError("that is not a local model server")
    def _gone():
        if model_process_start(pid) != int(start):
            return True
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            return state == "Z"  # zombie: terminated, parent has not reaped it yet
        except (OSError, IndexError):
            return True
    os.kill(pid, 15)
    deadline = _time.time() + grace_s
    while _time.time() < deadline:
        if _gone():
            return "SIGTERM (clean stop)"
        _time.sleep(0.25)
    if not _gone():
        os.kill(pid, 9)
        _time.sleep(0.5)
        return f"SIGKILL after no exit within {grace_s:g}s"
    return "SIGTERM (clean stop)"



def order_blocks(order=9, buddyinfo=None):
    """Free blocks of 2**order pages (order 9 = 2 MB) summed over all zones (/proc/buddyinfo)."""
    try:
        text = buddyinfo if buddyinfo is not None else Path("/proc/buddyinfo").read_text()
    except OSError:
        return None
    total, zones = 0, 0
    for line in text.splitlines():
        parts = line.split()
        if len(parts) > 4 + order and parts[0] == "Node":
            try:
                total += int(parts[4 + order])
                zones += 1
            except ValueError:
                return None
    return total if zones else None


def gpu_status(smi_output=None):
    """Free and total VRAM (GB) from nvidia-smi, or None when the GPU cannot be read."""
    try:
        out = smi_output if smi_output is not None else subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total,memory.free,memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10).stdout
        total, free, used = (float(x) for x in out.strip().splitlines()[0].split(","))
        return {"vram_total_gb": round(total / 1024, 2), "vram_free_gb": round(free / 1024, 2),
                "vram_used_gb": round(used / 1024, 2)}
    except Exception:
        return None


def check(label="generation", gpu=False, min_order9=None):
    """Return a status dict; ok=False with reasons when starting would be unsafe.

    Policy (revised 2026-12-21 after two pattern batches failed): a resident
    LLM is NOT by itself a refusal - one sd-cli (4.4 GB) can safely run
    alongside a 4B llama-server when enough RAM remains free. Instead the
    free-RAM floor rises to BIG_MODEL_FREE_GB while a big model is resident,
    giving headroom for the generator plus KV-cache growth. Duplicate sd-cli
    processes remain a hard refusal. The flock is the hard serialization.
    """
    free = free_ram_gb()
    procs = other_model_processes()
    big = [p for p in procs if p["kind"] != "sd-cli" and p["rss_gb"] > BIG_MODEL_RSS_GB]
    required = max(MIN_FREE_GB, BIG_MODEL_FREE_GB) if big else MIN_FREE_GB
    reasons = []
    if free < required:
        extra = ""
        if big:
            b = big[0]
            extra = f" headroom alongside resident {b['kind']} ({b['rss_gb']} GB, pid {b['pid']})"
        reasons.append(f"only {free:.1f} GB RAM available (need >= {required:.1f} GB{extra})")
    for p in procs:
        if p["kind"] == "sd-cli":
            reasons.append(f"another sd-cli generation is already running (pid {p['pid']})")
    extra = {}
    if gpu:
        blocks = order_blocks(9)
        vram = gpu_status()
        extra = {"order9_blocks": blocks, "min_order9_blocks": MIN_ORDER9_BLOCKS, "gpu": vram,
                 "min_vram_free_gb": MIN_VRAM_FREE_GB}
        need_blocks = MIN_ORDER9_BLOCKS if min_order9 is None else int(min_order9)
        extra["min_order9_blocks"] = need_blocks
        if blocks is None:
            reasons.append("cannot read /proc/buddyinfo (refusing a GPU start without it)")
        elif blocks < need_blocks:
            reasons.append(f"only {blocks} free 2 MB blocks in RAM (need >= {need_blocks}): "
                           "the NVIDIA driver cannot allocate what a CUDA start needs; reboot, or wait for memory to free up")
        if vram is None:
            reasons.append("cannot read the GPU (nvidia-smi)")
        elif vram["vram_free_gb"] < MIN_VRAM_FREE_GB:
            reasons.append(f"only {vram['vram_free_gb']} GB VRAM free (need >= {MIN_VRAM_FREE_GB} GB)")
    if ALLOW_PARALLEL:
        reasons = []
    return {"ok": not reasons, "label": label, "free_gb": round(free, 2),
            "min_free_gb": MIN_FREE_GB, "required_free_gb": required,
            "processes": procs, "big_residents": big, "reasons": reasons,
            "allow_parallel_override": ALLOW_PARALLEL, **extra}


def check_or_raise(label="generation", gpu=False, min_order9=None):
    st = check(label, gpu=gpu, min_order9=min_order9)
    if gpu and not st["ok"] and st.get("reasons") and all("2 MB blocks" in r for r in st["reasons"]):
        # Contiguous-block counts fluctuate within a minute as the kernel compacts after
        # a model stops. Wait briefly and recheck instead of refusing a likely-safe start.
        wait_s = float(os.environ.get("DEANDOS_ORDER9_WAIT_S", "30"))
        deadline = time.time() + wait_s
        while time.time() < deadline:
            time.sleep(2)
            st = check(label, gpu=gpu, min_order9=min_order9)
            if st["ok"] or not all("2 MB blocks" in r for r in st.get("reasons", [])):
                break
    if not st["ok"]:
        raise MemoryRefusal(
            "Refused to start: " + "; ".join(st["reasons"]) +
            ". Free memory or stop the other model, then try again.")
    return st


@contextmanager
def generation_guard(label="generation", gpu=False, min_order9=None):
    """Hold the device-wide single-generation lock for the with-block."""
    status = check(label, gpu=gpu, min_order9=min_order9)
    if not status["ok"]:
        raise MemoryRefusal("; ".join(status["reasons"]))
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOCK_FILE, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            holder = LOCK_FILE.read_text(errors="ignore").strip() if LOCK_FILE.exists() else ""
            raise MemoryRefusal(
                f"Refused to start: another generation already holds the lock"
                + (f" ({holder})" if holder else "") + ". Wait for it to finish.")
        os.ftruncate(fd, 0)
        os.write(fd, f"pid {os.getpid()} label={label}\n".encode())
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def run_mode(argv):
    """memguard run -- <command...>: run a heavy command under the safeguard.

    Holds the single-generation lock and passes the RAM/other-model checks
    for the whole lifetime of the command; refuses (exit 1, command NOT
    started) when unsafe. Intended for any heavy launcher on this device:
    sd-cli, inpaint, training, rembg, model servers, big ffmpeg jobs, ...
    """
    gpu = "--gpu" in argv
    if "--" not in argv:
        print("usage: memguard run [--gpu] -- <command...>", file=sys.stderr)
        return 2
    cmd = argv[argv.index("--") + 1:]
    if not cmd:
        print("memguard run: no command given", file=sys.stderr)
        return 2
    try:
        with generation_guard("cli:" + cmd[0], gpu=gpu):
            return subprocess.run(cmd).returncode
    except MemoryRefusal as exc:
        print(f"REFUSED by memguard: {exc}", file=sys.stderr)
        return 1
    except FileNotFoundError:
        print(f"memguard run: command not found: {cmd[0]}", file=sys.stderr)
        return 127


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["run"]:
        return run_mode(argv[1:])
    st = check("preflight", gpu="--gpu" in argv)
    if "--check" in argv:
        print("SAFE " + json.dumps(st) if st["ok"] else "REFUSE " + "; ".join(st["reasons"]))
    else:
        print(json.dumps(st, indent=2))
    return 0 if st["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
