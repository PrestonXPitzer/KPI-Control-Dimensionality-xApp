"""Bounded asynchronous JSONL storage for online experiment records.

This writer does not obtain telemetry or confirm control application. Callers
must supply records from the bridge and inspect the return value on overflow.
"""
from __future__ import annotations

import json
from pathlib import Path
from queue import Full, Queue
from threading import Lock, Thread

from .environment import _validate_observation


class OnlineLogError(RuntimeError):
    """The online log writer has failed or has been closed."""


class OnlineLog:
    """Write normalized cell, UE and action JSONL records in a worker thread.

    ``record_observation`` queues a whole observation as one bounded item, so
    queue overflow cannot leave a partially queued observation. Accepted data
    reaches the file buffers after ``flush`` or successful ``close``; this does
    not guarantee persistence through a power failure. Queue overflow
    returns False and increments ``dropped``; it never blocks the producer.
    Files are created exclusively to prevent accidental overwrite.
    """

    def __init__(self, directory, *, capacity=128):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("capacity must be a positive integer")
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        self._streams = {}
        try:
            for kind in ("cell", "ue", "action"):
                self._streams[kind] = (path / f"{kind}.jsonl").open("x", encoding="utf-8")
        except BaseException:
            for stream in self._streams.values():
                stream.close()
                Path(stream.name).unlink()
            raise
        self._queue = Queue(maxsize=capacity)
        self._lock = Lock()
        self._closed = False
        self._error = None
        self._dropped = 0
        self._thread = Thread(target=self._run, name="ranlab-online-log", daemon=True)
        self._thread.start()

    @property
    def dropped(self):
        with self._lock:
            return self._dropped

    def _submit(self, records):
        # Serialize before enqueueing so subsequent caller mutations cannot
        # change the record and invalid JSON is rejected synchronously.
        lines = [(kind, json.dumps(record, allow_nan=False, separators=(",", ":")) + "\n")
                 for kind, record in records]
        with self._lock:
            if self._closed:
                raise OnlineLogError("online log is closed")
            if self._error is not None:
                raise OnlineLogError("online log writer failed") from self._error
            try:
                self._queue.put_nowait(lines)
            except Full:
                self._dropped += 1
                return False
        return True

    def record_observation(self, observation):
        obs = _validate_observation(observation)
        common = {key: obs[key] for key in ("schema_version", "episode_id", "trial_id",
                   "sequence_id", "timestamp_ns", "interval_start_ns", "interval_end_ns")}
        records = [("cell", {**common, "record_type": "cell", "cell": obs["cell"],
                            "channel_state": obs["channel_state"],
                            "traffic_state": obs["traffic_state"], "validity": obs["validity"],
                            "ue_events": obs["ue_events"]})]
        records.extend(("ue", {**common, "record_type": "ue", "ue_record": ue})
                       for ue in obs["ues"])
        return self._submit(records)

    def record_action(self, info, *, episode_id, trial_id):
        if not isinstance(info, dict) or not isinstance(info.get("request_id"), str) or not info["request_id"]:
            raise ValueError("action info needs a request_id")
        if not all(isinstance(value, str) and value for value in (episode_id, trial_id)):
            raise ValueError("episode_id and trial_id must be nonempty strings")
        return self._submit([("action", {"schema_version": 1, "record_type": "action",
                                        "episode_id": episode_id, "trial_id": trial_id,
                                        "info": info})])

    def _run(self):
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                if self._error is None:
                    for kind, line in item:
                        self._streams[kind].write(line)
            except Exception as exc:
                self._error = exc
            finally:
                self._queue.task_done()

    def flush(self):
        with self._lock:
            if self._closed:
                raise OnlineLogError("online log is closed")
            self._queue.join()
            try:
                if self._error is not None:
                    raise OnlineLogError("online log writer failed") from self._error
                for stream in self._streams.values():
                    stream.flush()
            except OSError as exc:
                self._error = exc
                raise OnlineLogError("online log flush failed") from exc

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._queue.put(None)
            self._thread.join()
            error = self._error
            for stream in self._streams.values():
                try:
                    stream.close()
                except OSError as exc:
                    error = error or exc
            if error is not None:
                raise OnlineLogError("online log writer failed") from error

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
