"""Edge cases for core/tools.py and core/jobs.py that test_tools_and_jobs.py does not cover.

Tests marked xfail(strict=True) document a known gap; they will fail loudly (XPASS) once
the gap is fixed, which is the cue to remove the marker.
"""

import json
import subprocess
import sys
import threading

import numpy as np
import pytest
from pydantic import BaseModel, ValidationError

from libs_viewer.core import (
    MCP_MAX_TIER,
    JobCancelled,
    JobExpired,
    JobRunner,
    ToolRegistry,
    ToolTier,
)


class In(BaseModel):
    a: int = 1


class Out(BaseModel):
    ok: bool = True


class OtherOut(BaseModel):
    ok: bool = True


def _reg(**tools) -> ToolRegistry:
    reg = ToolRegistry()
    for name, tier in tools.items():
        reg.register(name.replace('_', '.'), tier=tier, description='d',
                     input_model=In, output_model=Out, handler=lambda _i: Out())
    return reg


# --------------------------------------------------------------------------- #
# ToolRegistry
# --------------------------------------------------------------------------- #
class TestToolRegistryEdges:
    def test_tier_3_is_never_in_mcp_views_for_any_namespace(self):
        reg = ToolRegistry()
        for ns in ('core', 'nist', 'libs', 'icpms'):
            reg.register(f'{ns}.secret', tier=ToolTier.USER_ONLY, namespace=ns, description='d',
                         input_model=In, output_model=Out, handler=lambda _i: Out())
            reg.register(f'{ns}.public', tier=ToolTier.LOOK, namespace=ns, description='d',
                         input_model=In, output_model=Out, handler=lambda _i: Out())
        assert reg.mcp_tools() and all(t.tier <= MCP_MAX_TIER for t in reg.mcp_tools())
        for ns in ('core', 'nist', 'libs', 'icpms'):
            assert all(t.tier <= MCP_MAX_TIER for t in reg.mcp_tools(namespace=ns))
        assert all(s['tier'] <= MCP_MAX_TIER for s in reg.schemas(max_tier=MCP_MAX_TIER))
        # an int limit works too, and cannot be used to reach Tier 3
        assert all(t.tier <= 2 for t in reg.list(max_tier=2))

    def test_tier_limit_is_validated_on_lookups(self):
        reg = _reg(core_a=0)
        for bad in (-1, 4, True):
            with pytest.raises(ValueError):
                reg.get('core.a', max_tier=bad)
            with pytest.raises(ValueError):
                reg.list(max_tier=bad)

    def test_unknown_tool_is_keyerror(self):
        reg = _reg(core_a=0)
        with pytest.raises(KeyError):
            reg.get('core.missing')
        with pytest.raises(KeyError):
            reg.invoke('core.missing')

    def test_invoke_with_no_params_uses_input_defaults(self):
        reg = _reg(core_a=0)
        assert reg.invoke('core.a') == Out()
        assert reg.invoke('core.a', None) == Out()
        assert reg.invoke('core.a', {}) == Out()

    def test_invoke_rejects_wrongly_typed_input(self):
        reg = _reg(core_a=0)
        with pytest.raises(ValidationError):
            reg.invoke('core.a', {'a': 'not-an-int'})

    def test_invoke_accepts_a_different_model_with_compatible_fields(self):
        reg = _reg(core_a=0)

        class Looks(BaseModel):
            a: int = 7

        assert reg.invoke('core.a', Looks()) == Out()

    def test_handler_returning_a_different_model_is_revalidated(self):
        reg = ToolRegistry()
        reg.register('core.x', tier=0, description='d', input_model=In, output_model=Out,
                     handler=lambda _i: OtherOut(ok=False))
        out = reg.invoke('core.x')
        assert type(out) is Out and out.ok is False

    def test_handler_exceptions_propagate_unchanged(self):
        reg = ToolRegistry()

        def boom(_i):
            raise RuntimeError('handler failed')

        reg.register('core.boom', tier=0, description='d', input_model=In,
                     output_model=Out, handler=boom)
        with pytest.raises(RuntimeError, match='handler failed'):
            reg.invoke('core.boom')

    def test_register_return_values_and_contains(self):
        reg = ToolRegistry()
        decorated = reg.register('core.d', tier=0, description='d', input_model=In,
                                 output_model=Out)

        def fn(_i):
            return Out()

        assert decorated(fn) is fn                 # decorator form returns the function
        assert 'core.d' in reg and 'core.nope' not in reg
        assert 123 not in reg                      # non-str never matches
        assert len(reg) == 1

    def test_non_callable_handler_is_rejected(self):
        reg = ToolRegistry()
        with pytest.raises(TypeError):
            reg.register('core.bad', tier=0, description='d', input_model=In,
                         output_model=Out, handler='not callable')  # type: ignore[arg-type]
        assert 'core.bad' not in reg               # nothing half-registered

    def test_failed_registration_leaves_registry_unchanged(self):
        reg = _reg(core_a=0)
        with pytest.raises(ValueError):
            reg.register('core.a', tier=0, description='dup', input_model=In,
                         output_model=Out, handler=lambda _i: Out())
        assert len(reg) == 1

    def test_name_and_description_are_stripped(self):
        reg = ToolRegistry()
        reg.register('  core.pad  ', tier=0, description='  hi  ', input_model=In,
                     output_model=Out, handler=lambda _i: Out())
        spec = reg.get('core.pad')
        assert spec.name == 'core.pad' and spec.description == 'hi'

    def test_schema_contains_every_field_and_is_json(self):
        reg = _reg(core_a=0)
        (schema,) = reg.schemas()
        assert schema['input_schema']['properties']['a']['type'] == 'integer'
        assert schema['tier_name'] == 'look'
        json.dumps(schema, allow_nan=False)

    def test_list_preserves_registration_order(self):
        reg = _reg(core_c=0, core_a=1, core_b=2)
        assert [t.name for t in reg.list()] == ['core.c', 'core.a', 'core.b']

    def test_unknown_input_fields_are_rejected(self):
        reg = _reg(core_a=0)
        with pytest.raises(ValidationError, match='typo'):
            reg.invoke('core.a', {'a': 2, 'typo': 9})
        assert reg.invoke('core.a', {'a': 2}) == Out()

    def test_lookups_fail_closed_without_max_tier(self):
        reg = _reg(core_pub=0, core_secret=3)
        assert [t.name for t in reg.list()] == ['core.pub']
        assert reg.schemas() == reg.schemas(max_tier=MCP_MAX_TIER)
        with pytest.raises(KeyError):
            reg.get('core.secret')
        with pytest.raises(KeyError):
            reg.invoke('core.secret')
        # user-level callers must ask for Tier 3 explicitly
        assert reg.get('core.secret', max_tier=ToolTier.USER_ONLY).name == 'core.secret'

    def test_dotted_name_must_match_namespace(self):
        reg = ToolRegistry()
        with pytest.raises(ValueError, match='namespace'):
            reg.register('nist.build', tier=0, namespace='libs', description='d',
                         input_model=In, output_model=Out, handler=lambda _i: Out())
        reg.register('nist.build', tier=0, namespace='nist', description='d',
                     input_model=In, output_model=Out, handler=lambda _i: Out())
        reg.register('plainname', tier=0, description='d', input_model=In,
                     output_model=Out, handler=lambda _i: Out())     # no prefix: any namespace
        assert len(reg) == 2

    def test_schema_is_cached_but_callers_get_independent_copies(self):
        reg = _reg(core_a=0)
        first = reg.schemas()[0]
        first['input_schema']['properties']['a']['type'] = 'tampered'
        assert reg.schemas()[0]['input_schema']['properties']['a']['type'] == 'integer'


