# -*- coding: utf-8 -*-
"""菜谱效果图（扒自菜谱网站，存在 data/covers/<id>.jpg）。

她的"随手拍"优先用这张成品图；本地 ComfyUI 出图改成偶尔的调剂。
"""
from __future__ import annotations

import base64
import json
from pathlib import Path


class CoverBook:
    def __init__(self, data_dir: Path | str):
        self.dir = Path(data_dir)
        self.cover_dir = self.dir / "covers"
        self._meta: dict | None = None

    # ---------- 基础查询 ----------
    def path(self, recipe_id: str) -> Path | None:
        rid = str(recipe_id or "").strip()
        if not rid:
            return None
        p = self.cover_dir / f"{rid}.jpg"
        try:
            if p.exists() and p.stat().st_size > 4096:
                return p
        except OSError:
            return None
        return None

    def exists(self, recipe_id: str) -> bool:
        return self.path(recipe_id) is not None

    def meta(self) -> dict:
        if self._meta is None:
            f = self.dir / "covers.json"
            try:
                self._meta = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
            except Exception:
                self._meta = {}
        return self._meta

    def source_of(self, recipe_id: str) -> dict:
        return dict(self.meta().get(str(recipe_id or ""), {}))

    # ---------- 给页面用 ----------
    def data_url(self, recipe_id: str) -> str:
        p = self.path(recipe_id)
        if p is None:
            return ""
        try:
            return "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode("ascii")
        except OSError:
            return ""

    def count(self) -> int:
        try:
            return sum(1 for _ in self.cover_dir.glob("*.jpg"))
        except OSError:
            return 0
