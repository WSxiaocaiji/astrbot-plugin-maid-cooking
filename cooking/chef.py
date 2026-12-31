# -*- coding: utf-8 -*-
"""厨艺成长 v2：三层成长（等级 / 菜系手感 / 单菜熟练度）+ 五档结果。

小元定的规则（2026-12-31）：
1. 等级只看「做过多少种菜 × 难度权重」，反复做同一道几乎不涨等级；
2. 单菜熟练度按同一道菜的次数累积，≥60 基本不翻车，≥80 稳定好吃；
3. 菜系熟练度按门类累积，并对同口味的别的菜有轻微"手感"外溢；
4. 结果是五档：翻车 / 勉强能吃 / 还行 / 好吃 / 惊艳。
"""
from __future__ import annotations

import json
import math
import random
from datetime import datetime
from pathlib import Path

# 每道菜第一次做成功时贡献的"见闻"（难度权重）
BREADTH_WEIGHT = {1: 1.0, 2: 2.0, 3: 4.0, 4: 7.0, 5: 12.0}

# 等级门槛：按「已做成过的菜」的见闻总和
LEVELS = [
    ("学徒", 0.0),
    ("初级厨师", 20.0),
    ("中级厨师", 60.0),
    ("高级厨师", 150.0),
    ("国宴大厨", 300.0),
]

QUALITY_ORDER = ["fail", "meh", "ok", "great", "perfect"]
QUALITY_WORD = {
    "perfect": "惊艳",
    "great": "好吃",
    "ok": "还行",
    "meh": "勉强能吃",
    "fail": "翻车",
}
QUALITY_ICON = {"perfect": "✨", "great": "😋", "ok": "🙂", "meh": "😐", "fail": "💥"}

# 熟练度节点：到了就抬下限、收窄波动
_PROF_FLOOR = [(0.8, 0.70), (0.6, 0.55), (0.3, 0.35)]
_PROF_SPREAD = [(0.8, 0.10), (0.6, 0.16), (0.3, 0.24)]


