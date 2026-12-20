"""Containment for model-written failure modules (red team, Level 2).

Model-written Python is untrusted. Two layers:

1. **AST gate** (``check_source`` / ``load_module``): only imports of numpy,
   pandas, math and scipy.stats; no dunder names/attributes; no file, OS,
   network or dynamic-code builtins; no classes; capped source size and AST
   node count; exec with a reduced ``__builtins__`` and a guarded
   ``__import__``.
2. **Isolated runner** (``run_isolated``): the parent app process never
   executes model code. A spawned subprocess receives the source, applies the
   gate, runs the validation gate (``validation.validate_failure``) and the
   attack-damage simulation (``engine.cell_metrics``) for each real design,
   and returns plain dicts. The child runs in a fresh temp directory, with API
   keys scrubbed from its environment, CPU time limited, and a wall-clock
   timeout enforced by the parent, which kills the process on timeout. On
   POSIX systems other than macOS, address space is capped too: the cap is
   the address space already mapped (NumPy, pandas and scipy map far more
   virtual memory than they use) plus ``memory_mb`` extra, so the libraries'
   own mappings do not leave the child without headroom (macOS RLIMIT_AS is
   unreliable with the Accelerate/NumPy allocator).

The AST gate stops accidental file/network access and common escapes; the
subprocess and its limits are the real boundary for runaway loops and memory.
Network access is blocked only at the Python level (no socket/urllib imports,
scrubbed env); a hard network boundary would need an OS sandbox.
"""

from __future__ import annotations

import ast
import builtins
import math
import multiprocessing
import os
import shutil
import sys
import tempfile
import time
import types
from collections.abc import Mapping, Sequence

try:  # POSIX only; Windows has no ``resource`` module (limits are skipped there)
    import resource
except ImportError:  # pragma: no cover - exercised on Windows
    resource = None  # type: ignore[assignment]

import numpy as np

from experiment_flight_sim.engine import cell_metrics
from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.simulation import DESIGNS, REAL_DESIGNS
from experiment_flight_sim.validation import VALIDATION_SPEC, validate_failure

MAX_SOURCE_CHARS = 20_000
MAX_AST_NODES = 2_000
DEFAULT_RUN_TIMEOUT_S = 30.0
DEFAULT_MEMORY_MB = 1536

# Red-team-side gate check (validation.py stays the stats lead's file): after
# validate_failure passes, an attack must actually move a pass-rule metric at
# its default intensity, or it is sent back for a retry like any other failure.
MOVE_CHECK_RUNS = 50
MOVE_CHECK_METRICS = ("bias_pct", "false_positive_rate", "ci_coverage")
MOVE_TOLERANCE = 1e-6

ALLOWED_IMPORT_ROOTS = frozenset({"numpy", "pandas", "math"})
ALLOWED_SCIPY_MODULES = frozenset({"scipy", "scipy.stats"})

BANNED_NAMES = frozenset(
    {
        "open",
        "exec",
        "eval",
        "compile",
        "input",
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "breakpoint",
        "memoryview",
        "help",
        "exit",
        "quit",
    }
)

# Attributes that can read/write files, touch the network, run code, or reach
# outside the data. Attack modules only need array/DataFrame math.
BANNED_ATTRS = frozenset(
    {
        "read_csv",
        "read_pickle",
        "read_parquet",
        "read_json",
        "read_html",
        "read_sql",
        "read_sql_query",
        "read_sql_table",
        "read_excel",
        "read_table",
        "read_fwf",
        "read_clipboard",
        "read_orc",
        "read_feather",
        "read_hdf",
        "read_stata",
        "read_sas",
        "read_spss",
        "read_xml",
        "to_csv",
        "to_pickle",
        "to_parquet",
        "to_json",
        "to_html",
        "to_sql",
        "to_excel",
        "to_clipboard",
        "to_feather",
        "to_hdf",
        "to_orc",
        "to_xml",
        "save",
        "savez",
        "savez_compressed",
        "savetxt",
        "load",
        "loads",
        "loadtxt",
        "fromfile",
        "tofile",
        "memmap",
        "genfromtxt",
        "system",
        "popen",
        "query",
        "ctypeslib",
        "dump",
        "dumps",
        "io",
        "get_handle",
        "open_memmap",
        "npyio",
        "mmap",
        "urlopen",
    }
)

