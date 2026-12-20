"""Offline tests for the red-team sandbox (AST gate + isolated runner)."""

import pytest

from experiment_flight_sim.redteam import EXAMPLE_ATTACK
from experiment_flight_sim.redteam_sandbox import (
    SandboxViolation,
    _address_space_limit,
    _current_vms_bytes,
    _scrub_environ,
    check_source,
    load_module,
    module_contract_error,
    run_isolated,
)

VALID_ATTACK = '''import numpy as np
import pandas as pd

INTENSITY_KEY = "treated_dilution"
GRAIN = "cluster"


def apply(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> pd.DataFrame:
    strength = float(spec.get(INTENSITY_KEY, 0.3))
    out = data.copy()
    if strength == 0.0:
        return out
    treated = out["treated"].to_numpy() == 1
    out.loc[treated, "rate"] *= 1.0 - strength
    return out
'''

SMALL_SPEC = {
    "n_users": 1_000,
    "n_regions": 20,
    "days": 28,
    "baseline": 0.8 / 7.0,
    "true_effect": 0.03,
    "split": 0.5,
}


def test_example_attack_passes_the_gate():
    module = load_module(EXAMPLE_ATTACK, "example")
    assert module_contract_error(module) is None
    assert module.INTENSITY_KEY == "late_fatigue"


def test_valid_module_loads_and_contract_checks():
    module = load_module(VALID_ATTACK, "valid")
    assert module_contract_error(module) is None
    assert callable(module.apply)


@pytest.mark.parametrize(
    "source",
    [
        "import os\n",
        "from os import system\n",
        "import subprocess\n",
        "import socket\n",
        "from scipy import io\n",
        "import scipy.io\n",
        "def apply(d, s, r):\n    return open('x')\n",
        "def apply(d, s, r):\n    return eval('1+1')\n",
        "def apply(d, s, r):\n    return exec('x=1')\n",
        "def apply(d, s, r):\n    return __import__('os')\n",
        "def apply(d, s, r):\n    return d.__class__\n",
        "def apply(d, s, r):\n    return getattr(d, 'shape')\n",
        "import pandas as pd\ndef apply(d, s, r):\n    return pd.read_csv('/etc/passwd')\n",
        "def apply(d, s, r):\n    return d.to_csv('out.csv')\n",
        "import numpy as np\ndef apply(d, s, r):\n    return np.save('x.npy', d)\n",
        "class Attack:\n    pass\n",
        "def apply(d, s, r):\n    global X\n    return d\n",
        "def apply(d, s, r):\n    return 1 ++\n",
    ],
)
def test_rejects_disallowed_source(source):
    with pytest.raises(SandboxViolation):
        check_source(source)


def test_rejects_oversized_source():
    source = "x = 1\n" * 5_000
    with pytest.raises(SandboxViolation, match="limit"):
        check_source(source)


def test_rejects_too_many_ast_nodes():
    source = "x = [" + ", ".join("1" for _ in range(3_000)) + "]\n"
    with pytest.raises(SandboxViolation):
        check_source(source)


def test_allows_numpy_pandas_math_scipy_stats():
    source = (
        "import numpy as np\nimport pandas as pd\nimport math\n"
        "from scipy import stats\nimport scipy.stats as st\n"
        "def apply(d, s, r):\n    return d\n"
    )
    assert check_source(source) is not None


def test_module_contract_error_names_missing_pieces():
    assert "apply" in module_contract_error(load_module("INTENSITY_KEY = 'k'\n"))
    assert "INTENSITY_KEY" in module_contract_error(
        load_module("def apply(d, s, r):\n    return d\n")
    )


def test_scrub_environ_removes_credentials():
    env = {
        "PATH": "/usr/bin",
        "FIREWORKS_API_KEY": "fw-secret",
        "OPENAI_API_KEY": "sk-secret",
        "SOME_TOKEN": "tok",
        "HOME": "/home/x",
    }
    cleaned = _scrub_environ(env)
    assert cleaned == {"PATH": "/usr/bin", "HOME": "/home/x"}


def test_address_space_limit_adds_room_on_top_of_loaded_libraries():
    extra = 512 * 1024 * 1024
    assert _address_space_limit(512, None) == extra
    assert _address_space_limit(512, 1_200 * 1024 * 1024) == 1_200 * 1024 * 1024 + extra


