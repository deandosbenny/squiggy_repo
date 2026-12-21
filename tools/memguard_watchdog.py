#!/usr/bin/env python3
"""Device-wide memory watchdog (user session, no sudo).

Polls MemAvailable every 15s. Logs warnings as RAM gets low. Emergency
pressure valve ONLY: when free RAM drops below EMERGENCY_GB *and* more than
one sd-cli generation is running (the known multi-model crash pattern on
this 16 GB machine), it terminates the NEWEST sd-cli so the desktop and the
longest-running job survive. It never kills anything else.

Env: DEANDOS_MEMGUARD_ENFORCE=0 disables the kill (log-only mode).
     DEANDOS_MEMGUARD_INTERVAL=15 poll seconds.
Log: ~/.local/state/deandos/memguard-watchdog.log
"""
import os, signal, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "taste_app"))
import memguard  # noqa: E402

INTERVAL = int(os.environ.get("DEANDOS_MEMGUARD_INTERVAL", "15"))
ENFORCE = os.environ.get("DEANDOS_MEMGUARD_ENFORCE", "1") == "1"
WARN_GB = 1.2
EMERGENCY_GB = 0.8
LOG = Path.home() / ".local/state/deandos/memguard-watchdog.log"
_running = True


def _stop(signum, frame):
    global _running
    _running = False


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    with LOG.open("a") as f:
        f.write(line + "\n")
    try:
        if LOG.stat().st_size > 1_000_000:  # crude rotation: keep the log bounded
            LOG.write_text(line + "\n")
    except OSError:
        pass


def kill_newest_sd_cli(procs):
    sd = sorted((p for p in procs if p["kind"] == "sd-cli"), key=lambda p: p["pid"])
    victim = sd[-1]["pid"]
    log(f"EMERGENCY duplicate sd-cli pressure valve: terminating newest sd-cli pid {victim}")
    try:
        os.kill(victim, signal.SIGTERM)
    except ProcessLookupError:
        return
    time.sleep(5)
    if Path(f"/proc/{victim}").exists():
        try:
            os.kill(victim, signal.SIGKILL)
            log(f"EMERGENCY pid {victim} ignored SIGTERM; sent SIGKILL")
        except ProcessLookupError:
            pass


def main():
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log(f"memguard-watchdog started pid={os.getpid()} enforce={ENFORCE} interval={INTERVAL}s")
    while _running:
        try:
            free = memguard.free_ram_gb()
            procs = memguard.other_model_processes()
            sd = [p for p in procs if p["kind"] == "sd-cli"]
            big = [p for p in procs if p["kind"] != "sd-cli" and p["rss_gb"] > 1.5]
            if free < WARN_GB:
                log(f"WARN low RAM free={free:.2f}GB sd-cli={len(sd)} big_models={[(p['kind'], p['pid'], p['rss_gb']) for p in big]}")
            if free < EMERGENCY_GB and len(sd) >= 2:
                if ENFORCE:
                    kill_newest_sd_cli(procs)
                else:
                    log("EMERGENCY would kill newest sd-cli but ENFORCE=0 (log-only)")
        except Exception as exc:  # never die on a check failure
            log(f"check error: {exc}")
        time.sleep(INTERVAL)
    log("memguard-watchdog stopped")


if __name__ == "__main__":
    main()
