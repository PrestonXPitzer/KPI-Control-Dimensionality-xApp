"""Lifecycle helper for environments that own their trial runner process."""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import signal
import subprocess
import sys


class ManagedTrialRunner:
    """Start and gracefully interrupt one `python -m ranlab run` process."""

    def __init__(self, config_path, *, log_dir=None, popen_factory=subprocess.Popen,
                 stop_timeout_s=180.0):
        self.config_path = Path(config_path).expanduser().resolve()
        if not self.config_path.is_file():
            raise ValueError(f"runner config does not exist: {self.config_path}")
        if stop_timeout_s <= 0:
            raise ValueError("stop_timeout_s must be positive")
        repo_root = Path(__file__).resolve().parents[1]
        self.log_dir = Path(log_dir or repo_root / "artifacts" / "managed-runners")
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._popen_factory = popen_factory
        self.stop_timeout_s = float(stop_timeout_s)
        self.process = None
        self.log_path = None
        self._log_stream = None

    def start(self):
        """Stop the current episode, then launch a fresh runner process."""
        self.stop()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        self.log_path = self.log_dir / f"runner-{stamp}.log"
        self._log_stream = self.log_path.open("wb")
        try:
            env = os.environ.copy()
            env["RANLAB_MANAGED_RUNNER"] = "1"
            self.process = self._popen_factory(
                [sys.executable, "-m", "ranlab", "run", "--config", str(self.config_path)],
                cwd=Path(__file__).resolve().parents[1],
                stdin=subprocess.DEVNULL, stdout=self._log_stream,
                stderr=subprocess.STDOUT, start_new_session=True, env=env)
        except Exception:
            self._close_log()
            raise
        return self.process

    def stop(self):
        """Ask the runner to run its cleanup path and wait for it to finish."""
        process = self.process
        if process is None:
            self._close_log()
            return None
        try:
            if process.poll() is None:
                process_id = getattr(process, "pid", None)
                if process_id is None:
                    process.send_signal(signal.SIGINT)
                else:
                    try:
                        os.killpg(process_id, signal.SIGINT)
                    except ProcessLookupError:
                        pass
                process.wait(timeout=self.stop_timeout_s)
            return process.returncode
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"managed trial did not finish cleanup within {self.stop_timeout_s:g}s; "
                f"runner log: {self.log_path}") from exc
        finally:
            if process.poll() is not None:
                self.process = None
                self._close_log()

    def failure_detail(self):
        if not self.log_path or not self.log_path.exists():
            return ""
        try:
            with self.log_path.open("rb") as stream:
                stream.seek(max(0, self.log_path.stat().st_size - 3000))
                return stream.read().decode("utf-8", errors="replace")
        except OSError:
            return ""

    def _close_log(self):
        if self._log_stream is not None:
            self._log_stream.close()
            self._log_stream = None

