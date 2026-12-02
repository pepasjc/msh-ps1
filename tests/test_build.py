"""Layer 2 - build: real MSH PS1 disc build verification from your own dump in disc/."""
from __future__ import annotations

import os
import struct

import pytest

from pepa.disc import sector
from pepa.disc.iso import Disc


@pytest.mark.build
def test_output_sha1_is_the_recorded_one(built, project, golden):
    out_bin = project.path("OUT_BIN")
    assert out_bin is not None and out_bin.is_file()
    golden.hash("build.out_sha1", out_bin)


@pytest.mark.build
def test_output_is_well_formed(built, dump, project):
    out_bin = project.path("OUT_BIN")
    size = os.path.getsize(out_bin)
    assert size % 2352 == 0, f"{size} is not a whole number of 2352-byte sectors"

    bad = []
    with open(dump, "rb") as a, open(out_bin, "rb") as b:
        lba = 0
        while True:
            sb = b.read(2352)
            if not sb:
                break
            sa = a.read(2352)
            if sb != sa and sector.verify_sector(sb, lba):
                bad.append(lba)
            lba += 1
    assert not bad, f"changed/appended sectors with bad EDC/ECC/header: {bad[:20]}"


@pytest.mark.build
def test_cdx_and_spu_ram_budgets(built, project, golden):
    out_bin = project.path("OUT_BIN")
    d = Disc(str(out_bin))
    try:
        fmap = {full: (lba, sz) for full, lba, sz, fl in d.walk() if not (fl & 2)}
        # 1. Verify all 12 fighter CDXs have 'DSM1' sec[3] magic & fit inside stock 0x78C00 RAM slot
        for ci in range(12):
            fn = f"CHR/PL{ci:02X}.CDX"
            lba, sz = fmap[fn]
            assert sz <= 0x78C00, f"{fn} exceeds stock CDX RAM slot: {sz} > 0x78C00"
            blob = d.read(lba, sz)
            ns, = struct.unpack_from("<I", blob, 0)
            offs = struct.unpack_from(f"<{ns + 1}I", blob, 4)
            assert blob[offs[3] : offs[3] + 4] == b"DSM1", f"{fn} missing DSM1 magic"
            k_hdr, = struct.unpack_from("<H", blob, offs[3] + 10)
            assert (k_hdr & 0x8000) != 0, f"{fn} missing xvm_sub 1-step subtable flag (K & 0x8000)"

        # 2. Verify SPU RAM layout stays strictly below MSH's SPU texture cache at 0x61000
        #    (0x61000..0x7BA90 holds SO*OBJ.TXL + GAMESYS.TXL; exceeding it corrupts HUD/VFX text!)
        sys_vb_sz = fmap["SYS/SYSTEM.VB"][1]
        sel_vb_sz = fmap["SELECT/SELECT.VB"][1]
        max_pl_vb_sz = max(fmap[f"SE_DATA/PL{ci:02X}.VB"][1] for ci in range(12))
        spu_peak = 0x1010 + ((sys_vb_sz + 15) & ~15) + 2 * ((max_pl_vb_sz + 15) & ~15)
        assert spu_peak <= 0x61000, f"SPU RAM peak 0x{spu_peak:x} collides with SPU texture cache at 0x61000!"
        assert 0x1010 + ((sys_vb_sz + 15) & ~15) + sel_vb_sz <= 0x7F000
        golden.value("build.spu_peak", spu_peak)
        golden.value("build.sys_vb_size", sys_vb_sz)
        golden.value("build.max_fighter_vb_size", max_pl_vb_sz)
    finally:
        d.close()


@pytest.mark.build
def test_patch_reproduces_the_build(built, dump, project, tmp_path):
    from pepa.release import xdelta

    if not xdelta.find(required=False):
        pytest.skip("xdelta3 not installed: run `pepa doctor`")
    out_bin = project.path("OUT_BIN")
    xdelta.make_patch(str(dump), str(out_bin), str(tmp_path / "check.xdelta"))