# --------------------------------------------------------------------------- #
# JobRunner
# --------------------------------------------------------------------------- #
class TestJobRunnerEdges:
    def test_unknown_job_id_is_keyerror_everywhere(self):
        with JobRunner(1) as runner:
            for call in (runner.status, runner.result, runner.cancel, runner.wait):
                with pytest.raises(KeyError):
                    call('nope')
            with pytest.raises(KeyError):
                runner.wait_for_update('nope', after_seq=0)

    def test_submit_validation(self):
        with JobRunner(1) as runner:
            with pytest.raises(TypeError):
                runner.submit('not callable')  # type: ignore[arg-type]
            with pytest.raises(ValueError):
                runner.submit(lambda p, c: 1, job_id='')
            runner.submit(lambda p, c: 1, job_id='dup')
            with pytest.raises(ValueError):
                runner.submit(lambda p, c: 1, job_id='dup')

    def test_result_before_finish_raises_runtimeerror(self):
        gate = threading.Event()
        with JobRunner(1) as runner:
            jid = runner.submit(lambda p, c: gate.wait(5.0))
            with pytest.raises(RuntimeError, match='still'):
                runner.result(jid)
            gate.set()
            runner.wait(jid, timeout=5.0)

    def test_wait_timeout_returns_a_non_terminal_snapshot(self):
        gate = threading.Event()
        with JobRunner(1) as runner:
            jid = runner.submit(lambda p, c: gate.wait(5.0))
            info = runner.wait(jid, timeout=0.05)
            assert info.state in ('queued', 'running')
            gate.set()
            assert runner.wait(jid, timeout=5.0).state == 'succeeded'

    def test_wait_for_update_times_out_when_nothing_changes(self):
        gate = threading.Event()
        started = threading.Event()
        with JobRunner(1) as runner:
            def work(p, c):
                started.set()
                gate.wait(5.0)

            jid = runner.submit(work)
            assert started.wait(5.0)
            snap = runner.status(jid)
            again = runner.wait_for_update(jid, after_seq=snap.seq, timeout=0.05)
            assert again.seq == snap.seq and again.state == 'running'
            gate.set()
            runner.wait(jid, timeout=5.0)

    def test_wait_for_update_returns_immediately_when_already_terminal(self):
        with JobRunner(1) as runner:
            jid = runner.submit(lambda p, c: 1)
            final = runner.wait(jid, timeout=5.0)
            got = runner.wait_for_update(jid, after_seq=10**6, timeout=5.0)
            assert got.state == 'succeeded' and got.seq == final.seq

    def test_seq_never_goes_backwards(self):
        with JobRunner(1) as runner:
            def work(progress, cancel):
                for i in range(5):
                    progress(i, 5, 'x')

            jid = runner.submit(work)
            seqs = [runner.status(jid).seq]
            seqs.append(runner.wait(jid, timeout=5.0).seq)
            assert seqs == sorted(seqs)

    def test_jobinfo_is_immutable_and_json_for_every_final_state(self):
        gate = threading.Event()
        started = threading.Event()
        with JobRunner(1) as runner:
            ok = runner.submit(lambda p, c: 1)

            def fail(p, c):
                raise ValueError('x')

            bad = runner.submit(fail)

            def slow(p, c):
                started.set()
                gate.wait(5.0)
                raise JobCancelled('stop')

            slow_id = runner.submit(slow)
            assert started.wait(5.0)
            runner.cancel(slow_id)
            gate.set()
            for jid in (ok, bad, slow_id):
                info = runner.wait(jid, timeout=5.0)
                json.dumps(info.to_dict(), allow_nan=False)
                with pytest.raises(Exception):
                    info.state = 'running'  # type: ignore[misc]   # frozen dataclass

    def test_progress_raises_jobcancelled_inside_worker_after_cancel(self):
        """Cooperative cancel: the next progress() call after cancel() stops the worker."""
        in_step = threading.Event()
        proceed = threading.Event()
        reached_end = threading.Event()
        with JobRunner(1) as runner:
            def work(progress, cancel):
                progress(1, 3, 'one')
                in_step.set()
                proceed.wait(5.0)
                progress(2, 3, 'two')          # must raise JobCancelled here
                reached_end.set()

            jid = runner.submit(work)
            assert in_step.wait(5.0)
            runner.cancel(jid)
            proceed.set()
            assert runner.wait(jid, timeout=5.0).state == 'cancelled'
            assert not reached_end.is_set()

    def test_cancel_request_is_visible_while_the_worker_is_still_running(self):
        in_step = threading.Event()
        proceed = threading.Event()
        with JobRunner(1) as runner:
            def work(progress, cancel):
                in_step.set()
                proceed.wait(5.0)

            jid = runner.submit(work)
            assert in_step.wait(5.0)
            runner.cancel(jid)
            info = runner.status(jid)
            assert info.state == 'running' and 'ancel' in info.message
            proceed.set()
            runner.wait(jid, timeout=5.0)

    def test_worker_that_ignores_cancel_still_finishes_as_succeeded(self):
        """Documents cooperative cancellation: cancel() is a request, not a kill."""
        in_step = threading.Event()
        proceed = threading.Event()
        with JobRunner(1) as runner:
            def stubborn(progress, cancel):
                in_step.set()
                proceed.wait(5.0)
                return 'finished anyway'

            jid = runner.submit(stubborn)
            assert in_step.wait(5.0)
            assert runner.cancel(jid) is True
            proceed.set()
            assert runner.wait(jid, timeout=5.0).state == 'succeeded'
            assert runner.result(jid) == 'finished anyway'

    def test_success_snaps_done_to_total(self):
        with JobRunner(1) as runner:
            def work(progress, cancel):
                progress(2, 10, 'partial')
                return 1

            jid = runner.submit(work)
            info = runner.wait(jid, timeout=5.0)
            assert (info.done, info.total, info.message) == (10, 10, 'Done')

    def test_history_never_evicts_running_or_queued_jobs(self):
        gate = threading.Event()
        started = threading.Event()
        with JobRunner(max_workers=1, max_history=1) as runner:
            def blocker(p, c):
                started.set()
                gate.wait(5.0)

            running = runner.submit(blocker, job_id='running')
            assert started.wait(5.0)
            queued = runner.submit(lambda p, c: 1, job_id='queued')
            # finish a pile of other jobs' worth of history: cancel queued ones repeatedly
            extra = [runner.submit(lambda p, c: 1, job_id=f'x{i}') for i in range(3)]
            for jid in extra:
                runner.cancel(jid)
            ids = [j.job_id for j in runner.list_jobs()]
            assert 'running' in ids and 'queued' in ids      # active jobs are never trimmed
            assert len([j for j in runner.list_jobs() if j.state == 'cancelled']) == 1
            gate.set()

    def test_shutdown_cancels_queued_and_running_jobs(self):
        started = threading.Event()
        ran_second = threading.Event()
        runner = JobRunner(max_workers=1)

        def blocker(progress, cancel):
            started.set()
            cancel.wait(5.0)
            raise JobCancelled('shutdown')

        first = runner.submit(blocker)
        assert started.wait(5.0)
        second = runner.submit(lambda p, c: ran_second.set())
        runner.shutdown(wait=True, cancel_pending=True)
        assert runner.status(first).state == 'cancelled'
        assert runner.status(second).state == 'cancelled'
        assert not ran_second.is_set()

    def test_shutdown_is_idempotent(self):
        runner = JobRunner(1)
        runner.shutdown()
        runner.shutdown()

    def test_many_concurrent_jobs_all_finish_once(self):
        counter = []
        lock = threading.Lock()
        with JobRunner(max_workers=4, max_history=200) as runner:
            def work(progress, cancel, n=0):
                for step in range(3):
                    progress(step + 1, 3, 's')
                with lock:
                    counter.append(n)
                return n

            ids = [runner.submit(lambda p, c, n=i: work(p, c, n)) for i in range(100)]
            infos = [runner.wait(j, timeout=15.0) for j in ids]
        assert all(i.state == 'succeeded' for i in infos)
        assert sorted(counter) == list(range(100))

    def test_many_waiters_on_one_job_all_wake(self):
        gate = threading.Event()
        woke = []
        with JobRunner(1) as runner:
            jid = runner.submit(lambda p, c: gate.wait(5.0))
            threads = [threading.Thread(target=lambda: woke.append(runner.wait(jid, 5.0).state))
                       for _ in range(8)]
            for t in threads:
                t.start()
            gate.set()
            for t in threads:
                t.join(5.0)
        assert woke == ['succeeded'] * 8

    def test_failed_job_error_message_does_not_include_a_traceback(self):
        with JobRunner(1) as runner:
            def boom(p, c):
                raise KeyError('missing')

            info = runner.wait(runner.submit(boom), timeout=5.0)
            assert info.error is not None and 'Traceback' not in info.error
            assert info.error.startswith('KeyError')

    def test_baseexception_in_worker_does_not_leave_job_running(self):
        with JobRunner(1) as runner:
            def boom(p, c):
                raise SystemExit(1)

            jid = runner.submit(boom)
            info = runner.wait(jid, timeout=2.0)
            assert info.state == 'failed' and info.error == 'SystemExit: 1'

    def test_trimmed_job_raises_jobexpired_which_is_still_a_keyerror(self):
        with JobRunner(max_workers=1, max_history=1) as runner:
            first = runner.submit(lambda p, c: 1)
            runner.wait(first, timeout=5.0)
            second = runner.submit(lambda p, c: 2)
            runner.wait(second, timeout=5.0)
            for call in (runner.status, runner.result, runner.cancel, runner.wait):
                with pytest.raises(JobExpired):
                    call(first)
            with pytest.raises(KeyError) as unknown:      # never existed: plain KeyError
                runner.status('never-existed')
            assert not isinstance(unknown.value, JobExpired)

    def test_history_trims_by_completion_order_not_submission_order(self):
        gate = threading.Event()
        started = threading.Event()
        with JobRunner(max_workers=2, max_history=1) as runner:
            def slow(p, c):
                started.set()
                gate.wait(5.0)
                return 'slow'

            slow_id = runner.submit(slow, job_id='slow')          # submitted first
            assert started.wait(5.0)
            fast_id = runner.submit(lambda p, c: 'fast', job_id='fast')
            runner.wait(fast_id, timeout=5.0)
            gate.set()
            runner.wait(slow_id, timeout=5.0)                      # finishes last
            assert [j.job_id for j in runner.list_jobs()] == ['slow']   # earliest-finished is gone

    def test_result_release_drops_the_runners_reference(self):
        import weakref

        class Big:
            pass

        holder = {}
        with JobRunner(1) as runner:
            def make(p, c):
                obj = Big()
                holder['ref'] = weakref.ref(obj)
                return obj

            jid = runner.submit(make)
            runner.wait(jid, timeout=5.0)
            got = runner.result(jid, release=True)
            assert isinstance(got, Big)
            del got
            assert holder['ref']() is None                         # runner no longer holds it
            with pytest.raises(RuntimeError, match='released'):
                runner.result(jid)
            assert runner.status(jid).state == 'succeeded'

    def test_finished_jobs_retain_their_results_unless_released(self):
        """Up to max_history results stay referenced by default (outside the SessionStore
        byte budget); result(..., release=True) or returning a store id avoids that."""
        with JobRunner(1, max_history=3) as runner:
            ids = [runner.submit(lambda p, c: np.zeros(1000)) for _ in range(5)]
            runner.wait(ids[-1], timeout=5.0)
            kept = [j.job_id for j in runner.list_jobs()]
            assert kept == ids[-3:]
            assert runner.result(ids[-1]).nbytes == 8000


# --------------------------------------------------------------------------- #
# Architecture boundary: transitive imports, not just direct ones
# --------------------------------------------------------------------------- #
def test_importing_core_does_not_load_ui_api_mcp_or_matplotlib():
    code = (
        "import sys, libs_viewer.core\n"
        "bad = {'matplotlib', 'fastapi', 'mcp', 'streamlit', 'uvicorn'} & set(sys.modules)\n"
        "assert not bad, bad\n"
    )
    proc = subprocess.run([sys.executable, '-I', '-c', code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
