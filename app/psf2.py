"""PSF2 字库的解析与生成。

只接受如下规格的 PSF2：
- 版本 0，带 Unicode 映射表；
- 256 个字位；
- 16×16 点阵（每字 32 字节）；
- 单字符映射：映射表里每一项都恰好是一个 Unicode 字符
  （不收多字符序列/连字映射）。一个字位可以没有字符（空位），
  也可以承载多个字符（相同点阵共用字位），但同一个字符不允许
  同时出现在两个字位上。

映射表字节约定（与 kbd 的 psf2 实现一致，见 PSF2_SEPARATOR/PSF2_STARTSEQ）：
- 0xFF：一个字位映射表的结束符；同一字位的多个单字符别名直接相邻存放，
  别名之间没有任何分隔字节；
- 0xFE（PSF2_STARTSEQ）：序列起始标记，它之后到 0xFF 之间的若干字符
  共同组成一个多字符序列（连字）。本修字台只收单字符映射，遇到序列一律
  按“无效映射”拒收。

旧修字台成品误用 0xFE 作为同一字位内别名之间的分隔符。这类文件只有在
操作者于页面上明确勾选对应上传项为“旧成品”后，才会按旧约定读取
（``legacy_alias=True``）；默认一律按标准 PSF2 解析。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

PSF2_MAGIC = b"\x72\xb5\x4a\x86"          # 即小端 u32 0x864AB572
PSF2_VERSION = 0
PSF2_HAS_UNICODE_TABLE = 0x01
HEADER_SIZE = 32
GLYPH_COUNT = 256
GLYPH_WIDTH = 16
GLYPH_HEIGHT = 16
GLYPH_BYTES = (GLYPH_WIDTH // 8) * GLYPH_HEIGHT  # 32

TERM = 0xFF       # PSF2_SEPARATOR：一个字位映射表的结束符
STARTSEQ = 0xFE   # PSF2_STARTSEQ：标准 PSF2 的多字符序列起始标记
# 旧修字台把 0xFE 当作同一字位内多个别名的分隔符（非标准用法）
LEGACY_ALIAS_SEP = 0xFE


class FontFormatError(Exception):
    """字库格式错误。category 为中文分类：坏魔数 / 截断 / 无效映射 / 规格不符。"""

    def __init__(self, category: str, detail: str):
        self.category = category
        self.detail = detail
        super().__init__(f"{category}: {detail}")


@dataclass
class Psf2Font:
    """内存中的 PSF2 字库。

    bitmaps[p]   —— 第 p 字位的 32 字节点阵
    pos_chars[p] —— 映射到第 p 字位的字符列表（空列表 = 空位）
    char_pos     —— 字符 -> 字位（由 pos_chars 推导，保证一字符一字位）
    """

    bitmaps: list[bytes]
    pos_chars: list[list[str]]
    char_pos: dict[str, int] = field(init=False)

    def __post_init__(self) -> None:
        if len(self.bitmaps) != GLYPH_COUNT:
            raise ValueError(f"点阵数应为 {GLYPH_COUNT}，实际 {len(self.bitmaps)}")
        for i, bm in enumerate(self.bitmaps):
            if len(bm) != GLYPH_BYTES:
                raise ValueError(f"第 {i} 字位点阵应为 {GLYPH_BYTES} 字节，实际 {len(bm)}")
        if len(self.pos_chars) != GLYPH_COUNT:
            raise ValueError(f"字位数应为 {GLYPH_COUNT}，实际 {len(self.pos_chars)}")
        char_pos: dict[str, int] = {}
        for p, chars in enumerate(self.pos_chars):
            for ch in chars:
                if ch in char_pos:
                    raise ValueError(
                        f"字符 {ch!r}(U+{ord(ch):04X}) 同时映射到第 {char_pos[ch]} 和第 {p} 字位"
                    )
                char_pos[ch] = p
        self.char_pos = char_pos

    # ------------------------------------------------------------------ 解析
    @classmethod
    def parse(cls, data: bytes, name: str = "字库", *, legacy_alias: bool = False) -> "Psf2Font":
        """解析 PSF2 字库。

        legacy_alias=False（默认）：按标准 PSF2 解析，0xFE 是多字符序列
        起始标记，出现序列即按“无效映射”拒收。
        legacy_alias=True：仅用于操作者已确认的旧修字台成品，0xFE 按旧
        约定当作同一字位内单字符别名的分隔符读取。
        """
        if len(data) < HEADER_SIZE:
            raise FontFormatError(
                "截断", f"{name}：文件头不足 {HEADER_SIZE} 字节（实际 {len(data)} 字节）"
            )
        if data[:4] != PSF2_MAGIC:
            raise FontFormatError(
                "坏魔数",
                f"{name}：PSF2 魔数应为 72 B5 4A 86，实际为 {data[:4].hex(' ')}",
            )
        _, version, headersize, flags, length, charsize, height, width = struct.unpack_from(
            "<8I", data, 0
        )
        if version != PSF2_VERSION:
            raise FontFormatError(
                "规格不符", f"{name}：PSF2 版本号应为 {PSF2_VERSION}，实际为 {version}"
            )
        if headersize < HEADER_SIZE:
            raise FontFormatError(
                "规格不符", f"{name}：头部长度 {headersize} 小于 {HEADER_SIZE} 字节"
            )
        if length != GLYPH_COUNT:
            raise FontFormatError(
                "规格不符", f"{name}：字位数应为 {GLYPH_COUNT}，实际为 {length}"
            )
        if width != GLYPH_WIDTH or height != GLYPH_HEIGHT:
            raise FontFormatError(
                "规格不符",
                f"{name}：点阵应为 {GLYPH_WIDTH}×{GLYPH_HEIGHT}，实际为 {width}×{height}",
            )
        if charsize != GLYPH_BYTES:
            raise FontFormatError(
                "规格不符",
                f"{name}：16×16 点阵每字应为 {GLYPH_BYTES} 字节，实际为 {charsize}",
            )
        if not (flags & PSF2_HAS_UNICODE_TABLE):
            raise FontFormatError(
                "无效映射", f"{name}：缺少 Unicode 映射表（flags=0x{flags:08X}）"
            )
        glyph_end = headersize + length * charsize
        if len(data) < glyph_end:
            raise FontFormatError(
                "截断",
                f"{name}：点阵数据应到第 {glyph_end} 字节，文件只有 {len(data)} 字节",
            )
        bitmaps = [
            bytes(data[headersize + i * charsize : headersize + (i + 1) * charsize])
            for i in range(length)
        ]
        table = data[glyph_end:]
        if legacy_alias:
            pos_chars = cls._parse_legacy_alias_table(table, name)
        else:
            pos_chars = cls._parse_standard_table(table, name)
        return cls(bitmaps=bitmaps, pos_chars=pos_chars)

    @staticmethod
    def _decode_entry(raw: bytes, name: str, glyph_idx: int) -> str:
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as e:
            raise FontFormatError(
                "无效映射",
                f"{name}：第 {glyph_idx} 字位的映射不是合法 UTF-8（{e.reason}）",
            ) from e

    @classmethod
    def _parse_standard_table(cls, table: bytes, name: str) -> list[list[str]]:
        """标准 PSF2 映射表（与 kbd 的 psf2 读写约定一致）。

        每个字位的映射表结构为 ``[单字符别名 ...] [0xFE 序列] 0xFF``：

        - 同一字位的多个单字符别名是**相邻的 UTF-8 项**，别名之间没有任何
          分隔字节，整个字位以 0xFF 结束；
        - 0xFE 是多字符序列起始标记：它之后到本字位 0xFF 之间的所有码点共同
          组成一个序列（连字），本修字台一律拒收；
        - 按 kbd 语义，0xFE 前面紧邻的 UTF-8 项是该序列的首码点。
        """
        pos_chars: list[list[str]] = []
        seen: dict[str, int] = {}
        p = 0
        for glyph_idx in range(GLYPH_COUNT):
            chars: list[str] = []
            terminated = False
            while not terminated:
                start = p
                while p < len(table) and table[p] not in (STARTSEQ, TERM):
                    p += 1
                if p >= len(table):
                    raise FontFormatError(
                        "截断",
                        f"{name}：映射表在第 {glyph_idx} 字位处结束，缺少 0xFF 结束符",
                    )
                raw = bytes(table[start:p])
                marker = table[p]
                p += 1

                if marker == STARTSEQ:
                    # 标准 PSF2：0xFE 引导一个多字符序列，读到本字位的 0xFF 为止
                    seq_parts: list[str] = []
                    if raw:
                        seq_parts.append(cls._decode_entry(raw, name, glyph_idx))
                    while True:
                        s2 = p
                        while p < len(table) and table[p] not in (STARTSEQ, TERM):
                            p += 1
                        if p >= len(table):
                            raise FontFormatError(
                                "截断",
                                f"{name}：第 {glyph_idx} 字位的 0xFE 序列缺少 0xFF 结束符",
                            )
                        raw2 = bytes(table[s2:p])
                        marker2 = table[p]
                        p += 1
                        if not raw2:
                            raise FontFormatError(
                                "无效映射",
                                f"{name}：第 {glyph_idx} 字位的 0xFE 序列含空项",
                            )
                        seq_parts.append(cls._decode_entry(raw2, name, glyph_idx))
                        if marker2 == TERM:
                            break
                        raise FontFormatError(
                            "无效映射",
                            f"{name}：第 {glyph_idx} 字位出现连续 0xFE 序列标记，映射表格式不合法",
                        )
                    seq_text = "".join(seq_parts)
                    raise FontFormatError(
                        "无效映射",
                        f"{name}：第 {glyph_idx} 字位存在多字符序列映射（0xFE 起始："
                        f"{seq_text!r}，共 {len(seq_text)} 个字符），本修字台只收单字符映射；"
                        "若该文件是旧修字台下载的成品，请勾选对应上传项的“旧成品”后按旧格式重读",
                    )

                # marker == TERM：本字位映射表到此结束
                if not raw:
                    if not chars:
                        terminated = True  # 空位：该字位没有任何字符映射
                        break
                    raise FontFormatError(
                        "无效映射", f"{name}：第 {glyph_idx} 字位的映射表含空项"
                    )
                # 相邻的 UTF-8 码点逐个切分为单字符别名（标准 PSF2 别名无分隔字节）
                text = cls._decode_entry(raw, name, glyph_idx)
                for alias in text:
                    if alias in seen:
                        raise FontFormatError(
                            "无效映射",
                            f"{name}：字符 {alias!r}(U+{ord(alias):04X}) 同时映射到第 "
                            f"{seen[alias]} 和第 {glyph_idx} 字位",
                        )
                    seen[alias] = glyph_idx
                    chars.append(alias)
                terminated = True  # 本字位以 0xFF 正常结束
            pos_chars.append(chars)
        # 256 个字位之后的残余字节视为填充，容忍忽略
        return pos_chars

    @classmethod
    def _parse_legacy_alias_table(cls, table: bytes, name: str) -> list[list[str]]:
        """旧修字台成品的映射表：0xFE 分隔同一字位内的单字符别名，0xFF 结束字位。"""
        pos_chars: list[list[str]] = []
        seen: dict[str, int] = {}
        p = 0
        for glyph_idx in range(GLYPH_COUNT):
            chars: list[str] = []
            while True:
                start = p
                while p < len(table) and table[p] not in (LEGACY_ALIAS_SEP, TERM):
                    p += 1
                if p >= len(table):
                    raise FontFormatError(
                        "截断",
                        f"{name}：映射表在第 {glyph_idx} 字位处结束，缺少 0xFF 结束符",
                    )
                raw = bytes(table[start:p])
                term = table[p]
                p += 1
                if not raw:
                    if term == TERM and not chars:
                        break  # 空位：该字位没有任何字符映射
                    raise FontFormatError(
                        "无效映射", f"{name}：第 {glyph_idx} 字位的映射表含空项"
                    )
                text = cls._decode_entry(raw, name, glyph_idx)
                if len(text) != 1:
                    raise FontFormatError(
                        "无效映射",
                        f"{name}：第 {glyph_idx} 字位存在多字符序列映射 {text!r}，旧成品里每项也必须是单字符",
                    )
                if text in seen:
                    raise FontFormatError(
                        "无效映射",
                        f"{name}：字符 {text!r}(U+{ord(text):04X}) 同时映射到第 {seen[text]} 和第 {glyph_idx} 字位",
                    )
                seen[text] = glyph_idx
                chars.append(text)
                if term == TERM:
                    break
            pos_chars.append(chars)
        return pos_chars

    # ------------------------------------------------------------------ 生成
    def build(self) -> bytes:
        """生成标准 PSF2：同一字位的单字符别名直接相邻，字位以 0xFF 结束。

        本工具不产生多字符序列，因此输出中不会出现 0xFE；旧修字台误用
        0xFE 分隔别名的写法在此修正。
        """
        out = bytearray()
        out += PSF2_MAGIC
        out += struct.pack(
            "<7I",
            PSF2_VERSION,
            HEADER_SIZE,
            PSF2_HAS_UNICODE_TABLE,
            GLYPH_COUNT,
            GLYPH_BYTES,
            GLYPH_HEIGHT,
            GLYPH_WIDTH,
        )
        for bm in self.bitmaps:
            out += bm
        for chars in self.pos_chars:
            for ch in sorted(chars, key=ord):
                out += ch.encode("utf-8")
            out.append(TERM)
        return bytes(out)
