"""Family validation is driven by the product's plugin and fails closed for products other than pfc3d."""

from __future__ import annotations

import pytest

from itasca_personal import plot_backend
from itasca_personal import user_figure as uf


def test_pfc3d_families_equal_declared_tuple():
    assert uf.backend_verified_families("pfc3d") == uf.FAMILIES


def test_flac3d_verified_families_are_zone_only():
    assert uf.backend_verified_families("flac3d") == uf.FLAC3D_FAMILIES == ("zone",)
    assert set(uf.COLOR_BY["zone"]) == {"none", "displacement", "stress-zz"}
    assert "color" not in uf.COLOR_BY["zone"]


def test_3dec_declares_nothing_so_nothing_is_verified():
    assert uf.backend_verified_families("3dec") == ()


def test_registry_missing_fails_closed_for_other_products(monkeypatch):
    monkeypatch.setattr(plot_backend, "_plugin_registry", lambda: None)
    assert uf.backend_verified_families("pfc3d") == uf.FAMILIES
    assert uf.backend_verified_families("flac3d") == uf.FLAC3D_FAMILIES
    assert uf.backend_verified_families("pfc2d") == ()


def test_registry_error_fails_closed_for_other_products(monkeypatch):
    class Boom:
        def resolve(self, product):
            raise RuntimeError("broken plugin tree")

    monkeypatch.setattr(plot_backend, "_plugin_registry", lambda: Boom())
    assert uf.backend_verified_families("pfc3d") == uf.FAMILIES
    assert uf.backend_verified_families("flac3d") == uf.FLAC3D_FAMILIES
    assert uf.backend_verified_families("pfc2d") == ()


def test_plugin_declared_family_with_color_table_entry_is_admitted(monkeypatch):
    """A family the plugin declares and COLOR_BY knows is accepted even if it is not in FAMILIES."""

    class Backend:
        def item_keywords(self):
            return {"ball": 1, "zone": 1}

        def color_channels(self):
            return {"ball": 1, "zone": 1}

    class Registry:
        def resolve(self, product):
            return Backend()

    monkeypatch.setattr(plot_backend, "_plugin_registry", lambda: Registry())
    monkeypatch.setitem(uf.COLOR_BY, "zone", {"none": ""})
    assert uf.backend_verified_families("pfc3d") == ("ball", "zone")


def _items(*families):
    return {"items": [{"family": f} for f in families]}


def test_check_content_default_product_is_pfc3d_and_still_accepts_known_families():
    items, _title, _view = uf._check_content(_items("ball", "wall", "contact", "clump"))
    assert [i["family"] for i in items] == ["ball", "wall", "contact", "clump"]


@pytest.mark.parametrize("family", ["zone", "structure-beam", "facet", None, 3])
def test_check_content_rejects_family_outside_allowed(family):
    with pytest.raises(uf.FigureError) as ei:
        uf._check_content(_items(family))
    assert ei.value.code == "invalid_content"
    assert ei.value.details["allowed"] == list(uf.FAMILIES)


def test_check_content_flac3d_accepts_zone_and_rejects_pfc_families():
    items, _t, _v = uf._check_content({"items": [{"family": "zone", "color_by": "displacement"}]}, "flac3d")
    assert items == [{"family": "zone", "color_by": "displacement"}]
    with pytest.raises(uf.FigureError) as ei:
        uf._check_content(_items("ball"), "flac3d")
    assert ei.value.code == "invalid_content" and ei.value.details["allowed"] == ["zone"]


def test_check_content_rejects_every_family_for_3dec():
    with pytest.raises(uf.FigureError) as ei:
        uf._check_content(_items("zone"), "3dec")
    assert ei.value.code == "invalid_content" and ei.value.details["allowed"] == []


def test_unverified_products_excludes_verified_and_keeps_stable_order():
    out = uf.list_styles()["unverified_products"]
    assert out[:2] == ["3dec", "pfc2d"]
    assert "pfc3d" not in out and "flac3d" not in out
    assert len(out) == len(set(out))
