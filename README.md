# hg-src · HGhubX 外置视频源

用 [url2src](tools/url2src.py) 从影视站自动生成的 HGhubX 外置源（`manifest` + 内联 QuickJS `code` + `updateUrls`），直接填地址导入即可。

## 直接可用的源

| 源 | 导入地址（jsDelivr） |
|---|---|
| 非凡资源 | `https://cdn.jsdelivr.net/gh/yuyuyutyu/hg-src@main/src/api-ffzyapi-com.json` |
| 无尽资源 | `https://cdn.jsdelivr.net/gh/yuyuyutyu/hg-src@main/src/api-wujinapi-me.json` |
| 360 资源 | `https://cdn.jsdelivr.net/gh/yuyuyutyu/hg-src@main/src/www-360zy-com.json` |

备用线路（主线路打不开时换）：

```
https://fastly.jsdelivr.net/gh/yuyuyutyu/hg-src@main/src/<文件名>.json
https://raw.githubusercontent.com/yuyuyutyu/hg-src/main/src/<文件名>.json
```

`*.tvbox.json` 是同一份数据的 TVBox 格式（`type:1` + 资源站 api），给影视仓那类壳用。

## 每个源里有什么

- `manifest.catalog.channels`：该站真实分类（49～63 个，采集接口返回什么就是什么）
- `capabilities`：home / search / detail / playback(hls+mp4) / lines 全开
- `network.origins`：站点主域 + `www` 变体；`mediaOrigins`：图片 CDN 与 m3u8 域名（探详情时抓的）
- `code`：`engine.js` 运行时，`maccms` 引擎直连采集接口，不走网页解析，速度快、字段全

## 自己再加一个源

```bash
# 本地工具（tools/ 里就有完整一份）
python tools/url2src.py https://新站点.com -o src --publish-base https://cdn.jsdelivr.net/gh/yuyuyutyu/hg-src@main/src
```

然后把 `src/新站点.json` 传上来，用 `https://cdn.jsdelivr.net/gh/yuyuyutyu/hg-src@main/src/新站点.json` 导入。

工具会自动判断站点类型：

- 苹果CMS/海洋CMS 采集接口 → `maccms` 引擎（`ac=list` / `ac=videolist` / `ac=detail`）
- 只给 XML → `xml` 引擎
- 接口关了 → `html` 引擎（DOM 里找卡片容器、分类导航、`vodplay` 剧集链接，播放页抓 m3u8/mp4）
- 自研接口 → `--engine json --api "https://站点/api/list?page={page}"`

## 目录

```
src/      生成的源 JSON（+ tvbox 版）
tools/    url2src.py、engine.js、Windows 一键 bat、自测脚本
```

## 工具自测

```bash
python tools/tests/run_tests.py
```

起本地 mock 站（苹果CMS 接口站 + 纯模板网页站）跑完整链路，26 项断言；另外三个线上源都已用真实接口验证过 `home / category / search / detail / playback` 能出可播放地址。