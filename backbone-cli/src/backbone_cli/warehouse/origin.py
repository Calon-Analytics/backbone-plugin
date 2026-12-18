"""Is ``backbone_runner`` the copy this package ships?

A repository can vendor its own ``backbone_runner`` and put it on PYTHONPATH, where it wins
over the installed copy. The commands that handle the Snowflake login ask this first, and it
answers without importing the package, so the other one's code does not run. It guards
against a mix-up, not an attacker: whoever sets PYTHONPATH can replace any module.
"""
import importlib.util
from pathlib import Path

RUNNER = "backbone_runner"
NOT_OURS = ("error: another backbone_runner is on PYTHONPATH, so the read-only guard would "
            "not be Backbone's. Unset PYTHONPATH and try again.")


def runner_is_ours() -> bool:
    spec = importlib.util.find_spec(RUNNER)
    if spec is None or spec.origin is None:
        return False
    ours = Path(__file__).resolve().parents[2] / RUNNER / "__init__.py"
    return Path(spec.origin).resolve() == ours
