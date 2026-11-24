"""Red-to-Green tests for Block 2 C++ plugin isolation, V9 ABI audit, toolchain & <=0.1% V&V brick."""
from __future__ import annotations

from pathlib import Path
import pytest

from itasca_personal.code import cpp_plugin_brick as brick


def test_stage_isolated_source_refuses_sdk_and_own_library(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "foo.h").write_text("// h", encoding="utf-8")
    (src / "foo.cpp").write_text("// cpp", encoding="utf-8")

    with pytest.raises(ValueError, match="isolated"):
        brick.stage_isolated_source(src, Path(r"D:\Program Files\Itasca\ItascaSoftware900\PluginFiles\bad"))
    with pytest.raises(ValueError, match="isolated"):
        brick.stage_isolated_source(src, Path(r"D:\CodexSidecars\itasca-mcp\own-library\bad"))

    dst = brick.stage_isolated_source(src, tmp_path / "work")
    assert (dst / "foo.h").is_file()
    assert (dst / "foo.cpp").is_file()


def test_audit_v9_cpp_abi_red_then_green(tmp_path: Path) -> None:
    bad = tmp_path / "legacy700"
    bad.mkdir()
    (bad / "ContactModelDBondrotation.h").write_text(
        """#pragma once
class ContactModelDBondrotation : public ContactModelMechanical {
    virtual double getEnergy(uint i) const;
    virtual UInt getMinorVersion() const;
    virtual DVect getForce(const IContactMechanical *) const;
};
""",
        encoding="utf-8",
    )
    (bad / "ContactModelDBondrotation.cpp").write_text(
        """#include "C:\\Program Files\\Itasca\\PFC700\\PluginFiles\\contactmodel\\example/version1.txt"
DVect ContactModelDBondrotation::getForce(const IContactMechanical *) const { return DVect(0.0); }
""",
        encoding="utf-8",
    )
    rep_bad = brick.audit_v9_cpp_abi(bad, plugin_kind="pfc_contactmodel")
    assert rep_bad.ok is False
    rules = {f.rule for f in rep_bad.findings}
    assert {
        "V9_CPP_HARDCODED_700_PATH",
        "V9_CPP_LEGACY_UINT_TYPE",
        "V9_CPP_GETFORCE_LEGACY_SIGNATURE",
        "V9_CPP_MISSING_ADD_TO_STORAGE",
        "V9_CPP_MISSING_MODEL_MOMENT",
        "V9_CPP_VERSION_TXT_MISSING_OR_OLD",
    }.issubset(rules)

    good = tmp_path / "migrated900"
    good.mkdir()
    (good / "version.txt").write_text(
        '#define MAJOR_VERSION     9\n#define MINOR_VERSION     1\n#define ORIGINAL_FILENAME "contactmodelmechanical3ddbondrotation009.dll"\n',
        encoding="utf-8",
    )
    (good / "ContactModelDBondrotation.h").write_text(
        """#pragma once
class ContactModelDBondrotation : public ContactModelMechanical {
    void addToStorage(poly::vector<ContactModelMechanical> *s, int ww = -1) override;
    double getEnergy(uint32 i) const override;
    uint32 getMinorVersion() const override;
    DVect getForce() const override;
    DAVect getModelMomentOn1() const override;
    DAVect getModelMomentOn2() const override;
};
""",
        encoding="utf-8",
    )
    (good / "ContactModelDBondrotation.cpp").write_text(
        """#include "version.txt"
void ContactModelDBondrotation::addToStorage(poly::vector<ContactModelMechanical> *s, int ww) { s->addToStorage<ContactModelDBondrotation>(*this, ww); }
DVect ContactModelDBondrotation::getForce() const { return DVect(0.0); }
DAVect ContactModelDBondrotation::getModelMomentOn1() const { return DAVect(0.0); }
DAVect ContactModelDBondrotation::getModelMomentOn2() const { return DAVect(0.0); }
""",
        encoding="utf-8",
    )
    rep_good = brick.audit_v9_cpp_abi(good, plugin_kind="pfc_contactmodel")
    assert rep_good.ok is True
    assert rep_good.findings == []


def test_detect_toolchain_and_missing_qt5_gate(tmp_path: Path) -> None:
    vcvars = tmp_path / "vcvars64.bat"
    vcvars.write_text("@echo off\n", encoding="utf-8")
    pf = tmp_path / "PluginFiles"
    (pf / "lib" / "exe64").mkdir(parents=True)
    (pf / "lib" / "exe64" / "base009.lib").write_bytes(b"lib")
    (pf / "lib" / "exe64" / "conmodel009.lib").write_bytes(b"lib")
    (pf / "lib" / "exe64" / "contactmodel3d009.lib").write_bytes(b"lib")

    st_flac = brick.detect_toolchain("flac3d_cmodel", vcvars_path=vcvars, pluginfiles_root=pf)
    assert st_flac.ready is True
    assert st_flac.missing == []

    st_pfc_noqt = brick.detect_toolchain("pfc_contactmodel", vcvars_path=vcvars, pluginfiles_root=pf, qt5_root=tmp_path / "noqt")
    assert st_pfc_noqt.ready is False
    assert "MISSING_QT5_SDK" in st_pfc_noqt.missing


def test_verify_single_element_analytical_gate() -> None:
    ok_res = brick.verify_single_element_analytical(-646575.0, -646410.16, max_rel_error_pct=0.1)
    assert ok_res.ok is True
    assert ok_res.rel_error_pct < 0.03

    bad_res = brick.verify_single_element_analytical(-647146.0, -646410.16, max_rel_error_pct=0.1)
    assert bad_res.ok is False
    assert bad_res.rel_error_pct > 0.1


def test_generate_msvc_build_bat(tmp_path: Path) -> None:
    bat = brick.generate_msvc_build_bat(
        tmp_path,
        plugin_kind="pfc_contactmodel",
        cpp_files=["ContactModelDBondrotation.cpp"],
        output_dll="contactmodelmechanical3ddbondrotation009.dll",
        extra_defines=["DBondrotation_LIB", "DIM=3"],
    )
    assert bat.is_file()
    txt = bat.read_text(encoding="utf-8")
    assert "vcvars64.bat" in txt
    assert "PluginFiles" in txt
    assert "contactmodel3d009.lib" in txt
    assert "base009.lib" in txt
    assert "contactmodelmechanical3ddbondrotation009.dll" in txt
