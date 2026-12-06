# language: Python 3.14, file: logic/parallel_eval.py, target: Zero-copy SoA Python 3.14 InterpreterPoolExecutor multi-core engine with ProcessPool fallback
from __future__ import annotations

import atexit
import os
import sys
import threading
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from concurrent.futures import Future

sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

LOGIC_DIR = Path(__file__).resolve().parent
if str(LOGIC_DIR) not in sys.path:
    sys.path.insert(0, str(LOGIC_DIR))

try:
    from concurrent.futures import InterpreterPoolExecutor
    HAS_INTERPRETER_POOL = True
except ImportError:
    InterpreterPoolExecutor = None  # type: ignore[assignment,misc]
    HAS_INTERPRETER_POOL = False

from dev import compile_dev_kernel  # noqa: E402
from dwrs import ATTR_VEC_LEN, DwrsEngine, decode_pos_mask  # noqa: E402
import fast_kernels as fk  # noqa: E402
from rust_bridge import (  # noqa: E402
    HAS_RUST_CORE,
    eval_groups_rust,
    eval_role_plans_rust,
    release_rust_workers,
)

_ROLE_NONE = 65535


class CancelToken:
    """Owner-bound cooperative cancellation token with zero-copy native AtomicU8 flag."""

    __slots__ = ("_evt", "_flag")

    def __init__(self) -> None:
        self._evt = threading.Event()
        self._flag = bytearray(1)

    def cancel(self) -> None:
        self._flag[0] = 1
        self._evt.set()

    @property
    def cancelled(self) -> bool:
        return self._flag[0] != 0 or self._evt.is_set()


@dataclass(frozen=True, slots=True)
class PlayerSlab:
    """Immutable contiguous Struct-of-Arrays binary snapshot of all loaded players (~96 bytes/player)."""

    source_key: str
    count: int
    max_row_id: int
    row_ids: array          # array('I') length count
    row_id_contiguous: bool # True iff row_ids[i] == i + 1 for all i
    row_id_to_idx: dict[int, int] | None  # only allocated when non-contiguous
    attr_buf: bytes         # count * 54
    pos_buf: bytes          # count * 14
    dev_buf: bytes          # count * 28 (<14h)
    age_known: bytes        # count * 1 (1 if age is not None else 0)
    dense_attr: bytes       # count * 1 (1 if all 54 attr bytes are non-zero)

    @classmethod
    def from_cursor(
        cls,
        source_key: str,
        count: int,
        rows_iter: Any,
    ) -> PlayerSlab:
        """Stream SQLite rows directly into pre-allocated SoA buffers with zero intermediate list copy."""
        cap = max(0, int(count))
        row_ids = array("I", [0]) * cap
        attr_ba = bytearray(cap * 54)
        pos_ba = bytearray(cap * 14)
        dev_ba = bytearray(cap * 28)
        age_ba = bytearray(cap)
        dense_ba = bytearray(cap)
        contiguous = True
        max_rid = 0
        n = 0

        for rid, age, avec, pvec, dblob in rows_iter:
            if n >= cap:
                # Rare dynamic growth if row count grew concurrently
                row_ids.append(0)
                attr_ba.extend(b"\x00" * 54)
                pos_ba.extend(b"\x00" * 14)
                dev_ba.extend(b"\x00" * 28)
                age_ba.append(0)
                dense_ba.append(0)
                cap += 1
            rid_i = int(rid)
            row_ids[n] = rid_i
            if rid_i > max_rid:
                max_rid = rid_i
            if rid_i != n + 1:
                contiguous = False
            ao = n * 54
            attr_ba[ao : ao + 54] = avec
            po = n * 14
            pos_ba[po : po + 14] = pvec
            do = n * 28
            dev_ba[do : do + 28] = dblob
            if age is not None:
                age_ba[n] = 1
            if 0 not in avec:
                dense_ba[n] = 1
            n += 1

        if n < cap:
            del row_ids[n:]
            del attr_ba[n * 54 :]
            del pos_ba[n * 14 :]
            del dev_ba[n * 28 :]
            del age_ba[n:]
            del dense_ba[n:]

        rid_map = None if contiguous else {int(row_ids[i]): i for i in range(n)}
        return cls(
            source_key=source_key,
            count=n,
            max_row_id=max_rid,
            row_ids=row_ids,
            row_id_contiguous=contiguous,
            row_id_to_idx=rid_map,
            attr_buf=bytes(attr_ba),
            pos_buf=bytes(pos_ba),
            dev_buf=bytes(dev_ba),
            age_known=bytes(age_ba),
            dense_attr=bytes(dense_ba),
        )

    @classmethod
    def from_sql_rows(
        cls,
        source_key: str,
        rows: list[tuple[int, int | None, bytes, bytes, bytes]],
    ) -> PlayerSlab:
        return cls.from_cursor(source_key, len(rows), rows)

    def row_id_to_index(self, row_id: int) -> int:
        if self.row_id_contiguous:
            idx = row_id - 1
            return idx if 0 <= idx < self.count else -1
        return self.row_id_to_idx.get(row_id, -1) if self.row_id_to_idx is not None else -1


