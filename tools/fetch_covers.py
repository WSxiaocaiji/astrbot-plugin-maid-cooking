"""给 30 道菜扒一张成品效果图，存进插件 data/covers/<id>.jpg。"""
import io
import json
import re
import sys
from pathlib import Path

import requests
from PIL import Image

PLUGIN = Path(r"D:\.astrbot_launcher\instances\faf6cca4-d694-40ed-a27e-af60d6b72064\core\data\plugins\astrbot_plugin_maid_cooking")
sys.path.insert(0, str(PLUGIN))
from cooking import recipes  # noqa: E402

DATA = PLUGIN / "data"
COVERS = DATA / "covers"
COVERS.mkdir(parents=True, exist_ok=True)
META = DATA / "covers.json"

BAD_TITLE = ("美团", "饿了么", "图片仅供参考", "加盟", "菜单", "餐饮", "海报", "素材", "矢量",
             "简笔画", "画法", "插画", "表情包", "壁纸", "logo", "广告", "外卖", "美食天下",
             "豆果", "香哈", "店", "套餐", "团购")
BAD_URL = ("meituan", "ele.me", "dianping", "waimai")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
      "Referer": "https://image.baidu.com/"}


def query(session, word):
    params = {"tn": "resultjson_com", "logid": "1", "ipn": "rj", "ct": "201326592", "is": "",
              "fp": "result", "queryWord": word, "cl": "2", "lm": "-1", "ie": "utf-8", "oe": "utf-8",
              "word": word, "s": "0", "width": "800", "height": "600", "face": "0", "istype": "2",
              "nc": "1", "pn": "0", "rn": "30", "gsm": "1e"}
    r = session.get("https://image.baidu.com/search/acjson", params=params, timeout=25)
    text = r.text or "{}"
    text = re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", text)  # 百度 JSON 偶发非法转义
    try:
        data = json.loads(text, strict=False)
    except Exception:
        data = {}
    out = []
    for it in data.get("data") or []:
        if not isinstance(it, dict):
            continue
        url = it.get("thumbURL") or it.get("middleURL") or ""
        if not url.startswith("http"):
            continue
        try:
            w = int(it.get("width") or 0)
            h = int(it.get("height") or 0)
        except Exception:
            w = h = 0
        if w and h:
            ratio = w / h
            if not (0.75 <= ratio <= 1.55):
                continue
            if w < 500:
                continue
        title = str(it.get("fromPageTitleEnc") or "").replace("<strong>", "").replace("</strong>", "")
        if any(b in title for b in BAD_TITLE) or any(b in url for b in BAD_URL):
            continue
        out.append({"url": url, "title": title, "w": w, "h": h})
    return out


def try_download(session, url):
    try:
        r = session.get(url, timeout=25)
        if r.status_code != 200 or len(r.content) < 20_000:
            return None
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
    except Exception:
        return None
    if img.width < 500 or img.height < 350:
        return None
    img.thumbnail((800, 800), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=86)
    return buf.getvalue()


def has_watermark(img_bytes):
    """粗查右下角是否有高亮文字块（外卖/菜谱站水印常见位置）。"""
    img = Image.open(io.BytesIO(img_bytes)).convert("L")
    w, h = img.size
    band = img.crop((int(w * 0.50), int(h * 0.84), w, h))
    px = list(band.getdata())
    bright = sum(1 for p in px if p > 236)
    return bright / max(1, len(px)) > 0.02


def main():
    session = requests.Session()
    session.headers.update(UA)
    meta = json.loads(META.read_text(encoding="utf-8")) if META.exists() else {}
    done, fail = 0, []
    for r in recipes.RECIPES:
        rid, name = r["id"], r["name"]
        target = COVERS / f"{rid}.jpg"
        if target.exists() and target.stat().st_size > 20_000:
            done += 1
            continue
        tried = []
        for word in (name, f"{name} 成品", f"{name} 家常菜"):
            for item in query(session, word):
                if item["title"] and ("做法" in item["title"] and name not in item["title"]):
                    continue
                raw = try_download(session, item["url"])
                if not raw:
                    continue
                if has_watermark(raw):
                    print(f"      skip(水印) {item['title'][:26]}")
                    continue
                target.write_bytes(raw)
                meta[rid] = {"file": f"{rid}.jpg", "source": item["url"], "title": item["title"][:60],
                             "query": word, "ts": __import__("datetime").datetime.now().isoformat(timespec="seconds")}
                done += 1
                print(f"[OK] {rid:16s} {name}  <- {word}  ({len(raw)//1024}KB)")
                break
            if target.exists():
                break
            tried.append(word)
        if not target.exists():
            fail.append(rid)
            print(f"[MISS] {rid} {name}  试过: {tried}")
    META.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n共 {len(recipes.RECIPES)} 道，已有/新增 {done}，失败 {len(fail)}：{fail}")


if __name__ == "__main__":
    main()
