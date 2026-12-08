"""PSF2 解析与生成的单元测试。"""
import struct

import pytest

from app.psf2 import (
    GLYPH_BYTES,
    GLYPH_COUNT,
    HEADER_SIZE,
    PSF2_MAGIC,
    STARTSEQ,
    TERM,
    FontFormatError,
    Psf2Font,
)


def make_font() -> Psf2Font:
    """合法字库：含共用字位（两个字符合用一个字位）与空位。"""
    bitmaps = [bytes([i]) * GLYPH_BYTES for i in range(GLYPH_COUNT)]
    pos_chars: list[list[str]] = [[] for _ in range(GLYPH_COUNT)]
    pos_chars[0] = ["乙", "甲"]           # 共用字位（按码位排序）
    pos_chars[5] = ["丙"]
    pos_chars[255] = ["丁"]
    return Psf2Font(bitmaps=bitmaps, pos_chars=pos_chars)


def build_raw(table: bytes) -> bytes:
    """直接拼头部 + 点阵 + 自定义映射表，用于构造畸形字库。"""
    header = PSF2_MAGIC + struct.pack("<7I", 0, HEADER_SIZE, 1, GLYPH_COUNT, GLYPH_BYTES, 16, 16)
    glyphs = b"".join(bytes([i]) * GLYPH_BYTES for i in range(GLYPH_COUNT))
    return header + glyphs + table


def expect(category: str, data: bytes, *, legacy_alias: bool = False):
    with pytest.raises(FontFormatError) as excinfo:
        Psf2Font.parse(data, legacy_alias=legacy_alias)
    assert excinfo.value.category == category
    return excinfo.value


class TestRoundTrip:
    def test_build_then_parse(self):
        font = make_font()
        again = Psf2Font.parse(font.build())
        assert again.bitmaps == font.bitmaps
        assert again.pos_chars == font.pos_chars
        assert again.char_pos == font.char_pos

    def test_build_uses_standard_layout_no_0xfe(self):
        """成品按标准写法输出：同字位别名相邻、无 0xFE、字位以 0xFF 结束。"""
        data = make_font().build()
        glyph_end = HEADER_SIZE + GLYPH_COUNT * GLYPH_BYTES
        table = data[glyph_end:]
        assert STARTSEQ not in table
        # 第 0 字位：两个别名的 UTF-8 直接相邻，随后一个 0xFF
        assert table.startswith("乙".encode() + "甲".encode() + bytes([TERM]))

    def test_header_layout(self):
        data = make_font().build()
        assert data[:4] == PSF2_MAGIC
        magic, version, headersize, flags, length, charsize, height, width = struct.unpack_from(
            "<8I", data, 0
        )
        assert (version, headersize, length, charsize, height, width) == (0, 32, 256, 32, 16, 16)
        assert flags & 1  # 带 Unicode 映射表

    def test_char_pos_lookup(self):
        font = make_font()
        assert font.char_pos == {"甲": 0, "乙": 0, "丙": 5, "丁": 255}


class TestStandardAliasParsing:
    def test_adjacent_utf8_aliases_share_glyph(self):
        """标准 PSF2：同字位两个单字符别名相邻存放，应正确拆成两个字符。"""
        table = "乙".encode() + "甲".encode() + b"\xff" + b"\xff" * 255
        font = Psf2Font.parse(build_raw(table))
        assert sorted(font.pos_chars[0]) == ["乙", "甲"]
        assert font.char_pos["甲"] == 0 and font.char_pos["乙"] == 0

    def test_0xfe_sequence_rejected_standard(self):
        """标准读法：0xFE 起始的双字符序列必须按无效映射拒收。"""
        table = bytes([STARTSEQ]) + "ab".encode() + b"\xff" + b"\xff" * 255
        err = expect("无效映射", build_raw(table))
        assert "多字符序列" in err.detail and "0xFE" in err.detail

    def test_0xfe_sequence_with_leading_codepoint(self):
        """kbd 写法：0xFE 前的码点也算序列首码点，整体仍是序列，拒收。"""
        table = "a".encode() + bytes([STARTSEQ]) + "b".encode() + b"\xff" + b"\xff" * 255
        err = expect("无效映射", build_raw(table))
        assert "多字符序列" in err.detail and "'ab'" in err.detail

    def test_consecutive_0xfe_rejected(self):
        table = bytes([STARTSEQ]) + "a".encode() + bytes([STARTSEQ]) + b"b\xff" + b"\xff" * 255
        expect("无效映射", build_raw(table))

    def test_0xfe_empty_sequence_rejected(self):
        table = bytes([STARTSEQ, TERM]) + b"\xff" * 255
        expect("无效映射", build_raw(table))

    def test_0xfe_sequence_truncated(self):
        table = bytes([STARTSEQ]) + "a".encode()  # 没有结束符
        expect("截断", build_raw(table))


