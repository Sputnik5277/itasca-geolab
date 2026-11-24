"""Engine -> backend resolution must identify the product or refuse to guess.

The recipe layer receives nothing but the engine object. If resolution guesses
wrong, the recipe issues another product's keyword set and the exported figure
looks plausible while being wrong - the failure mode this whole plugin layer
exists to prevent. So the contract tested here is: identify when the signals
agree, return None when they disagree or when nothing identifies the product.

Run under the engine's real import conditions: every ``render_*.py`` puts only
``<repo>/src`` on sys.path, never the repository root.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC = REPO_ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from itasca_personal.plot_backend import backend_for_engine  # noqa: E402


class BareEngine:
    """A stand-in engine with no product identity, like a test double."""

    def command(self, command):
        return None


class StatedEngine(BareEngine):
    """An engine that states its product."""

    def __init__(self, product):
        self.product = product


@pytest.fixture
def fake_itasca():
    """Install a fake ``itasca`` module for the duration of one test."""
    created = []

    def _install(path, **attrs):
        module = types.ModuleType("itasca")
        module.__file__ = path
        module.command = lambda command: None
        for key, value in attrs.items():
            setattr(module, key, value)
        sys.modules["itasca"] = module
        created.append("itasca")
        return module

    yield _install
    for name in created:
        sys.modules.pop(name, None)


def test_plugins_load_with_only_src_on_path():
    """The registry must be reachable from the engine's sys.path, not just a checkout."""
    from itasca_personal.plot_backend import _plugin_registry

    registry = _plugin_registry()
    assert registry is not None, (
        "plugin registry unreachable with only <repo>/src on sys.path; "
        "render scripts add nothing else, so every case would fall back")
    assert "pfc3d" in registry.list_backends()


def test_engine_attribute_identifies_product():
    assert backend_for_engine(StatedEngine("pfc3d")).name == "pfc3d"
    assert backend_for_engine(StatedEngine("pfc2d")).name == "pfc2d"
    assert backend_for_engine(StatedEngine("flac3d")).name == "flac3d"


def test_itasca_module_path_identifies_product(fake_itasca):
    """The install layout is <root>/<product>/itasca/__init__.py - walk up to find it."""
    fake_itasca("D:/Program Files/Itasca/ItascaSoftware900/exe64/pfc2d/itasca/__init__.py")
    assert backend_for_engine(BareEngine()).name == "pfc2d"


def test_module_attribute_beats_path_when_both_agree(fake_itasca):
    fake_itasca("D:/x/pfc3d/itasca/__init__.py", product="pfc3d")
    assert backend_for_engine(BareEngine()).name == "pfc3d"


def test_disagreeing_signals_refuse_rather_than_pick(fake_itasca):
    """A wrong backend is worse than none, so disagreement must yield None."""
    fake_itasca("D:/x/pfc2d/itasca/__init__.py")
    assert backend_for_engine(StatedEngine("pfc3d")) is None


def test_no_signal_and_several_products_refuses():
    """With nothing identifying the product and >1 registered, do not guess."""
    assert backend_for_engine(BareEngine()) is None


def test_unknown_product_is_not_guessed():
    assert backend_for_engine(StatedEngine("massflow")) is None


def test_resolution_is_read_only():
    """Resolving must not touch the engine: it runs before any drawing."""
    calls = []

    class Watched(BareEngine):
        product = "pfc3d"

        def command(self, command):
            calls.append(command)

    backend_for_engine(Watched())
    assert calls == [], "resolution issued engine commands: %r" % (calls,)
