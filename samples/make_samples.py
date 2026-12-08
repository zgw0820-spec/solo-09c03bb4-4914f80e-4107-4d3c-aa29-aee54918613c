#!/usr/bin/env python3
"""生成演示与测试用样库（确定性输出，可随时重新生成）。

- base.psf2      底库样例：U+4E00–U+4EFF 共 256 字，点阵两两不同
- patch.psf2     补字库样例：前 32 字位为 U+4E00–U+4E1F 的新点阵，其余为填充字
- shared.psf2    共享字位样例：若干字位点阵重复（10–13 同一组、20–21 同一组），
                 修补时相同点阵可共用字位，腾出空位
- legacy.psf2    旧修字台成品样例：同一字位的单字符别名用 0xFE 分隔（非标准旧约定），
                 标准读法会把 0xFE 当成序列起始而报“多字符序列”，
                 勾选“旧成品”后按旧格式可读；含重复点阵以演示共用字位
- seq.psf2       标准 PSF2 序列样例：第 0 字位含 0xFE 起始的双字符序列，
                 标准读法下必须被拒收
- truncated.psf2 截断样例：点阵数据中途被截断，用于验证拒收
- badmagic.psf2  坏魔数样例：魔数被改写，用于验证拒收
"""
from __future__ import annotations

import hashlib
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.psf2 import (  # noqa: E402
    GLYPH_BYTES,
    GLYPH_COUNT,
    HEADER_SIZE,
    PSF2_HAS_UNICODE_TABLE,
    PSF2_MAGIC,
    PSF2_VERSION,
    STARTSEQ,
    TERM,
    Psf2Font,
)

OUT = Path(__file__).resolve().parent


def bitmap(tag: str, index: int) -> bytes:
    return hashlib.sha256(f"{tag}-{index}".encode()).digest()


def make_base() -> bytes:
    chars = [chr(0x4E00 + i) for i in range(GLYPH_COUNT)]
    bitmaps = [bitmap("base", i) for i in range(GLYPH_COUNT)]
    assert len(set(bitmaps)) == GLYPH_COUNT
    return Psf2Font(bitmaps=bitmaps, pos_chars=[[c] for c in chars]).build()


def make_patch() -> bytes:
    chars = [chr(0x4E00 + i) for i in range(32)] + [chr(0x6000 + i) for i in range(224)]
    bitmaps = [bitmap("patch", i) for i in range(GLYPH_COUNT)]
    assert len(set(bitmaps)) == GLYPH_COUNT
    return Psf2Font(bitmaps=bitmaps, pos_chars=[[c] for c in chars]).build()


def make_shared() -> bytes:
    chars = [chr(0x4E00 + i) for i in range(GLYPH_COUNT)]
    bitmaps = [bitmap("shared", i) for i in range(GLYPH_COUNT)]
    # 10、11、12、13 号字位点阵相同；20、21 号字位点阵相同 → 可腾出 4 个字位
    for p in (11, 12, 13):
        bitmaps[p] = bitmaps[10]
    bitmaps[21] = bitmaps[20]
    return Psf2Font(bitmaps=bitmaps, pos_chars=[[c] for c in chars]).build()


def header() -> bytes:
    return PSF2_MAGIC + struct.pack(
        "<7I",
        PSF2_VERSION,
        HEADER_SIZE,
        PSF2_HAS_UNICODE_TABLE,
        GLYPH_COUNT,
        GLYPH_BYTES,
        16,
        16,
    )


def make_legacy() -> bytes:
    """旧修字台成品：0xFE 分隔同一字位内的单字符别名，0xFF 结束字位。

    第 0 字位承载两个别名（U+4E00 与私用区 U+E000），第 1 字位承载两个别名
    （U+4E01 与 U+E001），且第 2、3 字位与第 0、1 字位点阵重复以演示共用；
    第 255 字位为空位。
    """
    bitmaps = [bitmap("legacy", i) for i in range(GLYPH_COUNT)]
    bitmaps[2] = bitmaps[0]
    bitmaps[3] = bitmaps[1]
    pos_chars: list[list[str]] = [[] for _ in range(GLYPH_COUNT)]
    pos_chars[0] = [chr(0x4E00), chr(0xE000)]
    pos_chars[1] = [chr(0x4E01), chr(0xE001)]
    for p in range(4, GLYPH_COUNT - 1):
        pos_chars[p] = [chr(0x4E00 + p)]
    # 255 号字位留空

    table = bytearray()
    for glyph_idx in range(GLYPH_COUNT):
        entries = [ch.encode("utf-8") for ch in sorted(pos_chars[glyph_idx], key=ord)]
        table += b"\xfe".join(entries)
        table.append(TERM)
    return header() + b"".join(bitmaps) + bytes(table)


def make_seq() -> bytes:
    """标准 PSF2 序列样例：第 0 字位为 0xFE + 双字符序列，其余字位单字符映射。"""
    bitmaps = [bitmap("seq", i) for i in range(GLYPH_COUNT)]
    table = bytearray()
    # 第 0 字位：0xFE 起始的序列 U+4E00 U+4E01（标准 PSF2 的连字写法）
    table += bytes([STARTSEQ]) + chr(0x4E00).encode() + chr(0x4E01).encode() + bytes([TERM])
    for glyph_idx in range(1, GLYPH_COUNT):
        table += chr(0x4E00 + glyph_idx).encode()
        table.append(TERM)
    return header() + b"".join(bitmaps) + bytes(table)


def main() -> None:
    base = make_base()
    patch = make_patch()
    shared = make_shared()
    legacy = make_legacy()
    seq = make_seq()

    (OUT / "base.psf2").write_bytes(base)
    (OUT / "patch.psf2").write_bytes(patch)
    (OUT / "shared.psf2").write_bytes(shared)
    (OUT / "legacy.psf2").write_bytes(legacy)
    (OUT / "seq.psf2").write_bytes(seq)
    # 截断样例：文件在点阵数据中途被切断
    (OUT / "truncated.psf2").write_bytes(base[: 32 + 100 * 32 + 7])
    # 坏魔数样例
    (OUT / "badmagic.psf2").write_bytes(b"DEAD" + base[4:])

    for name in (
        "base.psf2",
        "patch.psf2",
        "shared.psf2",
        "legacy.psf2",
        "seq.psf2",
        "truncated.psf2",
        "badmagic.psf2",
    ):
        print(f"{name}: {(OUT / name).stat().st_size} 字节")


if __name__ == "__main__":
    main()