class TestLegacyAliasParsing:
    def test_legacy_0xfe_separates_aliases(self):
        """旧成品：0xFE 分隔同字位别名，勾选旧格式后应读出两个单字符别名。"""
        table = "乙".encode() + bytes([STARTSEQ]) + "甲".encode() + b"\xff" + b"\xff" * 255
        font = Psf2Font.parse(build_raw(table), legacy_alias=True)
        assert sorted(font.pos_chars[0]) == ["乙", "甲"]
        assert font.char_pos["甲"] == 0 and font.char_pos["乙"] == 0

    def test_legacy_file_rejected_without_confirmation(self):
        """未勾选旧成品时，旧文件按标准读法报多字符序列。"""
        table = "乙".encode() + bytes([STARTSEQ]) + "甲".encode() + b"\xff" + b"\xff" * 255
        err = expect("无效映射", build_raw(table))
        assert "多字符序列" in err.detail

    def test_legacy_roundtrip_normalizes_to_standard(self):
        """旧成品读入后重新生成，输出必须是标准写法（不再含 0xFE）。"""
        table = "乙".encode() + bytes([STARTSEQ]) + "甲".encode() + b"\xff" + b"\xff" * 255
        font = Psf2Font.parse(build_raw(table), legacy_alias=True)
        out = font.build()
        glyph_end = HEADER_SIZE + GLYPH_COUNT * GLYPH_BYTES
        assert STARTSEQ not in out[glyph_end:]
        again = Psf2Font.parse(out)  # 标准读法即可读回
        assert sorted(again.pos_chars[0]) == ["乙", "甲"]

    def test_legacy_empty_entry_rejected(self):
        # 第 0 字位以 0xFE 开头（空项）
        expect("无效映射", build_raw(b"\xfe" + b"\xff" * 256), legacy_alias=True)

    def test_legacy_multichar_entry_rejected(self):
        # 旧格式里每个分隔项也必须恰好一个 Unicode 字符
        table = bytes([STARTSEQ]) + "ab".encode() + b"\xff" + b"\xff" * 255
        expect("无效映射", build_raw(table), legacy_alias=True)


class TestRejections:
    def test_bad_magic(self):
        data = b"DEAD" + make_font().build()[4:]
        err = expect("坏魔数", data)
        assert "魔数" in err.detail

    def test_truncated_header(self):
        expect("截断", make_font().build()[:20])

    def test_truncated_glyphs(self):
        data = make_font().build()[: HEADER_SIZE + 100 * GLYPH_BYTES + 7]
        expect("截断", data)

    def test_truncated_table(self):
        # 映射表只有 255 个结束符，第 255 字位缺少 0xFF
        expect("截断", build_raw(b"\xff" * 255))

    def test_truncated_table_midway(self):
        data = make_font().build()
        expect("截断", data[:-1])  # 砍掉最后一个结束符

    def test_empty_file(self):
        expect("截断", b"")

    def test_no_unicode_table(self):
        data = bytearray(make_font().build())
        struct.pack_into("<I", data, 12, 0)  # flags = 0
        expect("无效映射", bytes(data))

    def test_duplicate_char(self):
        # “丙”同时映射到第 0、1 字位（标准相邻写法，各字位单字符）
        table = "丙".encode() + b"\xff" + "丙".encode() + b"\xff" + b"\xff" * 254
        err = expect("无效映射", build_raw(table))
        assert "丙" in err.detail

    def test_duplicate_char_among_adjacent_aliases(self):
        # 同一字位的相邻别名里出现重复字符（跨字位重复的另一种形态）
        table = "丙".encode() + "丙".encode() + b"\xff" + b"\xff" * 255
        expect("无效映射", build_raw(table))

    def test_empty_entry(self):
        # 0xFE 后没有任何码点就到 0xFF：标准写法下属于空序列项
        expect("无效映射", build_raw("丙".encode() + b"\xfe\xff" + b"\xff" * 255))

    def test_invalid_utf8(self):
        expect("无效映射", build_raw(b"\xc3\x28\xff" + b"\xff" * 255))

    def test_wrong_glyph_count(self):
        data = bytearray(make_font().build())
        struct.pack_into("<I", data, 16, 255)  # length = 255
        expect("规格不符", bytes(data))

    def test_wrong_size(self):
        data = bytearray(make_font().build())
        struct.pack_into("<I", data, 24, 8)  # height = 8
        expect("规格不符", bytes(data))

    def test_wrong_charsize(self):
        data = bytearray(make_font().build())
        struct.pack_into("<I", data, 20, 16)  # charsize = 16
        expect("规格不符", bytes(data))

    def test_wrong_version(self):
        data = bytearray(make_font().build())
        struct.pack_into("<I", data, 4, 1)  # version = 1
        expect("规格不符", bytes(data))


class TestModelValidation:
    def test_bitmap_count(self):
        with pytest.raises(ValueError):
            Psf2Font(bitmaps=[b"\x00" * 32] * 255, pos_chars=[[] for _ in range(GLYPH_COUNT)])

    def test_bitmap_size(self):
        with pytest.raises(ValueError):
            Psf2Font(
                bitmaps=[b"\x00" * 31] + [b"\x00" * 32] * 255,
                pos_chars=[[] for _ in range(GLYPH_COUNT)],
            )

    def test_duplicate_char_in_model(self):
        pos_chars = [[] for _ in range(GLYPH_COUNT)]
        pos_chars[3] = ["甲"]
        pos_chars[7] = ["甲"]
        with pytest.raises(ValueError):
            Psf2Font(bitmaps=[b"\x00" * 32] * 256, pos_chars=pos_chars)
