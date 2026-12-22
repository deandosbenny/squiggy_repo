"""Tests for memguard (tools/taste_app/memguard.py). Run: python3 test_memguard.py"""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import memguard


class MemGuardTests(unittest.TestCase):
    def setUp(self):
        self._saved = (memguard.MIN_FREE_GB, memguard.ALLOW_PARALLEL, memguard.other_model_processes, memguard.free_ram_gb)
        memguard.other_model_processes = lambda exclude_pids=None: []
        memguard.free_ram_gb = lambda meminfo=None: 8.0

    def tearDown(self):
        memguard.MIN_FREE_GB, memguard.ALLOW_PARALLEL, memguard.other_model_processes, memguard.free_ram_gb = self._saved

    def test_free_ram_parse(self):
        memguard.free_ram_gb = self._saved[3]  # real parser, not the mock
        sample = "MemTotal: 16384000 kB\nMemAvailable: 5242880 kB\n"
        self.assertAlmostEqual(memguard.free_ram_gb(sample), 5.0, places=2)

    def test_low_ram_refuses(self):
        memguard.MIN_FREE_GB = 99999.0
        memguard.ALLOW_PARALLEL = False
        st = memguard.check("test")
        self.assertFalse(st["ok"])
        self.assertTrue(any("RAM available" in r for r in st["reasons"]))
        with self.assertRaises(memguard.MemoryRefusal):
            memguard.check_or_raise("test")

    def test_big_resident_allowed_with_headroom(self):
        memguard.MIN_FREE_GB = 5.0
        memguard.ALLOW_PARALLEL = False
        memguard.other_model_processes = lambda exclude_pids=None: [
            {"pid": 999, "kind": "llama-server", "rss_gb": 5.1}]
        memguard.free_ram_gb = lambda meminfo=None: 8.0
        self.assertTrue(memguard.check("test")["ok"])  # 8.0 >= 6.5 alongside resident LLM
        memguard.free_ram_gb = lambda meminfo=None: 5.7
        st = memguard.check("test")
        self.assertFalse(st["ok"])  # 5.7 < 6.5 headroom floor while LLM resident
        self.assertTrue(any("headroom alongside resident" in r for r in st["reasons"]))

    def test_second_generation_refused_while_lock_held(self):
        memguard.MIN_FREE_GB = 0.0
        memguard.ALLOW_PARALLEL = True  # isolate lock behaviour from machine state
        with memguard.generation_guard("test-holder"):
            with self.assertRaises(memguard.MemoryRefusal):
                with memguard.generation_guard("test-second"):
                    pass

    def test_lock_released_after_block(self):
        memguard.MIN_FREE_GB = 0.0
        memguard.ALLOW_PARALLEL = True
        with memguard.generation_guard("test-a"):
            pass
        with memguard.generation_guard("test-b"):  # must not raise
            pass



class RunModeTests(unittest.TestCase):
    def _run(self, env_extra, marker_contents="ran"):
        import os, subprocess, tempfile
        with tempfile.TemporaryDirectory() as td:
            marker = Path(td) / "marker.txt"
            env = {**os.environ, **env_extra}
            r = subprocess.run(
                [sys.executable, str(Path(__file__).with_name("memguard.py")), "run", "--",
                 sys.executable, "-c", f"open({str(marker)!r},'w').write({marker_contents!r})"],
                capture_output=True, text=True, env=env, timeout=60)
            return r.returncode, marker.exists()

    def test_run_refused_when_ram_gate_high(self):
        code, ran = self._run({"DEANDOS_MIN_FREE_GB": "99999", "DEANDOS_ALLOW_PARALLEL_MODELS": "0"})
        self.assertEqual(code, 1)
        self.assertFalse(ran)

    def test_run_executes_when_safe(self):
        code, ran = self._run({"DEANDOS_MIN_FREE_GB": "0", "DEANDOS_ALLOW_PARALLEL_MODELS": "1"})
        self.assertEqual(code, 0)
        self.assertTrue(ran)




class GpuSafeguardTests(unittest.TestCase):
    SAMPLE = ("Node 0, zone      DMA      0      0      0      0      0      0      0      0      1      2      2\n"
              "Node 0, zone    DMA32   3741   2334   1845   1862   1154    777      0      0      0      0      0\n"
              "Node 0, zone   Normal    306   3174  42663  18723   3974   1930      0      0      5      0      0\n")

    def test_order9_sums_all_zones(self):
        import memguard
        self.assertEqual(memguard.order_blocks(9, self.SAMPLE), 2 + 0 + 0)  # DMA order-9=2, DMA32 0, Normal 0

    def test_order9_unreadable_is_none(self):
        import memguard
        self.assertIsNone(memguard.order_blocks(9, "garbage line\n"))

    def test_gpu_status_parses_nvidia_smi(self):
        import memguard
        g = memguard.gpu_status("6141, 5614, 527\n")
        self.assertAlmostEqual(g["vram_free_gb"], 5.48, places=2)
        self.assertEqual(g["vram_total_gb"], 6.0)

    def test_check_gpu_refuses_when_no_contiguous_blocks(self):
        import memguard
        orig_blocks, orig_gpu = memguard.order_blocks, memguard.gpu_status
        try:
            memguard.order_blocks = lambda order=9, buddyinfo=None: 0
            memguard.gpu_status = lambda smi_output=None: {"vram_total_gb": 6, "vram_free_gb": 5, "vram_used_gb": 1}
            st = memguard.check("t", gpu=True)
            self.assertFalse(st["ok"])
            self.assertTrue(any("2 MB blocks" in r for r in st["reasons"]))
        finally:
            memguard.order_blocks, memguard.gpu_status = orig_blocks, orig_gpu

    def test_check_gpu_refuses_low_vram(self):
        import memguard
        orig_blocks, orig_gpu = memguard.order_blocks, memguard.gpu_status
        try:
            memguard.order_blocks = lambda order=9, buddyinfo=None: 500
            memguard.gpu_status = lambda smi_output=None: {"vram_total_gb": 6, "vram_free_gb": 1.0, "vram_used_gb": 5}
            st = memguard.check("t", gpu=True)
            self.assertTrue(any("VRAM" in r for r in st["reasons"]))
        finally:
            memguard.order_blocks, memguard.gpu_status = orig_blocks, orig_gpu

    def test_cpu_check_unchanged_by_gpu_code(self):
        import memguard
        st = memguard.check("t", gpu=False)
        self.assertNotIn("order9_blocks", st)


