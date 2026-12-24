'''Tests for core/tools.py (Tier 0-3 registry), core/jobs.py (JobRunner), and cancellable run_study.'''

import ast
import json
import threading
from pathlib import Path

import numpy as np
import pytest
from pydantic import BaseModel, ValidationError

from conftest import gaussian, write_tdms
from libs_viewer.core import (
    MCP_MAX_TIER,
    JobCancelled,
    JobRunner,
    SessionStore,
    ToolRegistry,
    ToolTier,
)
from libs_viewer.core import jobs as jobs_mod
from libs_viewer.core import tools as tools_mod
from libs_viewer.libs import StudyCancelled, StudyResult, run_study

WL = np.round(np.arange(390.0, 420.0, 0.02), 4)
CE_LINES = [395.2545, 399.9237, 418.6596]


# --------------------------------------------------------------------------- #
# Sample Pydantic models for ToolRegistry tests
# --------------------------------------------------------------------------- #
class EchoIn(BaseModel):
    text: str
    repeat: int = 1


class EchoOut(BaseModel):
    result: str


class EmptyIn(BaseModel):
    pass


class StatusOut(BaseModel):
    ok: bool


# --------------------------------------------------------------------------- #
# core/tools.py
# --------------------------------------------------------------------------- #
class TestToolRegistry:
    def _populated_registry(self) -> ToolRegistry:
        reg = ToolRegistry()

        @reg.register(
            'nist.status',
            tier=ToolTier.LOOK,
            namespace='nist',
            description='Check local NIST DB status.',
            input_model=EmptyIn,
            output_model=StatusOut,
        )
        def nist_status(_inp: EmptyIn) -> StatusOut:
            return StatusOut(ok=True)

        reg.register(
            'libs.echo',
            tier=ToolTier.ANALYSE,
            namespace='libs',
            description='Repeat text.',
            input_model=EchoIn,
            output_model=EchoOut,
            handler=lambda inp: {'result': inp.text * inp.repeat},
        )

        reg.register(
            'libs.export',
            tier=ToolTier.REPORT,
            namespace='libs',
            description='Write report to output folder.',
            input_model=EmptyIn,
            output_model=StatusOut,
            handler=lambda _inp: StatusOut(ok=True),
        )

        reg.register(
            'nist.build',
            tier=ToolTier.USER_ONLY,
            namespace='nist',
            description='Build or rebuild the local NIST DB (user-only).',
            input_model=EmptyIn,
            output_model=StatusOut,
            handler=lambda _inp: StatusOut(ok=True),
        )
        return reg

    def test_tier_filtering_hides_tier3_from_mcp(self):
        reg = self._populated_registry()
        assert len(reg) == 4
        assert 'nist.build' in reg

        all_names = [t.name for t in reg.list(max_tier=ToolTier.USER_ONLY)]
        assert all_names == ['nist.status', 'libs.echo', 'libs.export', 'nist.build']

        mcp_names = [t.name for t in reg.mcp_tools()]
        assert mcp_names == ['nist.status', 'libs.echo', 'libs.export']
        assert 'nist.build' not in mcp_names

        # Tier 3 is invisible (KeyError) when queried with MCP_MAX_TIER
        with pytest.raises(KeyError):
            reg.get('nist.build', max_tier=MCP_MAX_TIER)
        with pytest.raises(KeyError):
            reg.invoke('nist.build', {}, max_tier=MCP_MAX_TIER)

        # Tier 3 works only for callers that ask for it explicitly
        assert reg.get('nist.build', max_tier=ToolTier.USER_ONLY).tier == ToolTier.USER_ONLY
        out = reg.invoke('nist.build', max_tier=ToolTier.USER_ONLY)
        assert isinstance(out, StatusOut) and out.ok is True

        # Tighter max_tier filters progressively
        assert [t.name for t in reg.list(max_tier=ToolTier.LOOK)] == ['nist.status']
        assert [t.name for t in reg.list(max_tier=ToolTier.ANALYSE)] == ['nist.status', 'libs.echo']

    def test_namespace_filtering(self):
        reg = self._populated_registry()
        assert [t.name for t in reg.list(namespace='libs', max_tier=ToolTier.USER_ONLY)] == ['libs.echo', 'libs.export']
        assert [t.name for t in reg.list(namespace='nist', max_tier=ToolTier.USER_ONLY)] == ['nist.status', 'nist.build']
        assert [t.name for t in reg.mcp_tools(namespace='nist')] == ['nist.status']
        assert reg.list(namespace='icpms') == []
        with pytest.raises(ValueError):
            reg.list(namespace='xrd')  # type: ignore[arg-type]

    def test_invoke_validates_pydantic_input_and_output(self):
        reg = self._populated_registry()

        out = reg.invoke('libs.echo', {'text': 'Ce', 'repeat': 3})
        assert isinstance(out, EchoOut)
        assert out.result == 'CeCeCe'

        # Also accepts a BaseModel instance directly
        out2 = reg.invoke('libs.echo', EchoIn(text='Gd', repeat=2))
        assert out2 == EchoOut(result='GdGd')

        # Missing required input field fails Pydantic validation
        with pytest.raises(ValidationError):
            reg.invoke('libs.echo', {'repeat': 2})

        # Bad handler output fails output_model validation
        reg.register(
            'core.broken',
            tier=ToolTier.LOOK,
            description='Returns invalid output.',
            input_model=EmptyIn,
            output_model=StatusOut,
            handler=lambda _inp: {'wrong': 1},
        )
        with pytest.raises(ValidationError):
            reg.invoke('core.broken')

    def test_schemas_are_strict_json(self):
        reg = self._populated_registry()
        mcp_schemas = reg.schemas(max_tier=MCP_MAX_TIER)
        assert len(mcp_schemas) == 3
        encoded = json.dumps(mcp_schemas, allow_nan=False)
        decoded = json.loads(encoded)
        assert all(s['tier'] <= 2 for s in decoded)
        assert 'properties' in decoded[1]['input_schema']
        assert 'properties' in decoded[1]['output_schema']

    def test_registration_validation(self):
        reg = ToolRegistry()
        reg.register(
            'core.ok', tier=0, description='ok',
            input_model=EmptyIn, output_model=StatusOut,
            handler=lambda _i: StatusOut(ok=True),
        )
        with pytest.raises(ValueError):
            reg.register(
                'core.ok', tier=0, description='dup',
                input_model=EmptyIn, output_model=StatusOut,
                handler=lambda _i: StatusOut(ok=True),
            )
        with pytest.raises(ValueError):
            reg.register(
                '   ', tier=0, description='empty',
                input_model=EmptyIn, output_model=StatusOut,
                handler=lambda _i: StatusOut(ok=True),
            )
        for bad_tier in (-1, 4, True):
            with pytest.raises(ValueError):
                reg.register(
                    'core.badtier', tier=bad_tier, description='bad',
                    input_model=EmptyIn, output_model=StatusOut,
                    handler=lambda _i: StatusOut(ok=True),
                )
        with pytest.raises(ValueError):
            reg.register(
                'core.badns', tier=0, namespace='other', description='bad',  # type: ignore[arg-type]
                input_model=EmptyIn, output_model=StatusOut,
                handler=lambda _i: StatusOut(ok=True),
            )
        with pytest.raises(TypeError):
            reg.register(
                'core.badin', tier=0, description='bad',
                input_model=dict, output_model=StatusOut,  # type: ignore[arg-type]
                handler=lambda _i: StatusOut(ok=True),
            )
        with pytest.raises(TypeError):
            reg.register(
                'core.badout', tier=0, description='bad',
                input_model=EmptyIn, output_model=dict,  # type: ignore[arg-type]
                handler=lambda _i: StatusOut(ok=True),
            )


