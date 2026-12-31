"""菜谱效果图 v2：优先下厨房（i2.chuimg.com，画质干净），兜底百度图片。"""
import io
import json
import re
import sys
from pathlib import Path

import requests
from PIL import Image

PLUGIN = Path(r"D:\.astrbot_launcher\instances\faf6cca4-d694-40ed-a27e-af60d6b72064\core\data\plugins\astrbot_plugin_maid_cooking")
DATA = Path(r"D:\.astrbot_launcher\instances\faf6cca4-d694-40ed-a27e-af60d6b72064\core\data\plugin_data\astrbot_plugin_maid_cooking")
sys.path.insert(0, str(PLUGIN))
from cooking import recipes  # noqa: E402

COVERS = DATA / "covers"
COVERS.mkdir(parents=True, exist_ok=True)
META = DATA / "covers.json"

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
      "Accept-Language": "zh-CN,zh;q=0.9"}
PROXY = {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}
GOOD_HOSTS = ("chuimg.com", "xiachufang.com", "xhscdn.com", "douguoimg.com", "meishij.net")


def session(with_proxy=False):
    s = requests.Session()
    s.headers.update(UA)
    if with_proxy:
        s.proxies = dict(PROXY)
    return s


def bing_images(sess, word, size_large=True):
    params = {"q": word, "first": 1}
    if size_large:
        params["qft"] = "+filterui:imagesize-large"
    r = sess.get("https://cn.bing.com/images/search", params=params, timeout=30)
    return re.findall(r"murl&quot;:&quot;(https?://[^&]+?)&quot;", r.text or "")


def baidu_images(sess, word):
    params = {"tn": "resultjson_com", "logid": "1", "ipn": "rj", "ct": "201326592", "is": "",
              "fp": "result", "queryWord": word, "cl": "2", "lm": "-1", "ie": "utf-8", "oe": "utf-8",
              "word": word, "s": "0", "width": "800", "height": "600", "face": "0", "istype": "2",
              "nc": "1", "pn": "0", "rn": "40", "gsm": "1e"}
    r = sess.get("https://image.baidu.com/search/acjson", params=params, timeout=25)
    text = re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", r.text or "{}")
    try:
        data = json.loads(text, strict=False)
    except Exception:
        return []
    out = []
    for it in data.get("data") or []:
        if not isinstance(it, dict):
            continue
        url = it.get("thumbURL") or it.get("middleURL") or ""
        if url.startswith("http"):
            out.append(url)
    return out


def download(sess, url):
    try:
        r = sess.get(url, timeout=25)
        if r.status_code != 200 or len(r.content) < 25_000:
            return None
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
    except Exception:
        return None
    if img.width < 600 or img.height < 400:
        return None
    ratio = img.width / img.height
    if not (0.72 <= ratio <= 1.6):
        return None
    img.thumbnail((900, 900), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def main():
    proxied = session(True)
    direct = session(False)
    meta = json.loads(META.read_text(encoding="utf-8")) if META.exists() else {}
    ok, fallback, fail = 0, 0, []
    for r in recipes.RECIPES:
        rid, name = r["id"], r["name"]
        target = COVERS / f"{rid}.jpg"
        if target.exists() and target.stat().st_size > 25_000:
            ok += 1
            continue
        got = ""
        # 1) 下厨房（Bing 站内检索）
        for url in bing_images(proxied, f"{name} site:xiachufang.com"):
            if not any(h in url for h in GOOD_HOSTS):
                continue
            raw = download(proxied, url)
            if raw:
                target.write_bytes(raw)
                meta[rid] = {"file": f"{rid}.jpg", "source": url, "from": "xiachufang/bing",
                             "ts": __import__("datetime").datetime.now().isoformat(timespec="seconds")}
                got = "下厨房"
                ok += 1
                break
        # 2) 兜底：百度
        if not got:
            for url in baidu_images(direct, name):
                raw = download(direct, url)
                if raw:
                    target.write_bytes(raw)
                    meta[rid] = {"file": f"{rid}.jpg", "source": url, "from": "baidu",
                                 "ts": __import__("datetime").datetime.now().isoformat(timespec="seconds")}
                    got = "百度"
                    fallback += 1
                    break
        if got:
            print(f"[{got}] {rid:18s} {name}")
        else:
            fail.append(rid)
            print(f"[MISS] {rid:18s} {name}")
    META.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n下厨房 {ok - fallback}、百度兜底 {fallback}、失败 {len(fail)} {fail}")


if __name__ == "__main__":
    main()
