#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地 mock 影视站：苹果CMS JSON 接口 + 苹果CMS v10 模板 HTML，用于测试 url2src。"""
import argparse
import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TYPES = [{"type_id": 1, "type_name": "电影"},
         {"type_id": 2, "type_name": "电视剧"},
         {"type_id": 3, "type_name": "动漫"}]

VIDEOS = []
for i in range(6):
    vid = 100 + i
    VIDEOS.append({
        "vod_id": vid,
        "vod_name": "测试影片%d" % (i + 1),
        "vod_pic": "/u/%d.jpg" % vid,
        "vod_remarks": "更新至%d集" % (i + 1),
        "vod_year": "2025",
        "vod_area": "大陆",
        "type_name": "电影" if i % 2 == 0 else "电视剧",
        "vod_actor": "演员甲,演员乙",
        "vod_director": "导演丙",
        "vod_content": "第%d部测试影片的剧情简介。" % (i + 1),
        "vod_play_from": "lzm3u8$$$hnm3u8",
        "vod_play_url": ("第01集$https://cdn.mock.local/hls/%d/1.m3u8#第02集$https://cdn.mock.local/hls/%d/2.m3u8"
                         "$$$第01集$https://cdn2.mock.local/x/%d/1.m3u8") % (vid, vid, vid),
    })


def api_response(path, query):
    ac = (query.get("ac") or [""])[0]
    if ac == "list":
        return {"code": 1, "msg": "数据列表", "page": 1, "pagecount": 1, "limit": "20",
                "total": len(VIDEOS), "class": TYPES, "list": VIDEOS[:3]}
    if ac == "videolist":
        t = (query.get("t") or [""])[0]
        wd = (query.get("wd") or [""])[0]
        pg = int((query.get("pg") or ["1"])[0] or 1)
        rows = VIDEOS
        if wd:
            rows = [v for v in VIDEOS if wd in v["vod_name"]]
        if t:
            rows = [v for v in rows if str(v["vod_id"])[-1] in ("0", "2", "4") or t == "1"]
        return {"code": 1, "msg": "数据列表", "page": pg, "pagecount": 3, "limit": "20",
                "total": len(rows), "class": TYPES, "list": rows}
    if ac == "detail":
        ids = (query.get("ids") or [""])[0]
        wd = (query.get("wd") or [""])[0]
        if ids:
            rows = [v for v in VIDEOS if str(v["vod_id"]) == ids]
        elif wd:
            rows = [v for v in VIDEOS if wd in v["vod_name"]]
        else:
            rows = VIDEOS[:1]
        return {"code": 1, "msg": "数据列表", "page": 1, "pagecount": 1, "limit": "20",
                "total": len(rows), "list": rows}
    return {"code": 0, "msg": "未知请求"}


def item_html(v):
    return (
        '<div class="module-item">'
        '<div class="module-item-pic">'
        '<a href="/voddetail/{id}.html" title="{name}">'
        '<img class="lazyload" data-src="{pic}" alt="{name}">'
        '</a></div>'
        '<div class="module-item-title"><a href="/voddetail/{id}.html">{name}</a></div>'
        '<span class="module-item-text">{note}</span>'
        '</div>'
    ).format(id=v["vod_id"], name=v["vod_name"], pic=v["vod_pic"], note=v["vod_remarks"])


def page_html(title, body):
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>%s</title></head><body>'
        '<header><nav>'
        '<a href="/">首页</a>'
        '<a href="/vodshow/1--------1---.html">电影</a>'
        '<a href="/vodshow/2--------1---.html">电视剧</a>'
        '<a href="/vodshow/3--------1---.html">动漫</a>'
        '</nav>'
        '<form action="/vodsearch/-------------.html" method="get">'
        '<input type="text" name="wd" placeholder="搜索"><button type="submit">搜索</button></form>'
        '</header>%s</body></html>'
    ) % (title, body)


def home_body():
    items = "".join(item_html(v) for v in VIDEOS[:3])
    pager = ('<div class="pagination">'
             '<a href="/vodshow/1--------1---.html">1</a>'
             '<a href="/vodshow/1--------2---.html">2</a>'
             '<a href="/vodshow/1--------3---.html">3</a></div>')
    return '<div class="module-list">%s</div>%s' % (items, pager)


def list_body(qs):
    items = "".join(item_html(v) for v in VIDEOS[3:])
    pager = ('<div class="pagination">'
             '<a href="/vodshow/1--------1---.html">1</a>'
             '<a href="/vodshow/1--------2---.html">2</a>'
             '<a href="/vodshow/1--------3---.html">3</a></div>')
    return '<div class="module-list">%s</div>%s' % (items, pager)


def detail_body(vid):
    v = next((x for x in VIDEOS if str(x["vod_id"]) == str(vid)), VIDEOS[0])
    return (
        '<div class="module-info">'
        '<h1>%s</h1>'
        '<div class="module-info-pic"><img src="%s" alt="%s"></div>'
        '<div class="module-info-introduction"><p>%s</p></div>'
        '</div>'
        '<div class="module-play-list">'
        '<a href="/vodplay/%s-1-1.html">第01集</a>'
        '<a href="/vodplay/%s-1-2.html">第02集</a>'
        '<a href="/vodplay/%s-2-1.html">第01集</a>'
        '</div>'
    ) % (v["vod_name"], v["vod_pic"], v["vod_name"], v["vod_content"],
         vid, vid, vid)


PLAY_PAGE = (
    '<!doctype html><html><head><meta charset="utf-8"><title>播放</title></head><body>'
    '<div id="player"></div>'
    '<script>var player_aaaa={"flag":"play","encrypt":0,'
    '"url":"https:\\/\\/cdn.mock.local\\/hls\\/100\\/1.m3u8","from":"lzm3u8"};</script>'
    '</body></html>'
)


class Handler(BaseHTTPRequestHandler):
    mode = "api"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path.startswith("/api.php"):
            if self.mode != "api":
                return self._send(404, "not found")
            data = api_response(path, query)
            return self._send(200, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")

        if path == "/":
            return self._send(200, page_html("测试影视站 - 免费在线观看", home_body()))
        if path.startswith("/vodshow/"):
            return self._send(200, page_html("测试影视站 - 列表", list_body(parsed.query)))
        if path.startswith("/voddetail/"):
            vid = path.rsplit("/", 1)[-1].replace(".html", "") or "100"
            return self._send(200, page_html("测试影视站 - 详情", detail_body(vid)))
        if path.startswith("/vodplay/"):
            return self._send(200, PLAY_PAGE)
        if path.startswith("/vodsearch/"):
            wd = (query.get("wd") or [""])[0]
            rows = [v for v in VIDEOS if wd and wd in v["vod_name"]] or VIDEOS[:2]
            body = '<div class="module-list">%s</div>' % "".join(item_html(v) for v in rows)
            return self._send(200, page_html("测试影视站 - 搜索", body))
        if path.startswith("/u/"):
            return self._send(404, "no image")
        return self._send(404, "not found")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--mode", default="api", choices=["api", "html"])
    args = ap.parse_args()
    Handler.mode = args.mode
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print("PORT=%d" % srv.server_address[1], flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()