#!/usr/bin/env python3
"""独立读法核对下载成品（不 import 修字台自身的解析代码，自成一套 PSF2 读法）。

核对内容：
1. 成品按**标准 PSF2** 独立解析：同一字位的单字符别名直接相邻，0xFF 结束字位，
   0xFE 只可能是多字符序列起始——成品里不应出现任何 0xFE/序列或空项；
2. 成品中每个字符别名对应的点阵，等于本次修补的期望点阵
   （要换的字符取补字库点阵，其余取底库点阵）；
3. 锁定字位的点阵与底库原始点阵逐字节相同；
4. 成品与底库的字符集合一致，同一字位内各字符的点阵一致。

用法：
  python -I verify_download.py --product 成品.psf2 --base 底库.psf2 --patch 补字库.psf2 \
      --chars 一丁丂七 --locked 200,0xC7 [--base-legacy] [--patch-legacy]

退出码 0 表示全部核对通过，1 表示发现问题并逐条打印。
"""
from __future__ import annotations

import argparse
import struct
import sys

PSF2_MAGIC = b"\x72\xb5\x4a\x86"
HEADER_SIZE = 32
GLYPH_COUNT = 256
GLYPH_BYTES = 32
TERM = 0xFF
STARTSEQ = 0xFE


class VerifyError(Exception):
    pass


def read_psf2(path: str, *, legacy_alias: bool = False) -> dict:
    """独立 PSF2 读法：返回 {bitmaps, pos_chars, char_pos}。

    legacy_alias=False 时严格按标准 PSF2：0xFE 是序列起始，出现即报错；
    legacy_alias=True 时按旧修字台约定：0xFE 是同字位别名分隔符。
    """
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < HEADER_SIZE:
        raise VerifyError(f"{path}：文件头不足 {HEADER_SIZE} 字节（截断）")
    if data[:4] != PSF2_MAGIC:
        raise VerifyError(f"{path}：魔数不是 PSF2 的 72 B5 4A 86（坏魔数）")
    _, version, headersize, flags, length, charsize, height, width = struct.unpack_from(
        "<8I", data, 0
    )
    if (version, headersize, length, charsize, height, width) != (
        0,
        HEADER_SIZE,
        GLYPH_COUNT,
        GLYPH_BYTES,
        16,
        16,
    ):
        raise VerifyError(
            f"{path}：规格不符 version={version} headersize={headersize} "
            f"length={length} charsize={charsize} {width}x{height}"
        )
    if not (flags & 0x01):
        raise VerifyError(f"{path}：缺少 Unicode 映射表")
    glyph_end = headersize + length * charsize
    if len(data) < glyph_end:
        raise VerifyError(f"{path}：点阵数据不完整（截断）")
    bitmaps = [
        bytes(data[headersize + i * charsize : headersize + (i + 1) * charsize])
        for i in range(length)
    ]

    table = data[glyph_end:]
    pos_chars: list[list[str]] = []
    char_pos: dict[str, int] = {}
    p = 0
    for glyph_idx in range(GLYPH_COUNT):
        chars: list[str] = []
        terminated = False
        while not terminated:
            start = p
            while p < len(table) and table[p] not in (STARTSEQ, TERM):
                p += 1
            if p >= len(table):
                raise VerifyError(f"{path}：映射表在第 {glyph_idx} 字位处截断")
            raw = bytes(table[start:p])
            marker = table[p]
            p += 1

            if marker == STARTSEQ and not legacy_alias:
                raise VerifyError(
                    f"{path}：第 {glyph_idx} 字位出现 0xFE 序列标记，成品不应含多字符序列"
                )
            # legacy_alias=True 时 0xFE 是别名分隔符：raw 即上一个别名项，继续循环
            if marker == TERM and not raw:
                if not chars:
                    terminated = True  # 空位
                    break
                raise VerifyError(f"{path}：第 {glyph_idx} 字位映射表含空项")
            if not raw:
                # 旧格式下 0xFE 后的空项、或标准格式下不应出现的空项
                raise VerifyError(f"{path}：第 {glyph_idx} 字位映射表含空项")
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as e:
                raise VerifyError(f"{path}：第 {glyph_idx} 字位映射不是合法 UTF-8（{e.reason}）")
            # 标准写法里同一字位的多个单字符别名是相邻 UTF-8 项，逐码点拆开
            for alias in text:
                if alias in char_pos:
                    raise VerifyError(
                        f"{path}：字符 {alias!r}(U+{ord(alias):04X}) 同时映射到第 "
                        f"{char_pos[alias]} 和第 {glyph_idx} 字位"
                    )
                char_pos[alias] = glyph_idx
                chars.append(alias)
            if marker == TERM:
                terminated = True
        pos_chars.append(chars)

    # 成品必须是标准写法：映射表字节里不应残留 0xFE
    if not legacy_alias and STARTSEQ in table:
        raise VerifyError(f"{path}：成品映射表含 0xFE，不符合标准 PSF2 写法")
    return {"bitmaps": bitmaps, "pos_chars": pos_chars, "char_pos": char_pos}


