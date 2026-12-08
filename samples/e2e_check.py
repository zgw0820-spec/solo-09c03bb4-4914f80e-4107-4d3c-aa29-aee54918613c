#!/usr/bin/env python3
"""实测脚本（对着运行中的网页）：
换字 → 下载 → 回读校验 → 成品再作底库 → 共享字位 → 拒收 →
旧成品混用（标准字库 + 0xFE 旧别名）→ 独立读法核对 → 失败后成品仍可下载。
"""
import importlib.util
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.patcher import verify_patch  # noqa: E402
from app.psf2 import Psf2Font  # noqa: E402

# 独立核对脚本（自成一套 PSF2 读法，不 import app.psf2）
_spec = importlib.util.spec_from_file_location(
    "verify_download", ROOT / "samples" / "verify_download.py"
)
verify_download = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verify_download)

BASE = "http://127.0.0.1:8000"
SAMPLES = ROOT / "samples"


def post_patch(base_bytes, patch_bytes, chars, locked, base_legacy=False, patch_legacy=False):
    boundary = "X" * 24
    parts = []

    def field(name, value):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())

    def filefield(name, filename, data):
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n"
        )

    filefield("base_file", "base.psf2", base_bytes)
    filefield("patch_file", "patch.psf2", patch_bytes)
    field("chars", chars)
    field("locked", locked)
    if base_legacy:
        field("base_legacy", "1")
    if patch_legacy:
        field("patch_legacy", "1")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(BASE + "/patch", data=b"".join(parts), method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def download():
    with urllib.request.urlopen(BASE + "/download") as resp:
        return resp.status, resp.read()


def independent_check(product_bytes, base_path, patch_path, chars, locked,
                      base_legacy=False, patch_legacy=False, tmp_dir=None):
    """用独立读法脚本核对下载文件（脚本以 -I 等价的隔离方式按路径加载）。"""
    tmp_dir = tmp_dir or SAMPLES
    product_path = Path(tmp_dir) / "_e2e_product.psf2"
    product_path.write_bytes(product_bytes)
    problems = verify_download.verify(
        str(product_path),
        str(base_path),
        str(patch_path),
        set(chars),
        verify_download.parse_locked(locked),
        base_legacy=base_legacy,
        patch_legacy=patch_legacy,
    )
    return problems, product_path


def main():
    base_b = (SAMPLES / "base.psf2").read_bytes()
    patch_b = (SAMPLES / "patch.psf2").read_bytes()
    legacy_b = (SAMPLES / "legacy.psf2").read_bytes()
    seq_b = (SAMPLES / "seq.psf2").read_bytes()
    base = Psf2Font.parse(base_b)
    patch = Psf2Font.parse(patch_b)

    # 1) 换字：U+4E00..U+4E03，锁定 200 与 0xC7
    targets1 = {chr(0x4E00 + i) for i in range(4)}
    status, html = post_patch(base_b, patch_b, "".join(targets1), "200, 0xC7")
    assert status == 200 and "修补成功" in html, f"第一次修补失败: {status}"
    status, product1 = download()
    assert status == 200
    problems = verify_patch(product1, base, patch, targets1, {200, 0xC7})
    assert problems == [], problems
    out1 = Psf2Font.parse(product1)
    for c in targets1:  # 按字符读回 = 补字库点阵
        assert out1.bitmaps[out1.char_pos[c]] == patch.bitmaps[patch.char_pos[c]]
    for p in (200, 0xC7):  # 按字位读回：锁定字位原样
        assert out1.bitmaps[p] == base.bitmaps[p]
    # 独立读法核对：标准单字符别名、对应点阵、锁定字位原始点阵
    ind, product_path = independent_check(
        product1, SAMPLES / "base.psf2", SAMPLES / "patch.psf2",
        "".join(targets1), "200,0xC7",
    )
    assert ind == [], ind
    product_path.unlink(missing_ok=True)
    print("1) 换字+回读+独立核对：OK（4 字换阵，锁定 200/0xC7 原样，成品无 0xFE）")

    # 2) 成品再作底库：换 U+4E04..U+4E07，锁定 250-251
    targets2 = {chr(0x4E04 + i) for i in range(4)}
    status, html = post_patch(product1, patch_b, "".join(targets2), "250-251")
    assert status == 200 and "修补成功" in html, f"第二次修补失败: {status}"
    status, product2 = download()
    base2 = Psf2Font.parse(product1)
    problems = verify_patch(product2, base2, patch, targets2, {250, 251})
    assert problems == [], problems
    out2 = Psf2Font.parse(product2)
    for c in targets1:  # 第一轮的结果仍然成立
        assert out2.bitmaps[out2.char_pos[c]] == patch.bitmaps[patch.char_pos[c]]
    print("2) 成品回传再作底库+回读：OK（两轮换字结果都符合）")

    # 3) 共享字位样库：腾出 4 个空位
    shared_b = (SAMPLES / "shared.psf2").read_bytes()
    status, html = post_patch(shared_b, patch_b, "一", "")
    assert status == 200 and "空位数" in html
    _, product3 = download()
    out3 = Psf2Font.parse(product3)
    free = sum(1 for cs in out3.pos_chars if not cs)
    assert free == 4, free
    print("3) 共享字位：OK（相同点阵共用字位，腾出 4 个空位）")

    # 4) 拒收检查
    cases = [
        ("truncated.psf2", "截断"),
        ("badmagic.psf2", "坏魔数"),
    ]
    for fname, keyword in cases:
        status, html = post_patch((SAMPLES / fname).read_bytes(), patch_b, "一", "")
        assert status == 400 and keyword in html, (fname, status)
        print(f"4) 拒收 {fname}：OK（{keyword}，页面指明出错上传项）")

    # 缺字
    status, html = post_patch(base_b, patch_b, "一龘", "")
    assert status == 400 and "缺字" in html and "龘" in html
    print("4) 拒收 缺字：OK")

    # 装不下：锁定“丁”(U+4E01) 所在的 1 号字位并换它
    status, html = post_patch(base_b, patch_b, "丁", "1")
    assert status == 400 and "装不下" in html
    print("4) 拒收 装不下：OK")

    # 5) 旧成品（0xFE 分隔别名）：未确认时按标准读法报多字符序列
    status, html = post_patch(legacy_b, patch_b, "一", "")
    assert status == 400 and "多字符序列" in html and "底库" in html
    print("5) 旧成品未确认：OK（标准读法拒收并提示勾选旧成品）")

    # 6) 操作者确认后按旧格式读，与标准补字库在同一次修补中混用
    status, html = post_patch(legacy_b, patch_b, "一", "200", base_legacy=True)
    assert status == 200 and "修补成功" in html, html
    _, product_legacy = download()
    out_legacy = Psf2Font.parse(product_legacy)  # 新成品按标准读法可读
    assert 0xFE not in product_legacy[32 + 256 * 32 :]  # 成品映射表不再含 0xFE
    legacy_font = Psf2Font.parse(legacy_b, legacy_alias=True)
    assert out_legacy.bitmaps[200] == legacy_font.bitmaps[200]  # 锁定字位原始点阵
    assert chr(0xE000) in out_legacy.char_pos  # 旧别名保留
    ind, product_path = independent_check(
        product_legacy, SAMPLES / "legacy.psf2", SAMPLES / "patch.psf2",
        "一", "200", base_legacy=True,
    )
    assert ind == [], ind
    product_path.unlink(missing_ok=True)
    print("6) 旧成品+标准补字库混用：OK（勾选后按旧格式读，成品标准化，独立核对通过）")

    # 7) 标准序列样例始终拒收（即使误勾旧成品，里面是真多码点项）
    status, html = post_patch(seq_b, patch_b, "一", "")
    assert status == 400 and "多字符序列" in html
    status, html = post_patch(seq_b, patch_b, "一", "", base_legacy=True)
    assert status == 400 and "无效映射" in html
    print("7) 标准序列映射拒收：OK（标准读法报序列，误勾旧格式也无法蒙混）")

    # 8) 新成品可继续作底库（旧成品修补后的产物，无需再勾旧格式）
    status, html = post_patch(product_legacy, patch_b, "丁", "250")
    assert status == 200 and "修补成功" in html, html
    _, product_reuse = download()
    print("8) 新成品继续作底库：OK（标准读法直接可读）")

    # 9) 再失败一次：上一份成品（第 8 步产物）仍可下载，不被失败覆盖
    status, html = post_patch((SAMPLES / "truncated.psf2").read_bytes(), patch_b, "一", "")
    assert status == 400 and "截断" in html and "底库" in html
    status, again = download()
    assert status == 200 and again == product_reuse
    print("9) 失败后上一份成品仍可下载：OK")

    print("全部实测通过")


if __name__ == "__main__":
    main()