# --------------------------------------------------------------------------- #
# core/jobs.py
# --------------------------------------------------------------------------- #
class TestJobRunner:
    def test_submit_progress_wait_and_result(self):
        with JobRunner(max_workers=2) as runner:
            def work(progress, cancel_event):
                for i in range(1, 4):
                    progress(i, 3, f'step {i}')
                return {'answer': 42}

            jid = runner.submit(work, kind='test.work')
            final = runner.wait(jid, timeout=5.0)
            assert final.state == 'succeeded'
            assert final.done == 3 and final.total == 3
            assert final.error is None
            assert runner.result(jid) == {'answer': 42}
            json.dumps(final.to_dict(), allow_nan=False)

    def test_failed_job_captures_error(self):
        with JobRunner(max_workers=1) as runner:
            def boom(progress, cancel_event):
                raise ValueError('bad input')

            jid = runner.submit(boom, kind='test.fail')
            info = runner.wait(jid, timeout=5.0)
            assert info.state == 'failed'
            assert info.error == 'ValueError: bad input'
            with pytest.raises(RuntimeError, match='ValueError: bad input'):
                runner.result(jid)

    def test_mid_run_cancellation_via_cancel_event(self):
        started = threading.Event()
        with JobRunner(max_workers=1) as runner:
            def slow(progress, cancel_event):
                progress(0, 10, 'starting')
                started.set()
                cancel_event.wait(timeout=5.0)
                if cancel_event.is_set():
                    raise JobCancelled('stopped by user')
                return 'finished'

            jid = runner.submit(slow, kind='test.slow')
            assert started.wait(timeout=5.0)
            assert runner.cancel(jid) is True
            info = runner.wait(jid, timeout=5.0)
            assert info.state == 'cancelled'
            assert runner.cancel(jid) is False   # already terminal
            with pytest.raises(JobCancelled):
                runner.result(jid)

    def test_cancel_while_queued_prevents_execution(self):
        gate = threading.Event()
        entered_first = threading.Event()
        ran_second = threading.Event()

        with JobRunner(max_workers=1) as runner:
            def blocker(progress, cancel_event):
                entered_first.set()
                gate.wait(timeout=5.0)
                return 'done'

            def second(progress, cancel_event):
                ran_second.set()
                return 'should not run'

            j1 = runner.submit(blocker, kind='test.block')
            assert entered_first.wait(timeout=5.0)
            j2 = runner.submit(second, kind='test.queued')
            assert runner.cancel(j2) is True
            assert runner.status(j2).state == 'cancelled'
            gate.set()
            assert runner.wait(j1, timeout=5.0).state == 'succeeded'
            assert not ran_second.is_set()

    def test_wait_for_update_wakes_on_progress(self):
        allow_step2 = threading.Event()
        with JobRunner(max_workers=1) as runner:
            def two_step(progress, cancel_event):
                progress(1, 2, 'halfway')
                allow_step2.wait(timeout=5.0)
                progress(2, 2, 'done')
                return 'ok'

            jid = runner.submit(two_step)
            snap = runner.status(jid)
            while snap.done < 1 and snap.state not in ('succeeded', 'failed', 'cancelled'):
                snap = runner.wait_for_update(jid, after_seq=snap.seq, timeout=5.0)
            assert snap.done == 1
            assert snap.message == 'halfway'
            allow_step2.set()
            final = runner.wait(jid, timeout=5.0)
            assert final.state == 'succeeded'

    def test_max_history_evicts_oldest_finished_jobs_only(self):
        with JobRunner(max_workers=1, max_history=2) as runner:
            ids = []
            for i in range(4):
                jid = runner.submit(lambda p, c, n=i: n, job_id=f'j{i}')
                runner.wait(jid, timeout=5.0)
                ids.append(jid)
            remaining = [j.job_id for j in runner.list_jobs()]
            assert remaining == ['j2', 'j3']
            with pytest.raises(KeyError):
                runner.status('j0')

    def test_validation_and_shutdown(self):
        with pytest.raises(ValueError):
            JobRunner(max_workers=0)
        with pytest.raises(ValueError):
            JobRunner(max_history=0)

        runner = JobRunner(max_workers=1)
        runner.shutdown()
        with pytest.raises(RuntimeError):
            runner.submit(lambda p, c: 1)