def verify(
    product_path: str,
    base_path: str,
    patch_path: str,
    targets: set[str],
    locked: set[int],
    *,
    base_legacy: bool = False,
    patch_legacy: bool = False,
) -> list[str]:
    """返回问题列表，空列表表示核对通过。"""
    product = read_psf2(product_path)  # 成品始终按标准读法
    base = read_psf2(base_path, legacy_alias=base_legacy)
    patch = read_psf2(patch_path, legacy_alias=patch_legacy)
    problems: list[str] = []

    # 1) 锁定字位：成品点阵必须与底库原始点阵逐字节相同
    for pos in sorted(locked):
        if product["bitmaps"][pos] != base["bitmaps"][pos]:
            problems.append(f"锁定字位 {pos} 的点阵与底库原始点阵不一致")

    # 2) 字符集合与底库一致
    if set(product["char_pos"]) != set(base["char_pos"]):
        lost = set(base["char_pos"]) - set(product["char_pos"])
        extra = set(product["char_pos"]) - set(base["char_pos"])
        problems.append(f"成品字符集与底库不一致（丢失 {sorted(lost)}，多出 {sorted(extra)}）")

    # 3) 逐字符核对期望点阵
    for ch, base_pos in base["char_pos"].items():
        if ch in targets:
            if ch not in patch["char_pos"]:
                problems.append(f"补字库缺少目标字符 {ch!r}(U+{ord(ch):04X})")
                continue
            want = patch["bitmaps"][patch["char_pos"][ch]]
        else:
            want = base["bitmaps"][base_pos]
        new_pos = product["char_pos"].get(ch)
        if new_pos is None:
            problems.append(f"字符 {ch!r}(U+{ord(ch):04X}) 在成品中丢失")
        elif product["bitmaps"][new_pos] != want:
            problems.append(
                f"字符 {ch!r}(U+{ord(ch):04X}) 的成品点阵与期望点阵不符"
                f"（成品第 {new_pos} 字位）"
            )

    # 4) 同一字位内各字符的点阵必须一致（共用字位的基本约束）
    for pos, chars in enumerate(product["pos_chars"]):
        if len(chars) > 1:
            bm = product["bitmaps"][pos]
            for ch in chars:
                if product["bitmaps"][product["char_pos"][ch]] != bm:
                    problems.append(f"第 {pos} 字位的共用字符 {ch!r} 点阵不一致")
    return problems


def parse_locked(text: str) -> set[int]:
    positions: set[int] = set()
    for token in text.replace("，", ",").replace(" ", "").split(","):
        if not token:
            continue
        if "-" in token:
            a_s, b_s = token.split("-", 1)
            a, b = int(a_s, 0), int(b_s, 0)
        else:
            a = b = int(token, 0)
        if not (0 <= a <= 255 and 0 <= b <= 255):
            raise VerifyError(f"锁定字位 {token} 超出 0~255")
        positions.update(range(min(a, b), max(a, b) + 1))
    return positions


def main() -> int:
    ap = argparse.ArgumentParser(description="独立读法核对下载的 PSF2 成品")
    ap.add_argument("--product", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--patch", required=True)
    ap.add_argument("--chars", default="", help="本次要换的字符（直接连写）")
    ap.add_argument("--locked", default="", help="锁定字位，逗号分隔，支持 0x 与区间")
    ap.add_argument("--base-legacy", action="store_true", help="底库按旧成品格式（0xFE 分隔别名）读")
    ap.add_argument("--patch-legacy", action="store_true", help="补字库按旧成品格式读")
    args = ap.parse_args()

    targets = {ch for ch in args.chars if not ch.isspace() and ch not in ",，"}
    try:
        locked = parse_locked(args.locked)
        problems = verify(
            args.product,
            args.base,
            args.patch,
            targets,
            locked,
            base_legacy=args.base_legacy,
            patch_legacy=args.patch_legacy,
        )
    except VerifyError as e:
        print(f"核对失败：{e}")
        return 1

    if problems:
        print("核对发现问题：")
        for item in problems:
            print(f"  - {item}")
        return 1
    total = len(read_psf2(args.base, legacy_alias=args.base_legacy)["char_pos"])
    print(
        f"核对通过：成品按标准 PSF2 独立解析，{len(targets)} 个换字字符点阵取自补字库，"
        f"其余 {total - len(targets)} 个字符点阵与底库一致，"
        f"{len(locked)} 个锁定字位原始点阵未改动。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
