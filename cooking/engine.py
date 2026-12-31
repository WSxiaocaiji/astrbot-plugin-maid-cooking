# -*- coding: utf-8 -*-
"""小厨房的档案层：冰箱库存、做饭记录、今天的菜单。"""
from __future__ import annotations

import json, random, time
from datetime import datetime, timedelta
from pathlib import Path

from . import recipes
from . import chef as chef_mod

PANTRY = {
    "盐", "糖", "生抽", "老抽", "香醋", "醋", "油", "食用油", "料酒", "淀粉", "花椒粉",
    "豆瓣酱", "蚝油", "蒸鱼豉油", "冰糖", "蜂蜜", "黑胡椒", "白胡椒", "辣椒油", "八角",
    "姜", "蒜", "葱", "枸杞", "黄油", "咖喱块",
}

DEFAULT_INVENTORY = [
 {"name": "鸡蛋", "qty": 6, "unit": "个", "tag": "常备"},
 {"name": "番茄", "qty": 3, "unit": "个", "tag": "蔬菜"},
 {"name": "葱", "qty": 1, "unit": "把", "tag": "调味"},
 {"name": "蒜", "qty": 1, "unit": "头", "tag": "调味"},
 {"name": "面条", "qty": 1, "unit": "包", "tag": "主食"},
 {"name": "猪里脊", "qty": 1, "unit": "份", "tag": "肉"},
 {"name": "牛奶", "qty": 1, "unit": "盒", "tag": "常备"},
 {"name": "生抽", "qty": 1, "unit": "瓶", "tag": "调味"},
 {"name": "盐", "qty": 1, "unit": "袋", "tag": "调味"},
]

def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")

