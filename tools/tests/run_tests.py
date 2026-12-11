#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""url2src 端到端测试：起本地 mock 站 → 生成源 → Node 里跑插件全链路 → 验签。"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import url2src  # noqa: E402

PASS, FAIL = [], []


def check(cond, label, extra=""):
    if cond:
        PASS.append(label)
        print("PASS %s %s" % (label, extra))
    else:
        FAIL.append(label)
        print("FAIL %s %s" % (label, extra))
    return cond


def start_mock(mode):
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_site.py"), "--mode", mode],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    line = p.stdout.readline().strip()
    m = re.search(r"PORT=(\d+)", line)
    if not m:
        raise RuntimeError("mock 站没起来: %r" % line)
    return p, int(m.group(1))


def gen(url, outdir, extra=None):
    cmd = [sys.executable, os.path.join(ROOT, "url2src.py"), url, "-o", outdir,
           "--publish-base", "https://cdn.jsdelivr.net/gh/me/repo@main/src", "--quiet"]
    cmd += extra or []
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        print(r.stdout, r.stderr)
        raise RuntimeError("生成失败 %s" % url)
    host = url.split("//")[-1].split("/")[0]
    slug = re.sub(r"[^a-z0-9]+", "-", host.lower()).strip("-")
    path = os.path.join(outdir, slug + ".json")
    return path, r.stdout + r.stderr


def validate_source(path, expect_engine):
    src = json.load(open(path, encoding="utf-8"))
    check(src.get("schemaVersion") == 1, "schemaVersion", path)
    man = src.get("manifest") or {}
    check(bool(man.get("id")) and bool(man.get("name")), "manifest.id/name", man.get("id"))
    check(man.get("runtime", {}).get("kind") == "quickjs", "runtime.quickjs")
    check(isinstance(man.get("catalog", {}).get("channels"), list) and man["catalog"]["channels"],
          "manifest.channels", str(len(man.get("catalog", {}).get("channels", []))))
    check("__ADAPTER_JSON__" not in src.get("code", ""), "code 已注入 adapter")
    check(('"engine": "%s"' % expect_engine) in src.get("code", ""), "引擎=%s" % expect_engine)
    check(len(src.get("updateUrls") or []) >= 2, "updateUrls 多线路", str(src.get("updateUrls")))
    return src


def run_node(source_path, origin):
    r = subprocess.run(["node", os.path.join(HERE, "run_plugin.js"), source_path, origin],
                       capture_output=True, text=True, encoding="utf-8")
    sys.stdout.write(r.stdout)
    if r.returncode != 0:
        sys.stdout.write(r.stderr)
    return r.returncode == 0


def test_ed25519():
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    want_pub = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    want_sig = ("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
                "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
    pub = url2src.public_key(seed).hex()
    sig = url2src.ed25519_sign(b"", seed).hex()
    check(pub == want_pub, "ed25519 公钥向量", pub[:16])
    check(sig == want_sig, "ed25519 签名向量", sig[:16])


def main():
    test_ed25519()
    outdir = tempfile.mkdtemp(prefix="u2s-")
    servers = []
    try:
        p1, port1 = start_mock("api")
        servers.append(p1)
        p2, port2 = start_mock("html")
        servers.append(p2)
        time.sleep(0.2)

        # 1) 苹果CMS 接口站
        url1 = "http://127.0.0.1:%d" % port1
        print("\n--- 接口站 %s ---" % url1)
        path1, log1 = gen(url1, outdir)
        validate_source(path1, "maccms")
        check(run_node(path1, url1), "接口站插件全链路")

        # 2) 纯网页站（无接口）
        url2 = "http://127.0.0.1:%d" % port2
        print("\n--- 网页站 %s ---" % url2)
        path2, log2 = gen(url2, outdir)
        src2 = validate_source(path2, "html")
        check("vodshow/{cate}--------{page}---.html" in json.dumps(src2, ensure_ascii=False),
              "html 列表模板识别")
        check("module-item" in json.dumps(src2, ensure_ascii=False), "html 卡片选择器识别")
        check(run_node(path2, url2), "网页站插件全链路")

        # 3) 签名
        keypath = os.path.join(outdir, "key.hex")
        with open(keypath, "w", encoding="utf-8") as f:
            f.write("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        path3, _ = gen(url1, outdir, ["--sign-key", keypath, "--version", "1.2.3"])
        src3 = json.load(open(path3, encoding="utf-8"))
        sig = src3.get("signature") or {}
        check(sig.get("algorithm") == "ed25519" and len(sig.get("sig", "")) > 40,
              "签名段生成", sig.get("keyId"))
        check(src3["manifest"]["version"] == "1.2.3", "版本号写入")

        # 4) TVBox 附带输出
        path4, _ = gen(url1, outdir, ["--tvbox"])
        tv = os.path.join(outdir, os.path.basename(path4).replace(".json", ".tvbox.json"))
        check(os.path.exists(tv), "TVBox json 输出")
        if os.path.exists(tv):
            t = json.load(open(tv, encoding="utf-8"))
            check(t["sites"][0]["api"].endswith("/api.php/provide/vod/"), "TVBox api", t["sites"][0]["api"])

        # 5) updateUrls 多线路
        src1 = json.load(open(path1, encoding="utf-8"))
        check(any("fastly.jsdelivr.net" in u for u in src1["updateUrls"]), "updateUrls 生成 fastly 线路")
        check(any("raw.githubusercontent.com" in u for u in src1["updateUrls"]), "updateUrls 生成 raw 线路")
    finally:
        for p in servers:
            p.terminate()

    print("\n===== 结果: %d 通过 / %d 失败 =====" % (len(PASS), len(FAIL)))
    if FAIL:
        print("失败项: " + ", ".join(FAIL))
        return 1
    print("输出目录: %s" % outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())