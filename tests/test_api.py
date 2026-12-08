"""FastAPI 修字页的端到端测试。"""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.patcher import verify_patch
from app.psf2 import Psf2Font

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture()
def client():
    app.state.last_result = None
    with TestClient(app) as c:
        yield c


def upload(client, base="base.psf2", patch="patch.psf2", chars="", locked="",
           base_legacy=False, patch_legacy=False):
    files = {
        "base_file": (base, (SAMPLES / base).read_bytes(), "application/octet-stream"),
        "patch_file": (patch, (SAMPLES / patch).read_bytes(), "application/octet-stream"),
    }
    data = {"chars": chars, "locked": locked}
    if base_legacy:
        data["base_legacy"] = "1"
    if patch_legacy:
        data["patch_legacy"] = "1"
    return client.post("/patch", files=files, data=data)


class TestPages:
    def test_index(self, client):
        r = client.get("/")
        assert r.status_code == 200
        assert "修字台" in r.text and "底库" in r.text and "补字库" in r.text

    def test_samples_served(self, client):
        r = client.get("/samples/base.psf2")
        assert r.status_code == 200
        assert r.content[:4] == b"\x72\xb5\x4a\x86"

    def test_download_before_any_result(self, client):
        r = client.get("/download")
        assert r.status_code == 404


class TestPatchFlow:
    def test_success_and_download(self, client):
        chars = "".join(chr(0x4E00 + i) for i in range(4))  # 一丁丂七
        r = upload(client, chars=chars, locked="200, 0xC7")
        assert r.status_code == 200
        assert "修补成功" in r.text
        assert "改位字符数" in r.text and "空位数" in r.text

        d = client.get("/download")
        assert d.status_code == 200
        assert d.headers["content-type"] == "application/octet-stream"
        out = Psf2Font.parse(d.content)
        base = Psf2Font.parse((SAMPLES / "base.psf2").read_bytes())
        patch = Psf2Font.parse((SAMPLES / "patch.psf2").read_bytes())
        targets = set(chars)
        # 按字位和按字符读回都须符合本次修补
        assert verify_patch(d.content, base, patch, targets, {200, 0xC7}) == []
        for c in targets:
            assert out.bitmaps[out.char_pos[c]] == patch.bitmaps[patch.char_pos[c]]
        assert out.bitmaps[200] == base.bitmaps[200]
        assert out.bitmaps[0xC7] == base.bitmaps[0xC7]

    def test_shared_sample_frees_positions(self, client):
        chars = chr(0x4E00)
        r = upload(client, base="shared.psf2", chars=chars)
        assert r.status_code == 200
        assert "修补成功" in r.text
        out = Psf2Font.parse(client.get("/download").content)
        free = sum(1 for cs in out.pos_chars if not cs)
        assert free == 4  # 10–13、20–21 共用字位后腾出 4 个空位

    def test_output_reused_as_base(self, client):
        """下载的成品可再作底库。"""
        chars1 = "".join(chr(0x4E00 + i) for i in range(4))
        r1 = upload(client, chars=chars1, locked="250")
        assert r1.status_code == 200
        first = client.get("/download").content

        chars2 = "".join(chr(0x4E04 + i) for i in range(4))
        files = {
            "base_file": ("first.psf2", first, "application/octet-stream"),
            "patch_file": ("patch.psf2", (SAMPLES / "patch.psf2").read_bytes(), "application/octet-stream"),
        }
        r2 = client.post("/patch", files=files, data={"chars": chars2, "locked": "250-251"})
        assert r2.status_code == 200
        assert "修补成功" in r2.text
        out = Psf2Font.parse(client.get("/download").content)
        base2 = Psf2Font.parse(first)
        patch = Psf2Font.parse((SAMPLES / "patch.psf2").read_bytes())
        assert verify_patch(client.get("/download").content, base2, patch, set(chars2), {250, 251}) == []
        # 第一轮的结果仍然成立
        for c in set(chars1):
            assert out.bitmaps[out.char_pos[c]] == patch.bitmaps[patch.char_pos[c]]


class TestRejections:
    def test_truncated_rejected(self, client):
        r = upload(client, base="truncated.psf2", chars=chr(0x4E00))
        assert r.status_code == 400
        assert "截断" in r.text

    def test_bad_magic_rejected(self, client):
        r = upload(client, base="badmagic.psf2", chars=chr(0x4E00))
        assert r.status_code == 400
        assert "坏魔数" in r.text

    def test_missing_char_rejected(self, client):
        r = upload(client, chars=chr(0x4E00) + "龘")  # 补字库和底库都没有“龘”
        assert r.status_code == 400
        assert "缺字" in r.text and "龘" in r.text

    def test_does_not_fit_rejected(self, client):
        # 锁定 ch(9) 所在的 9 号字位并换它 → 新点阵无处安置
        r = upload(client, chars=chr(0x4E09), locked="9")
        assert r.status_code == 400
        assert "装不下" in r.text

    def test_invalid_locked_input(self, client):
        r = upload(client, chars=chr(0x4E00), locked="三百")
        assert r.status_code == 400
        assert "输入无效" in r.text

    def test_previous_result_survives_failure(self, client):
        """上一份成品在修补失败后仍可下载。"""
        chars = chr(0x4E00)
        ok = upload(client, chars=chars)
        assert ok.status_code == 200
        good = client.get("/download").content

        bad = upload(client, base="truncated.psf2", chars=chars)
        assert bad.status_code == 400
        assert "上一份成品仍可下载" in bad.text

        again = client.get("/download")
        assert again.status_code == 200
        assert again.content == good  # 仍是上一份成品


