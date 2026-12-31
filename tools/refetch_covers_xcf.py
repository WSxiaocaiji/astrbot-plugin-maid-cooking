"""给当前来自百度的封面再试一轮下厨房（多个检索式），成功就替换。"""
import io
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image

PLUGIN = Path(r"D:\.astrbot_launcher\instances\faf6cca4-d694-40ed-a27e-af60d6b72064\core\data\plugins\astrbot_plugin_maid_cooking")
DATA = Path(r"D:\.astrbot_launcher\instances\faf6cca4-d694-40ed-a27e-af60d6b72064\core\data\plugin_data\astrbot_plugin_maid_cooking")
sys.path.insert(0, str(PLUGIN))
from cooking import recipes  # noqa: E402

COVERS, META = DATA / "covers", DATA / "covers.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
      "Accept-Language": "zh-CN,zh;q=0.9"}
PROXY = {"http": "http://127.0.0.1:7897", "https": "http://127.0.0.1:7897"}
GOOD_HOSTS = ("chuimg.com", "xiachufang.com", "xhscdn.com", "douguoimg.com", "meishij.net")
QUERIES = ("{n} site:xiachufang.com", "{n} 做法 site:xiachufang.com", "{n} 成品图 site:xiachufang.com",
           "{n} site:m.xiachufang.com", "{n} 下厨房")


def bing(sess, word):
    r = sess.get("https://cn.bing.com/images/search",
                 params={"q": word, "first": 1, "qft": "+filterui:imagesize-large"}, timeout=30)
    return re.findall(r"murl&quot;:&quot;(https?://[^&]+?)&quot;", r.text or "")


def fetch(sess, url):
    try:
        r = sess.get(url, timeout=25)
        if r.status_code != 200 or len(r.content) < 25_000:
            return None
        img = Image.open(io.BytesIO(r.content)).convert("RGB")
    except Exception:
        return None
    if img.width < 600 or img.height < 400:
        return None
    if not (0.72 <= img.width / img.height <= 1.6):
        return None
    img.thumbnail((900, 900), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def main():
    sess = requests.Session()
    sess.headers.update(UA)
    sess.proxies = dict(PROXY)
    meta = json.loads(META.read_text(encoding="utf-8")) if META.exists() else {}
    todo = [r for r in recipes.RECIPES if (meta.get(r["id"], {}).get("from") or "").startswith("baidu")]
    print("待补", len(todo))
    fixed = 0
    for r in todo:
        rid, name = r["id"], r["name"]
        for q in QUERIES:
            for url in bing(sess, q.format(n=name)):
                if not any(h in url for h in GOOD_HOSTS):
                    continue
                raw = fetch(sess, url)
                if not raw:
                    continue
                (COVERS / f"{rid}.jpg").write_bytes(raw)
                meta[rid] = {"file": f"{rid}.jpg", "source": url, "from": "xiachufang/bing2",
                             "ts": datetime.now().isoformat(timespec="seconds")}
                fixed += 1
                print(f"[换] {rid:18s} {name}  <- {q.format(n=name)}")
                break
            else:
                continue
            break
    META.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("换上", fixed, "仍为百度", len(todo) - fixed)


if __name__ == "__main__":
    main()
