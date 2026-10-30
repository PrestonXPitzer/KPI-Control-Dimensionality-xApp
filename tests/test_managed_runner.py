import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from ranlab.managed_runner import ManagedTrialRunner


class FakeProcess:
    next_pid = 1000

    def __init__(self, command, **kwargs):
        self.pid = FakeProcess.next_pid
        FakeProcess.next_pid += 1
        self.command = command
        self.kwargs = kwargs
        self.returncode = None
        self.signals = []

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


class ManagedRunnerTests(unittest.TestCase):
    def test_start_restarts_with_sigint_and_stop_waits_for_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "episode.yaml"
            config.write_text("e2: {}\n")
            processes = []

            def popen(command, **kwargs):
                process = FakeProcess(command, **kwargs)
                processes.append(process)
                return process

            runner = ManagedTrialRunner(config, log_dir=Path(temp) / "logs",
                                        popen_factory=popen, stop_timeout_s=2)
            def signal_group(pid, value):
                process = next(item for item in processes if item.pid == pid)
                process.signals.append(value)
                process.returncode = 130

            with patch("ranlab.managed_runner.os.killpg", side_effect=signal_group) as killpg:
                first = runner.start()
                second = runner.start()
                self.assertEqual(runner.stop(), 130)

            self.assertIs(first, processes[0])
            self.assertEqual(first.signals, [signal.SIGINT])
            self.assertIs(second, processes[1])
            self.assertEqual(second.command[-2:], ["--config", str(config.resolve())])
            self.assertEqual(second.kwargs["start_new_session"], True)
            self.assertEqual(second.kwargs["env"]["RANLAB_MANAGED_RUNNER"], "1")
            self.assertEqual(killpg.call_args_list,
                             [call(first.pid, signal.SIGINT), call(second.pid, signal.SIGINT)])
            self.assertIsNone(runner.process)

    def test_missing_runner_config_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "runner config does not exist"):
                ManagedTrialRunner(Path(temp) / "missing.yaml")


if __name__ == "__main__":
    unittest.main()
