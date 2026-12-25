"""Time the main stages on real data, to find bottlenecks. Dev tool, not part of the package.

Usage (from the repo root, in the libs_viewer env):

    python scripts/profile_pipeline.py data/libs_data/Conference_Data
    python scripts/profile_pipeline.py DATA_FOLDER --manifest M.csv --study   # also run_study
    python scripts/profile_pipeline.py DATA_FOLDER --cprofile                # top functions

Flame graph with py-spy (pip install py-spy), which needs no code changes:

    py-spy record -o profile.svg -- python scripts/profile_pipeline.py DATA_FOLDER --repeat 5
    py-spy record --native -o profile.svg -- python scripts/profile_pipeline.py DATA_FOLDER

Only reads the data folder (raw .tdms files are never written).
"""

import argparse
import cProfile
import pstats
import time
from pathlib import Path

from libs_viewer.core.jobs import JobRunner
from libs_viewer.core.session import SessionStore, estimate_nbytes
from libs_viewer.libs import LoadLIBSData, detect_peaks, global_baseline
from libs_viewer.libs.inspect import describe_file, select_spectra, thin_minmax
from libs_viewer.nist import query as nist_query


def timed(label: str, fn, *args, **kwargs):
    t0 = time.perf_counter()
    out = fn(*args, **kwargs)
    print(f"  {label:<28}{time.perf_counter() - t0:8.3f} s")
    return out


def run_once(folder: Path, manifest: str | None, study: bool) -> None:
    data = timed("load .tdms files", LoadLIBSData, folder, recursive=True)
    nbytes = timed("estimate_nbytes (dataset)", estimate_nbytes, data)
    store = SessionStore()
    did = timed("store.put_dataset", store.put_dataset, data)
    timed("store.get_dataset", store.get_dataset, did)
    timed("store.stats", store.stats)
    print(f"  ({len(data)} files, ~{nbytes / 1e6:.1f} MB in memory)")

    if len(data) > 0:
        # Inspect-stage hot paths (representative file with the most stored spectra)
        largest_key = max(data, key=lambda k: data[k].spectra.shape[1])
        f = data[largest_key]
        wl = f.wavelengths
        print(f"  [inspect hot paths on {largest_key} ({f.spectra.shape[1]} spectra, {len(wl)} px)]")
        timed("describe_file", describe_file, f, key=largest_key)
        mean_y = timed("select_spectra (mean)", select_spectra, f, "mean")["Mean"]
        timed("select_spectra (locations)", select_spectra, f, "locations")
        shots = timed("select_spectra (single_shot)", select_spectra, f, "single_shot")
        timed("thin_minmax (all shots)",
              lambda: [thin_minmax(wl, y) for y in shots.values()])
        timed("global_baseline (snip)", global_baseline, wl, mean_y, method="snip")
        timed("global_baseline (airpls)", global_baseline, wl, mean_y, method="airpls")
        timed("detect_peaks", detect_peaks, wl, mean_y)
        try:
            from libs_viewer.api.binary import encode_float32_frame, thin_series
        except ImportError:
            print("  (binary frames skipped: needs the `api` extra)")
        else:
            corrected, baseline = global_baseline(wl, mean_y)
            timed("encode frame (mean)", encode_float32_frame, wl, {"Mean": mean_y})
            timed("encode frame (all shots)", encode_float32_frame, wl, shots)
            timed("encode frame (baseline)", encode_float32_frame, wl,
                  {"baseline:Mean": baseline, "corrected:Mean": corrected})
            timed("thin_series (all shots)", thin_series, wl, shots, 2000)

    if nist_query.database_info()["exists"]:
        timed("nist.elements", nist_query.elements)
        timed("nist.strong_lines (Ce)", nist_query.strong_lines, "Ce")

    # Tool registry binding & schema export (Chunk 2.5)
    from libs_viewer.core.tools import ToolTier
    from libs_viewer.tools import build_tool_registry
    reg = timed("build_tool_registry", build_tool_registry, store=store)
    timed("registry.schemas (all)", reg.schemas, max_tier=ToolTier.USER_ONLY)
    if len(data) > 0:
        timed("tool: libs.file_summary", reg.invoke, "libs.file_summary",
              {"dataset_id": did, "file_key": largest_key})
        timed("tool: libs.detect_peaks", reg.invoke, "libs.detect_peaks",
              {"dataset_id": did, "file_key": largest_key})

    if study:
        if manifest is None:
            raise SystemExit("--study needs --manifest")
        from libs_viewer.libs import run_study
        with JobRunner(max_workers=1) as runner:
            def _study_job(progress, cancel):
                res = run_study(folder, manifest=manifest, progress=progress, cancel_event=cancel)
                return store.put_study(res, source=folder)

            def _run_via_runner():
                jid = runner.submit(_study_job, kind="libs.study")
                runner.wait(jid)
                return runner.result(jid)

            sid = timed("run_study + store (JobRunner)", _run_via_runner)
        result = store.get_study(sid)
        study_nbytes = timed("estimate_nbytes (study)", estimate_nbytes, result)
        timed("result.to_zip", result.to_zip)
        print(f"  (study {sid[:8]} ~{study_nbytes / 1e6:.1f} MB in memory)")


def main() -> None:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("folder", type=Path, help="folder of .tdms files")
    p.add_argument("--manifest", help="manifest .csv/.xlsx for --study")
    p.add_argument("--study", action="store_true", help="also time run_study (needs --manifest)")
    p.add_argument("--repeat", type=int, default=1, help="run the stages N times")
    p.add_argument("--cprofile", action="store_true", help="print the 20 slowest functions")
    args = p.parse_args()

    profiler = cProfile.Profile() if args.cprofile else None
    for i in range(args.repeat):
        print(f"run {i + 1}/{args.repeat}")
        if profiler:
            profiler.enable()
        run_once(args.folder, args.manifest, args.study)
        if profiler:
            profiler.disable()

    if profiler:
        pstats.Stats(profiler).sort_stats("cumulative").print_stats(20)


if __name__ == "__main__":
    main()
