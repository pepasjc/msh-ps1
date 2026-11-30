"""Reusable PS1 MODE2/2352 Form 1 EDC/ECC writer and ISO9660 directory updater."""
from __future__ import annotations
import struct

_edc_lut = []
for _i in range(256):
    _edc = _i
    for _ in range(8):
        _edc = (_edc >> 1) ^ (0xD8018001 if _edc & 1 else 0)
    _edc_lut.append(_edc)

_ecc_f = [0] * 256
_ecc_b = [0] * 256
for _i in range(256):
    _j = ((_i << 1) ^ (0x11D if _i & 0x80 else 0)) & 0xFF
    _ecc_f[_i] = _j
    _ecc_b[_i ^ _j] = _i


def edc_compute(data: bytes | bytearray) -> int:
    edc = 0
    for b in data:
        edc = (edc >> 8) ^ _edc_lut[(edc ^ b) & 0xFF]
    return edc


def ecc_block(src: bytearray, major_count: int, minor_count: int, major_mult: int, minor_inc: int) -> bytearray:
    size = major_count * minor_count
    dest = bytearray(major_count * 2)
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        a = b = 0
        for _ in range(minor_count):
            t = src[index]
            index += minor_inc
            if index >= size:
                index -= size
            a ^= t
            b ^= t
            a = _ecc_f[a]
        a = _ecc_b[_ecc_f[a] ^ b]
        dest[major] = a
        dest[major + major_count] = a ^ b
    return dest


def _bcd(v: int) -> int:
    return ((v // 10) << 4) | (v % 10)


def fix_sector_in_place(sec: bytearray) -> None:
    sec[2072:2076] = struct.pack("<I", edc_compute(sec[16:2072]))
    body = bytearray(4) + sec[16:2076]
    p = ecc_block(body, 86, 24, 2, 86)
    sec[2076:2076 + 172] = p
    q = ecc_block(body + p, 52, 43, 86, 88)
    sec[2248:2248 + 104] = q


def build_mode2_form1_sector(lba: int, payload2048: bytes, is_eof: bool = False) -> bytearray:
    sec = bytearray(2352)
    sec[0:12] = b"\x00\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff\x00"
    f_total = lba + 150
    sec[12] = _bcd(f_total // (75 * 60))
    sec[13] = _bcd((f_total // 75) % 60)
    sec[14] = _bcd(f_total % 75)
    sec[15] = 2
    submode = 0x89 if is_eof else 0x08
    sec[16:20] = bytes([0, 0, submode, 0])
    sec[20:24] = bytes([0, 0, submode, 0])
    sec[24:24 + 2048] = payload2048
    fix_sector_in_place(sec)
    return sec


def write_file_sectors(f, lba: int, data: bytes) -> int:
    nsec = (len(data) + 2047) // 2048
    f.seek(lba * 2352)
    for s in range(nsec):
        chunk = data[s * 2048:(s + 1) * 2048]
        if len(chunk) < 2048:
            chunk += bytes(2048 - len(chunk))
        f.write(build_mode2_form1_sector(lba + s, chunk, is_eof=(s == nsec - 1)))
    return nsec


def find_dir_lba(f, dir_name: str) -> tuple[int, int]:
    f.seek(16 * 2352 + 24 + 156)
    root_rec = f.read(34)
    r_lba, = struct.unpack_from("<I", root_rec, 2)
    r_sz, = struct.unpack_from("<I", root_rec, 10)
    if not dir_name:
        return r_lba, r_sz
    for si in range((r_sz + 2047) // 2048):
        f.seek((r_lba + si) * 2352 + 24)
        sec = f.read(2048)
        i = 0
        while i < 2048:
            l = sec[i]
            if l == 0:
                break
            nl = sec[i + 32]
            nm = sec[i + 33:i + 33 + nl].decode("ascii", "replace").split(";")[0]
            if nm == dir_name:
                return struct.unpack_from("<I", sec, i + 2)[0], struct.unpack_from("<I", sec, i + 10)[0]
            i += l
    raise RuntimeError(f"Directory {dir_name} not found")


def update_dir_entries(f, dir_lba: int, dir_sz: int, updates: dict[str, tuple[int, int]]) -> int:
    patched = 0
    for si in range((dir_sz + 2047) // 2048):
        sec_lba = dir_lba + si
        f.seek(sec_lba * 2352)
        raw = bytearray(f.read(2352))
        touched = False
        i = 0
        while i < 2048:
            l = raw[24 + i]
            if l == 0:
                break
            nl = raw[24 + i + 32]
            nm = raw[24 + i + 33:24 + i + 33 + nl].decode("ascii", "replace").split(";")[0]
            if nm in updates:
                new_lba, new_sz = updates[nm]
                struct.pack_into("<I", raw, 24 + i + 2, new_lba)
                struct.pack_into(">I", raw, 24 + i + 6, new_lba)
                struct.pack_into("<I", raw, 24 + i + 10, new_sz)
                struct.pack_into(">I", raw, 24 + i + 14, new_sz)
                touched = True
                patched += 1
            i += l
        if touched:
            fix_sector_in_place(raw)
            f.seek(sec_lba * 2352)
            f.write(raw)
    return patched
