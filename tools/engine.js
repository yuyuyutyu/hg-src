"use strict";
/* ==========================================================================
 * url2src · 通用外置视频源运行时（HGhubX / QuickJS 外置源格式）
 * 引擎: maccms(苹果CMS/海洋CMS JSON接口) | xml(采集XML) | json(自定义JSON) | html(网页解析)
 * 由 url2src.py 注入 CFG 后打包进源 JSON 的 "code" 字段。
 * 宿主 API: host.fetch / host.htmlQuery / host.storage / host.info
 * ========================================================================== */

const CFG = __ADAPTER_JSON__;

const UA = CFG.ua || "Mozilla/5.0 (Linux; Android 10; SM-G981B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Mobile Safari/537.36";
const CACHE_TTL = 6 * 3600 * 1000;

function s(v) {
  return v === undefined || v === null ? "" : String(v);
}

function base() {
  try {
    const info = host.info || {};
    const b = info.baseUrl || (info.origins && info.origins[0]);
    if (b && /^https?:\/\//i.test(String(b))) return String(b).replace(/\/+$/, "");
  } catch (e) { /* ignore */ }
  return String(CFG.origin || "").replace(/\/+$/, "");
}

function abs(u) {
  const v = s(u).trim();
  if (!v) return "";
  if (/^https?:\/\//i.test(v)) return v;
  if (v.indexOf("//") === 0) return "https:" + v;
  if (v.charAt(0) === "/") return base() + v;
  return base() + "/" + v.replace(/^\.?\//, "");
}

function clean(v) {
  let t = s(v);
  if (!t) return "";
  t = t.replace(/<script[\s\S]*?<\/script>/gi, " ")
    .replace(/<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<br\s*\/?>/gi, " ")
    .replace(/<[^>]*>/g, " ");
  t = t.replace(/&nbsp;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&quot;/gi, "\"")
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&mdash;/gi, "-")
    .replace(/&#(\d+);/g, function (_m, d) { try { return String.fromCharCode(Number(d)); } catch (e) { return " "; } })
    .replace(/&#x([0-9a-f]+);/gi, function (_m, d) { try { return String.fromCharCode(parseInt(d, 16)); } catch (e) { return " "; } });
  t = t.replace(/[\u200b\u200e\u200f\ufeff]/g, "");
  return t.replace(/\s+/g, " ").trim();
}

function pick(obj, keys) {
  if (!obj || typeof obj !== "object") return "";
  for (let i = 0; i < keys.length; i += 1) {
    const v = obj[keys[i]];
    if (v !== undefined && v !== null && v !== "") return v;
  }
  return "";
}

function num(v, dflt) {
  const n = Number(v);
  return isFinite(n) && n > 0 ? n : dflt;
}

/* ------------------------------- 缓存 ------------------------------- */
function store() {
  try {
    return host.storage || null;
  } catch (e) {
    return null;
  }
}

function cacheGet(key) {
  const st = store();
  if (!st) return null;
  try {
    const raw = st.get("u2s:" + key);
    if (!raw) return null;
    const o = JSON.parse(raw);
    if (!o || !o.t) return null;
    if (Date.now() - o.t > (o.ttl || CACHE_TTL)) return null;
    return o.d;
  } catch (e) {
    return null;
  }
}

function cacheSet(key, data, ttl) {
  const st = store();
  if (!st) return;
  try {
    st.set("u2s:" + key, JSON.stringify({ t: Date.now(), d: data, ttl: ttl || CACHE_TTL }));
  } catch (e) { /* 存储满时忽略 */ }
}

/* ------------------------------- 网络 ------------------------------- */
function req(url, opt) {
  opt = opt || {};
  const headers = {};
  const common = {
    "User-Agent": UA,
    "Accept": opt.json ? "application/json, text/plain, */*" : "text/html,application/xhtml+xml,application/xml,*/*",
    "Referer": base() + "/",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6"
  };
  for (const k in common) headers[k] = common[k];
  const extra = CFG.headers || {};
  for (const k in extra) headers[k] = extra[k];
  const oh = opt.headers || {};
  for (const k in oh) headers[k] = oh[k];

  const payload = { method: opt.method || "GET", url: url, headers: headers, timeoutMs: opt.timeout || 15000 };
  if (opt.body !== undefined && opt.body !== null) payload.body = opt.body;

  const res = host.fetch(payload);
  const status = res && res.status ? res.status : 0;
  const body = res && res.text !== undefined && res.text !== null ? String(res.text) : "";
  if (!res || res.ok === false || status >= 400 || (status && status < 200)) {
    throw new Error("HTTP " + status + " " + url);
  }
  if (!body) throw new Error("响应为空 " + url);
  return body;
}

function jsonOf(raw) {
  let t = s(raw).replace(/^\uFEFF/, "").trim();
  if (!t) return null;
  try { return JSON.parse(t); } catch (e) { /* 继续 */ }
  const i = t.indexOf("{"), j = t.lastIndexOf("}");
  if (i >= 0 && j > i) {
    try { return JSON.parse(t.slice(i, j + 1)); } catch (e) { /* 继续 */ }
  }
  const a = t.indexOf("["), b = t.lastIndexOf("]");
  if (a >= 0 && b > a) {
    try { return JSON.parse(t.slice(a, b + 1)); } catch (e) { /* 继续 */ }
  }
  return null;
}

/* ------------------------- 卡片标准化 ------------------------- */
function card(raw) {
  if (!raw || typeof raw !== "object") return null;
  const id = s(pick(raw, ["vod_id", "id", "video_id", "vid", "vodId"]));
  if (!id) return null;
  const title = s(pick(raw, ["vod_name", "name", "title", "vodName"]));
  const pic = s(pick(raw, ["vod_pic", "pic", "cover", "vod_pic_thumb", "pic_thumb", "vod_pic_slide"]));
  const note = s(pick(raw, ["vod_remarks", "remarks", "note", "vod_note", "state"]));
  return {
    id: id,
    video_id: id,
    title: title || ("视频 " + id),
    name: title || ("视频 " + id),
    cover: abs(pic),
    pic: abs(pic),
    remarks: note,
    note: note,
    year: s(pick(raw, ["vod_year", "year"])),
    area: s(pick(raw, ["vod_area", "area"])),
    lang: s(pick(raw, ["vod_lang", "lang"])),
    type_name: s(pick(raw, ["type_name", "type", "class", "vod_class"])),
    type_id: s(pick(raw, ["type_id", "tid"])),
    score: Number(pick(raw, ["vod_score", "score", "vod_douban_score"]) || 0) || 0,
    actor: clean(pick(raw, ["vod_actor", "actor"])),
    director: clean(pick(raw, ["vod_director", "director"])),
    content: clean(pick(raw, ["vod_blurb", "vod_content", "content", "des", "description"]))
  };
}

/* ============================= maccms ============================= */
function apiUrl(params) {
  const api = s(CFG.api);
  if (!api) throw new Error("未配置接口地址");
  const sep = api.indexOf("?") >= 0 ? "&" : "?";
  const all = {};
  const dflt = CFG.defaultParams || {};
  for (const k in dflt) all[k] = dflt[k];
  for (const k in params) all[k] = params[k];
  const kv = [];
  for (const k in all) {
    const v = all[k];
    if (v === undefined || v === null || v === "") continue;
    kv.push(encodeURIComponent(k) + "=" + encodeURIComponent(v));
  }
  return api + sep + kv.join("&");
}

function macRawList(node) {
  if (!node) return [];
  if (Array.isArray(node)) return node;
  if (Array.isArray(node.list)) return node.list;
  if (node.data && Array.isArray(node.data.list)) return node.data.list;
  if (Array.isArray(node.data)) return node.data;
  if (node.data && Array.isArray(node.data.videos)) return node.data.videos;
  return [];
}

function xmlList(text) {
  const out = [];
  const re = /<video>([\s\S]*?)<\/video>/gi;
  let m;
  while ((m = re.exec(text)) !== null) {
    const block = m[1];
    const tag = function (n) {
      const r = new RegExp("<" + n + ">([\\s\\S]*?)<\\/" + n + ">", "i").exec(block);
      return r ? r[1].replace(/<!\[CDATA\[|\]\]>/g, "").trim() : "";
    };
    const dd = [];
    const dre = /<dd\s+flag="([^"]*)"[^>]*>([\s\S]*?)<\/dd>/gi;
    let d;
    while ((d = dre.exec(block)) !== null) dd.push({ flag: d[1], url: d[2].replace(/<!\[CDATA\[|\]\]>/g, "").trim() });
    out.push({
      vod_id: tag("id"),
      vod_name: tag("name"),
      vod_pic: tag("pic"),
      vod_remarks: tag("note"),
      vod_year: tag("year"),
      vod_area: tag("area"),
      type_name: tag("type"),
      vod_actor: tag("actor"),
      vod_director: tag("director"),
      vod_content: tag("des"),
      vod_play_from: dd.map(function (x) { return x.flag; }).join("$$$"),
      vod_play_url: dd.map(function (x) { return x.url; }).join("$$$")
    });
  }
  return out;
}

function macClasses() {
  const hit = cacheGet("classes");
  if (hit && hit.length) return hit;
  let classes = [];
  try {
    const body = req(apiUrl({ ac: "list", pg: 1 }), { json: true });
    const j = jsonOf(body);
    let arr = [];
    if (j && Array.isArray(j.class)) arr = j.class;
    else if (j && j.data && Array.isArray(j.data.class)) arr = j.data.class;
    classes = arr.map(function (c) {
      return {
        id: s(pick(c, ["type_id", "id", "tid"])),
        name: s(pick(c, ["type_name", "name", "title"])),
        pid: s(pick(c, ["type_pid", "pid"]))
      };
    }).filter(function (c) { return c.id && c.name; });
  } catch (e) { /* 忽略，退回配置里的分类 */ }
  if (!classes.length) classes = (CFG.classes || []).slice();
  if (classes.length) cacheSet("classes", classes, 24 * 3600 * 1000);
  return classes;
}

function macList(params) {
  const pg = num(params.pg, 1);
  const body = req(apiUrl(Object.assign({}, params, { pg: pg })), { json: true });
  const j = jsonOf(body);
  let rawItems = [];
  if (j) rawItems = macRawList(j);
  if (!rawItems.length && /<video>/i.test(body)) rawItems = xmlList(body);
  const items = rawItems.map(card).filter(function (x) { return !!x; });
  const pages = num(pick(j || {}, ["pagecount", "page_count", "totalpage", "pages"]), 1);
  const total = num(pick(j || {}, ["total", "recordcount"]), items.length);
  const size = num(pick(j || {}, ["limit", "pagesize"]), items.length);
  return { items: items, page: pg, pages: Math.max(1, pages), total: total, size: size };
}

function macLines(raw) {
  const froms = s(pick(raw, ["vod_play_from", "play_from"])).split("$$$");
  const urls = s(pick(raw, ["vod_play_url", "play_url"])).split("$$$");
  const lines = [];
  for (let i = 0; i < urls.length; i += 1) {
    const seg = urls[i];
    if (!seg) continue;
    const eps = [];
    const parts = seg.split("#");
    for (let k = 0; k < parts.length; k += 1) {
      const one = parts[k];
      if (!one) continue;
      const cut = one.indexOf("$");
      let name = "";
      let url = "";
      if (cut >= 0) {
        name = one.slice(0, cut);
        url = one.slice(cut + 1);
      } else {
        url = one;
      }
      url = url.trim();
      if (!url) continue;
      eps.push({ name: clean(name) || ("第" + (eps.length + 1) + "集"), url: abs(url) });
    }
    if (!eps.length) continue;
    lines.push({ name: clean(froms[i]) || ("线路" + (lines.length + 1)), episodes: eps });
  }
  if (!lines.length && urls.length && s(urls[0])) {
    /* 兼容某些只给一个裸地址的采集接口 */
    const eps = urls[0].split("#").filter(Boolean).map(function (u, i) {
      return { name: "第" + (i + 1) + "集", url: abs(u) };
    });
    if (eps.length) lines.push({ name: "默认", episodes: eps });
  }
  return lines;
}

function macDetail(id) {
  const body = req(apiUrl({ ac: "detail", ids: id }), { json: true });
  const j = jsonOf(body);
  let items = [];
  if (j) items = macRawList(j);
  if (!items.length && /<video>/i.test(body)) items = xmlList(body);
  const raw = items[0] || null;
  if (!raw) throw new Error("详情不存在：" + id);
  const base0 = card(raw) || { id: s(id), title: s(id), name: s(id) };
  const lines = macLines(raw);
  const out = {};
  for (const k in base0) out[k] = base0[k];
  out.id = s(id);
  out.video_id = s(id);
  out.lines = lines;
  out.episodes = lines.length ? lines[0].episodes : [];
  out.content = clean(pick(raw, ["vod_content", "content", "des", "vod_blurb"])) || base0.content || "";
  out.linesCount = lines.length;
  return out;
}

/* ============================== html ============================== */
function q(html, selector) {
  try {
    const nodes = host.htmlQuery(html, selector);
    return nodes || [];
  } catch (e) {
    return [];
  }
}

function selOf(name) {
  const v = CFG.sel && CFG.sel[name];
  if (!v) return [];
  return Array.isArray(v) ? v : [v];
}

function nodesBy(html, name) {
  const sels = selOf(name);
  for (let i = 0; i < sels.length; i += 1) {
    const got = q(html, sels[i]);
    if (got && got.length) return got;
  }
  return [];
}

function nodeText(n) {
  return clean(n && (n.text !== undefined ? n.text : ""));
}

function nodeAttr(n, keys) {
  const a = (n && n.attrs) || {};
  for (let i = 0; i < keys.length; i += 1) {
    if (a[keys[i]]) return s(a[keys[i]]);
  }
  return "";
}

function htmlItems(html) {
  const boxes = nodesBy(html, "item");
  const out = [];
  for (let i = 0; i < boxes.length; i += 1) {
    const box = boxes[i];
    const inner = box.html || "";
    const links = q(inner, "a[href]");
    const a = links.length ? links[0] : (box.attrs && box.attrs.href ? box : null);
    if (!a) continue;
    const href = nodeAttr(a, ["href", "data-href"]);
    if (!href || /^javascript:/i.test(href)) continue;
    let title = nodeAttr(a, ["title", "data-title"]);
    if (!title) {
      let tNodes = nodesBy(inner, "itemTitle");
      if (!tNodes.length) tNodes = nodesBy(inner, "title");
      if (tNodes.length) title = nodeText(tNodes[0]) || nodeAttr(tNodes[0], ["title", "alt"]);
    }
    if (!title) {
      const imgs = nodesBy(inner, "cover");
      if (imgs.length) title = nodeAttr(imgs[0], ["alt", "title"]);
    }
    if (!title) title = nodeText(a);
    const coverNodes = nodesBy(inner, "cover");
    const cover = coverNodes.length ? nodeAttr(coverNodes[0], ["data-original", "data-src", "data-echo", "src", "data-lazy-src"]) : "";
    const noteNodes = nodesBy(inner, "remarks");
    const note = noteNodes.length ? nodeText(noteNodes[0]) : "";
    const id = idFromHref(href);
    const item = {
      id: id,
      video_id: id,
      title: title || id,
      name: title || id,
      cover: abs(cover),
      pic: abs(cover),
      remarks: note,
      note: note,
      url: abs(href)
    };
    out.push(item);
  }
  return out;
}

function captureId(href) {
  const tpl = s(CFG.detail);
  if (!tpl || tpl.indexOf("{id}") < 0) return "";
  const parts = tpl.split("{id}");
  if (parts.length !== 2) return "";
  const path = s(href).split("#")[0].split("?")[0];
  const pre = parts[0];
  const post = parts[1];
  if (path.length <= pre.length + post.length) return "";
  if (path.indexOf(pre) !== 0) return "";
  if (post && path.slice(path.length - post.length) !== post) return "";
  const mid = path.slice(pre.length, path.length - post.length);
  if (!mid || mid.indexOf("/") >= 0) return "";
  try { return decodeURIComponent(mid); } catch (e) { return mid; }
}

function idFromHref(href) {
  const got = captureId(abs(href));
  return got || abs(href);
}

function fromDetailTemplate(id) {
  const tpl = s(CFG.detail);
  if (!tpl) return s(id);
  if (/^https?:\/\//i.test(id)) return s(id);
  return tpl.split("{id}").join(encodeURIComponent(id));
}

function listUrl(cate, page) {
  const tpl = s(CFG.list);
  const p = String(num(page, 1));
  const c = s(cate) || (CFG.classes && CFG.classes[0] ? s(CFG.classes[0].id) : "");
  if (!tpl) return base() + "/";
  return tpl.split("{cate}").join(encodeURIComponent(c)).split("{page}").join(p);
}

function searchUrl(keyword, page) {
  const tpl = s(CFG.search) || (base() + "/vodsearch/-------------.html?wd={q}");
  return tpl.split("{q}").join(encodeURIComponent(keyword)).split("{page}").join(String(num(page, 1)));
}

function guessPages(html, page) {
  let max = num(page, 1);
  const links = q(html, "a[href]");
  for (let i = 0; i < links.length; i += 1) {
    const t = nodeText(links[i]);
    const n = Number(t);
    if (t && /^\d{1,4}$/.test(t) && n > max) max = n;
  }
  return Math.max(max, num(page, 1));
}

function htmlDetail(id) {
  const url = fromDetailTemplate(s(id));
  const html = req(url);
  let title = nodeText(nodesBy(html, "title")[0] || {});
  if (!title) {
    const m = /<title>([\s\S]*?)<\/title>/i.exec(html);
    if (m) title = clean(m[1]);
  }
  const cover = nodeAttr(nodesBy(html, "cover")[0] || {}, ["data-original", "data-src", "src"]);
  const content = nodeText(nodesBy(html, "content")[0] || {});
  const epNodes = nodesBy(html, "episode");
  const pattern = s(CFG.epPattern);
  const eps = [];
  for (let i = 0; i < epNodes.length; i += 1) {
    const href = nodeAttr(epNodes[i], ["href", "data-href"]);
    if (!href || /^javascript:/i.test(href)) continue;
    if (pattern && !(new RegExp(pattern, "i")).test(href)) continue;
    eps.push({ name: nodeText(epNodes[i]) || nodeAttr(epNodes[i], ["title"]) || ("第" + (eps.length + 1) + "集"), url: abs(href) });
  }
  const lines = eps.length ? [{ name: "默认", episodes: eps }] : [{ name: "默认", episodes: [{ name: "正片", url: url }] }];
  return {
    id: s(id),
    video_id: s(id),
    title: title || s(id),
    name: title || s(id),
    cover: abs(cover),
    pic: abs(cover),
    content: content,
    lines: lines,
    episodes: lines[0].episodes,
    linesCount: lines.length
  };
}

/* ------------------------ 网页播放地址解析 ------------------------ */
function extractMedia(html, pageUrl) {
  let text = s(html).replace(/\\\//g, "/");
  const re = /(https?:\/\/[^"'\s<>\\]+?\.(?:m3u8|mp4|flv)(?:\?[^"'\s<>\\]*)?)/gi;
  let m;
  let first = "";
  while ((m = re.exec(text)) !== null) {
    const c = m[1];
    if (/\.m3u8/i.test(c)) return c;
    if (!first) first = c;
  }
  if (first) return first;
  const pm = text.match(/player_[a-z0-9_]*\s*=\s*(\{[\s\S]*?\})\s*;?/i);
  if (pm) {
    const j = jsonOf(pm[1]);
    if (j) {
      const u = s(pick(j, ["url", "src", "video"]));
      if (u && /\.(m3u8|mp4|flv)/i.test(u)) return abs(u);
    }
  }
  const um = text.match(/["'](?:url|src|file|video)["']\s*:\s*["']([^"']{8,300})["']/i);
  if (um && /\.(m3u8|mp4|flv)/i.test(um[1])) return abs(um[1]);
  return "";
}

function mediaFromPage(pageUrl) {
  const html = req(pageUrl);
  let got = extractMedia(html, pageUrl);
  if (!got) {
    const ifr = q(html, "iframe[src]");
    if (ifr.length) {
      const src = abs(nodeAttr(ifr[0], ["src", "data-src"]));
      if (src && src !== pageUrl) {
        try { got = extractMedia(req(src), src); } catch (e) { /* 忽略 */ }
      }
    }
  }
  if (!got) throw new Error("未解析到播放地址：" + pageUrl);
  return got;
}

/* --------------------------- 详情缓存 --------------------------- */
function detailById(id) {
  if (CFG.engine === "html") return htmlDetail(id);
  if (CFG.engine === "json") return jsonDetail(id);
  return macDetail(id);
}

function detailCached(id) {
  const key = "detail:" + CFG.engine + ":" + id;
  const hit = cacheGet(key);
  if (hit && hit.lines && hit.lines.length) return hit;
  const d = detailById(id);
  const slim = { id: d.id, title: d.title, cover: d.cover, lines: d.lines, episodes: d.episodes, content: d.content };
  cacheSet(key, slim, CACHE_TTL);
  return slim;
}

/* ====================== 通用 JSON 接口引擎 ====================== */
function findArray(node, depth) {
  depth = depth || 0;
  if (depth > 6 || node === null || typeof node !== "object") return null;
  if (Array.isArray(node)) {
    if (node.length && typeof node[0] === "object" && node[0] !== null) return node;
    return null;
  }
  let best = null;
  for (const k in node) {
    const got = findArray(node[k], depth + 1);
    if (got && (!best || got.length > best.length)) best = got;
  }
  return best;
}

function jsonCard(raw) {
  const c = card(raw);
  if (c) return c;
  const id = s(pick(raw, ["id", "vid", "key", "slug"]));
  if (!id) return null;
  const title = s(pick(raw, ["title", "name", "vod_name"]));
  return { id: id, video_id: id, title: title || id, name: title || id, cover: "", pic: "", remarks: "", note: "" };
}

function jsonList(params) {
  const tpl = s(CFG.api);
  const url = tpl.split("{page}").join(String(num(params.pg, 1)))
    .split("{cate}").join(encodeURIComponent(s(params.t)))
    .split("{q}").join(encodeURIComponent(s(params.wd)));
  const j = jsonOf(req(url, { json: true }));
  const arr = findArray(j) || [];
  const items = arr.map(jsonCard).filter(function (x) { return !!x; });
  return { items: items, page: num(params.pg, 1), pages: num(pick(j || {}, ["pages", "pagecount", "totalpage"]), 1), total: num(pick(j || {}, ["total", "count"]), items.length), size: items.length };
}

function jsonDetail(id) {
  const url = s(CFG.detail).split("{id}").join(encodeURIComponent(s(id)));
  const body = req(url, { json: true });
  const j = jsonOf(body);
  const arr = findArray(j) || [];
  const raw = arr[0] || (j && typeof j === "object" ? j : {});
  const c = jsonCard(raw) || { id: s(id), title: s(id), name: s(id) };
  let lines = macLines(raw);
  if (!lines.length && Array.isArray(raw.episodes)) {
    lines = [{ name: "默认", episodes: raw.episodes.map(function (e, i) {
      return { name: s(e && (e.name || e.title)) || ("第" + (i + 1) + "集"), url: abs(s(e && (e.url || e.play_url || e.src))) };
    }) }];
  }
  return { id: s(id), video_id: s(id), title: c.title, name: c.title, cover: c.cover, pic: c.pic, content: c.content, lines: lines, episodes: lines.length ? lines[0].episodes : [], linesCount: lines.length };
}

/* ============================ 导出接口 ============================ */
function channels() {
  let classes = [];
  if (CFG.engine === "maccms" || CFG.engine === "xml") {
    try { classes = macClasses(); } catch (e) { classes = (CFG.classes || []).slice(); }
  } else {
    classes = (CFG.classes || []).slice();
  }
  const limit = Number(CFG.maxChannels) > 0 ? Number(CFG.maxChannels) : 24;
  return classes.slice(0, limit).map(function (c) {
    return { id: c.id, name: c.name, kind: "video", sorts: ["latest"] };
  });
}

function home() {
  const chs = channels();
  if (CFG.engine === "html") {
    const html = req(base() + "/");
    const items = htmlItems(html);
    return {
      channels: chs,
      items: items,
      sections: [{ id: "home", title: "首页推荐", items: items }],
      pagination: { page: 1, pages: 1, size: items.length, total: items.length }
    };
  }
  let list = { items: [], page: 1, pages: 1, total: 0 };
  const first = chs.length ? chs[0].id : "";
  try {
    list = CFG.engine === "json" ? jsonList({ pg: 1, t: first }) : macList({ ac: "videolist", t: first, pg: 1 });
  } catch (e) { /* 继续兜底 */ }
  if (!list.items.length) {
    /* 有些站父分类不带片，或只认 ac=list */
    const tries = CFG.engine === "json" ? [{ pg: 1 }] : [{ ac: "videolist", pg: 1 }, { ac: "detail", pg: 1 }, { ac: "list", pg: 1 }];
    for (let i = 0; i < tries.length && !list.items.length; i += 1) {
      try {
        const got = CFG.engine === "json" ? jsonList(tries[i]) : macList(tries[i]);
        if (got.items.length) list = got;
      } catch (e) { /* 继续 */ }
    }
  }
  return {
    channels: chs,
    items: list.items,
    sections: [{ id: "newest", title: "最新更新", items: list.items }],
    pagination: { page: 1, pages: list.pages, size: list.items.length, total: list.total }
  };
}

function category(input) {
  input = input || {};
  const cate = s(input.cate);
  const page = num(input.page, 1);
  if (CFG.engine === "html") {
    const html = req(listUrl(cate, page));
    const items = htmlItems(html);
    return { items: items, pagination: { page: page, pages: guessPages(html, page), size: items.length, total: items.length } };
  }
  let list = { items: [], page: page, pages: 1, total: 0 };
  const safe = function (fn) {
    try { return fn(); } catch (e) { return { items: [], page: page, pages: 1, total: 0 }; }
  };
  if (CFG.engine === "json") {
    list = safe(function () { return jsonList({ pg: page, t: cate }); });
  } else {
    list = safe(function () { return macList({ ac: "videolist", t: cate, pg: page }); });
    if (!list.items.length) {
      /* 父分类往往只挂子分类：挑第一个子分类顶上 */
      const kids = (macClasses() || []).filter(function (c) { return s(c.pid) === cate; });
      if (kids.length) list = safe(function () { return macList({ ac: "videolist", t: kids[0].id, pg: page }); });
    }
    if (!list.items.length) list = safe(function () { return macList({ ac: "detail", t: cate, pg: page }); });
    if (!list.items.length) list = safe(function () { return macList({ ac: "videolist", pg: page }); });
  }
  return { items: list.items, pagination: { page: list.page, pages: list.pages, size: list.size, total: list.total } };
}

function search(input) {
  input = input || {};
  const keyword = s(input.q || input.wd || input.keyword || input.key || "");
  const page = num(input.page, 1);
  if (!keyword) return { items: [], pagination: { page: 1, pages: 0, size: 0, total: 0 } };
  if (CFG.engine === "html") {
    const html = req(searchUrl(keyword, page));
    const items = htmlItems(html);
    return { items: items, pagination: { page: page, pages: guessPages(html, page), size: items.length, total: items.length } };
  }
  let list = { items: [], page: page, pages: 1, total: 0, size: 0 };
  if (CFG.engine === "json") {
    list = jsonList({ pg: page, q: keyword });
  } else {
    try { list = macList({ ac: "videolist", wd: keyword, pg: page }); } catch (e) { /* 继续 */ }
    if (!list.items.length) {
      try { list = macList({ ac: "detail", wd: keyword, pg: page }); } catch (e) { /* 继续 */ }
    }
  }
  return { items: list.items, pagination: { page: list.page, pages: list.pages, size: list.size, total: list.total } };
}

function detail(input) {
  input = input || {};
  const id = s(input.id || input.video_id || input.vid);
  if (!id) throw new Error("缺少视频 id");
  return detailById(id);
}

function playback(input) {
  input = input || {};
  const id = s(input.id || input.video_id || input.vid);
  if (!id) throw new Error("缺少视频 id");
  const d = detailCached(id);
  const lines = (d && d.lines) || [];
  if (!lines.length) throw new Error("没有可用播放线路");
  let li = 0;
  const line = input.line;
  if (line !== undefined && line !== null && line !== "") {
    const n = Number(line);
    if (isFinite(n) && n > 0) li = n - 1;
    else {
      const idx = lines.findIndex(function (x) { return s(x.name) === s(line); });
      if (idx >= 0) li = idx;
    }
  }
  li = Math.max(0, Math.min(lines.length - 1, li));
  const eps = lines[li].episodes || [];
  if (!eps.length) throw new Error("该线路没有剧集");
  let ei = 0;
  const epIn = input.ep !== undefined ? input.ep : input.index;
  const epNum = Number(epIn);
  if (isFinite(epNum) && epNum > 0) {
    ei = Math.round(epNum) - 1;
  } else if (epIn !== undefined && epIn !== null && epIn !== "") {
    const idx = eps.findIndex(function (x) { return s(x.name) === s(epIn); });
    if (idx >= 0) ei = idx;
  }
  ei = Math.max(0, Math.min(eps.length - 1, ei));
  const cur = eps[ei];
  let url = s(cur.url);
  if (CFG.engine === "html" && !/\.(m3u8|mp4|flv|mkv|ts)(\?|$)/i.test(url)) {
    url = mediaFromPage(url);
  }
  let kind = "";
  if (/\.m3u8(\?|$)/i.test(url)) kind = "hls";
  else if (/\.mp4(\?|$)/i.test(url)) kind = "mp4";
  else if (/\.flv(\?|$)/i.test(url)) kind = "flv";
  if (!kind) kind = "hls";
  return {
    url: url,
    video_url: url,
    play_url: url,
    type: kind,
    line: lines[li].name,
    lineIndex: li + 1,
    name: cur.name,
    index: ei + 1,
    headers: { "User-Agent": UA, "Referer": base() + "/" }
  };
}

function classes() {
  return channels();
}

module.exports = {
  home: home,
  category: category,
  search: search,
  detail: detail,
  playback: playback,
  classes: classes,
  channels: channels
};