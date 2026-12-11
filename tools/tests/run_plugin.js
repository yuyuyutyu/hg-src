#!/usr/bin/env node
/* 用本地 mock host 跑一遍生成的插件代码，验证 home/category/search/detail/playback 全链路。
 * 用法: node run_plugin.js <source.json> <baseOrigin>
 */
"use strict";
const fs = require("fs");
const { execFileSync } = require("child_process");

const VOID = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link",
  "meta", "param", "source", "track", "wbr"]);

function parseAttrs(str) {
  const attrs = {};
  const re = /([\w:.-]+)(?:\s*=\s*("([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  let m;
  while ((m = re.exec(str)) !== null) {
    const k = m[1].toLowerCase();
    if (k === "/") continue;
    attrs[k] = m[3] !== undefined ? m[3] : m[4] !== undefined ? m[4] : m[5] !== undefined ? m[5] : "";
  }
  return attrs;
}

function findTagEnd(html, from) {
  let i = from + 1, quote = "";
  while (i < html.length) {
    const ch = html[i];
    if (quote) {
      if (ch === quote) quote = "";
    } else if (ch === "\"" || ch === "'") {
      quote = ch;
    } else if (ch === ">") {
      return i;
    }
    i += 1;
  }
  return -1;
}

function parseHTML(html) {
  const root = { tag: "#root", attrs: {}, children: [], parent: null, text: "" };
  const stack = [root];
  let i = 0;
  const addText = (t) => { if (t) stack[stack.length - 1].text += t; };
  while (i < html.length) {
    const lt = html.indexOf("<", i);
    if (lt < 0) { addText(html.slice(i)); break; }
    if (lt > i) addText(html.slice(i, lt));
    if (html.startsWith("<!--", lt)) {
      const end = html.indexOf("-->", lt + 4);
      i = end < 0 ? html.length : end + 3;
      continue;
    }
    const gt = findTagEnd(html, lt);
    if (gt < 0) { addText(html.slice(lt)); break; }
    const raw = html.slice(lt + 1, gt);
    i = gt + 1;
    if (!raw || raw[0] === "!" || raw[0] === "?") continue;
    const closing = raw[0] === "/";
    let body = closing ? raw.slice(1) : raw;
    const selfClose = body.trimEnd().endsWith("/");
    if (selfClose) body = body.trimEnd().slice(0, -1);
    const sp = body.search(/\s/);
    const tag = (sp < 0 ? body : body.slice(0, sp)).trim().toLowerCase();
    if (!tag) continue;
    if (closing) {
      for (let k = stack.length - 1; k > 0; k -= 1) {
        if (stack[k].tag === tag) { stack.length = k; break; }
      }
      continue;
    }
    const node = { tag, attrs: parseAttrs(sp < 0 ? "" : body.slice(sp)), children: [], parent: stack[stack.length - 1], text: "" };
    node.parent.children.push(node);
    if (!VOID.has(tag) && !selfClose) stack.push(node);
  }
  return root;
}

function* walk(node) {
  const stack = [node];
  while (stack.length) {
    const n = stack.pop();
    yield n;
    for (let i = n.children.length - 1; i >= 0; i -= 1) stack.push(n.children[i]);
  }
}

function textOf(node) {
  if (!node) return "";
  let out = node.text || "";
  for (const c of node.children) out += " " + textOf(c);
  return out.replace(/\s+/g, " ").trim();
}

function esc(v) {
  return String(v).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function attrsStr(node) {
  const a = node.attrs || {};
  return Object.keys(a).map((k) => " " + k + "=\"" + esc(a[k]) + "\"").join("");
}

function serialize(node) {
  if (!node) return "";
  if (node.tag === "#root") return node.children.map(outer).join("");
  return (node.text || "") + node.children.map(outer).join("");
}

function outer(node) {
  if (!node) return "";
  if (node.tag === "#text") return esc(node.text || "");
  if (VOID.has(node.tag)) return "<" + node.tag + attrsStr(node) + ">";
  return "<" + node.tag + attrsStr(node) + ">" + serialize(node) + "</" + node.tag + ">";
}

function matchCompound(node, part) {
  const m = /^([a-zA-Z0-9]+|\*)?((?:[.#][\w-]+|\[[^\]]+\])*)$/.exec(part);
  if (!m) return false;
  const tag = m[1] || "";
  if (tag && tag !== "*" && node.tag !== tag.toLowerCase()) return false;
  const rest = m[2] || "";
  const tokens = rest.match(/[.#][\w-]+|\[[^\]]+\]/g) || [];
  const classes = (node.attrs.class || "").split(/\s+/).filter(Boolean);
  for (const t of tokens) {
    if (t[0] === ".") {
      if (!classes.includes(t.slice(1))) return false;
    } else if (t[0] === "#") {
      if (node.attrs.id !== t.slice(1)) return false;
    } else {
      const bodyStr = t.slice(1, -1);
      if (bodyStr.includes("=")) {
        const [k, v] = bodyStr.split("=");
        const want = v.trim().replace(/^["']|["']$/g, "");
        if (node.attrs[k.trim().toLowerCase()] !== want) return false;
      } else if (!(bodyStr.trim().toLowerCase() in node.attrs)) return false;
    }
  }
  return true;
}

function queryAll(root, selector) {
  const parts = (selector || "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return [];
  let current = [root];
  for (const part of parts) {
    const next = [];
    const seen = new Set();
    for (const c of current) {
      for (const d of walk(c)) {
        if (d === c) continue;
        if (!seen.has(d) && matchCompound(d, part)) { seen.add(d); next.push(d); }
      }
    }
    current = next;
    if (!current.length) return [];
  }
  return current;
}

function httpSync(url, opt) {
  const args = ["-sS", "-L", "--max-time", "25", url];
  const headers = (opt && opt.headers) || {};
  let hasUA = false;
  for (const k of Object.keys(headers)) {
    if (headers[k] === undefined || headers[k] === null || headers[k] === "") continue;
    if (k.toLowerCase() === "user-agent") hasUA = true;
    args.unshift("-H", k + ": " + headers[k]);
  }
  if (!hasUA) args.unshift("-A", "url2src-test");
  try {
    const out = execFileSync("curl", args, { encoding: "utf8", maxBuffer: 32 * 1024 * 1024 });
    return { ok: true, status: 200, text: out, headers: {} };
  } catch (e) {
    const text = (e.stdout || "") + "";
    return { ok: false, status: e.status || 0, text: text, headers: {} };
  }
}

function makeHost(origin) {
  const mem = new Map();
  return {
    info: { baseUrl: origin, origins: [origin], publishOrigins: [], limits: { timeoutMs: 15000 } },
    storage: {
      get(k) { return mem.has(k) ? mem.get(k) : null; },
      set(k, v) { if (v === null || v === undefined) mem.delete(k); else mem.set(k, String(v)); }
    },
    fetch(opt) { return httpSync(opt.url, opt); },
    htmlQuery(html, sel) {
      return queryAll(parseHTML(html), sel).map((n) => ({
        attrs: n.attrs, text: textOf(n), html: serialize(n), outer: outer(n)
      }));
    },
    crypto: {},
    auth: { token: null }
  };
}

function loadPlugin(sourcePath, origin) {
  const src = JSON.parse(fs.readFileSync(sourcePath, "utf8"));
  const code = src.code;
  const host = makeHost(origin);
  const mod = { exports: {} };
  const factory = new Function("host", "module", "exports", "console", code + "\n;return module.exports;");
  const api = factory(host, mod, mod.exports, console);
  return { api, src, host };
}

function main() {
  const sourcePath = process.argv[2];
  const origin = process.argv[3];
  if (!sourcePath || !origin) {
    console.error("usage: node run_plugin.js <source.json> <baseOrigin>");
    process.exit(2);
  }
  const { api, src } = loadPlugin(sourcePath, origin);
  const fails = [];
  const ok = (cond, label, extra) => {
    if (cond) {
      console.log("  PASS " + label + (extra ? " :: " + extra : ""));
    } else {
      console.log("  FAIL " + label + (extra ? " :: " + extra : ""));
      fails.push(label);
    }
  };

  console.log("== " + src.manifest.name + " (" + sourcePath + ")");
  ok(src.manifest && src.manifest.runtime && src.manifest.runtime.kind === "quickjs", "manifest.runtime=quickjs");
  ok(Array.isArray(src.updateUrls) && src.updateUrls.length > 0, "updateUrls 非空", src.updateUrls[0]);
  ok(typeof api.home === "function" && typeof api.playback === "function", "导出 home/playback");

  const home = api.home();
  ok(home && Array.isArray(home.items) && home.items.length > 0, "home.items", (home.items || []).length + " 条");
  ok(home && Array.isArray(home.channels) && home.channels.length > 0, "home.channels", (home.channels || []).length + " 个");
  const first = home.items[0];
  ok(!!first.title && first.title !== first.id, "home 首条标题", first.title);
  ok(!!first.cover, "home 首条封面", first.cover);

  const cate = home.channels.length > 1 ? home.channels[1].id : home.channels[0].id;
  const cat = api.category({ cate, page: 1, size: 20 });
  ok(cat && Array.isArray(cat.items) && cat.items.length > 0, "category.items", (cat.items || []).length + " 条");
  ok(cat && cat.pagination && cat.pagination.page === 1, "category.pagination");

  const key = String(first.title || "").slice(0, 2) || "测试";
  const se = api.search({ q: key, page: 1 });
  ok(se && Array.isArray(se.items) && se.items.length > 0, "search.items", (se.items || []).length + " 条");

  const id = cat.items[0].id;
  const det = api.detail({ id });
  ok(!!det.title, "detail.title", det.title);
  ok(Array.isArray(det.lines) && det.lines.length > 0, "detail.lines", (det.lines || []).length + " 条线路");
  const eps = (det.lines[0] && det.lines[0].episodes) || [];
  ok(eps.length > 0, "detail.episodes", eps.length + " 集");

  const pb = api.playback({ id, ep: 2 });
  ok(!!pb.url && /^https?:\/\//.test(pb.url), "playback.url", pb.url);
  ok(/^https?:\/\//.test(pb.url) && /^(hls|mp4|flv)$/.test(pb.type), "playback 媒体类型", pb.type + " " + pb.url.slice(0, 48));
  if (det.lines.length > 1) {
    const pb2 = api.playback({ id, ep: 1, line: 2 });
    ok(!!pb2.url, "playback 第二线路", pb2.url);
  }
  const pb3 = api.playback({ id, ep: 1 });
  ok(pb3.index === 1, "playback 集数索引");

  if (fails.length) {
    console.log("RESULT FAIL " + fails.join(","));
    process.exit(1);
  }
  console.log("RESULT PASS");
}

if (require.main === module) main();
module.exports = { parseHTML, queryAll, textOf, makeHost, loadPlugin, httpSync };