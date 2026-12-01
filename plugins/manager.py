"""Configuration-driven registration of the built-in plugins (#82). Nothing is imported until it is enabled."""

from dataclasses import dataclass
import importlib
import logging
from types import ModuleType

API_VERSION = 1
BUILT_IN = {
    "dental-measurement": "plugins.dental_measurement.plugin",
    "dental-panorama": "plugins.dental_panorama.plugin",
}
_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PluginStatus:
    id: str
    enabled: bool
    api_version: int | None
    reason: str = ""       # why it is off: "not_configured", "load_failed" or "version_mismatch"


class PluginManager:
    """One broken plugin turns itself off; Core and the other plugin keep running.

    This isolates start-up failures only. Both plugins share the API process, so it is not a sandbox.
    """

    def __init__(self, configured: tuple[str, ...] = ()):
        self._modules: dict[str, ModuleType] = {}
        self._status: dict[str, PluginStatus] = {}
        if set(configured) - set(BUILT_IN):
            _log.warning("Unknown plugin names in PACS_PLUGINS were ignored.")
        for name, path in BUILT_IN.items():
            self._status[name] = (self._load(name, path) if name in configured
                                  else PluginStatus(name, False, None, "not_configured"))

    def _load(self, name: str, path: str) -> PluginStatus:
        try:
            module = importlib.import_module(path)
            if module.PLUGIN_ID != name or module.API_VERSION != API_VERSION:
                return PluginStatus(name, False, None, "version_mismatch")
        except Exception:
            _log.exception("Plugin %s failed to load and was disabled.", name)
            return PluginStatus(name, False, None, "load_failed")
        self._modules[name] = module
        return PluginStatus(name, True, API_VERSION)

    def statuses(self) -> list[PluginStatus]:
        return list(self._status.values())

    def enabled(self, name: str) -> bool:
        return name in self._modules

    def any_enabled(self) -> bool:
        return bool(self._modules)
