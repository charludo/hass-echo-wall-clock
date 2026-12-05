"""The core must not import Home Assistant: it is loaded under a stand-in package,
so the real `__init__` (which does) never runs. The Home Assistant tests hand the
same modules to the integration as its `core`, so there is one copy of the core,
under one name."""

import importlib
import pkgutil
import sys
import types
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "echo_wall_clock"

package = types.ModuleType("echo_wall_clock")
package.__path__ = [str(PACKAGE)]
sys.modules.setdefault("echo_wall_clock", package)


def share_core(integration: str) -> None:
    core = importlib.import_module("echo_wall_clock.core")
    sys.modules[f"{integration}.core"] = core
    for module in pkgutil.iter_modules(core.__path__):
        name = f"core.{module.name}"
        sys.modules[f"{integration}.{name}"] = importlib.import_module(f"echo_wall_clock.{name}")
