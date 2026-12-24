'''Local ThreadPoolExecutor-backed job runner with progress and cancellation (Chunk 2.2).

Runs long-running operations (such as `run_study` or Tier-3 `nist build`) off the API
event loop without multiprocessing pickle/spawn overhead on Windows + PyInstaller.

Worker signature:
    fn(progress: ProgressCallback, cancel_event: threading.Event) -> Any

`progress(done, total, message)` updates job status and wakes any progress-stream waiter.
Workers check `cancel_event.is_set()` and raise `JobCancelled` (or a subclass like
`StudyCancelled`) to stop cleanly.

Memory boundary: `JobRunner` retains finished job results in history up to `max_history`
(unless fetched with `result(..., release=True)`). To keep heavy objects inside
`SessionStore`'s LRU/byte budget, job wrappers (e.g. in FastAPI) should store large
outputs in `SessionStore` inside the worker and return only lightweight handles/summaries
(such as `{'study_id': sid}`).

Nothing in this module imports FastAPI, MCP, Streamlit, or matplotlib.
'''

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Literal

JobState = Literal['queued', 'running', 'succeeded', 'failed', 'cancelled']
TERMINAL_STATES: frozenset[str] = frozenset({'succeeded', 'failed', 'cancelled'})

ProgressCallback = Callable[[int, int, str], None]
JobCallable = Callable[[ProgressCallback, threading.Event], Any]


class JobCancelled(Exception):
    '''Raised by a background job when its `cancel_event` is set.'''


class JobExpired(KeyError):
    '''The job existed but was trimmed from the bounded finished-job history.

    A `KeyError` subclass, so `except KeyError` still catches it; catch `JobExpired` first to
    tell "too old, re-run it" apart from "never existed".
    '''


@dataclass(frozen=True)
class JobInfo:
    '''Immutable, JSON-serializable snapshot of a background job's status.'''
    job_id: str
    kind: str
    state: JobState
    done: int
    total: int
    message: str
    error: str | None
    created: float
    started: float | None
    finished: float | None
    seq: int

    def to_dict(self) -> dict[str, Any]:
        return {
            'job_id': self.job_id,
            'kind': self.kind,
            'state': self.state,
            'done': self.done,
            'total': self.total,
            'message': self.message,
            'error': self.error,
            'created': self.created,
            'started': self.started,
            'finished': self.finished,
            'seq': self.seq,
        }


@dataclass
class _JobRecord:
    job_id: str
    kind: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    state: JobState = 'queued'
    done: int = 0
    total: int = 0
    message: str = 'Queued'
    error: str | None = None
    result: Any = None
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    seq: int = 0
    finish_order: int = 0          # runner-wide completion counter (clock-resolution safe)
    result_released: bool = False
    future: Future[Any] | None = None

    def snapshot(self) -> JobInfo:
        return JobInfo(
            job_id=self.job_id,
            kind=self.kind,
            state=self.state,
            done=self.done,
            total=self.total,
            message=self.message,
            error=self.error,
            created=self.created,
            started=self.started,
            finished=self.finished,
            seq=self.seq,
        )


