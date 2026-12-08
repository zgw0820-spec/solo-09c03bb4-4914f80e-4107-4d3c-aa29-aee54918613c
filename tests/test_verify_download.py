"""独立读法核对脚本 samples/verify_download.py 的测试。

该脚本刻意不 import app 包，这里按文件路径加载，验证它用自成一套的
PSF2 读法能核对成品、并能识别非标准写法。
"""
import importlib.util
from pathlib import Path

import pytest

from app.psf2 import Psf2Font
from app.patcher import patch_font

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"

spec = importlib.util.spec_from_file_location(
    "verify_download", SAMPLES / "verify_download.py"
)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


@pytest.fixture()
def paths(tmp_path):
    base = Psf2Font.parse((SAMPLES / "base.psf2").read_bytes())
    patch = Psf2Font.parse((SAMPLES / "patch.psf2").read_bytes())
    targets = {chr(0x4E00 + i) for i in range(4)}
    locked = {200, 0xC7}
    result = patch_font(base, patch, sorted(targets), locked)
    product_path = tmp_path / "product.psf2"
    product_path.write_bytes(result.font_bytes)
    return {
        "product": product_path,
        "base": SAMPLES / "base.psf2",
        "patch": SAMPLES / "patch.psf2",
        "targets": targets,
        "locked": locked,
    }


class TestVerifyDownload:
    def test_clean_product_passes(self, paths):
        problems = verifier.verify(
            str(paths["product"]),
            str(paths["base"]),
            str(paths["patch"]),
            paths["targets"],
            paths["locked"],
        )
        assert problems == []

    def test_independent_reader_parses_standard_aliases(self, paths):
        font = verifier.read_psf2(str(paths["product"]))
        # 独立读法拿到的字符集合与 app 自身读法一致
        app_font = Psf2Font.parse(paths["product"].read_bytes())
        assert font["char_pos"] == app_font.char_pos
        assert font["bitmaps"] == app_font.bitmaps

    def test_locked_bitmap_tampering_detected(self, paths):
        # 篡改成品中锁定字位 200 的点阵
        data = bytearray(paths["product"].read_bytes())
        offset = 32 + 200 * 32
        data[offset] ^= 0xFF
        paths["product"].write_bytes(bytes(data))
        problems = verifier.verify(
            str(paths["product"]),
            str(paths["base"]),
            str(paths["patch"]),
            paths["targets"],
            paths["locked"],
        )
        assert any("锁定字位 200" in p for p in problems)

    def test_wrong_bitmap_detected(self, paths):
        # 把成品里换字字符所在字位的点阵改掉
        app_font = Psf2Font.parse(paths["product"].read_bytes())
        pos = app_font.char_pos[chr(0x4E00)]
        data = bytearray(paths["product"].read_bytes())
        offset = 32 + pos * 32
        data[offset] ^= 0x01
        paths["product"].write_bytes(bytes(data))
        problems = verifier.verify(
            str(paths["product"]),
            str(paths["base"]),
            str(paths["patch"]),
            paths["targets"],
            paths["locked"],
        )
        assert any("U+4E00" in p for p in problems)

    def test_0xfe_in_product_rejected(self, paths):
        # 在成品映射表中注入一个 0xFE：独立读法必须指出不符合标准写法
        data = bytearray(paths["product"].read_bytes())
        table_start = 32 + 256 * 32
        data[table_start] = 0xFE
        paths["product"].write_bytes(bytes(data))
        with pytest.raises(verifier.VerifyError, match="0xFE"):
            verifier.read_psf2(str(paths["product"]))

    def test_legacy_inputs_supported_with_flag(self, paths, tmp_path):
        # 旧成品作底库、标准补字库修补后，独立核对通过
        legacy = Psf2Font.parse((SAMPLES / "legacy.psf2").read_bytes(), legacy_alias=True)
        patch = Psf2Font.parse((SAMPLES / "patch.psf2").read_bytes())
        result = patch_font(legacy, patch, [chr(0x4E00)], {200})
        product = tmp_path / "from_legacy.psf2"
        product.write_bytes(result.font_bytes)
        problems = verifier.verify(
            str(product),
            str(SAMPLES / "legacy.psf2"),
            str(SAMPLES / "patch.psf2"),
            {chr(0x4E00)},
            {200},
            base_legacy=True,
        )
        assert problems == []

    def test_seq_sample_rejected(self):
        with pytest.raises(verifier.VerifyError, match="0xFE"):
            verifier.read_psf2(str(SAMPLES / "seq.psf2"))