_SAFE_BUILTIN_NAMES = (
    "abs",
    "all",
    "any",
    "bool",
    "dict",
    "divmod",
    "enumerate",
    "filter",
    "float",
    "int",
    "isinstance",
    "issubclass",
    "len",
    "list",
    "map",
    "max",
    "min",
    "pow",
    "range",
    "round",
    "set",
    "sorted",
    "str",
    "sum",
    "tuple",
    "zip",
    "ArithmeticError",
    "AssertionError",
    "Exception",
    "FloatingPointError",
    "IndexError",
    "KeyError",
    "NotImplementedError",
    "OverflowError",
    "RuntimeError",
    "TypeError",
    "ValueError",
    "ZeroDivisionError",
)


class SandboxViolation(ValueError):
    """The module source is not allowed to run."""


def _import_allowed(module: str) -> bool:
    if not module:
        return False
    root = module.split(".", 1)[0]
    if root == "scipy":
        return module in ALLOWED_SCIPY_MODULES
    return root in ALLOWED_IMPORT_ROOTS


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
    """Guarded ``__import__`` for model modules: allowed roots only."""
    if level != 0 or not _import_allowed(name):
        raise ImportError(f"import of {name!r} is not allowed")
    if name == "scipy":
        for item in fromlist or ():
            if item != "stats":
                raise ImportError(f"from scipy import {item!r} is not allowed")
    return builtins.__import__(name, globals, locals, fromlist, level)


SAFE_BUILTINS: dict[str, object] = {
    name: getattr(builtins, name) for name in _SAFE_BUILTIN_NAMES
}
SAFE_BUILTINS["__import__"] = _safe_import