def _build_engine_from_cfg(dwrs_cfg: dict[str, Any]) -> DwrsEngine:
    return DwrsEngine(
        LOGIC_DIR / "data" / "definitions_fm27.json",
        LOGIC_DIR / "data" / "harvestgreen-comparison.json",
        rating_mode=str(dwrs_cfg.get("rating_mode", "strict")),
        role_share=float(dwrs_cfg.get("role_share", 0.33)),
        gk_role_share=float(dwrs_cfg.get("gk_role_share", 0.20)),
        key_factor=float(dwrs_cfg.get("key_factor", 1.5)),
        preferable_factor=float(dwrs_cfg.get("preferable_factor", 1.2)),
        cutoff_pp=float(dwrs_cfg.get("cutoff_pp", 4.0)),
        include_hidden_hg=bool(dwrs_cfg.get("include_hidden_hg", True)),
        custom_weights=dwrs_cfg.get("custom_weights"),
        custom_curves=dwrs_cfg.get("custom_curves"),
        custom_role_mods=dwrs_cfg.get("custom_role_mods"),
        custom_role_weights=dwrs_cfg.get("custom_role_weights"),
        pos_familiarity_boost=float(dwrs_cfg.get("pos_familiarity_boost", 0.0)),
        pos_familiarity_scope=str(dwrs_cfg.get("pos_familiarity_scope", "both")),
        custom_role_familiarity=dwrs_cfg.get("custom_role_familiarity"),
        custom_synergies=dwrs_cfg.get("custom_synergies"),
    )