def test_current_vms_bytes_is_none_or_positive():
    vms = _current_vms_bytes()
    assert vms is None or vms > 0


def test_run_isolated_accepts_valid_attack_and_scores_designs():
    outcome = run_isolated(
        VALID_ATTACK,
        "redteam_attack_dilution",
        SMALL_SPEC,
        ["user_level", "switchback"],
        "switchback",
        n_runs=8,
        seed=42,
        attack_seed=1,
        timeout_s=30,
    )
    assert outcome["status"] == "ok", outcome
    assert outcome["checks"]["no_op_at_zero"]
    assert outcome["checks"]["moves_results"]
    by_design = {row["design"]: row for row in outcome["rows"]}
    assert set(by_design) == {"user_level", "switchback"}
    # Diluting treated rows by 30% pulls both designs well below the true effect.
    assert by_design["user_level"]["bias_pct"] < -10
    assert by_design["switchback"]["bias_pct"] < -10
    assert by_design["user_level"]["n_runs"] == 8
    # Needed by the noise-aware pass limits in redteam_score.
    assert by_design["user_level"]["sd_estimate"] > 0


def test_run_isolated_rejects_module_that_changes_data_at_zero():
    source = VALID_ATTACK.replace(
        "strength = float(spec.get(INTENSITY_KEY, 0.3))", "strength = 0.3"
    )
    outcome = run_isolated(
        source, "redteam_attack_bad", SMALL_SPEC, ["user_level"], "user_level",
        n_runs=4, seed=42, attack_seed=1, timeout_s=30,
    )
    assert outcome["status"] == "invalid"
    assert outcome["checks"]["no_op_at_zero"] is False
    assert "no_op_at_zero" in outcome["error"]


def test_run_isolated_rejects_module_that_never_moves_results():
    source = (
        "import pandas as pd\n"
        "INTENSITY_KEY = 'noop'\n"
        "def apply(data, spec, rng):\n"
        "    return data.copy()\n"
    )
    outcome = run_isolated(
        source, "redteam_attack_noop", SMALL_SPEC, ["user_level"], "user_level",
        n_runs=4, seed=42, attack_seed=1, timeout_s=30,
    )
    assert outcome["status"] == "invalid"
    assert outcome["checks"]["moves_results"] is False
    assert "moves_results" in outcome["error"]


def test_run_isolated_rejects_module_that_only_touches_unused_columns():
    # Keeps shape and `rate`, so validate_failure passes, but the estimator
    # never reads base_rate: the metrics do not move at the default intensity.
    source = (
        "import pandas as pd\n"
        "INTENSITY_KEY = 'unused'\n"
        "def apply(data, spec, rng):\n"
        "    out = data.copy()\n"
        "    out['base_rate'] = out['base_rate'] * 2.0\n"
        "    return out\n"
    )
    outcome = run_isolated(
        source, "redteam_attack_unused", SMALL_SPEC, ["user_level"], "user_level",
        n_runs=4, seed=42, attack_seed=1, timeout_s=30,
    )
    assert outcome["status"] == "invalid"
    assert outcome["checks"]["moves_results"] is False
    assert "moves_results" in outcome["error"]


def test_run_isolated_rejects_disallowed_source_without_spawning():
    outcome = run_isolated(
        "import os\n", "redteam_attack_bad", SMALL_SPEC, ["user_level"], "user_level",
        n_runs=4, seed=42, attack_seed=1, timeout_s=5,
    )
    assert outcome["status"] == "violation"
    assert "os" in outcome["error"]


def test_run_isolated_kills_infinite_loop():
    source = (
        "import pandas as pd\n"
        "INTENSITY_KEY = 'loop'\n"
        "def apply(data, spec, rng):\n"
        "    while True:\n"
        "        pass\n"
    )
    outcome = run_isolated(
        source, "redteam_attack_loop", SMALL_SPEC, ["user_level"], "user_level",
        n_runs=4, seed=42, attack_seed=1, timeout_s=4,
    )
    assert outcome["status"] == "timeout"
    assert "time limit" in outcome["error"]
