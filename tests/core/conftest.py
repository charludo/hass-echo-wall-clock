"""The core must not import Home Assistant: it is loaded under a stand-in package,
so the real `__init__` (which does) never runs."""

import sys
import types
from pathlib import Path

package = types.ModuleType("echo_wall_clock")
package.__path__ = [
    str(Path(__file__).resolve().parents[2] / "custom_components" / "echo_wall_clock")
]
sys.modules["echo_wall_clock"] = package