class TestLegacyAndSequence:
    def test_legacy_sample_rejected_without_confirmation(self, client):
        """旧成品按标准读法上传：0xFE 被当成序列起始，报多字符序列且指明底库。"""
        r = upload(client, base="legacy.psf2", chars=chr(0x4E00))
        assert r.status_code == 400
        assert "多字符序列" in r.text
        assert "底库" in r.text

    def test_seq_sample_always_rejected_even_with_legacy_flag(self, client):
        """标准序列样例即使误勾旧成品也无法通过：里面是真正的多码点项。"""
        r1 = upload(client, base="seq.psf2", chars=chr(0x4E00))
        assert r1.status_code == 400 and "多字符序列" in r1.text
        r2 = upload(client, base="seq.psf2", chars=chr(0x4E00), base_legacy=True)
        assert r2.status_code == 400 and "无效映射" in r2.text

    def test_legacy_base_mixed_with_standard_patch(self, client):
        """旧成品作底库（勾选旧格式）+ 标准补字库，同一次修补混用成功。"""
        r = upload(client, base="legacy.psf2", chars=chr(0x4E00), locked="200", base_legacy=True)
        assert r.status_code == 200, r.text
        product = client.get("/download").content
        out = Psf2Font.parse(product)  # 成品按标准读法可读
        # 旧成品里的私用区别名在成品中保留；换字后它与原别名点阵不同，迁到空字位
        assert chr(0xE000) in out.char_pos and chr(0x4E00) in out.char_pos
        assert out.char_pos[chr(0xE000)] != out.char_pos[chr(0x4E00)]
        # 成品是标准写法：映射表不再含 0xFE
        from app.psf2 import HEADER_SIZE, GLYPH_COUNT, GLYPH_BYTES, STARTSEQ
        assert STARTSEQ not in product[HEADER_SIZE + GLYPH_COUNT * GLYPH_BYTES :]
        # 锁定字位原始点阵
        base = Psf2Font.parse((SAMPLES / "legacy.psf2").read_bytes(), legacy_alias=True)
        assert out.bitmaps[200] == base.bitmaps[200]
        # 换字字符的点阵取自标准补字库
        patch = Psf2Font.parse((SAMPLES / "patch.psf2").read_bytes())
        assert out.bitmaps[out.char_pos[chr(0x4E00)]] == patch.bitmaps[patch.char_pos[chr(0x4E00)]]

    def test_legacy_patch_mixed_with_standard_base(self, client):
        """标准底库 + 旧成品补字库（勾选旧格式）混用成功。"""
        r = upload(client, patch="legacy.psf2", chars=chr(0x4E00), patch_legacy=True)
        assert r.status_code == 200, r.text
        out = Psf2Font.parse(client.get("/download").content)
        legacy = Psf2Font.parse((SAMPLES / "legacy.psf2").read_bytes(), legacy_alias=True)
        assert out.bitmaps[out.char_pos[chr(0x4E00)]] == legacy.bitmaps[0]

    def test_legacy_product_can_be_base_again_standard_mode(self, client):
        """旧成品修补后下载的新成品，无需勾选旧格式即可继续作底库。"""
        r1 = upload(client, base="legacy.psf2", chars=chr(0x4E00), base_legacy=True)
        assert r1.status_code == 200
        product = client.get("/download").content
        files = {
            "base_file": ("product.psf2", product, "application/octet-stream"),
            "patch_file": ("patch.psf2", (SAMPLES / "patch.psf2").read_bytes(), "application/octet-stream"),
        }
        r2 = client.post("/patch", files=files, data={"chars": chr(0x4E01), "locked": "250"})
        assert r2.status_code == 200, r2.text
        assert Psf2Font.parse(client.get("/download").content)

    def test_truncated_upload_identified_by_role(self, client):
        """截断文件报错时须指明出错的是哪一份上传。"""
        r_base = upload(client, base="truncated.psf2", chars=chr(0x4E00))
        assert r_base.status_code == 400 and "截断" in r_base.text and "底库" in r_base.text
        r_patch = upload(client, patch="truncated.psf2", chars=chr(0x4E00))
        assert r_patch.status_code == 400 and "截断" in r_patch.text and "补字库" in r_patch.text

    def test_failure_keeps_previous_product_with_legacy_input(self, client):
        """旧成品混用成功后，再传坏文件失败，上一份成品仍可下载。"""
        ok = upload(client, base="legacy.psf2", chars=chr(0x4E00), base_legacy=True)
        assert ok.status_code == 200
        good = client.get("/download").content
        bad = upload(client, base="badmagic.psf2", chars=chr(0x4E00))
        assert bad.status_code == 400 and "坏魔数" in bad.text
        assert client.get("/download").content == good


class TestSamplesPage:
    def test_new_samples_listed(self, client):
        r = client.get("/samples")
        assert r.status_code == 200
        assert "legacy.psf2" in r.text and "seq.psf2" in r.text

    def test_legacy_sample_downloadable(self, client):
        r = client.get("/samples/legacy.psf2")
        assert r.status_code == 200 and r.content[:4] == b"\x72\xb5\x4a\x86"

    def test_home_explains_0xfe_semantics(self, client):
        r = client.get("/")
        assert r.status_code == 200
        assert "旧修字台" in r.text and "base_legacy" in r.text and "patch_legacy" in r.text
