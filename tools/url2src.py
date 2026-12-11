#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
url2src.py —— 输入一个影视站网址，自动探测接口/模板，生成 HGhubX 外置视频源 JSON
（manifest + 内联 QuickJS 插件 + updateUrls [+ 可选 ed25519 签名]）

用法：
    python url2src.py https://example.com
    python url2src.py https://example.com -o out --publish-base https://cdn.jsdelivr.net/gh/USER/REPO@main/src
    python url2src.py https://a.com https://b.com --tvbox

只依赖标准库（Python 3.8+）。
"""

import argparse
import base64
import hashlib
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

UA = ("Mozilla/5.0 (Linux; Android 10; SM-G981B) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0.0.0 Mobile Safari/537.36")
ROOT = os.path.dirname(os.path.abspath(__file__))
ENGINE_JS = os.path.join(ROOT, "engine.js")

# ==========================================================================
# 网络
# ==========================================================================
_SSL_CTX = ssl.create_default_context()
_SSL_LAX = ssl._create_unverified_context()


def http_get(url, timeout=12, headers=None, referer=None):
    """返回 (text, final_url, status, ctype)；失败返回 (None, url, 0, '')"""
    hdrs = {
        "User-Agent": UA,
        "Accept": "text/html,application/json,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
        "Accept-Encoding": "identity",
    }
    if referer:
        hdrs["Referer"] = referer
    if headers:
        hdrs.update(headers)
    for ctx in (_SSL_CTX, _SSL_LAX):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "") or ""
                return _decode(raw, ctype), resp.geturl(), resp.status, ctype
        except urllib.error.HTTPError as e:
            try:
                raw = e.read()
            except Exception:
                raw = b""
            ctype = (e.headers or {}).get("Content-Type", "") if e.headers else ""
            if e.code in (403, 404, 405, 500, 502, 503):
                return _decode(raw, ctype or ""), url, e.code, ctype or ""
            continue
        except (ssl.SSLError, urllib.error.URLError, socket.timeout, ConnectionError, OSError):
            continue
        except Exception:
            continue
    return None, url, 0, ""


def _decode(raw, ctype):
    if not raw:
        return ""
    if raw[:2] == b"\x1f\x8b":
        import gzip
        try:
            raw = gzip.decompress(raw)
        except Exception:
            pass
    m = re.search(r"charset=([\w\-]+)", ctype or "", re.I)
    encs = []
    if m:
        encs.append(m.group(1))
    encs += ["utf-8", "gb18030", "gbk", "big5"]
    for enc in encs:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def try_json(text):
    if not text:
        return None
    t = text.lstrip("\ufeff").strip()
    try:
        return json.loads(t)
    except Exception:
        pass
    i, j = t.find("{"), t.rfind("}")
    if i >= 0 and j > i:
        try:
            return json.loads(t[i:j + 1])
        except Exception:
            pass
    i, j = t.find("["), t.rfind("]")
    if i >= 0 and j > i:
        try:
            return json.loads(t[i:j + 1])
        except Exception:
            pass
    return None


# ==========================================================================
# 极简 DOM / 选择器（用于自动识别网页结构）
# ==========================================================================
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input",
             "link", "meta", "param", "source", "track", "wbr", "!doctype"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "text")

    def __init__(self, tag="", attrs=None, parent=None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children = []
        self.parent = parent
        self.text = ""

    def classes(self):
        return (self.attrs.get("class") or "").split()

    def __repr__(self):
        return "<%s %s>" % (self.tag, " ".join(self.classes()[:2]))


class _DomBuilder(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.root = Node("#root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: (v or "") for k, v in attrs}, self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        node = Node(tag, {k: (v or "") for k, v in attrs}, self.stack[-1])
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.stack:
            self.stack[-1].text += data


def parse_html(html):
    b = _DomBuilder()
    try:
        b.feed(html or "")
        b.close()
    except Exception:
        pass
    return b.root


def iter_nodes(root):
    stack = [root]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.children))


def text_of(node, depth=0):
    if node is None:
        return ""
    parts = [node.text]
    if depth < 8:
        for c in node.children:
            parts.append(text_of(c, depth + 1))
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _compound_match(node, part):
    m = re.match(r"^([a-zA-Z0-9]+|\*)?((?:[.#][\w\-]+|\[[^\]]+\])*)$", part)
    if not m:
        return False
    tag, rest = m.group(1) or "", m.group(2) or ""
    if tag and tag != "*" and node.tag.lower() != tag.lower():
        return False
    for token in re.findall(r"[.#][\w\-]+|\[[^\]]+\]", rest):
        if token[0] == ".":
            if token[1:] not in node.classes():
                return False
        elif token[0] == "#":
            if node.attrs.get("id") != token[1:]:
                return False
        else:
            body = token[1:-1]
            if "=" in body:
                k, v = body.split("=", 1)
                v = v.strip("\"'")
                if node.attrs.get(k.strip()) != v:
                    return False
            elif body.strip() not in node.attrs:
                return False
    return True


def find_all(root, selector, limit=4000):
    """descendant 组合选择器，如 'div.module-item a[href]'"""
    parts = [p for p in (selector or "").split() if p]
    if not parts:
        return []
    current = [root]
    for part in parts:
        nxt, seen = [], set()
        for c in current:
            for d in iter_nodes(c):
                if d is c:
                    continue
                if _compound_match(d, part):
                    key = id(d)
                    if key not in seen:
                        seen.add(key)
                        nxt.append(d)
                if len(nxt) >= limit:
                    break
        current = nxt
        if not current:
            return []
    return current


def css_of(node, token_keyword=None):
    """把节点变成可用选择器：tag.class"""
    classes = node.classes()
    if not classes:
        return node.tag
    if token_keyword:
        for c in classes:
            if re.search(token_keyword, c, re.I):
                return "%s.%s" % (node.tag, c)
    return "%s.%s" % (node.tag, classes[0])


# ==========================================================================
# maccms 接口探测
# ==========================================================================
API_CANDIDATES = [
    "/api.php/provide/vod/",
    "/api.php/provide/vod/at/json/",
    "/api.php/provide/vod/from/json/",
    "/api.php/provide/json/",
    "/index.php/api/vod",
    "/api.php/provide/vod",
    "/vod/api.php/provide/vod/",
    "/inc/api.php/provide/vod/",
    "/api/json.php",
    "/api.php/provide/vod/at/xml/",
]


def _types_from_list(j):
    """接口不给 class 数组时，从视频列表里反推分类"""
    if not isinstance(j, dict):
        return []
    rows = j.get("list") or (j.get("data") or {}).get("list") if isinstance(j.get("data"), dict) else j.get("list")
    if not isinstance(rows, list):
        return []
    out, seen = [], set()
    for r in rows:
        if not isinstance(r, dict):
            continue
        tid = r.get("type_id") or r.get("tid")
        tname = r.get("type_name") or r.get("type")
        if tid and tname and str(tid) not in seen:
            seen.add(str(tid))
            out.append({"id": str(tid), "name": str(tname)})
    return out


def _classes_of(j):
    if not isinstance(j, dict):
        return []
    for holder in (j, j.get("data") if isinstance(j.get("data"), dict) else {}):
        arr = holder.get("class") if isinstance(holder, dict) else None
        if isinstance(arr, list):
            out = []
            for c in arr:
                if not isinstance(c, dict):
                    continue
                cid = c.get("type_id") or c.get("id") or c.get("tid")
                cname = c.get("type_name") or c.get("name")
                if cid and cname:
                    out.append({"id": str(cid), "name": str(cname)})
            if out:
                return out
    return []


def _has_videos(j):
    if not isinstance(j, dict):
        return False
    for holder in (j, j.get("data") if isinstance(j.get("data"), dict) else {}):
        if not isinstance(holder, dict):
            continue
        arr = holder.get("list")
        if isinstance(arr, list) and arr and isinstance(arr[0], dict):
            if any(k in arr[0] for k in ("vod_id", "vod_name", "vod_pic")):
                return True
    return False


def probe_maccms(origin):
    """返回 (adapter 片段, None) 或 (None, 日志)"""
    logs = []
    for path in API_CANDIDATES:
        api = origin + path
        sep = "&" if "?" in api else "?"
        for extra in ({"ac": "list"}, {"ac": "videolist", "pg": "1"}):
            qs = urllib.parse.urlencode(extra)
            text, final, status, ctype = http_get(api + sep + qs, timeout=10, referer=origin + "/")
            if not text:
                logs.append("miss %s (%s)" % (path, status))
                continue
            j = try_json(text)
            classes = _classes_of(j) if j is not None else []
            has_list = _has_videos(j) if j is not None else False
            if classes or has_list:
                return {
                    "engine": "maccms",
                    "api": api,
                    "defaultParams": {"at": "json"},
                    "classes": classes or _types_from_list(j),
                }, logs
            if "<rss" in text[:400].lower() or "<video>" in text[:2000].lower():
                return {
                    "engine": "xml",
                    "api": api,
                    "defaultParams": {"at": "xml"},
                    "classes": [],
                }, logs
            # ac=list 有时只给分类字段名不同的数据，再做一次详情探测
            if path.endswith("/"):
                dtext, _, _, _ = http_get(api + sep + "ac=detail&ids=1", timeout=10, referer=origin + "/")
                dj = try_json(dtext)
                if _classes_of(dj) or _has_videos(dj):
                    return {
                        "engine": "maccms",
                        "api": api,
                        "defaultParams": {"at": "json"},
                        "classes": _classes_of(dj),
                    }, logs
            logs.append("no-api %s" % path)
    return None, logs


# ==========================================================================
# 网页结构探测
# ==========================================================================
CATEGORY_HREF_RE = re.compile(r"/(vodtype|vodshow|type|list|category|channel|video/list)/(\d+)", re.I)
DETAIL_HREF_RE = re.compile(r"/(voddetail|vodplay|detail|video|movie|mv|show|info)/(\d+)", re.I)


def detect_categories(root):
    out, seen = [], set()
    for a in find_all(root, "a[href]"):
        href = a.attrs.get("href") or ""
        name = text_of(a)
        m = CATEGORY_HREF_RE.search(href)
        if not m or not name or len(name) > 10:
            continue
        tid = m.group(2)
        if tid in seen:
            continue
        seen.add(tid)
        out.append({"id": tid, "name": name, "href": href})
    return out[:30]


def detect_item_selector(root):
    """在首页/列表页里找出重复出现的卡片容器（取「离 a 最近、又能带出标题文字」的那层）"""
    anchors = []
    for a in find_all(root, "a[href]"):
        href = a.attrs.get("href") or ""
        if not href or href.startswith("javascript:") or href.startswith("#"):
            continue
        if not any(d.tag == "img" for d in iter_nodes(a)):
            continue
        anchors.append(a)
    if not anchors:
        return None
    cand = {}
    for a in anchors[:800]:
        node, depth = a, 0
        while node is not None and depth < 5:
            node = node.parent
            depth += 1
            if node is None or node.tag in ("#root", "body", "html"):
                break
            classes = node.classes()
            if not classes:
                continue
            sig = (node.tag, classes[0])
            rec = cand.setdefault(sig, {"n": 0, "depth": depth, "node": node, "classes": classes})
            rec["n"] += 1
            if depth < rec["depth"]:
                rec["depth"] = depth
    best = None
    for sig, rec in cand.items():
        if rec["n"] < 3:
            continue
        text_len = len(text_of(rec["node"]))
        if text_len < 2 or text_len > 90:
            continue
        kw = sum(2 for c in rec["classes"]
                 if re.search(r"(item|card|video|post|box|grid|stui|module)", c, re.I))
        score = rec["n"] * 3 + kw - rec["depth"]
        if best is None or score > best[0]:
            best = (score, rec)
    if not best:
        return None
    rec = best[1]
    node, classes = rec["node"], rec["classes"]
    token = None
    for c in classes:
        if re.search(r"(item|card|video|post|box|grid|stui|module)", c, re.I):
            token = c
            break
    token = token or classes[0]
    return {"n": rec["n"], "tag": node.tag, "classes": classes,
            "selector": "%s.%s" % (node.tag, token)}


def detect_remarks_selectors(root, item_selector):
    sels = []
    for box in find_all(root, item_selector)[:20]:
        for d in iter_nodes(box):
            for c in d.classes():
                if re.search(r"(note|remark|status|text|badge|corner|score|tip)", c, re.I):
                    sel = "%s.%s" % (d.tag, c)
                    if sel not in sels:
                        sels.append(sel)
    return sels[:4]


def guess_detail_template(href, origin):
    full = urllib.parse.urljoin(origin + "/", href)
    m = re.match(r"^(.*?)(\d+)([^\d/]*)$", full)
    if m and m.group(2) and len(m.group(2)) >= 1:
        return full[:m.start(2)] + "{id}" + full[m.end(2):]
    return full


def guess_list_template(cat_href, origin, tid):
    href = urllib.parse.urljoin(origin + "/", cat_href)
    if re.search(r"vodshow/\d+", href):
        pre = href[:href.index("vodshow/") + len("vodshow/")]
        return pre + "{cate}--------{page}---.html"
    if re.search(r"vodtype/\d+", href):
        base_ = re.sub(r"vodtype/\d+\.html.*$", "vodtype/{cate}.html", href)
        return base_
    full = re.sub(r"/%s(?=[-/_\d]|$)" % re.escape(tid), "/{cate}", href, count=1)
    return full


def guess_search_template(root, origin):
    """从首页搜索表单里提取搜索地址"""
    form_action, field = None, None
    for form in find_all(root, "form"):
        action = form.attrs.get("action") or ""
        for inp in find_all(form, "input"):
            name = (inp.attrs.get("name") or "").strip()
            if name.lower() in ("wd", "keyword", "kw", "q", "searchword", "key", "searchkey", "wd1"):
                field = name
                form_action = action
                break
        if field:
            break
    if field:
        action = urllib.parse.urljoin(origin + "/", form_action or "/")
        sep = "&" if "?" in action else "?"
        return action + sep + field + "={q}"
    return origin + "/vodsearch/-------------.html?wd={q}"


def detect_episode_pattern(root):
    """在详情页里找出剧集链接的 href 特征"""
    hits = []
    for a in find_all(root, "a[href]"):
        href = a.attrs.get("href") or ""
        if re.search(r"(vodplay|/play/|/vod/play|-1-\d+\.html)", href, re.I):
            hits.append(href)
    if hits:
        if re.search(r"vodplay", hits[0], re.I):
            return r"vodplay"
        if re.search(r"/play/", hits[0], re.I):
            return r"/play/"
    return r"vodplay|/play/|#"


def probe_html(origin):
    text, final, status, _ = http_get(origin + "/", timeout=12, referer=origin + "/")
    if not text:
        return None, ["首页打不开"]
    root = parse_html(text)
    title = ""
    m = re.search(r"<title>([\s\S]*?)</title>", text, re.I)
    if m:
        title = re.sub(r"\s+", " ", m.group(1)).strip()
    cats = detect_categories(root)
    det = detect_item_selector(root)
    item_selector = det["selector"] if det else "li"
    remarks = detect_remarks_selectors(root, item_selector) if det else []
    list_tpl = None
    if cats:
        list_tpl = guess_list_template(cats[0]["href"], origin, cats[0]["id"])
    detail_tpl = None
    for a in find_all(root, "a[href]"):
        href = a.attrs.get("href") or ""
        if DETAIL_HREF_RE.search(href):
            detail_tpl = guess_detail_template(href, origin)
            break
    if not detail_tpl:
        detail_tpl = origin + "/voddetail/{id}.html"
    search_tpl = guess_search_template(root, origin)

    ep_pattern = r"vodplay|/play/"
    media_hosts = []
    # 抓一个详情页确认剧集与播放域名
    sample_id = None
    if "{id}" in detail_tpl:
        for a in find_all(root, "a[href]"):
            href = a.attrs.get("href") or ""
            mm = DETAIL_HREF_RE.search(href)
            if mm:
                sample_id = mm.group(2)
                break
    if sample_id:
        durl = detail_tpl.replace("{id}", sample_id)
        dtext, _, _, _ = http_get(durl, timeout=12, referer=origin + "/")
        if dtext:
            droot = parse_html(dtext)
            ep_pattern = detect_episode_pattern(droot)
            for a in find_all(droot, "a[href]"):
                href = a.attrs.get("href") or ""
                if re.search(ep_pattern, href, re.I):
                    purl = urllib.parse.urljoin(durl, href)
                    ptext, _, _, _ = http_get(purl, timeout=10, referer=durl)
                    if ptext:
                        for murl in re.findall(r"https?://[^\s\"'<>\\]+?\.(?:m3u8|mp4|flv)", ptext.replace("\\/", "/")):
                            host = urllib.parse.urlsplit(murl).netloc
                            if host and host not in media_hosts:
                                media_hosts.append(host)
                    break

    adapter = {
        "engine": "html",
        "classes": [{"id": c["id"], "name": c["name"]} for c in cats],
        "detail": detail_tpl,
        "list": list_tpl or (origin + "/"),
        "search": search_tpl,
        "epPattern": ep_pattern,
        "sel": {
            "item": [item_selector],
            "link": ["a[href]"],
            "itemTitle": ([".module-item-title", ".title", "h3", ".name", ".vodname", "p"]),
            "title": ["h1", ".module-info-name", ".vodh", ".video-title", "title"],
            "cover": [".module-item-pic img", ".vodImg img", "img.lazyload", ".pic img", "img"],
            "remarks": remarks + [".module-item-text", ".pic-text", ".note", ".remarks", ".continu", ".state"],
            "episode": ["a[href]"],
            "content": [".module-info-introduction", ".vod_content", ".content", "#content", ".desc"]
        },
        "mediaHosts": media_hosts,
        "siteTitle": title,
    }
    return adapter, []


# ==========================================================================
# 组装 adapter / manifest
# ==========================================================================
def normalize_origin(raw):
    raw = (raw or "").strip()
    if not raw:
        return ""
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    p = urllib.parse.urlsplit(raw)
    return "%s://%s" % (p.scheme, p.netloc)


def load_engine_template():
    with open(ENGINE_JS, "r", encoding="utf-8") as f:
        return f.read()


def slugify(host):
    s = re.sub(r"[^a-z0-9]+", "-", (host or "site").lower()).strip("-")
    return s or "site"


def build_adapter(url, engine="auto", api=None, list_url=None, detail_url=None,
                  search_url=None, ua=None):
    origin = normalize_origin(url)
    if not origin:
        raise SystemExit("网址无效：%r" % url)
    adapter = {"origin": origin, "classes": [], "headers": {}, "ua": ua or UA}
    logs = []
    chosen = None

    if api:
        chosen = {"engine": "maccms", "api": api, "defaultParams": {"at": "json"}, "classes": []}
        if re.search(r"\{page\}|\{q\}", api):
            chosen["engine"] = "json"
    elif engine in ("auto", "maccms", "xml"):
        got, logs = probe_maccms(origin)
        if got:
            chosen = got
    if not chosen and engine in ("auto", "html", "json"):
        got, logs2 = probe_html(origin)
        logs += logs2
        if got:
            chosen = got
    if not chosen:
        chosen = {"engine": "html", "classes": [], "detail": origin + "/voddetail/{id}.html",
                  "list": origin + "/", "search": origin + "/vodsearch/-------------.html?wd={q}",
                  "epPattern": "vodplay|/play/",
                  "sel": {"item": ["li"], "link": ["a[href]"], "itemTitle": [".title", "h3", "a"],
                          "title": ["h1", "title"], "cover": ["img"], "remarks": [".note"],
                          "episode": ["a[href]"], "content": [".content"]},
                  "mediaHosts": [], "siteTitle": ""}

    adapter.update(chosen)
    if list_url:
        adapter["list"] = list_url
    if detail_url:
        adapter["detail"] = detail_url
    if search_url:
        adapter["search"] = search_url

    # 分类补齐（接口偶发只回几个分类：重试 + 与列表里的 type 合并）
    if adapter["engine"] in ("maccms", "xml"):
        api = adapter.get("api") or ""
        sep = "&" if "?" in api else "?"
        if len(adapter.get("classes") or []) < 8:
            best = list(adapter.get("classes") or [])
            for _ in range(2):
                text, _, _, _ = http_get(api + sep + "ac=list", timeout=12, referer=origin + "/")
                got = _classes_of(try_json(text or ""))
                if len(got) > len(best):
                    best = got
                if len(best) >= 8:
                    break
            if len(best) < 8:
                text, _, _, _ = http_get(api + sep + "ac=videolist&pg=1", timeout=12,
                                         referer=origin + "/")
                seen = {c["id"] for c in best}
                for c in _types_from_list(try_json(text or "")):
                    if c["id"] not in seen:
                        best.append(c)
                        seen.add(c["id"])
            adapter["classes"] = best

    if not adapter.get("classes"):
        if adapter["engine"] in ("maccms", "xml"):
            api = adapter["api"]
            sep = "&" if "?" in api else "?"
            text, _, _, _ = http_get(api + sep + "ac=list", timeout=10, referer=origin + "/")
            adapter["classes"] = _classes_of(try_json(text or ""))
            if not adapter["classes"]:
                text, _, _, _ = http_get(api + sep + "ac=videolist&pg=1", timeout=10,
                                         referer=origin + "/")
                adapter["classes"] = _types_from_list(try_json(text or ""))
        if not adapter.get("classes"):
            text, _, _, _ = http_get(origin + "/", timeout=10, referer=origin + "/")
            if text:
                adapter["classes"] = [{"id": c["id"], "name": c["name"]}
                                      for c in detect_categories(parse_html(text))]
    if not adapter.get("classes"):
        adapter["classes"] = [{"id": "1", "name": "全部"}]

    # 站点名
    site_title = adapter.pop("siteTitle", "") or ""
    site_title = re.sub(r"[-_|·—].*$", "", site_title).strip() or urllib.parse.urlsplit(origin).netloc
    adapter["siteTitle"] = site_title

    # 采集接口站：顺手探一个详情，把 m3u8 所在域名带进 mediaOrigins
    if adapter["engine"] in ("maccms", "xml") and not adapter.get("mediaHosts"):
        try:
            adapter["mediaHosts"] = probe_media_hosts(adapter, origin)
        except Exception:
            adapter["mediaHosts"] = []
    return adapter, logs


def probe_media_hosts(adapter, origin):
    api = adapter.get("api") or ""
    if not api:
        return []
    sep = "&" if "?" in api else "?"
    text, _, _, _ = http_get(api + sep + "ac=videolist&pg=1", timeout=10, referer=origin + "/")
    j = try_json(text or "")
    rows = []
    if isinstance(j, dict):
        rows = j.get("list") or []
        if not rows and isinstance(j.get("data"), dict):
            rows = j["data"].get("list") or []
    vid = ""
    if rows and isinstance(rows[0], dict):
        vid = str(rows[0].get("vod_id") or rows[0].get("id") or "")
    own = urllib.parse.urlsplit(origin).netloc
    hosts = []
    for row in rows[:12]:
        if not isinstance(row, dict):
            continue
        pic = str(row.get("vod_pic") or row.get("pic") or "")
        if "://" in pic:
            net = urllib.parse.urlsplit(pic).netloc
            if net and net != own and net not in hosts:
                hosts.append(net)
    if not vid:
        return hosts[:6]
    dtext, _, _, _ = http_get(api + sep + "ac=detail&ids=" + vid, timeout=10, referer=origin + "/")
    if not dtext:
        return hosts[:6]
    for murl in re.findall(r"https?://[^\s\"'<>\\$#]+?\.(?:m3u8|mp4|flv)", dtext.replace("\\/", "/")):
        net = urllib.parse.urlsplit(murl).netloc
        if net and net != own and net not in hosts:
            hosts.append(net)
    return hosts[:8]


def adapter_origins(adapter):
    """站点自身 + 模板里出现的其它域名（接口分域名时很常见）+ www 变体"""
    origins = [adapter["origin"]]
    for key in ("api", "detail", "list", "search"):
        tpl = adapter.get(key) or ""
        if "://" not in tpl:
            continue
        p = urllib.parse.urlsplit(tpl)
        if not p.netloc:
            continue
        o = "%s://%s" % (p.scheme, p.netloc)
        if o not in origins:
            origins.append(o)
    out = []
    for o in origins:
        if o not in out:
            out.append(o)
        p = urllib.parse.urlsplit(o)
        net = p.netloc
        if re.match(r"^\d+\.\d+\.\d+\.\d+", net):
            continue
        alt = net[4:] if net.startswith("www.") else "www." + net
        alt_o = "%s://%s" % (p.scheme, alt)
        if alt_o not in out:
            out.append(alt_o)
    return out


def media_hosts_of(adapter):
    hosts = []
    for h in [adapter["origin"]] + list(adapter.get("mediaHosts") or []):
        net = urllib.parse.urlsplit(h if "://" in h else "https://" + h).netloc
        if net and net not in hosts:
            hosts.append(net)
    return hosts


def build_manifest(adapter, opts):
    origin = adapter["origin"]
    netloc = urllib.parse.urlsplit(origin).netloc
    slug = slugify(netloc)
    classes = adapter.get("classes") or [{"id": "1", "name": "全部"}]
    channels = [{"id": str(c["id"]), "label": c["name"], "kind": "video", "sorts": ["latest"]}
                for c in classes[:24]]
    media_hosts = media_hosts_of(adapter)
    publish_hosts = []
    for u in opts.update_urls:
        h = urllib.parse.urlsplit(u).netloc
        if h and h not in publish_hosts:
            publish_hosts.append(h)

    manifest = {
        "schemaVersion": 1,
        "id": opts.source_id or ("com.url2src." + slug.replace("-", "")),
        "name": opts.name or adapter.get("siteTitle") or netloc,
        "version": opts.version,
        "apiVersion": "1",
        "description": "%s · url2src 自动生成外置源（%s 引擎，%d 个分类）" % (
            adapter.get("siteTitle") or netloc, adapter["engine"], len(classes)),
        "author": opts.author,
        "runtime": {"kind": "quickjs", "entry": "inline"},
        "network": {
            "origins": adapter_origins(adapter),
            "mediaOrigins": ["https://" + h for h in media_hosts],
            "publishOrigins": ["https://" + h for h in publish_hosts],
        },
        "capabilities": {
            "home": True,
            "search": True,
            "catalog": {"categories": True, "topics": False, "tags": False,
                        "rankings": False, "authors": False},
            "detail": {"episodes": True, "related": False, "comments": False},
            "playback": {"hls": True, "mp4": True, "subtitles": False},
            "posts": False,
            "account": False,
            "lines": True,
        },
        "catalog": {
            "shortcuts": [{"id": "newest", "label": "最新更新", "icon": "clock"}],
            "channels": channels,
        },
    }
    return manifest


def render_code(adapter):
    tpl = load_engine_template()
    payload = {k: v for k, v in adapter.items() if k != "siteTitle"}
    js = tpl.replace("__ADAPTER_JSON__", json.dumps(payload, ensure_ascii=False, indent=2))
    return js


def build_source(adapter, opts):
    manifest = build_manifest(adapter, opts)
    code = render_code(adapter)
    source = {
        "schemaVersion": 1,
        "manifest": manifest,
        "code": code,
        "updateUrls": list(opts.update_urls),
    }
    if opts.sign_key:
        source["signature"] = sign_source(source, opts.sign_key, opts.key_id)
    return source


def build_tvbox(adapter, opts):
    if adapter["engine"] not in ("maccms", "xml", "json"):
        return None
    netloc = urllib.parse.urlsplit(adapter["origin"]).netloc
    key = slugify(netloc)
    api = adapter.get("api") or ""
    if adapter["engine"] == "json":
        api = api.replace("{page}", "1").replace("{cate}", "").replace("{q}", "")
    site = {
        "key": key,
        "name": adapter.get("siteTitle") or netloc,
        "type": 1,
        "api": api,
        "searchable": 1,
        "quickSearch": 1,
        "filterable": 1,
    }
    return {
        "sites": [site],
        "parses": [],
        "flags": [],
        "lives": [],
        "wallpaper": "",
        "spider": "",
    }


# ==========================================================================
# ed25519 签名（纯标准库，RFC 8032）
# ==========================================================================
_P = 2 ** 255 - 19
_Q = 2 ** 252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _sha512(data):
    return hashlib.sha512(data).digest()


def _pt_add(P, Q):
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % _P
    B = (P[1] + P[0]) * (Q[1] + Q[0]) % _P
    C = 2 * P[3] * Q[3] * _D % _P
    D_ = 2 * P[2] * Q[2] % _P
    E, F, G, H = B - A, D_ - C, D_ + C, B + A
    return [E * F % _P, G * H % _P, F * G % _P, E * H % _P]


def _pt_mul(P, e):
    Q = [0, 1, 1, 0]
    while e > 0:
        if e & 1:
            Q = _pt_add(Q, P)
        P = _pt_add(P, P)
        e >>= 1
    return Q


def _pt_eq(P, Q):
    return (P[0] * Q[2] - Q[0] * P[2]) % _P == 0 and (P[1] * Q[2] - Q[1] * P[2]) % _P == 0


def _xrecover(y):
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = x * _I % _P
    if x % 2 != 0:
        x = _P - x
    return x


_GY = 4 * pow(5, _P - 2, _P) % _P
_GX = _xrecover(_GY)
G = [_GX % _P, _GY % _P, 1, _GX * _GY % _P]


def _sha512_modq(data):
    return int.from_bytes(_sha512(data), "little") % _Q


def _secret_key(seed):
    h = _sha512(seed)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= (1 << 254)
    return a, h[32:]


def public_key(seed):
    a, _ = _secret_key(seed)
    return _encode_point(_pt_mul(G, a))


def _encode_point(P):
    zinv = pow(P[2], _P - 2, _P)
    x = P[0] * zinv % _P
    y = P[1] * zinv % _P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decode_point(s):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = x * _I % _P
    if (x * x - x2) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return [x, y, 1, x * y % _P]


def ed25519_sign(msg, seed):
    a, prefix = _secret_key(seed)
    pub = _encode_point(_pt_mul(G, a))
    r = _sha512_modq(prefix + msg)
    R = _pt_mul(G, r)
    Rb = _encode_point(R)
    h = _sha512_modq(Rb + pub + msg)
    s = (r + h * a) % _Q
    return Rb + int.to_bytes(s, 32, "little")


def _read_key(path):
    with open(path, "rb") as f:
        raw = f.read()
    if b"-----BEGIN" in raw:
        body = re.sub(rb"-----[^-]+-----", b"", raw)
        raw = base64.b64decode(re.sub(rb"\s+", b"", body))
        if len(raw) == 48:  # PKCS8
            raw = raw[-32:]
        elif len(raw) == 32:
            pass
    raw = raw.strip()
    if len(raw) == 64 and re.fullmatch(rb"[0-9a-fA-F]{64}", raw):
        raw = bytes.fromhex(raw.decode())
    elif len(raw) != 32:
        try:
            raw = base64.urlsafe_b64decode(raw + b"=" * (-len(raw) % 4))
        except Exception:
            pass
    if len(raw) != 32:
        raise SystemExit("私钥格式不对：需要 32 字节 ed25519 seed（hex / base64 / PEM）")
    return raw


def b64u(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def sign_source(source, key_path, key_id):
    seed = _read_key(key_path)
    payload = json.dumps({"manifest": source["manifest"], "code": source["code"]},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    sig = ed25519_sign(payload, seed)
    return {
        "algorithm": "ed25519",
        "keyId": key_id,
        "publicKey": b64u(public_key(seed)),
        "sig": b64u(sig),
    }


# ==========================================================================
# CLI
# ==========================================================================
def default_update_urls(publish_base, slug):
    if not publish_base:
        return ["https://your-host.example/%s.json" % slug]
    base = publish_base.rstrip("/")
    urls = ["%s/%s.json" % (base, slug)]
    m = re.match(r"^https?://cdn\.jsdelivr\.net/gh/([^/]+)/([^/@]+)(?:@([^/]+))?/?(.*)$", base)
    if m:
        user, repo, branch, sub = m.group(1), m.group(2), m.group(3) or "main", (m.group(4) or "").strip("/")
        path = (sub + "/" if sub else "") + slug + ".json"
        urls.append("https://fastly.jsdelivr.net/gh/%s/%s@%s/%s" % (user, repo, branch, path))
        urls.append("https://raw.githubusercontent.com/%s/%s/%s/%s" % (user, repo, branch, path))
        return urls
    m = re.match(r"^https?://cdn\.jsdelivr\.net/npm/(.+)$", base)
    if m:
        pkg = m.group(1).strip("/")
        urls.append("https://fastly.jsdelivr.net/npm/%s/%s.json" % (pkg, slug))
        urls.append("https://unpkg.com/%s/%s.json" % (pkg, slug))
    return urls


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="把影视站网址转成 HGhubX 外置视频源 JSON（manifest + 内联 QuickJS）")
    ap.add_argument("urls", nargs="*", help="站点地址，可多个")
    ap.add_argument("-o", "--out", default="out", help="输出目录，默认 out")
    ap.add_argument("--name", default="", help="源名称")
    ap.add_argument("--id", dest="source_id", default="", help="源 id，如 com.me.demo")
    ap.add_argument("--version", default="1.0.0", help="版本号，默认 1.0.0")
    ap.add_argument("--author", default="url2src", help="作者字段")
    ap.add_argument("--engine", default="auto", choices=["auto", "maccms", "xml", "json", "html"],
                    help="强制引擎，默认自动探测")
    ap.add_argument("--api", default="", help="强制接口地址（maccms 接口或含 {page}/{q} 的 JSON 模板）")
    ap.add_argument("--list-url", default="", help="强制列表页模板，含 {cate}/{page}")
    ap.add_argument("--detail-url", default="", help="强制详情页模板，含 {id}")
    ap.add_argument("--search-url", default="", help="强制搜索模板，含 {q}")
    ap.add_argument("--publish-base", default="", help="源文件将来托管的目录 URL，用于生成 updateUrls")
    ap.add_argument("--update-url", action="append", default=[], help="直接指定 updateUrls，可重复")
    ap.add_argument("--sign-key", default="", help="ed25519 私钥路径（hex/base64/PEM），给了就签名")
    ap.add_argument("--key-id", default="url2src-k1", help="签名 keyId")
    ap.add_argument("--tvbox", action="store_true", help="同时输出 TVBox 格式 json")
    ap.add_argument("--file", default="", help="批量：每行一个网址的文本文件")
    ap.add_argument("--serve", type=int, default=0, help="生成后在本机起静态服务，端口例如 8787")
    ap.add_argument("--quiet", action="store_true", help="只输出结果路径")
    args = ap.parse_args(argv)

    urls = list(args.urls)
    if args.file:
        try:
            with open(args.file, "r", encoding="utf-8") as f:
                urls += [ln.strip() for ln in f if ln.strip() and not ln.strip().startswith("#")]
        except OSError as e:
            print("读不了 %s: %s" % (args.file, e))
            return 2
    if not urls:
        try:
            urls = [input("请输入影视站网址: ").strip()]
        except EOFError:
            urls = []
    urls = [u for u in urls if u]
    if not urls:
        print("没有拿到网址。用法: python url2src.py https://example.com")
        return 2

    os.makedirs(args.out, exist_ok=True)
    made = []
    for url in urls:
        adapter, logs = build_adapter(url, engine=args.engine, api=args.api,
                                      list_url=args.list_url, detail_url=args.detail_url,
                                      search_url=args.search_url)
        netloc = urllib.parse.urlsplit(adapter["origin"]).netloc
        slug = slugify(netloc)
        args.update_urls = args.update_url or default_update_urls(args.publish_base, slug)
        args.update_urls = list(args.update_urls)
        source = build_source(adapter, args)
        path = os.path.join(args.out, slug + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(source, f, ensure_ascii=False, indent=2)
        made.append((path, adapter, source))
        if args.tvbox:
            tv = build_tvbox(adapter, args)
            if tv:
                tpath = os.path.join(args.out, slug + ".tvbox.json")
                with open(tpath, "w", encoding="utf-8") as f:
                    json.dump(tv, f, ensure_ascii=False, indent=2)
                made.append((tpath, adapter, tv))
        if not args.quiet:
            det = adapter.get("sel", {}).get("item")
            print("[ok] %s" % adapter["origin"])
            print("     引擎: %-7s 分类: %d 个  %s" % (
                adapter["engine"], len(adapter.get("classes") or []),
                ("接口: " + adapter["api"]) if adapter.get("api") else
                ("详情模板: " + str(adapter.get("detail")))))
            if adapter["engine"] == "html":
                print("     列表模板: %s" % adapter.get("list"))
                print("     搜索模板: %s" % adapter.get("search"))
                print("     卡片选择器: %s" % det)
            if adapter["engine"] == "maccms" and not adapter.get("classes"):
                print("     [提示] 接口没返回分类，稍后可用 --engine html 重新生成")
            print("     输出: %s" % path)

    if args.serve:
        serve_dir(args.out, args.serve, made)
    elif not args.quiet:
        print("\n导入方式：把 json 放到你的仓库/网盘直链，填 json 的 URL；或用 --serve 8787 起本地服务后填本机地址。")
        for path, _a, _s in made:
            print("  文件: %s" % path)
    return 0


def serve_dir(outdir, port, made):
    import http.server
    import threading

    try:
        ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        ip = "127.0.0.1"

    # 占位 updateUrls 换成真正的局域网地址，宿主更新检查才不会打空
    for path, _a, source in made:
        if not isinstance(source, dict) or "updateUrls" not in source:
            continue
        name = os.path.basename(path)
        if any("your-host.example" in u for u in source.get("updateUrls") or []):
            source["updateUrls"] = ["http://%s:%d/%s" % (ip, port, name),
                                    "http://127.0.0.1:%d/%s" % (port, name)]
            net = (source.get("manifest") or {}).get("network") or {}
            if net:
                net["publishOrigins"] = ["http://%s:%d" % (ip, port), "http://127.0.0.1:%d" % port]
            with open(path, "w", encoding="utf-8") as f:
                json.dump(source, f, ensure_ascii=False, indent=2)

    os.chdir(outdir)
    handler = http.server.SimpleHTTPRequestHandler

    def run():
        srv = http.server.ThreadingHTTPServer(("0.0.0.0", port), handler)
        srv.serve_forever()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    print("\n本地源地址（手机与电脑同一 WiFi 时用第一个）：")
    for path, _a, _s in made:
        name = os.path.basename(path)
        print("  http://%s:%d/%s" % (ip, port, name))
        print("  http://127.0.0.1:%d/%s" % (port, name))
    print("按 Ctrl+C 结束。")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("已停止。")


if __name__ == "__main__":
    sys.exit(main())