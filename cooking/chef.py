# -*- coding: utf-8 -*-
"""厨艺成长系统：厨师等级、经验、每道菜的熟练度，以及"这一锅做得怎么样"的判定。

设计意图（和面板/引擎对齐）：
- 等级决定"上手陌生菜"的下限；菜本身的难度决定难度系数。
- 每道菜有独立熟练度：做多了，即使等级不高也能把这菜做好。
- 做失败也给经验（学到的比做成的多），难度越高给得越多。
"""
from __future__ import annotations

import json
import math
import random
from datetime import datetime
from pathlib import Path

# 等级门槛（累计经验）
LEVELS = [
    ("学徒", 0),
    ("初级厨师", 120),
    ("中级厨师", 400),
    ("高级厨师", 900),
    ("国宴大厨", 1800),
]

QUALITY_WORD = {"great": "好吃", "ok": "还行", "meh": "一般", "fail": "翻车"}


def _sigmoid(x: float) -> float:
    if x < -60:
        return 0.0
    if x > 60:
        return 1.0
    return 1.0 / (1.0 + math.exp(-x))


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Chef:
    def __init__(self, data_dir: Path | str):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / "chef.json"
        self.data = self._load()

    # ---------- 存储 ----------
    def _load(self) -> dict:
        if self.file.exists():
            try:
                d = json.loads(self.file.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    d.setdefault("exp", 0)
                    d.setdefault("dishes", {})
                    d.setdefault("cuisines", {})
                    d.setdefault("cooks", 0)
                    return d
            except Exception:
                pass
        return {"exp": 0, "dishes": {}, "cuisines": {}, "cooks": 0}

    def save(self) -> None:
        self.file.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # ---------- 等级 ----------
    @property
    def exp(self) -> int:
        return int(self.data.get("exp") or 0)

    @property
    def level_index(self) -> int:
        idx = 0
        for i, (_n, need) in enumerate(LEVELS):
            if self.exp >= need:
                idx = i
        return idx

    @property
    def level_name(self) -> str:
        return LEVELS[self.level_index][0]

    @property
    def next_need(self) -> int:
        if self.level_index >= len(LEVELS) - 1:
            return int(LEVELS[-1][1])
        return int(LEVELS[self.level_index + 1][1])

    @property
    def level_progress(self) -> float:
        """当前等级内的进度 0~1。"""
        base = LEVELS[self.level_index][1]
        nxt = self.next_need
        if nxt <= base:
            return 1.0
        return max(0.0, min(1.0, (self.exp - base) / float(nxt - base)))

    @property
    def skill(self) -> float:
        """等级折算成"手艺值"：学徒 0.6 → 国宴 4.6。"""
        return 0.6 + 1.0 * self.level_index

    # ---------- 单菜熟练度 ----------
    def proficiency(self, rid: str) -> float:
        d = self.data.get("dishes", {}).get(rid) or {}
        return max(0.0, min(1.0, float(d.get("prof") or 0)))

    def cooks_of(self, rid: str) -> int:
        d = self.data.get("dishes", {}).get(rid) or {}
        return int(d.get("cooks") or 0)

    # ---------- 判定 ----------
    def chance(self, recipe: dict) -> float:
        """这道菜这次做成"好吃"概率（也用于面板显示难度手感）。"""
        d = int(recipe.get("difficulty") or 1)
        prof = self.proficiency(str(recipe.get("id") or ""))
        z = 1.15 * (self.skill - d + 2.2) + 2.6 * prof
        return max(0.02, min(0.98, _sigmoid(z)))

    @staticmethod
    def _base_exp(difficulty: int) -> int:
        return int(round(8.0 * (difficulty ** 1.5)))

    def evaluate(self, recipe: dict) -> dict:
        d = max(1, min(5, int(recipe.get("difficulty") or 1)))
        rid = str(recipe.get("id") or "")
        prof_before = self.proficiency(rid)
        p = self.chance(recipe)
        hit = random.random() < p

        # 手感分：概率高时更容易出好菜，但也留一点意外
        q = p + random.gauss(0.0, 0.13)
        if q >= 0.78:
            quality = "great"
        elif q >= 0.5:
            quality = "ok"
        elif q >= 0.28:
            quality = "meh"
        else:
            quality = "fail"
        if not hit and quality in ("great", "ok"):
            quality = "meh" if random.random() < 0.5 else "fail"

        mult = {"great": 1.3, "ok": 1.0, "meh": 0.85, "fail": 0.7}[quality]
        exp_gain = max(1, int(round(self._base_exp(d) * mult)))

        exp_before = self.exp
        lvl_before = self.level_index
        self.data["exp"] = exp_before + exp_gain
        self.data["cooks"] = int(self.data.get("cooks") or 0) + 1

        dishes = self.data.setdefault("dishes", {})
        dish = dishes.setdefault(rid, {"cooks": 0, "prof": 0.0})
        dish["cooks"] = int(dish.get("cooks") or 0) + 1
        gain = (0.045 + 0.02 * d) * (1.4 if quality == "great" else 1.0)
        dish["prof"] = round(min(1.0, float(dish.get("prof") or 0.0) + gain), 4)
        dish["last"] = _now()

        cuisine = str(recipe.get("cuisine") or "家常")
        cs = self.data.setdefault("cuisines", {})
        cs[cuisine] = int(cs.get(cuisine) or 0) + exp_gain
        self.save()

        lvl_after = self.level_index
        return {
            "chance": round(p, 3),
            "quality": quality,
            "quality_word": QUALITY_WORD[quality],
            "exp_gain": exp_gain,
            "exp_before": exp_before,
            "exp_after": self.exp,
            "level_before": lvl_before,
            "level_after": lvl_after,
            "level_up": lvl_after > lvl_before,
            "level_name": self.level_name,
            "prof_before": round(prof_before, 3),
            "prof_after": round(self.proficiency(rid), 3),
        }

    # ---------- 面板 ----------
    def summary(self, limit: int = 8) -> dict:
        dishes = self.data.get("dishes", {}) or {}
        rows = [
            {"id": rid, "prof": round(float(v.get("prof") or 0), 3),
             "cooks": int(v.get("cooks") or 0), "last": v.get("last") or ""}
            for rid, v in dishes.items()
        ]
        rows.sort(key=lambda x: (-x["prof"], -x["cooks"]))
        return {
            "level_name": self.level_name,
            "level_index": self.level_index,
            "levels": [n for n, _ in LEVELS],
            "exp": self.exp,
            "next_need": self.next_need,
            "progress": round(self.level_progress, 3),
            "skill": round(self.skill, 2),
            "cooks": int(self.data.get("cooks") or 0),
            "dishes": rows[:limit],
            "cuisines": dict(sorted((self.data.get("cuisines") or {}).items(), key=lambda kv: -kv[1])),
        }
