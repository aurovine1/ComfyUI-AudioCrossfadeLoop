import os
from pathlib import Path
import threading

_CACHE_LOCK = threading.Lock()
_PLUGIN_CACHE = {}
_DEFAULT_STATES = {}


def _resolve_inner_vst3(vst_path: str) -> str:
    """On Windows, fall back to the inner x86_64-win binary inside a .vst3 bundle if needed."""
    p = Path(vst_path)
    if p.is_dir() and p.suffix.lower() == ".vst3":
        inner = p / "Contents" / "x86_64-win" / p.name
        if inner.is_file():
            return str(inner)
    return vst_path


def load_cached_plugin(vst_path: str, plugin_name: str = ""):
    """Load a VST3 plugin once and keep it alive to prevent Windows DLL teardown crashes."""
    try:
        from pedalboard import load_plugin
    except ImportError as exc:
        raise ImportError(
            "pedalboard is required for VST3 nodes. "
            "Install it with: pip install pedalboard"
        ) from exc

    clean_name = (plugin_name or "").strip()
    cache_key = (os.path.normcase(os.path.abspath(vst_path)), clean_name)

    with _CACHE_LOCK:
        plugin = _PLUGIN_CACHE.get(cache_key)
        if plugin is None:
            load_kwargs = {"plugin_name": clean_name} if clean_name else {}
            try:
                plugin = load_plugin(vst_path, **load_kwargs)
            except ImportError:
                inner = _resolve_inner_vst3(vst_path)
                if inner != vst_path:
                    plugin = load_plugin(inner, **load_kwargs)
                else:
                    raise
            _PLUGIN_CACHE[cache_key] = plugin
            try:
                _DEFAULT_STATES[cache_key] = plugin.raw_state
            except Exception:
                _DEFAULT_STATES[cache_key] = None
        else:
            # Restore clean default state so presets/overrides never bleed between nodes
            default_state = _DEFAULT_STATES.get(cache_key)
            if default_state is not None:
                try:
                    plugin.raw_state = default_state
                except Exception:
                    pass
            try:
                plugin.reset()
            except Exception:
                pass

        return plugin