class JobRunner:
    '''Thread-safe local background job runner with bounded finished-job history.'''

    def __init__(self, max_workers: int = 2, max_history: int = 64) -> None:
        if max_workers < 1:
            raise ValueError(f'max_workers must be >= 1, got {max_workers}')
        if max_history < 1:
            raise ValueError(f'max_history must be >= 1, got {max_history}')
        self.max_workers = max_workers
        self.max_history = max_history
        self._cond = threading.Condition(threading.RLock())
        self._jobs: OrderedDict[str, _JobRecord] = OrderedDict()
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix='libs-viewer-job',
        )
        self._closed = False
        self._finish_counter = 0
        # ids trimmed from history, so lookups can say "expired" instead of "unknown".
        self._expired: OrderedDict[str, None] = OrderedDict()

    # NOTE: all jobs share one Condition, so notify_all() wakes every waiter on every job.
    # Fine for a handful of workers/streams; give each job its own Condition if that grows.

    def _lookup(self, job_id: str) -> _JobRecord:
        '''The record for `job_id` (caller holds the lock). KeyError / JobExpired if absent.'''
        rec = self._jobs.get(job_id)
        if rec is None:
            if job_id in self._expired:
                raise JobExpired(job_id)
            raise KeyError(job_id)
        return rec

    def submit(
        self,
        fn: JobCallable,
        *,
        kind: str = 'generic',
        job_id: str | None = None,
    ) -> str:
        '''Queue `fn(progress, cancel_event)` on the worker pool and return its `job_id`.'''
        if not callable(fn):
            raise TypeError(f'fn must be callable, got {fn!r}')

        with self._cond:
            if self._closed:
                raise RuntimeError('JobRunner has been shut down')
            jid = uuid.uuid4().hex if job_id is None else job_id
            if not jid:
                raise ValueError('job_id must be non-empty')
            if jid in self._jobs:
                raise ValueError(f'job_id already in use: {jid!r}')

            rec = _JobRecord(job_id=jid, kind=kind)
            self._jobs[jid] = rec
            rec.future = self._executor.submit(self._execute, rec, fn)
            self._cond.notify_all()
            return jid

    def _finish(self, rec: _JobRecord, state: JobState, message: str,
                error: str | None = None) -> None:
        '''Move `rec` to a terminal state, trim history, wake waiters. Caller holds the lock.'''
        rec.state = state
        rec.message = message
        rec.error = error
        rec.finished = time.time()
        self._finish_counter += 1
        rec.finish_order = self._finish_counter
        rec.seq += 1
        self._trim_history()
        self._cond.notify_all()

    def _execute(self, rec: _JobRecord, fn: JobCallable) -> None:
        with self._cond:
            if rec.state == 'cancelled':
                return
            if rec.cancel_event.is_set():       # cancelled in the gap before the worker started
                self._finish(rec, 'cancelled', 'Cancelled')
                return
            rec.state = 'running'
            rec.message = 'Running'
            rec.started = time.time()
            rec.seq += 1
            self._cond.notify_all()

        def _progress(done: int, total: int, message: str) -> None:
            if rec.cancel_event.is_set():
                raise JobCancelled('Job cancelled')
            with self._cond:
                rec.done = int(done)
                rec.total = int(total)
                rec.message = str(message)
                rec.seq += 1
                self._cond.notify_all()

        try:
            value = fn(_progress, rec.cancel_event)
        except JobCancelled as exc:
            with self._cond:
                self._finish(rec, 'cancelled', str(exc) or 'Cancelled')
        except BaseException as exc:  # noqa: BLE001
            # BaseException (SystemExit, KeyboardInterrupt, ...) too: otherwise the job would
            # stay 'running' forever and wait(timeout=None) would hang.
            with self._cond:
                self._finish(rec, 'failed', 'Failed', f'{type(exc).__name__}: {exc}')
            if not isinstance(exc, Exception):
                raise
        else:
            with self._cond:
                rec.result = value
                if rec.total > 0:
                    rec.done = rec.total
                self._finish(rec, 'succeeded', 'Done')

    def _trim_history(self) -> None:
        '''Evict the earliest-finished jobs past `max_history`; never queued/running ones.'''
        finished = sorted((r for r in self._jobs.values() if r.state in TERMINAL_STATES),
                          key=lambda r: r.finish_order)
        for rec in finished[:max(0, len(finished) - self.max_history)]:
            del self._jobs[rec.job_id]
            self._expired[rec.job_id] = None
        while len(self._expired) > self._MAX_EXPIRED:
            self._expired.popitem(last=False)

    _MAX_EXPIRED = 1024

    def status(self, job_id: str) -> JobInfo:
        '''Return a JSON-serializable snapshot of `job_id`. Raises KeyError if unknown
        (`JobExpired`, a KeyError subclass, if it was trimmed from history).'''
        with self._cond:
            return self._lookup(job_id).snapshot()

    def result(self, job_id: str, *, release: bool = False) -> Any:
        '''
        Return the finished job's value.

        With `release=True` the runner drops its reference afterwards, so a large result
        (e.g. a StudyResult) is not kept alive in history outside the SessionStore's byte
        budget. Prefer returning a store id from the job and keeping the data in the store.

        Raises:
            KeyError / JobExpired: unknown or trimmed `job_id`.
            JobCancelled: the job was cancelled.
            RuntimeError: the job is still running/queued, failed, or its result was released.
        '''
        with self._cond:
            rec = self._lookup(job_id)
            if rec.state == 'succeeded':
                if rec.result_released:
                    raise RuntimeError(f'result of job {job_id!r} was already released')
                value = rec.result
                if release:
                    rec.result = None
                    rec.result_released = True
                return value
            if rec.state == 'cancelled':
                raise JobCancelled(rec.message or 'Job cancelled')
            if rec.state == 'failed':
                raise RuntimeError(f'job {job_id!r} failed: {rec.error}')
            raise RuntimeError(f'job {job_id!r} is still {rec.state}')

    def cancel(self, job_id: str) -> bool:
        '''
        Request cancellation for `job_id`.

        Cancellation is cooperative: a queued job never starts, but a running one stops only
        when it calls `progress(...)` or checks its `cancel_event`; a worker that does neither
        runs to completion and ends `succeeded`.

        Returns True if the job was active (queued or running), False if already terminal.
        Raises KeyError / JobExpired if `job_id` is unknown or trimmed.
        '''
        with self._cond:
            rec = self._lookup(job_id)
            if rec.state in TERMINAL_STATES:
                return False
            rec.cancel_event.set()
            if rec.future is not None and rec.future.cancel():
                # Cancelled before a worker thread picked it up.
                self._finish(rec, 'cancelled', 'Cancelled')
            else:
                rec.message = 'Cancelling...'
                rec.seq += 1
                self._cond.notify_all()
            return True

    def wait(self, job_id: str, timeout: float | None = None) -> JobInfo:
        '''Block until `job_id` reaches a terminal state or `timeout` seconds elapse.'''
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            rec = self._lookup(job_id)
            while rec.state not in TERMINAL_STATES:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    break
                self._cond.wait(timeout=remaining)
            return rec.snapshot()

    def wait_for_update(
        self,
        job_id: str,
        after_seq: int,
        timeout: float | None = None,
    ) -> JobInfo:
        '''
        Block until `job_id` advances past `after_seq`, reaches a terminal state, or
        `timeout` seconds elapse. Drives streamed progress endpoints without busy-polling.
        '''
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            rec = self._lookup(job_id)
            while rec.seq <= after_seq and rec.state not in TERMINAL_STATES:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    break
                self._cond.wait(timeout=remaining)
            return rec.snapshot()

    def list_jobs(self) -> list[JobInfo]:
        '''Snapshots of all tracked jobs in submission order.'''
        with self._cond:
            return [rec.snapshot() for rec in self._jobs.values()]

    def shutdown(self, *, wait: bool = True, cancel_pending: bool = True) -> None:
        '''Stop accepting new jobs, optionally cancel active ones, and shut down the pool.'''
        with self._cond:
            self._closed = True
            if cancel_pending:
                for jid, rec in list(self._jobs.items()):
                    if rec.state not in TERMINAL_STATES:
                        self.cancel(jid)
        self._executor.shutdown(wait=wait, cancel_futures=cancel_pending)

    def __enter__(self) -> JobRunner:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.shutdown(wait=True, cancel_pending=True)