class Kitchen:
    def __init__(self, data_dir: Path | str):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.chef = chef_mod.Chef(self.dir)

    def _file(self, name: str) -> Path:
        return self.dir / name

    def _read(self, name: str, default):
        f = self._file(name)
        if not f.exists(): return default
        try: return json.loads(f.read_text(encoding="utf-8"))
        except Exception: return default

    def _write(self, name: str, obj) -> None:
        self._file(name).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------- 冰箱 ----------
    def inventory(self) -> list:
        items = self._read("inventory.json", None)
        if not items:
            items = DEFAULT_INVENTORY
            self._write("inventory.json", items)
        return items

    def save_inventory(self, items: list) -> list:
        clean = []
        for it in items or []:
            name = str(it.get("name") or "").strip()
            if not name: continue
            try: qty = float(it.get("qty") or 0)
            except Exception: qty = 0
            clean.append({"name": name, "qty": qty, "unit": str(it.get("unit") or ""), "tag": str(it.get("tag") or "")})
        self._write("inventory.json", clean)
        return clean

    def restock(self, extra: list) -> list:
        cur = {it["name"]: it for it in self.inventory()}
        for it in extra or []:
            if isinstance(it, str):
                it = {"name": it}
            name = str(it.get("name") or "").strip()
            if not name: continue
            try: add = float(it.get("qty") or 1)
            except Exception: add = 1
            if name in cur: cur[name]["qty"] = float(cur[name].get("qty") or 0) + add
            else: cur[name] = {"name": name, "qty": add, "unit": str(it.get("unit") or ""), "tag": "补货"}
        items = list(cur.values())
        self._write("inventory.json", items)
        return items

    def missing(self, recipe: dict) -> list:
        have = {it["name"] for it in self.inventory() if float(it.get("qty") or 0) > 0}
        return [i["name"] for i in recipe["ingredients"] if i["name"] not in have and i["name"] not in PANTRY]

    def consume(self, recipe: dict) -> list:
        items = self.inventory()
        used = []
        for need in recipe["ingredients"]:
            for it in items:
                if it["name"] == need["name"] and float(it.get("qty") or 0) > 0:
                    it["qty"] = max(0, float(it["qty"]) - float(need["qty"]))
                    used.append(need["name"]); break
        self._write("inventory.json", items)
        return used

    # ---------- 做饭 ----------
    def peek(self, recipe_id: str = "") -> dict:
        """先挑好菜（不出记录），给"随手拍"提示词用。"""
        return recipes.BY_ID.get(recipe_id) or random.choice(recipes.RECIPES)

    def records(self, limit: int = 50) -> list:
        f = self._file("records.jsonl")
        if not f.exists(): return []
        rows = []
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line: continue
            try: rows.append(json.loads(line))
            except Exception: continue
        return rows[-limit:][::-1]

    def today_records(self) -> list:
        return [r for r in self.records(200) if str(r.get("ts","")).startswith(_today())]

    def cook(self, recipe_id: str = "", portions: int = 1, mood: str = "", image: str = "") -> dict:
        recipe = recipes.BY_ID.get(recipe_id) or random.choice(recipes.RECIPES)
        need_prep, ready_at = self.prep_status(recipe)
        if need_prep:
            return {
                "ok": False,
                "need_prep": True,
                "prep_hours": self.prep_hours(recipe),
                "prep_ready_at": ready_at,
                "id": recipe["id"],
                "name": recipe["name"],
                "impression": f"这道菜得先备料（{self.prep_hours(recipe)} 小时），现在下锅味道出不来。",
            }
        missing = self.missing(recipe)
        ok = not missing
        game = self.chef.evaluate(recipe) if ok else {}
        started = time.time()
        used = self.consume(recipe) if ok else []
        minutes = int(recipe["minutes"] * (0.9 + random.random() * 0.3))
        impression = self._impression(recipe, ok, missing, mood, game.get("quality"))
        record = {
            "ts": _now(), "date": _today(), "id": recipe["id"], "name": recipe["name"],
            "emoji": recipe["emoji"], "cuisine": recipe["cuisine"], "minutes": minutes,
            "portions": portions, "ok": ok, "missing": missing, "used": used,
            "impression": impression, "style": "随手拍", "image": image,
            "steps_done": recipe["steps"] if ok else [],
            "quality": game.get("quality", ""), "quality_word": game.get("quality_word", ""),
            "exp_gain": game.get("exp_gain", 0), "chance": game.get("chance", 0.0),
            "level_name": game.get("level_name", ""), "level_up": game.get("level_up", False),
            "prof": game.get("prof", 0.0),
        }
        with self._file("records.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._write("today.json", {"date": _today(), "plan": {"id": recipe["id"], "name": recipe["name"]}, "at": _now()})
        record["elapsed_s"] = round(time.time() - started, 2)
        return record

    def _impression(self, recipe: dict, ok: bool, missing: list, mood: str, quality: str = "") -> str:
        if not ok:
            return f"想做个{recipe['name']}，翻了一圈冰箱，缺{'、'.join(missing)}，只好记在清单上，等买回来。"
        pool = {
            "perfect": [
                "出锅的时候自己先愣了一下，这真的是我做的？赶紧拍了张照。",
                "香气一出来就知道稳了，锅里那层油光很漂亮。",
            ],
            "great": [
                "盛出来看着就舒服，配饭一口下去，满足得眯眼。",
                "火候刚好，调味也在点上，忍不住想留一半给别人尝。",
            ],
            "ok": [
                "出锅时热气糊住眼镜片，尝了一口——能吃，挺好。",
                "卖相一般，但第一口挺像样，又夹了一筷子。",
            ],
            "meh": [
                "有点咸，扒拉了两口饭压压，反正自己做的也不挑。",
                "形状不太好看，味道还凑合，边吃边想下次怎么改。",
            ],
            "fail": [
                "锅里糊了一层，刷锅的时候叹了口气，下次老老实实看步骤。",
                "尝了一口就放下了，把火关掉，闷闷地吃了两块饼干。",
            ],
        }
        base = random.choice(pool.get(quality or "ok", pool["ok"]))
        extra = random.choice(["厨房收拾到一半就懒得动了。", "锅还没洗，先坐着歇会儿。", "把剩下的装了一小盒，明天还能吃。"])
        return base + (f"（{mood}）" if mood else "") + extra

    def stats(self) -> dict:
        rows = self.today_records()
        all_rows = self.records(1000)
        streak = {}
        for r in all_rows:
            if r.get("ok"): streak[r.get("date","")] = streak.get(r.get("date",""), 0) + 1
        return {
            "today_count": len([r for r in rows if r.get("ok")]),
            "today_fail": len([r for r in rows if not r.get("ok")]),
            "total_count": len([r for r in all_rows if r.get("ok")]),
            "top": sorted(streak.items())[-7:],
            "last": rows[0] if rows else None,
        }

    def share_text(self, record: dict, invite: bool = True) -> str:
        if not record or not record.get("ok"):
            return ""
        line = f"今天做了{record['emoji']}{record['name']}，{record['impression']}"
        if invite:
            line += "\n要不要过来一起吃？我盛两碗，等你。"
        return line

    # ---------- 备料（跨时段） ----------
    PREP_HOURS = {
        "buddha-jumps-wall": 12, "nine-turn-intestine": 6, "scallion-sea-cucumber": 4,
        "squirrel-fish": 2,
    }

    def prep_hours(self, recipe: dict) -> float:
        return float(self.PREP_HOURS.get(recipe.get("id") or "", recipe.get("prep_hours") or 0) or 0)

    def _prep_path(self):
        return self._file("prep.json")

    def prep_book(self) -> dict:
        try:
            return json.loads(self._prep_path().read_text(encoding="utf-8")) or {}
        except Exception:
            return {}

    def prep_status(self, recipe: dict):
        """返回 (是否还需要等, 预计可用时间)。"""
        hours = self.prep_hours(recipe)
        if hours <= 0:
            return False, ""
        book = self.prep_book()
        ready_at = str(book.get(recipe["id"]) or "")
        if not ready_at:
            return True, ""
        try:
            due = datetime.strptime(ready_at, "%Y-%m-%d %H:%M:%S")
        except Exception:
            return True, ""
        if datetime.now() >= due:
            return False, ready_at
        return True, ready_at

    def start_prep(self, recipe: dict, hours: float = 0) -> str:
        hours = float(hours or self.prep_hours(recipe) or 4)
        ready_at = (datetime.now() + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
        book = self.prep_book()
        book[recipe["id"]] = ready_at
        self._prep_path().write_text(json.dumps(book, ensure_ascii=False, indent=1), encoding="utf-8")
        return ready_at

    # ---------- 慢炖（可中断） ----------
    def _cooking_path(self):
        return self._file("cooking.json")

    def cooking_state(self) -> dict:
        try:
            return json.loads(self._cooking_path().read_text(encoding="utf-8")) or {}
        except Exception:
            return {}

    def begin_cooking(self, recipe: dict, portions: int = 1, mood: str = "") -> dict:
        minutes = int(recipe["minutes"])
        now = datetime.now()
        state = {
            "id": recipe["id"], "name": recipe["name"], "emoji": recipe["emoji"],
            "minutes": minutes, "portions": portions, "mood": mood,
            "started_ts": now.strftime("%Y-%m-%d %H:%M:%S"),
            "done_ts": (now + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._cooking_path().write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        return state

    def finish_cooking(self, image: str = "") -> dict:
        state = self.cooking_state()
        if not state:
            return {}
        self._cooking_path().unlink(missing_ok=True)
        return self.cook(state.get("id") or "", int(state.get("portions") or 1), str(state.get("mood") or ""), image)

    def cancel_cooking(self, reason: str = "关火了") -> dict:
        state = self.cooking_state()
        if not state:
            return {}
        self._cooking_path().unlink(missing_ok=True)
        recipe = recipes.BY_ID.get(state.get("id") or "") or {}
        rec = {
            "ts": _now(), "date": _today(), "id": state.get("id"), "name": state.get("name"),
            "emoji": state.get("emoji"), "cuisine": recipe.get("cuisine", ""),
            "minutes": state.get("minutes"), "portions": state.get("portions") or 1,
            "ok": False, "missing": [], "used": [], "style": "随手拍", "image": "",
            "impression": f"{reason}，锅还热着，菜没做成。",
            "quality": "fail", "quality_word": "翻车", "exp_gain": 0, "chance": 0.0,
            "level_name": self.chef.summary().get("level_name", ""), "level_up": False, "prof": 0.0,
        }
        with self._file("records.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    # ---------- 买菜花钱 ----------
    PRICE = {"default": 4.0}
    RARE = {"海参": 68, "鲍鱼": 58, "花胶": 55, "干贝": 30, "鱼翅": 120, "鹅": 45, "鸭": 22, "牛排": 38, "鳜鱼": 32, "鲈鱼": 21, "黑鱼": 20}

    def _purse_path(self):
        return self._file("purse.json")

    def purse(self) -> dict:
        try:
            data = json.loads(self._purse_path().read_text(encoding="utf-8"))
        except Exception:
            data = {"balance": 200.0}
        data.setdefault("balance", 200.0)
        return data

    def _save_purse(self, data: dict) -> dict:
        self._purse_path().write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return data

    def price_of(self, name: str) -> float:
        return float(self.RARE.get(name, self.PRICE["default"]))

    def restock_cost(self, extra: list) -> float:
        total = 0.0
        for it in extra or []:
            if isinstance(it, str):
                it = {"name": it}
            name = str(it.get("name") or "").strip()
            if not name:
                continue
            try:
                qty = float(it.get("qty") or 1)
            except Exception:
                qty = 1
            total += self.price_of(name) * qty
        return round(total, 2)

    def spend(self, amount: float) -> dict:
        data = self.purse()
        data["balance"] = round(float(data.get("balance") or 0) - float(amount or 0), 2)
        data["last_spend"] = round(float(amount or 0), 2)
        data["ts"] = _now()
        return self._save_purse(data)
