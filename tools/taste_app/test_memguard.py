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


if __name__ == "__main__":
    unittest.main(verbosity=2)