# --------------------------------------------------------------------------- #
# Cancellable run_study (direct + via JobRunner)
# --------------------------------------------------------------------------- #
def _write_mini_study(folder: Path) -> Path:
    for sample in ('s1', 's2'):
        for t, scale in ((300, 1.0), (350, 1.5), (400, 2.0)):
            y = 100.0 + sum(gaussian(WL, c, 20.0 * scale, sigma=0.03) for c in CE_LINES)
            write_tdms(folder / 'Ce' / sample / f'Ce_{sample}_{t}C.tdms', y, wl=WL)
    return folder


class TestCancellableStudy:
    def test_preset_cancel_event_stops_before_reading_even_without_progress(self, tmp_path, nist_db):
        cancel = threading.Event()
        cancel.set()
        with pytest.raises(StudyCancelled):
            run_study(
                tmp_path / 'does_not_even_exist',
                pattern='{element}/{sample}/*{temperature}*',
                db_path=nist_db,
                cancel_event=cancel,
            )

    def test_mid_study_cancellation_stops_early(self, tmp_path, nist_db):
        folder = _write_mini_study(tmp_path / 'data')
        cancel = threading.Event()
        seen_steps: list[tuple[int, int, str]] = []

        def on_progress(done: int, total: int, msg: str) -> None:
            seen_steps.append((done, total, msg))
            if len(seen_steps) >= 2:
                cancel.set()

        with pytest.raises(StudyCancelled):
            run_study(
                folder,
                pattern='{element}/{sample}/*{temperature}*',
                db_path=nist_db,
                progress=on_progress,
                cancel_event=cancel,
            )
        # Stopped right after step 2, well before the full study finished
        assert len(seen_steps) == 2
        assert seen_steps[-1][0] < seen_steps[-1][1]

    def test_study_runs_and_cancels_through_job_runner(self, tmp_path, nist_db):
        folder = _write_mini_study(tmp_path / 'data')
        store = SessionStore()

        with JobRunner(max_workers=1) as runner:
            # 1. Full run to completion: worker stores StudyResult in SessionStore and returns only
            #    the study_id so JobRunner never retains heavy results outside the store's budget.
            def _study_job(progress, cancel):
                res = run_study(
                    folder,
                    pattern='{element}/{sample}/*{temperature}*',
                    db_path=nist_db,
                    scatter=False,
                    progress=progress,
                    cancel_event=cancel,
                )
                return store.put_study(res, source=folder)

            jid_ok = runner.submit(_study_job, kind='libs.study')
            info_ok = runner.wait(jid_ok, timeout=15.0)
            assert info_ok.state == 'succeeded'
            assert info_ok.done == info_ok.total and info_ok.total > 0
            study_id = runner.result(jid_ok)
            assert isinstance(study_id, str)
            assert isinstance(store.get_study(study_id), StudyResult)

            # 2. Mid-run cancellation through JobRunner.cancel()
            step_hit = threading.Event()
            release_step = threading.Event()

            def cancellable_study(progress, cancel):
                def hooked(done, total, msg):
                    progress(done, total, msg)
                    if done == 1:
                        step_hit.set()
                        release_step.wait(timeout=5.0)

                return run_study(
                    folder,
                    pattern='{element}/{sample}/*{temperature}*',
                    db_path=nist_db,
                    progress=hooked,
                    cancel_event=cancel,
                )

            jid_cancel = runner.submit(cancellable_study, kind='libs.study')
            assert step_hit.wait(timeout=10.0)
            assert runner.cancel(jid_cancel) is True
            release_step.set()
            info_cancel = runner.wait(jid_cancel, timeout=10.0)
            assert info_cancel.state == 'cancelled'
            with pytest.raises(JobCancelled):
                runner.result(jid_cancel)


# --------------------------------------------------------------------------- #
# Architecture boundary (CLAUDE.md rule)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('module', [tools_mod, jobs_mod])
def test_core_modules_have_no_forbidden_imports(module):
    '''core/ must never import FastAPI, MCP, Streamlit, or matplotlib.'''
    forbidden = {'fastapi', 'mcp', 'streamlit', 'matplotlib'}
    tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split('.')[0])
    assert imported.isdisjoint(forbidden)