class ParallelEvaluator:
    """
    Full-core zero-copy parallel compute engine.
    - Python 3.14+: InterpreterPoolExecutor (per-interpreter independent GILs in ONE process,
      zero-copy memoryview read/write, zero OS child processes, ~3x lower RAM, ~80ms warm).
    - Python < 3.14: ProcessPoolExecutor spawn fallback.
    """

    def __init__(
        self,
        max_workers: int | None = None,
        *,
        idle_release_seconds: float = 2.5,
        on_idle_release: Any = None,
        prefer_rust: bool = True,
    ) -> None:
        cpu = os.cpu_count() or 4
        # Cap fallback Python sub-interpreters at 4; native Rust Rayon uses all hardware cores with 256KB stacks.
        default_workers = min(4, max(2, cpu // 2)) if cpu >= 4 else max(2, cpu)
        self.workers = max_workers if max_workers is not None else default_workers
        self._use_rust = bool(prefer_rust and HAS_RUST_CORE)
        self._use_interpreters = HAS_INTERPRETER_POOL
        self._state_lock = threading.Lock()
        self._pool: Any = None
        self._rust_warm: bool = False
        self._closed: bool = False
        self._warm_thread: threading.Thread | None = None
        self._warm_cancel = threading.Event()
        self._idle_seconds = max(0.0, float(idle_release_seconds))
        self._on_idle_release = on_idle_release
        self._idle_timer: threading.Timer | None = None
        self._active_calls = 0
        atexit.register(self.close)

    @property
    def backend_name(self) -> str:
        if self._use_rust:
            return "rust"
        return "subinterpreters" if self._use_interpreters else "processes"

    @staticmethod
    def _file_backed_main() -> bool:
        main_file = getattr(sys.modules.get("__main__"), "__file__", "") or ""
        return bool(main_file and main_file not in ("<stdin>", "<string>"))

    @staticmethod
    def spawn_supported() -> bool:
        if HAS_RUST_CORE or HAS_INTERPRETER_POOL:
            return True
        return ParallelEvaluator._file_backed_main()

    def _acquire_pool_active(self) -> Any:
        """Atomically acquire (or create) the worker pool and increment _active_calls under _state_lock."""
        with self._state_lock:
            if self._closed:
                raise RuntimeError("ParallelEvaluator is closed")
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            if self._pool is None:
                logic_str = str(LOGIC_DIR)
                cur_pp = os.environ.get("PYTHONPATH", "")
                if logic_str not in cur_pp.split(os.pathsep):
                    os.environ["PYTHONPATH"] = f"{logic_str}{os.pathsep}{cur_pp}" if cur_pp else logic_str
                if self._use_interpreters and InterpreterPoolExecutor is not None:
                    init_code = (
                        "import sys; sys.dont_write_bytecode = True; "
                        f"({logic_str!r} in sys.path) or sys.path.insert(0, {logic_str!r})"
                    )
                    self._pool = InterpreterPoolExecutor(
                        max_workers=self.workers,
                        initializer=exec,
                        initargs=(init_code,),
                    )
                else:
                    if not self._file_backed_main():
                        raise RuntimeError("Multiprocessing spawn requires a file-backed __main__ module")
                    from concurrent.futures import ProcessPoolExecutor
                    from multiprocessing import get_context
                    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
                    self._pool = ProcessPoolExecutor(
                        max_workers=self.workers,
                        mp_context=get_context("spawn"),
                    )
            self._active_calls += 1
            return self._pool

    def _release_active(self) -> None:
        with self._state_lock:
            self._active_calls = max(0, self._active_calls - 1)
        self._schedule_idle_release()

    def _ensure_pool(self) -> Any:
        with self._state_lock:
            if self._closed:
                raise RuntimeError("ParallelEvaluator is closed")
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            if self._pool is None:
                logic_str = str(LOGIC_DIR)
                cur_pp = os.environ.get("PYTHONPATH", "")
                if logic_str not in cur_pp.split(os.pathsep):
                    os.environ["PYTHONPATH"] = f"{logic_str}{os.pathsep}{cur_pp}" if cur_pp else logic_str
                if self._use_interpreters and InterpreterPoolExecutor is not None:
                    init_code = (
                        "import sys; sys.dont_write_bytecode = True; "
                        f"({logic_str!r} in sys.path) or sys.path.insert(0, {logic_str!r})"
                    )
                    self._pool = InterpreterPoolExecutor(
                        max_workers=self.workers,
                        initializer=exec,
                        initargs=(init_code,),
                    )
                else:
                    if not self._file_backed_main():
                        raise RuntimeError("Multiprocessing spawn requires a file-backed __main__ module")
                    from concurrent.futures import ProcessPoolExecutor
                    from multiprocessing import get_context
                    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
                    self._pool = ProcessPoolExecutor(
                        max_workers=self.workers,
                        mp_context=get_context("spawn"),
                    )
            return self._pool

    def _schedule_idle_release(self) -> None:
        if self._idle_seconds <= 0.0:
            return
        with self._state_lock:
            if self._closed or (self._pool is None and not self._rust_warm) or self._active_calls > 0:
                return
            if self._idle_timer is not None:
                self._idle_timer.cancel()

            def _reap() -> None:
                with self._state_lock:
                    if self._closed or self._active_calls > 0:
                        return
                    self._idle_timer = None
                if not self.release_if_idle():
                    return
                cb = self._on_idle_release
                if callable(cb):
                    try:
                        cb()
                    except Exception:
                        pass

            timer = threading.Timer(self._idle_seconds, _reap)
            timer.daemon = True
            timer.name = "fm27-ipe-idle-reaper"
            self._idle_timer = timer
            timer.start()

    def prewarm_async(self) -> None:
        """Warm fallback sub-interpreters with owner-bound cancellation; native Rust needs zero prewarm."""
        if self._use_rust:
            return
        with self._state_lock:
            if self._closed or self._pool is not None or self._warm_thread is not None or not self.spawn_supported():
                return
            cancel_evt = threading.Event()
            self._warm_cancel = cancel_evt

            def _warm() -> None:
                try:
                    if cancel_evt.is_set():
                        return
                    pool = self._ensure_pool()
                    futs: list[Future[Any]] = []
                    for i in range(self.workers):
                        if cancel_evt.is_set():
                            break
                        with self._state_lock:
                            if cancel_evt.is_set() or self._pool is not pool or self._closed:
                                break
                            futs.append(pool.submit(fk.run_noop, i))
                    for f in futs:
                        if cancel_evt.is_set():
                            f.cancel()
                            continue
                        f.result()
                except Exception:
                    pass
                finally:
                    with self._state_lock:
                        if self._warm_cancel is cancel_evt:
                            self._warm_thread = None

            t = threading.Thread(target=_warm, daemon=True, name="fm27-ipe-prewarm")
            self._warm_thread = t
            t.start()

    def release_if_idle(self) -> bool:
        """Shut down idle workers immediately if no computation is currently running."""
        with self._state_lock:
            if self._active_calls > 0:
                return False
            if self._pool is None and self._warm_thread is None and not self._rust_warm:
                if self._idle_timer is not None:
                    self._idle_timer.cancel()
                    self._idle_timer = None
                return False
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            self._warm_cancel.set()
            wt = self._warm_thread
            self._warm_thread = None
            pool = self._pool
            self._pool = None
            had_rust = self._rust_warm
            self._rust_warm = False
            if had_rust:
                # Release native Rayon workers while holding _state_lock so no new _enter_rust_call races.
                release_rust_workers()
        if wt is not None and wt is not threading.current_thread():
            wt.join(timeout=2.0)
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)
        return True

    def release_idle_workers(self) -> None:
        """Cancel any owner-bound warmup, then cleanly shut down idle workers to return RAM to the OS."""
        with self._state_lock:
            if self._active_calls > 0:
                return
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            self._warm_cancel.set()
            wt = self._warm_thread
            self._warm_thread = None
            pool = self._pool
            self._pool = None
            had_rust = self._rust_warm
            self._rust_warm = False
            if had_rust:
                release_rust_workers()
        if wt is not None and wt is not threading.current_thread():
            wt.join(timeout=5.0)
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)

    def close(self) -> None:
        try:
            atexit.unregister(self.close)
        except Exception:
            pass
        with self._state_lock:
            self._closed = True
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            self._warm_cancel.set()
            wt = self._warm_thread
            self._warm_thread = None
            pool = self._pool
            self._pool = None
            had_rust = self._rust_warm
            self._rust_warm = False
            can_release_rust = had_rust and self._active_calls == 0
            if can_release_rust:
                release_rust_workers()
        if wt is not None and wt is not threading.current_thread():
            wt.join(timeout=5.0)
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)

    def _run_futures(self, pool: Any, fn: Any, tasks: list[Any], cancel: CancelToken | None) -> list[Any]:
        from concurrent.futures import wait as _wait_futs

        futs: list[Future[Any]] = [pool.submit(fn, t) for t in tasks]
        try:
            results: list[Any] = []
            for f in futs:
                if cancel is not None and cancel.cancelled:
                    raise InterruptedError("Query cancelled")
                results.append(f.result())
            return results
        except BaseException:
            for rem in futs:
                rem.cancel()
            # Ensure every already-running task finishes before callers release shared memoryviews!
            _wait_futs(futs)
            raise

    def _enter_rust_call(self, will_spawn: bool) -> None:
        with self._state_lock:
            if self._closed:
                raise RuntimeError("ParallelEvaluator is closed")
            self._active_calls += 1
            if will_spawn:
                self._rust_warm = True
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None

    def _exit_rust_call(self) -> None:
        with self._state_lock:
            self._active_calls = max(0, self._active_calls - 1)
        self._schedule_idle_release()

    def compute_slab_plan_scores(
        self,
        slab: PlayerSlab,
        plan_specs: dict[int, tuple[Any, ...]],
        cancel: CancelToken | None = None,
    ) -> dict[int, array]:
        """
        Evaluate one or more unique compiled RolePlans across all N players in the SoA slab
        using zero-copy native Rust SIMD+Rayon (with sub-interpreter/process fallback).
        Returns {plan_idx: array('d')} indexed by row_id (1..max_row_id, -1.0 for None).
        """
        n = slab.count
        if n == 0 or not plan_specs:
            return {}
        if self._use_rust:
            self._enter_rust_call(will_spawn=(n * len(plan_specs) >= 96))
            try:
                return eval_role_plans_rust(slab, plan_specs, cancel=cancel)
            finally:
                self._exit_rust_call()
        if not self._use_interpreters and not self._file_backed_main():
            out_inline: dict[int, array] = {}
            for pidx, spec in plan_specs.items():
                if cancel is not None and cancel.cancelled:
                    raise InterruptedError("Query cancelled")
                _, raw_b = fk.run_role_slice_bytes((slab.attr_buf, slab.pos_buf, slab.dense_attr, 0, n, spec))
                vals = array("d")
                vals.frombytes(raw_b)
                if slab.row_id_contiguous:
                    arr = array("d", [-1.0])
                    arr.extend(vals)
                    out_inline[pidx] = arr
                else:
                    arr = array("d", [-1.0]) * (slab.max_row_id + 1)
                    rids = slab.row_ids
                    for i in range(n):
                        arr[rids[i]] = vals[i]
                    out_inline[pidx] = arr
            return out_inline
        pool = self._acquire_pool_active()
        w = min(self.workers, n)
        chunk = (n + w - 1) // w
        attr_mv = memoryview(slab.attr_buf)
        pos_mv = memoryview(slab.pos_buf)
        dense_mv = memoryview(slab.dense_attr)
        out_map: dict[int, array] = {}

        try:
            if self._use_interpreters:
                # Zero-copy direct write into disjoint slices of preallocated float64 buffers!
                raw_bufs: dict[int, bytearray] = {}
                raw_mvs: dict[int, memoryview] = {}
                tasks: list[tuple[Any, ...]] = []
                for pidx, spec in plan_specs.items():
                    ba = bytearray(n * 8)
                    mv = memoryview(ba)
                    raw_bufs[pidx] = ba
                    raw_mvs[pidx] = mv
                    for s in range(0, n, chunk):
                        tasks.append((attr_mv, pos_mv, dense_mv, mv, s, min(n, s + chunk), spec))
                try:
                    self._run_futures(pool, fk.run_role_slice, tasks, cancel)
                finally:
                    for mv in raw_mvs.values():
                        mv.release()
                for pidx, ba in raw_bufs.items():
                    vals = array("d")
                    vals.frombytes(ba)
                    if slab.row_id_contiguous:
                        arr = array("d", [-1.0])
                        arr.extend(vals)
                        out_map[pidx] = arr
                    else:
                        arr = array("d", [-1.0]) * (slab.max_row_id + 1)
                        rids = slab.row_ids
                        for i in range(n):
                            arr[rids[i]] = vals[i]
                        out_map[pidx] = arr
            else:
                for pidx, spec in plan_specs.items():
                    tasks_p = [(slab.attr_buf, slab.pos_buf, slab.dense_attr, s, min(n, s + chunk), spec) for s in range(0, n, chunk)]
                    parts = self._run_futures(pool, fk.run_role_slice_bytes, tasks_p, cancel)
                    parts.sort(key=lambda x: x[0])
                    vals = array("d")
                    for _, raw_b in parts:
                        vals.frombytes(raw_b)
                    if slab.row_id_contiguous:
                        arr = array("d", [-1.0])
                        arr.extend(vals)
                        out_map[pidx] = arr
                    else:
                        arr = array("d", [-1.0]) * (slab.max_row_id + 1)
                        rids = slab.row_ids
                        for i in range(n):
                            arr[rids[i]] = vals[i]
                        out_map[pidx] = arr
        finally:
            attr_mv.release()
            pos_mv.release()
            dense_mv.release()
            self._release_active()

        return out_map

    def compute_slab_groups(
        self,
        slab: PlayerSlab,
        target_indices: array | None,
        engine: DwrsEngine,
        dev_cfg: dict[str, Any],
        groups: set[str],
        min_pos_rating: int,
        cancel: CancelToken | None = None,
    ) -> tuple[array | None, array | None, array | None]:
        """
        Fused multi-core zero-copy SoA evaluation of any subset of:
        {"development", "position", "best_ip", "best_oop", "pure_ip", "pure_oop"}.
        Returns packed (dev_arr_f64_x3, pos_arr_u16_x2, sum_arr_u16_x8).
        """
        total = len(target_indices) if target_indices is not None else slab.count
        if total == 0 or not groups:
            return None, None, None

        if self._use_rust:
            self._enter_rust_call(will_spawn=(total >= 96))
            try:
                return eval_groups_rust(
                    slab,
                    target_indices,
                    engine,
                    dev_cfg,
                    groups,
                    min_pos_rating,
                    cancel=cancel,
                )
            finally:
                self._exit_rust_call()

        need_dev = "development" in groups
        need_pos = "position" in groups
        need_bip = "best_ip" in groups
        need_boop = "best_oop" in groups
        need_pip = "pure_ip" in groups
        need_poop = "pure_oop" in groups
        need_any_sum = need_bip or need_boop or need_pip or need_poop
        flags = (need_dev, need_pos, need_bip, need_boop, need_pip, need_poop)

        dev_kernel = compile_dev_kernel(dev_cfg) if need_dev else None
        summary_dispatch = engine.summary_dispatch if need_any_sum else None

        dev_ba = bytearray(total * 24) if need_dev else None
        pos_ba = bytearray(total * 4) if need_pos else None
        sum_ba = bytearray(total * 16) if need_any_sum else None

        attr_mv = memoryview(slab.attr_buf)
        pos_mv = memoryview(slab.pos_buf)
        dev_mv = memoryview(slab.dev_buf)
        age_mv = memoryview(slab.age_known)
        dense_mv = memoryview(slab.dense_attr)
        idx_bytes = target_indices.tobytes() if target_indices is not None else None
        idx_mv = memoryview(idx_bytes) if idx_bytes is not None else None
        out_dev_mv = memoryview(dev_ba) if dev_ba is not None else None
        out_pos_mv = memoryview(pos_ba) if pos_ba is not None else None
        out_sum_mv = memoryview(sum_ba) if sum_ba is not None else None

        try:
            if self._use_interpreters and total >= 64:
                pool = self._acquire_pool_active()
                try:
                    w = min(self.workers, total)
                    chunk = (total + w - 1) // w
                    tasks = [
                        (
                            attr_mv, pos_mv, dev_mv, age_mv, dense_mv, idx_mv,
                            out_dev_mv, out_pos_mv, out_sum_mv,
                            s, min(total, s + chunk), flags, min_pos_rating,
                            dev_kernel, summary_dispatch,
                        )
                        for s in range(0, total, chunk)
                    ]
                    self._run_futures(pool, fk.run_groups_slice, tasks, cancel)
                finally:
                    self._release_active()
            else:
                fk.run_groups_slice((
                    attr_mv, pos_mv, dev_mv, age_mv, dense_mv, idx_mv,
                    out_dev_mv, out_pos_mv, out_sum_mv,
                    0, total, flags, min_pos_rating,
                    dev_kernel, summary_dispatch,
                ))
        finally:
            attr_mv.release()
            pos_mv.release()
            dev_mv.release()
            age_mv.release()
            dense_mv.release()
            if idx_mv is not None:
                idx_mv.release()
            if out_dev_mv is not None:
                out_dev_mv.release()
            if out_pos_mv is not None:
                out_pos_mv.release()
            if out_sum_mv is not None:
                out_sum_mv.release()

        dev_arr: array | None = None
        if dev_ba is not None:
            dev_arr = array("d")
            dev_arr.frombytes(dev_ba)
        pos_arr: array | None = None
        if pos_ba is not None:
            pos_arr = array("H")
            pos_arr.frombytes(pos_ba)
        sum_arr: array | None = None
        if sum_ba is not None:
            sum_arr = array("H")
            sum_arr.frombytes(sum_ba)
        return dev_arr, pos_arr, sum_arr

    # Backward-compatible SQL batch adapters (now powered by zero-copy sub-interpreters!)
    def compute_sql_roles_batch(
        self,
        rows: list[tuple[int, bytes]],
        dwrs_cfg: dict[str, Any],
        role_ids: tuple[str, ...],
        max_row_id: int,
    ) -> dict[str, array]:
        n = len(rows)
        if n == 0 or not role_ids:
            return {}
        eng = _build_engine_from_cfg(dwrs_cfg)
        row_ids = array("I", [0]) * n
        attr_ba = bytearray(n * ATTR_VEC_LEN)
        dense_ba = bytearray(n)
        contiguous = True
        for i, (rid, vec) in enumerate(rows):
            rid_i = int(rid)
            row_ids[i] = rid_i
            if rid_i != i + 1:
                contiguous = False
            ao = i * ATTR_VEC_LEN
            attr_ba[ao : ao + ATTR_VEC_LEN] = vec
            if 0 not in vec:
                dense_ba[i] = 1
        slab = PlayerSlab(
            source_key="",
            count=n,
            max_row_id=max_row_id,
            row_ids=row_ids,
            row_id_contiguous=contiguous,
            row_id_to_idx=None if contiguous else {int(row_ids[i]): i for i in range(n)},
            attr_buf=bytes(attr_ba),
            pos_buf=b"",
            dev_buf=b"",
            age_known=b"",
            dense_attr=bytes(dense_ba),
        )
        r2p = eng.role_to_plan_idx
        specs = eng.plan_specs
        needed_plans: dict[int, tuple[Any, ...]] = {}
        for rid in role_ids:
            pidx = r2p.get(rid)
            if pidx is not None and pidx not in needed_plans:
                needed_plans[pidx] = specs[pidx]
        plan_arrays = self.compute_slab_plan_scores(slab, needed_plans)
        return {rid: plan_arrays[r2p[rid]] for rid in role_ids if rid in r2p}

    def compute_sql_groups_batch(
        self,
        rows: list[tuple[int, int | None, bytes, bytes, bytes]],
        dwrs_cfg: dict[str, Any],
        dev_cfg: dict[str, Any],
        groups: set[str],
    ) -> list[tuple[int, dict[str, Any]]]:
        n = len(rows)
        if n == 0 or not groups:
            return []
        eng = _build_engine_from_cfg(dwrs_cfg)
        slab = PlayerSlab.from_sql_rows("", rows)
        min_rating = int(dwrs_cfg.get("min_position_rating", 15))
        dev_arr, pos_arr, sum_arr = self.compute_slab_groups(slab, None, eng, dev_cfg, groups, min_rating)

        need_dev = "development" in groups
        need_pos = "position" in groups
        need_bip = "best_ip" in groups
        need_boop = "best_oop" in groups
        need_pip = "pure_ip" in groups
        need_poop = "pure_oop" in groups
        valid_roles = eng.valid_roles
        n_roles = len(valid_roles)
        rids = slab.row_ids
        age_known = slab.age_known

        results: list[tuple[int, dict[str, Any]]] = []
        for i in range(n):
            vals: dict[str, Any] = {}
            if need_dev and dev_arr is not None and age_known[i]:
                j3 = i * 3
                dp = dev_arr[j3]
                if dp >= 0.0:
                    vals["dev_pct"] = dp
                    vals["ga_dev_pct"] = dev_arr[j3 + 1]
                    vals["proj_ca"] = dev_arr[j3 + 2]
            if need_pos and pos_arr is not None:
                j2 = i * 2
                vals["positions"] = decode_pos_mask(pos_arr[j2])
                vals["is_gk"] = int(pos_arr[j2 + 1])
            if sum_arr is not None:
                j8 = i * 8
                if need_bip:
                    ri = sum_arr[j8]
                    vals["best_ip_role"] = valid_roles[ri] if ri < n_roles else ""
                    vals["best_ip_score"] = round(sum_arr[j8 + 1] * 0.1, 1) if ri < n_roles else 0.0
                if need_boop:
                    ri = sum_arr[j8 + 2]
                    vals["best_oop_role"] = valid_roles[ri] if ri < n_roles else ""
                    vals["best_oop_score"] = round(sum_arr[j8 + 3] * 0.1, 1) if ri < n_roles else 0.0
                if need_pip:
                    ri = sum_arr[j8 + 4]
                    vals["pure_ip_role"] = valid_roles[ri] if ri < n_roles else ""
                    vals["pure_ip_score"] = round(sum_arr[j8 + 5] * 0.1, 1) if ri < n_roles else 0.0
                if need_poop:
                    ri = sum_arr[j8 + 6]
                    vals["pure_oop_role"] = valid_roles[ri] if ri < n_roles else ""
                    vals["pure_oop_score"] = round(sum_arr[j8 + 7] * 0.1, 1) if ri < n_roles else 0.0
            if vals:
                results.append((int(rids[i]), vals))
        return results