def _sigmoid(x: float) -> float:
    if x < -60:
        return 0.0
    if x > 60:
        return 1.0
    return 1.0 / (1.0 + math.exp(-x))


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Chef:
    def __init__(self, data_dir: Path, state_file: str = "chef.json"):
        self.dir = Path(data_dir)
        self.path = self.dir / state_file
        self.state = self._load()

    # ---------- 状态 ----------
    def _empty(self) -> dict:
        return {
            "version": 2,
            "dishes": {},
            "cuisines": {},
            "tastes": {},
            "count": 0,
        }

    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return self._empty()
        if raw.get("version") == 2:
            base = self._empty()
            base.update({k: v for k, v in raw.items() if k in base})
            return base
        # v1 → v2 迁移：老结构是 {exp, dishes:{id:{prof,count}}, cuisines}
        return {
            "version": 2,
            "dishes": raw.get("dishes") or {},
            "cuisines": raw.get("cuisines") or {},
            "tastes": {},
            "count": raw.get("count", 0),
            "_migrated_from_v1": True,
        }

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8"
            )
        except Exception:
            pass

    # ---------- 等级 ----------
    def _breadth(self) -> float:
        total = 0.0
        for rec in self.state["dishes"].values():
            if rec.get("ok_count", 0) > 0:
                total += BREADTH_WEIGHT.get(int(rec.get("difficulty") or 1), 1.0)
        return total

    def level_info(self) -> dict:
        breadth = self._breadth()
        cur = LEVELS[0]
        nxt = None
        for i, (name, need) in enumerate(LEVELS):
            if breadth >= need:
                cur = (name, need, i)
                nxt = LEVELS[i + 1] if i + 1 < len(LEVELS) else None
        name, need, idx = cur
        span = (nxt[1] - need) if nxt else max(1.0, breadth - need)
        prog = (breadth - need) / span if span else 1.0
        return {
            "level_index": idx,
            "level_name": name,
            "breadth": round(breadth, 1),
            "need": nxt[1] if nxt else None,
            "next_name": nxt[0] if nxt else "已封顶",
            "progress": round(max(0.0, min(1.0, prog)), 3),
            "dish_kinds": sum(1 for r in self.state["dishes"].values() if r.get("ok_count", 0) > 0),
        }

    # ---------- 概率 ----------
    def _cuisine_skill(self, cuisine: str) -> float:
        return float(self.state["cuisines"].get(cuisine, 0.0) or 0.0)

    def _taste_skill(self, tags) -> float:
        if not tags:
            return 0.0
        vals = [float(self.state["tastes"].get(t, 0.0) or 0.0) for t in tags]
        return sum(vals) / max(1, len(vals))

    def chance(self, recipe: dict) -> float:
        lvl = self.level_info()["level_index"]
        dish = self.state["dishes"].get(recipe["id"]) or {}
        prof = float(dish.get("prof") or 0.0)
        # 等级只给"上手底线"的加成，主力还是难度和这道菜的熟练度
        skill = 0.10 + 0.10 * lvl
        diff = int(recipe.get("difficulty") or 1)
        logit = (
            1.25 * (skill - diff + 2.0)
            + 2.2 * prof
            + 0.50 * self._cuisine_skill(recipe.get("cuisine") or "")
            + 0.25 * self._taste_skill(recipe.get("tags") or [])
        )
        p = _sigmoid(logit)
        for th, floor in _PROF_FLOOR:
            if prof >= th:
                p = max(p, floor)
                break
        return max(0.02, min(0.985, p))

    def _spread(self, prof: float) -> float:
        for th, sp in _PROF_SPREAD:
            if prof >= th:
                return sp
        return 0.34

    # ---------- 判定 ----------
    def evaluate(self, recipe: dict) -> dict:
        rid = recipe["id"]
        dish = self.state["dishes"].setdefault(
            rid,
            {
                "prof": 0.0,
                "count": 0,
                "ok_count": 0,
                "best": "",
                "best_ts": "",
                "first_ok_ts": "",
                "difficulty": int(recipe.get("difficulty") or 1),
                "name": recipe.get("name", ""),
                "cuisine": recipe.get("cuisine", ""),
            },
        )
        dish["difficulty"] = int(recipe.get("difficulty") or 1)
        dish["name"] = recipe.get("name", dish.get("name", ""))
        dish["cuisine"] = recipe.get("cuisine", dish.get("cuisine", ""))
        prof = float(dish.get("prof") or 0.0)
        p = self.chance(recipe)
        spread = self._spread(prof)
        roll = random.random()
        # 把 roll 映射成相对 p 的位置，再按档位切
        pos = (roll - p) / spread  # -1 附近=稳；+1 附近=糟
        if pos <= -0.75:
            quality = "perfect"
        elif pos <= -0.12:
            quality = "great"
        elif pos <= 0.16:
            quality = "ok"
        elif pos <= 0.6:
            quality = "meh"
        else:
            quality = "fail"

        # 做成（不是翻车）才算"见过世面"
        ok = quality != "fail"
        gain = 0.0
        if ok:
            gain = BREADTH_WEIGHT.get(dish["difficulty"], 1.0) if dish["ok_count"] == 0 else 0.0
            dish["ok_count"] = int(dish.get("ok_count") or 0) + 1
            if not dish.get("first_ok_ts"):
                dish["first_ok_ts"] = _now()
            rank = QUALITY_ORDER.index(quality)
            best_rank = QUALITY_ORDER.index(dish["best"]) if dish.get("best") in QUALITY_ORDER else -1
            if rank > best_rank:
                dish["best"] = quality
                dish["best_ts"] = _now()
            # 熟练度：好吃以上涨得多，勉强也涨
            prof_gain = 0.035 + 0.015 * dish["difficulty"]
            if quality == "perfect":
                prof_gain *= 1.6
            elif quality == "great":
                prof_gain *= 1.35
            elif quality == "ok":
                prof_gain *= 1.0
            else:
                prof_gain *= 0.6
        else:
            prof_gain = 0.008  # 翻车也学到一点点，但不给见闻
        dish["prof"] = round(min(1.0, prof + prof_gain), 4)
        dish["count"] = int(dish.get("count") or 0) + 1
        self.state["count"] = int(self.state.get("count") or 0) + 1

        # 菜系 / 口味手感累积（做成才加，权重按质量和难度）
        if ok:
            q_w = {"perfect": 1.0, "great": 0.8, "ok": 0.6, "meh": 0.35, "fail": 0.0}[quality]
            add_c = 0.02 * q_w * (1 + 0.3 * dish["difficulty"])
            cu = recipe.get("cuisine") or ""
            if cu:
                self.state["cuisines"][cu] = round(min(1.0, self._cuisine_skill(cu) + add_c), 4)
            for t in (recipe.get("tags") or [])[:3]:
                self.state["tastes"][t] = round(
                    min(1.0, float(self.state["tastes"].get(t, 0.0)) + add_c * 0.7), 4
                )

        before = self.level_info()
        self.save()
        after = self.level_info()
        return {
            "quality": quality,
            "quality_word": QUALITY_WORD[quality],
            "quality_icon": QUALITY_ICON[quality],
            "chance": round(p, 3),
            "exp_gain": round(gain, 1),  # 兼容旧字段：现在表示"见闻"
            "breadth_gain": round(gain, 1),
            "prof": dish["prof"],
            "level_name": after["level_name"],
            "level_up": after["level_index"] > before["level_index"],
        }

    # ---------- 迁移 ----------
    def backfill_from_records(self, records: list) -> int:
        """按历史做饭记录补算：做成过的菜计入见闻、熟练度与图鉴。"""
        changed = 0
        for rec in records or []:
            if rec.get("ok") is False or not rec.get("name"):
                continue
            rid = rec.get("id")
            name = rec.get("name")
            if not rid:
                continue
            dish = self.state["dishes"].setdefault(
                rid,
                {
                    "prof": 0.0,
                    "count": 0,
                    "ok_count": 0,
                    "best": "",
                    "best_ts": "",
                    "first_ok_ts": "",
                    "difficulty": int(rec.get("difficulty") or 2),
                    "name": name,
                    "cuisine": rec.get("cuisine", ""),
                },
            )
            dish.setdefault("difficulty", int(rec.get("difficulty") or 2))
            dish.setdefault("name", name)
            if "prof" not in dish:
                dish["prof"] = 0.0
            dish["count"] = int(dish.get("count") or 0) + 1
            dish["ok_count"] = int(dish.get("ok_count") or 0) + 1
            ts = rec.get("ts") or ""
            if not dish.get("first_ok_ts"):
                dish["first_ok_ts"] = ts
            q = rec.get("quality") or "ok"
            if q in QUALITY_ORDER:
                rank = QUALITY_ORDER.index(q)
                best_rank = QUALITY_ORDER.index(dish["best"]) if dish.get("best") in QUALITY_ORDER else -1
                if rank > best_rank:
                    dish["best"] = q
                    dish["best_ts"] = ts
            dish["prof"] = round(min(1.0, float(dish.get("prof") or 0) + 0.05), 4)
            changed += 1
        if changed:
            self.state["count"] = sum(int(d.get("count") or 0) for d in self.state["dishes"].values())
            self.save()
        return changed

    # ---------- 外部评价 ----------
    def rate(self, dish_id: str, good: int) -> dict:
        """good: 1=好吃, 0=一般, -1=难吃。回写熟练度与菜系手感。"""
        dish = self.state["dishes"].setdefault(
            dish_id, {"prof": 0.0, "count": 0, "ok_count": 0, "best": "", "best_ts": "", "first_ok_ts": "", "difficulty": 2, "name": dish_id, "cuisine": ""}
        )
        delta = {1: 0.05, 0: 0.005, -1: -0.04}.get(int(good), 0.0)
        dish["prof"] = round(max(0.0, min(1.0, float(dish.get("prof") or 0) + delta)), 4)
        cu = dish.get("cuisine") or ""
        if cu and delta:
            cur = float(self.state["cuisines"].get(cu, 0.0) or 0.0)
            self.state["cuisines"][cu] = round(max(0.0, min(1.0, cur + delta * 0.5)), 4)
        self.save()
        return {"id": dish_id, "prof": dish["prof"], "delta": delta}

    # ---------- 面板 ----------
    def summary(self) -> dict:
        lv = self.level_info()
        dishes = []
        for rid, rec in self.state["dishes"].items():
            if not rec.get("count"):
                continue
            dishes.append(
                {
                    "id": rid,
                    "name": rec.get("name") or rid,
                    "prof": round(float(rec.get("prof") or 0), 3),
                    "count": int(rec.get("count") or 0),
                    "best": rec.get("best") or "",
                    "best_word": QUALITY_WORD.get(rec.get("best") or "", ""),
                    "first_ok": rec.get("first_ok_ts") or "",
                    "difficulty": int(rec.get("difficulty") or 1),
                }
            )
        dishes.sort(key=lambda d: (-d["prof"], -d["count"]))
        cuisines = [
            {"name": k, "skill": round(float(v), 3)}
            for k, v in sorted(self.state["cuisines"].items(), key=lambda kv: -float(kv[1]))
        ]
        tastes = [
            {"name": k, "skill": round(float(v), 3)}
            for k, v in sorted(self.state["tastes"].items(), key=lambda kv: -float(kv[1]))
        ][:8]
        dish_map = {
            d["id"]: {
                "prof": d["prof"],
                "count": d["count"],
                "best": d["best"],
                "best_word": d["best_word"],
                "first_ok": d["first_ok"],
            }
            for d in dishes
        }
        return {
            **lv,
            "cuisines": cuisines,
            "tastes": tastes,
            "dishes": dishes[:12],
            "dish_map": dish_map,
            "dish_kinds": len(dishes),
            "total_cooked": self.state.get("count", 0),
        }