class ClassifyTests(unittest.TestCase):
    def test_real_programs_classify(self):
        import memguard
        self.assertEqual(memguard._classify(["/home/dean/.local/share/sd-cpp/bin/sd-cli", "-p", "x"]), "sd-cli")
        self.assertEqual(memguard._classify(["/usr/bin/llama-server", "-m", "x.gguf"]), "llama-server")
        self.assertEqual(memguard._classify(["ollama", "serve"]), "ollama")

    def test_wrappers_and_mentions_do_not_classify(self):
        import memguard
        self.assertIsNone(memguard._classify(["python3", "memguard.py", "run", "--", "/x/sd-cli"]))
        self.assertIsNone(memguard._classify(["/bin/bash", "-c", "echo sd-cli"]))
        self.assertIsNone(memguard._classify(["python3", "taste_app.py", "serve"]))

    def test_timeout_and_env_wrappers_classify(self):
        import memguard
        self.assertEqual(memguard._classify(["timeout", "900", "/x/sd-cli", "-p", "y"]), "sd-cli")
        self.assertEqual(memguard._classify(["env", "LD_LIBRARY_PATH=/x", "/x/llama-server"]), "llama-server")


class StopBlockerTests(unittest.TestCase):
    def _spawn_fake_server(self):
        import subprocess, tempfile, textwrap
        from pathlib import Path
        d = Path(tempfile.mkdtemp(prefix="fake-llama-"))
        script = d / "llama-server"
        shutil = __import__("shutil")
        shutil.copy(shutil.which("sleep"), script)
        proc = subprocess.Popen([str(script), "60"])
        return proc

    def test_stoppable_blocker_lifecycle(self):
        import memguard
        proc = self._spawn_fake_server()
        try:
            import time as _t
            _t.sleep(0.5)
            blockers = [b for b in memguard.stoppable_blockers() if b["pid"] == proc.pid]
            self.assertEqual(len(blockers), 1, blockers)
            self.assertIsNone(blockers[0]["port"])  # fake binary has no --port arg
            with self.assertRaises(ValueError):
                memguard.stop_model_process(proc.pid, blockers[0]["start"] + 1)
            self.assertIsNone(proc.poll())
            how = memguard.stop_model_process(proc.pid, blockers[0]["start"])
            self.assertIn("SIGTERM", how)
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()



class Order9WaitTests(unittest.TestCase):
    def test_waits_for_blocks_to_recover(self):
        import os, memguard
        calls = {"n": 0}
        orig_check, orig_sleep = memguard.check, memguard.time.sleep
        os.environ["DEANDOS_ORDER9_WAIT_S"] = "10"
        def fake_check(label="generation", gpu=False, min_order9=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"ok": False, "reasons": ["only 2 free 2 MB blocks in RAM (need >= 16)"]}
            return {"ok": True, "reasons": []}
        try:
            memguard.check = fake_check
            memguard.time.sleep = lambda _s: None
            st = memguard.check_or_raise("t", gpu=True)
            self.assertTrue(st["ok"])
            self.assertGreaterEqual(calls["n"], 2)
        finally:
            memguard.check, memguard.time.sleep = orig_check, orig_sleep
            os.environ.pop("DEANDOS_ORDER9_WAIT_S", None)

    def test_no_wait_for_other_reasons(self):
        import memguard
        orig_check = memguard.check
        try:
            memguard.check = lambda label="generation", gpu=False, min_order9=None: {"ok": False, "reasons": ["only 1.0 GB VRAM free"]}
            with self.assertRaises(memguard.MemoryRefusal):
                memguard.check_or_raise("t", gpu=True)
        finally:
            memguard.check = orig_check




class MinOrder9Tests(unittest.TestCase):
    def test_vulkan_floor_allows_low_blocks(self):
        import memguard
        orig_blocks, orig_gpu, orig_free = memguard.order_blocks, memguard.gpu_status, memguard.free_ram_gb
        orig_models = memguard.other_model_processes
        try:
            memguard.order_blocks = lambda order=9, buddyinfo=None: 2
            memguard.gpu_status = lambda smi_output=None: {"vram_total_gb": 6, "vram_free_gb": 5.5, "vram_used_gb": 0.5}
            memguard.free_ram_gb = lambda meminfo=None: 9.0
            memguard.other_model_processes = lambda exclude_pids=None: []
            self.assertTrue(memguard.check("t", gpu=True, min_order9=2)["ok"])
            self.assertFalse(memguard.check("t", gpu=True)["ok"])          # CUDA default stays strict
            self.assertFalse(memguard.check("t", gpu=True, min_order9=16)["ok"])
        finally:
            memguard.order_blocks, memguard.gpu_status, memguard.free_ram_gb = orig_blocks, orig_gpu, orig_free
            memguard.other_model_processes = orig_models


if __name__ == "__main__":
    unittest.main(verbosity=2)