class _Checker(ast.NodeVisitor):
    def __init__(self) -> None:
        self.errors: list[str] = []

    def _fail(self, node: ast.AST, message: str) -> None:
        line = getattr(node, "lineno", "?")
        self.errors.append(f"line {line}: {message}")

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if not _import_allowed(alias.name):
                self._fail(node, f"import of {alias.name!r} is not allowed")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level:
            self._fail(node, "relative imports are not allowed")
        elif not node.module or not _import_allowed(node.module):
            self._fail(node, f"import from {node.module!r} is not allowed")
        elif node.module == "scipy":
            for alias in node.names:
                if alias.name != "stats":
                    self._fail(node, f"from scipy import {alias.name!r} is not allowed")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if "__" in node.id:
            self._fail(node, f"name {node.id!r} uses dunder access, which is not allowed")
        elif node.id in BANNED_NAMES:
            self._fail(node, f"use of {node.id!r} is not allowed")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if "__" in node.attr:
            self._fail(node, f"attribute {node.attr!r} uses dunder access, which is not allowed")
        elif node.attr in BANNED_ATTRS:
            self._fail(node, f"attribute {node.attr!r} is not allowed")
        self.generic_visit(node)

    def visit_arg(self, node: ast.arg) -> None:
        if "__" in node.arg:
            self._fail(node, f"parameter {node.arg!r} uses a dunder name")
        self.generic_visit(node)

    def _visit_named(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        if "__" in node.name:
            self._fail(node, f"name {node.name!r} uses a dunder name")
        self.generic_visit(node)

    visit_FunctionDef = _visit_named
    visit_AsyncFunctionDef = _visit_named

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._fail(node, "classes are not allowed; write plain functions")

    def visit_Global(self, node: ast.Global) -> None:
        self._fail(node, "global statements are not allowed")

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        self._fail(node, "nonlocal statements are not allowed")


def check_source(source: str) -> ast.Module:
    """Parse and AST-check model source; raise SandboxViolation on any issue."""
    if not isinstance(source, str):
        raise SandboxViolation("module source must be a string")
    if len(source) > MAX_SOURCE_CHARS:
        raise SandboxViolation(
            f"module source is {len(source)} chars; the limit is {MAX_SOURCE_CHARS}"
        )
    try:
        tree = ast.parse(source, filename="<redteam:attack>")
    except SyntaxError as exc:
        raise SandboxViolation(f"syntax error: {exc.msg} (line {exc.lineno})") from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_AST_NODES:
        raise SandboxViolation(f"module is too complex (more than {MAX_AST_NODES} AST nodes)")
    checker = _Checker()
    checker.visit(tree)
    if checker.errors:
        raise SandboxViolation("; ".join(checker.errors[:5]))
    return tree


def load_module(source: str, name: str = "redteam_attack") -> types.ModuleType:
    """AST-check, compile and exec model source into a fresh module."""
    tree = check_source(source)
    try:
        code = compile(tree, f"<redteam:{name}>", "exec")
    except (SyntaxError, ValueError) as exc:
        raise SandboxViolation(f"compile error: {exc}") from exc
    module = types.ModuleType(name)
    module.__dict__["__builtins__"] = dict(SAFE_BUILTINS)
    try:
        exec(code, module.__dict__)  # noqa: S102 - gated source in a reduced namespace
    except SandboxViolation:
        raise
    except Exception as exc:
        raise SandboxViolation(
            f"module failed while loading: {type(exc).__name__}: {exc}"
        ) from exc
    return module


def module_contract_error(module: types.ModuleType) -> str | None:
    """Missing pieces of the failure plug-in contract, or None if complete."""
    if not callable(getattr(module, "apply", None)):
        return "module must define apply(data, spec, rng)"
    key = getattr(module, "INTENSITY_KEY", None)
    if not isinstance(key, str) or not key.isidentifier():
        return "module must define INTENSITY_KEY as a spec key name (identifier string)"
    looks = getattr(module, "looks", None)
    if looks is not None and not callable(looks):
        return "looks must be a function looks(spec) -> list[int] when defined"
    return None


def _scrub_environ(environ: Mapping[str, str]) -> dict[str, str]:
    """Copy of ``environ`` without credentials (keys, tokens, secrets)."""
    cleaned: dict[str, str] = {}
    for key, value in environ.items():
        upper = key.upper()
        if upper.endswith(("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")):
            continue
        if "FIREWORKS" in upper or "OPENAI" in upper or "ANTHROPIC" in upper:
            continue
        cleaned[key] = value
    return cleaned


def _checks_error(checks: Mapping[str, bool]) -> str:
    failed = [name for name, ok in checks.items() if not ok]
    return "failed validation checks: " + ", ".join(failed) if failed else "validation failed"


def _metric_moved(before: float, after: float) -> bool:
    if math.isnan(before) or math.isnan(after):
        return math.isnan(before) != math.isnan(after)
    return abs(after - before) > MOVE_TOLERANCE


def _moves_results(
    module: types.ModuleType,
    design_module: types.ModuleType,
    seed: int,
    n_runs: int = MOVE_CHECK_RUNS,
) -> bool:
    """True if the attack changes a pass-rule metric at its default intensity.

    Runs the validation spec with and without the failure using the same RNG
    seed, so a module that leaves the data unchanged (or changes columns the
    estimator ignores) gives bit-identical metrics and fails this check.
    """
    spec = dict(VALIDATION_SPEC)
    baseline = cell_metrics(
        design_module, None, spec, n_runs, np.random.default_rng([seed, 101])
    )
    attacked = cell_metrics(
        design_module, module, spec, n_runs, np.random.default_rng([seed, 101])
    )
    return any(
        _metric_moved(float(baseline[key]), float(attacked[key]))
        for key in MOVE_CHECK_METRICS
    )


def _run_module_work(
    source: str,
    name: str,
    spec: Mapping[str, object],
    designs: Sequence[str],
    gate_design: str,
    n_runs: int,
    seed: int,
    attack_seed: int,
) -> dict:
    """Load the module, run the validation gate, then score it per design."""
    check_start = time.perf_counter()
    try:
        module = load_module(source, name)
    except SandboxViolation as exc:
        message = str(exc)
        loading_error = message.startswith(("module failed while loading", "module must"))
        status = "invalid" if loading_error else "violation"
        return {"status": status, "error": message}

    contract = module_contract_error(module)
    if contract is not None:
        return {"status": "invalid", "checks": {"contract": False}, "error": contract}

    real = [d for d in designs if d in REAL_DESIGNS]
    gate = REAL_DESIGNS.get(gate_design)
    if gate is None and real:
        gate = REAL_DESIGNS[real[0]]
    if gate is None:
        return {"status": "error", "error": "no real design available for the validation gate"}

    gate_result = validate_failure(module, gate, seed=seed)
    if not gate_result["passed"]:
        error = gate_result.get("error") or _checks_error(gate_result["checks"])
        return {
            "status": "invalid",
            "checks": gate_result["checks"],
            "error": error,
        }

    checks = {**gate_result["checks"]}
    try:
        moved = _moves_results(module, gate, seed)
    except Exception as exc:
        checks["moves_results"] = False
        return {
            "status": "invalid",
            "checks": checks,
            "error": (
                "attack failed at its default intensity: "
                f"{type(exc).__name__}: {exc}"
            ),
        }
    checks["moves_results"] = bool(moved)
    if not moved:
        return {
            "status": "invalid",
            "checks": checks,
            "error": (
                "moves_results: the attack does not change bias, false-positive "
                "rate or coverage at its default intensity"
            ),
        }

    check_seconds = round(time.perf_counter() - check_start, 3)
    score_start = time.perf_counter()
    full_spec = {**SIMULATION_DEFAULTS, **spec}
    rows: list[dict[str, object]] = []
    for design in real:
        design_module = REAL_DESIGNS[design]
        rng = np.random.default_rng([seed, DESIGNS.index(design), attack_seed])
        start = time.perf_counter()
        try:
            metrics = cell_metrics(design_module, module, full_spec, n_runs, rng)
            row: dict[str, object] = {
                "design": design,
                "n_runs": int(n_runs),
                "true_effect": metrics["true_effect"],
                "mean_estimate": round(float(metrics["mean_estimate"]), 6),
                "bias_pct": round(float(metrics["bias_pct"]), 2),
                "false_positive_rate": round(float(metrics["false_positive_rate"]), 4),
                "power": round(float(metrics["power"]), 4),
                "ci_coverage": round(float(metrics["ci_coverage"]), 4),
                "sd_estimate": round(float(metrics["sd_estimate"]), 6),
                "note": "",
            }
        except Exception as exc:  # attack can fail on a design/spec; report, don't crash
            row = {
                "design": design,
                "n_runs": int(n_runs),
                "true_effect": float(full_spec["true_effect"]),
                "mean_estimate": float("nan"),
                "bias_pct": float("nan"),
                "false_positive_rate": float("nan"),
                "power": float("nan"),
                "ci_coverage": float("nan"),
                "sd_estimate": float("nan"),
                "note": f"{type(exc).__name__}: {exc}",
            }
        row["runtime_s"] = round(time.perf_counter() - start, 2)
        rows.append(row)
    return {
        "status": "ok",
        "checks": checks,
        "rows": rows,
        "timings": {
            "check": check_seconds,
            "score": round(time.perf_counter() - score_start, 3),
        },
    }


def _current_vms_bytes() -> int | None:
    """This process's virtual address space from /proc, or None if unknown."""
    try:
        with open("/proc/self/status", encoding="ascii", errors="ignore") as handle:
            for line in handle:
                if line.startswith("VmSize:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _address_space_limit(memory_mb: int, current_vms_bytes: int | None = None) -> int:
    """RLIMIT_AS value: address space already mapped plus ``memory_mb`` extra.

    NumPy, pandas and scipy map far more virtual memory than they use, so an
    absolute cap of ``memory_mb`` left the 50,000-row user-level design with
    almost no headroom and failed with a spurious MemoryError. The cap is the
    libraries' own mapping plus the allowed extra.
    """
    extra = int(memory_mb) * 1024 * 1024
    if current_vms_bytes is None:
        return extra
    return int(current_vms_bytes) + extra


def _apply_limits(timeout_s: float, memory_mb: int) -> None:
    """Best-effort CPU and address-space limits for the child process."""
    if resource is None:
        return
    try:
        cpu = int(timeout_s) + 5
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    except (ValueError, OSError):
        pass
    if sys.platform != "darwin":
        try:
            limit = _address_space_limit(memory_mb, _current_vms_bytes())
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except (ValueError, OSError):
            pass


def _isolated_worker(
    conn,
    source: str,
    name: str,
    spec: Mapping[str, object],
    designs: Sequence[str],
    gate_design: str,
    n_runs: int,
    seed: int,
    attack_seed: int,
    timeout_s: float,
    memory_mb: int,
) -> None:
    """Subprocess entry point: no parent state, scrubbed env, temp cwd."""
    workdir = tempfile.mkdtemp(prefix="efs-redteam-")
    outcome: dict
    try:
        _apply_limits(timeout_s, memory_mb)
        os.chdir(workdir)
        outcome = _run_module_work(
            source, name, spec, designs, gate_design, n_runs, seed, attack_seed
        )
    except Exception as exc:
        outcome = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
    finally:
        try:
            os.chdir(tempfile.gettempdir())
            shutil.rmtree(workdir, ignore_errors=True)
        except Exception:
            pass
    try:
        conn.send(outcome)
    except Exception:
        pass
    finally:
        conn.close()


def _worker_entry(
    conn,
    source: str,
    name: str,
    spec: Mapping[str, object],
    designs: Sequence[str],
    gate_design: str,
    n_runs: int,
    seed: int,
    attack_seed: int,
    timeout_s: float,
    memory_mb: int,
) -> None:
    """Scrub credentials from the child's env, then run the isolated work."""
    cleaned = _scrub_environ(os.environ)
    os.environ.clear()
    os.environ.update(cleaned)
    _isolated_worker(
        conn,
        source,
        name,
        spec,
        designs,
        gate_design,
        n_runs,
        seed,
        attack_seed,
        timeout_s,
        memory_mb,
    )


def run_isolated(
    source: str,
    name: str,
    spec: Mapping[str, object],
    designs: Sequence[str],
    gate_design: str,
    n_runs: int,
    seed: int,
    attack_seed: int,
    *,
    timeout_s: float = DEFAULT_RUN_TIMEOUT_S,
    memory_mb: int = DEFAULT_MEMORY_MB,
) -> dict:
    """Gate, validate and score one model-written module in a spawned process.

    Returns a dict with ``status`` in {"ok", "invalid", "violation", "timeout",
    "crashed", "error"}; ``rows`` (one per real design) when ``status == "ok"``;
    and ``error``/``checks`` otherwise. Never raises for bad model code.
    """
    try:
        check_source(source)
    except SandboxViolation as exc:
        return {"status": "violation", "error": str(exc)}

    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    process = ctx.Process(
        target=_worker_entry,
        args=(
            child,
            source,
            name,
            dict(spec),
            list(designs),
            gate_design,
            int(n_runs),
            int(seed),
            int(attack_seed),
            float(timeout_s),
            int(memory_mb),
        ),
        daemon=True,
    )
    process.start()
    child.close()
    outcome = None
    try:
        if parent.poll(timeout_s):
            try:
                outcome = parent.recv()
            except EOFError:
                outcome = None
    finally:
        parent.close()
    if outcome is None:
        if process.is_alive():
            process.kill()
            process.join(1.0)
            return {
                "status": "timeout",
                "error": f"attack module exceeded the {timeout_s:g}s time limit",
            }
        process.join(1.0)
        return {
            "status": "crashed",
            "error": f"attack runner exited with code {process.exitcode}",
        }
    process.join(5.0)
    if process.is_alive():
        process.kill()
        process.join(1.0)
    return outcome
