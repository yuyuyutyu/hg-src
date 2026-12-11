#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
publish.py —— 一条命令：生成源 → 推到 GitHub → 直接给出可导入的 CDN 地址

用法：
    set GITHUB_TOKEN=ghp_xxx
    python publish.py https://www.360zy.com --repo 用户名/仓库名

    python publish.py https://www.360zy.com --repo 用户名/仓库名 --dir src --tag v26
    python publish.py https://a.com https://b.com --repo 用户名/仓库名

会做的事：
1) 复用 url2src 的探测/生成逻辑，产出合法的外置源 JSON（channels 自动截到 24）
2) updateUrls 自动写成 jsDelivr 四条线路（fastly / gcore / cdn / jsd.onmicrosoft.cn）
3) 通过 GitHub Contents API 写入 仓库/目录/文件名.json（仓库不存在会新建公开库）
4) 打一个 tag（可选），避免 @main 的 CDN 缓存拿到旧版本
5) 打印可直接粘进软件的地址

只依赖标准库。
"""

import argparse
import base64
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.request
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import url2src as u2s  # noqa: E402

MIRRORS = ["https://fastly.jsdelivr.net", "https://gcore.jsdelivr.net",
           "https://cdn.jsdelivr.net", "https://jsd.onmicrosoft.cn"]
API = "https://api.github.com"


class GH:
    def __init__(self, token):
        self.token = token

    def call(self, method, path, payload=None):
        url = API + path if path.startswith("/") else path
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", "Bearer " + self.token)
        req.add_header("User-Agent", "url2src-publish")
        req.add_header("Accept", "application/vnd.github+json")
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            try:
                resp = urllib.request.urlopen(req, timeout=40)
            except (ssl.SSLError, urllib.error.URLError):
                # 证书链不完整（本机代理/中间证书）时退回不校验，只影响这一条发布请求
                resp = urllib.request.urlopen(req, timeout=40,
                                              context=ssl._create_unverified_context())
            with resp as r:
                body = r.read().decode("utf-8", "replace")
                return r.status, (json.loads(body) if body.strip() else {})
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(body)
            except Exception:
                parsed = {"message": body[:200]}
            return e.code, parsed
        except Exception as e:
            return 0, {"message": str(e)}

    def ensure_repo(self, full, private=False):
        owner, name = full.split("/", 1)
        st, me = self.call("GET", "/user")
        if st == 200 and me.get("login") and me["login"].lower() != owner.lower():
            print("[warn] token 属于 %s，但仓库写在 %s 名下，需要该组织权限" % (me["login"], owner))
        st, repo = self.call("GET", "/repos/" + full)
        if st == 200:
            return True, repo
        if st != 404:
            print("[err] 查询仓库失败 %s %s" % (st, repo.get("message")))
            return False, {}
        st, repo = self.call("POST", "/user/repos" if owner.lower() == (me.get("login") or "").lower()
                             else "/orgs/%s/repos" % owner,
                             {"name": name, "private": bool(private), "auto_init": True,
                              "description": "HGhubX 外置视频源（url2src 生成）"})
        if st in (200, 201):
            print("[ok] 已新建仓库 %s" % full)
            return True, repo
        print("[err] 建仓库失败 %s %s" % (st, repo.get("message")))
        return False, {}

    def put_file(self, full, path, content_bytes, message, branch="main"):
        enc = "/".join(urllib.request.quote(p, safe="") for p in path.split("/"))
        st, cur = self.call("GET", "/repos/%s/contents/%s?ref=%s" % (full, enc, branch))
        payload = {"message": message,
                   "content": base64.b64encode(content_bytes).decode(),
                   "branch": branch}
        if st == 200 and isinstance(cur, dict) and cur.get("sha"):
            payload["sha"] = cur["sha"]
        st, res = self.call("PUT", "/repos/%s/contents/%s" % (full, enc), payload)
        if st in (200, 201):
            return True, res.get("content", {}).get("sha", "")
        print("[err] 上传 %s 失败 %s %s" % (path, st, res.get("message")))
        return False, ""

    def head_sha(self, full, branch="main"):
        st, res = self.call("GET", "/repos/%s/commits?per_page=1&sha=%s" % (full, branch))
        if st == 200 and isinstance(res, list) and res:
            return res[0].get("sha", "")
        return ""

    def make_tag(self, full, tag, sha):
        if not tag or not sha:
            return False
        st, _ = self.call("GET", "/repos/%s/git/ref/tags/%s" % (full, tag))
        if st == 200:
            st2, _ = self.call("PATCH", "/repos/%s/git/refs/tags/%s" % (full, tag),
                               {"sha": sha, "force": True})
            ok = st2 in (200, 201)
        else:
            st2, _ = self.call("POST", "/repos/%s/git/refs" % full,
                               {"ref": "refs/tags/" + tag, "sha": sha})
            ok = st2 in (200, 201)
        print(("[ok] tag %s -> %s" % (tag, sha[:8])) if ok else "[warn] 打 tag 失败")
        return ok


def token_from(args):
    t = args.token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if not t:
        p = os.path.expanduser("~/.github_token")
        if os.path.exists(p):
            t = open(p, encoding="utf-8").read().strip()
    return t.strip()


def build(url, args):
    adapter, _logs = u2s.build_adapter(url, engine=args.engine, api=args.api,
                                      list_url=args.list_url, detail_url=args.detail_url,
                                      search_url=args.search_url)
    netloc = u2s.urllib.parse.urlsplit(adapter["origin"]).netloc
    slug = u2s.slugify(netloc)
    fname = slug + ".json"
    ref = ("@" + args.tag) if args.tag else "@" + args.branch
    base = "%s/gh/%s%s/%s" % (MIRRORS[0], args.repo, ref, args.dir.strip("/"))
    opts = SimpleNamespace(update_urls=[], name=args.name, source_id=args.source_id,
                           version=args.version, author=args.author, sign_key=args.sign_key,
                           key_id=args.key_id)
    opts.update_urls = ["%s/gh/%s%s/%s/%s" % (m, args.repo, ref, args.dir.strip("/"), fname)
                        for m in MIRRORS]
    source = u2s.build_source(adapter, opts)
    # manifest 里的 publishOrigins 跟着实际托管地址走
    source["manifest"].setdefault("network", {})["publishOrigins"] = MIRRORS
    body = json.dumps(source, ensure_ascii=False, indent=2).encode("utf-8")
    return adapter, fname, body, opts.update_urls, base


def main(argv=None):
    ap = argparse.ArgumentParser(description="生成视频源并直接发布到 GitHub（输出可导入的 CDN 地址）")
    ap.add_argument("urls", nargs="+", help="影视站网址，可多个")
    ap.add_argument("--repo", required=True, help="GitHub 仓库，如 yourname/hg-src")
    ap.add_argument("--dir", default="src", help="仓库里的目录，默认 src")
    ap.add_argument("--branch", default="main", help="分支，默认 main")
    ap.add_argument("--tag", default="", help="打一个 tag（推荐），如 v26，URL 用 @v26 不吃旧缓存")
    ap.add_argument("--token", default="", help="GitHub token；不填读 GITHUB_TOKEN / GH_TOKEN / ~/.github_token")
    ap.add_argument("--private", action="store_true", help="仓库不存在时建成私有库（CDN 将无法访问）")
    ap.add_argument("--out", default="out", help="本地也存一份，默认 out")
    ap.add_argument("--name", default="", help="源名称")
    ap.add_argument("--id", dest="source_id", default="", help="源 id")
    ap.add_argument("--version", default="1.0.0", help="版本号")
    ap.add_argument("--author", default="url2src", help="作者")
    ap.add_argument("--engine", default="auto", choices=["auto", "maccms", "xml", "json", "html"])
    ap.add_argument("--api", default="", help="强制接口地址")
    ap.add_argument("--list-url", default="", help="强制列表模板")
    ap.add_argument("--detail-url", default="", help="强制详情模板")
    ap.add_argument("--search-url", default="", help="强制搜索模板")
    ap.add_argument("--sign-key", default="", help="ed25519 私钥路径")
    ap.add_argument("--key-id", default="url2src-k1", help="签名 keyId")
    ap.add_argument("--no-upload", action="store_true", help="只生成不推送（试跑）")
    args = ap.parse_args(argv)

    tok = token_from(args)
    if not args.no_upload and not tok:
        print("没有 token：先 set GITHUB_TOKEN=ghp_xxx，或写进 ~/.github_token")
        return 2

    gh = GH(tok) if tok else None
    if not args.no_upload:
        ok, repo = gh.ensure_repo(args.repo, private=args.private)
        if not ok:
            return 1
        args.branch = repo.get("default_branch") or args.branch
        if args.private:
            print("[warn] 私有仓库的 jsDelivr 地址不可用，导入会失败")

    os.makedirs(args.out, exist_ok=True)
    results, uploaded = [], False
    for url in args.urls:
        try:
            adapter, fname, body, urls, base = build(url, args)
        except SystemExit as e:
            print("[err] %s" % e)
            continue
        local = os.path.join(args.out, fname)
        with open(local, "wb") as f:
            f.write(body)
        chans = len(json.loads(body)["manifest"]["catalog"]["channels"])
        print("[gen] %s  引擎=%s  分类=%d  → %s" % (adapter["origin"], adapter["engine"], chans, local))
        remote = "%s/%s" % (args.dir.strip("/"), fname)
        if not args.no_upload:
            ok, _sha = gh.put_file(args.repo, remote, body,
                                   "source: %s (%s)" % (adapter["origin"], args.version))
            if not ok:
                continue
            uploaded = True
            print("[push] %s/%s" % (args.repo, remote))
        results.append((adapter["origin"], urls))

    if uploaded and args.tag:
        sha = gh.head_sha(args.repo, args.branch)
        gh.make_tag(args.repo, args.tag, sha)

    print("\n==== 导入地址（粘进软件的「视频源」）====")
    for origin, urls in results:
        print("\n# %s" % origin)
        for u in urls:
            print("  " + u)
    if not args.tag:
        print("\n提示：不带 --tag 时地址用 @main，jsDelivr 有 12 小时缓存；"
              "改完想立刻生效就加 --tag vN 并换用 @vN 地址。")
    return 0


if __name__ == "__main__":
    sys.exit(main())