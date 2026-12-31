# -*- coding: utf-8 -*-
"""小元的小厨房：菜谱库 + 冰箱 + 做饭活动 + 邀请主人吃饭。"""
from __future__ import annotations

import json
import random
from pathlib import Path

from quart import request

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register

from .cooking import engine, recipes


PLUGIN_NAME = "astrbot_plugin_maid_cooking"

@register("astrbot_plugin_maid_cooking", "lead", "小元的小厨房：菜谱、冰箱与做饭", "0.1.0")
class MaidCooking(Star):
    def __init__(self, context: Context, config: dict | None = None):
        super().__init__(context)
        self.config = config or {}
        self.data_dir = Path(StarTools.get_data_dir("astrbot_plugin_maid_cooking"))
        self.kitchen = engine.Kitchen(self.data_dir)
        self._last_record: dict = {}

    async def initialize(self):
        self._register_apis()
        logger.info("[小厨房] 已就绪：%s 道菜，冰箱 %s 种食材", len(recipes.RECIPES), len(self.kitchen.inventory()))

    # ---------------- Web API ----------------
    def _register_apis(self) -> None:
        register = getattr(self.context, "register_web_api", None)
        if register is None:
            logger.warning("[小厨房] 当前 AstrBot 不支持 register_web_api")
            return
        routes = (
            ("page/overview", self.api_overview, ["GET"], "小厨房：概览"),
            ("page/recipes", self.api_recipes, ["GET"], "小厨房：菜谱库"),
            ("page/cook", self.api_cook, ["POST"], "小厨房：做一道菜"),
            ("page/inventory", self.api_inventory, ["GET"], "小厨房：冰箱"),
            ("page/inventory/save", self.api_inventory_save, ["POST"], "小厨房：保存冰箱"),
            ("page/restock", self.api_restock, ["POST"], "小厨房：补货"),
            ("page/records", self.api_records, ["GET"], "小厨房：做饭记录"),
            ("page/share", self.api_share, ["POST"], "小厨房：生成分享文案"),
            ("page/share/send", self.api_share_send, ["POST"], "小厨房：发到主人 QQ"),
        )
        for route, handler, methods, desc in routes:
            register(f"/{PLUGIN_NAME}/{route}", handler, methods, desc)

    async def api_overview(self):
        stats = self.kitchen.stats()
        inv = self.kitchen.inventory()
        low = [it for it in inv if float(it.get("qty") or 0) <= 1]
        return {"ok": True, "stats": stats, "inventory": inv, "low_stock": low,
                "recipes": len(recipes.RECIPES), "cuisines": recipes.CUISINES, "tags": recipes.TAGS}

    async def api_recipes(self):
        q = request.args.get("q", "")
        tag = request.args.get("tag", "")
        cuisine = request.args.get("cuisine", "")
        items = recipes.search(q, tag, cuisine)
        inv_names = {it["name"] for it in self.kitchen.inventory() if float(it.get("qty") or 0) > 0}
        for it in items:
            it["ready"] = all(i["name"] in inv_names for i in it["ingredients"])
        return {"ok": True, "items": items, "total": len(items)}

    async def api_cook(self):
        payload = await request.json(default={})
        rid = str(payload.get("id") or "").strip()
        mood = str(payload.get("mood") or "").strip()
        record = self.kitchen.cook(rid, int(payload.get("portions") or 1), mood)
        self._last_record = record
        return {"ok": True, "record": record, "share_text": self.kitchen.share_text(record)}

    async def api_inventory(self):
        return {"ok": True, "items": self.kitchen.inventory()}

    async def api_inventory_save(self):
        payload = await request.json(default={})
        items = payload.get("items") if isinstance(payload.get("items"), list) else []
        return {"ok": True, "items": self.kitchen.save_inventory(items)}

    async def api_restock(self):
        payload = await request.json(default={})
        extra = payload.get("items") if isinstance(payload.get("items"), list) else []
        return {"ok": True, "items": self.kitchen.restock(extra)}

    async def api_records(self):
        return {"ok": True, "records": self.kitchen.records(60), "stats": self.kitchen.stats()}

    async def api_share(self):
        payload = await request.json(default={})
        record = payload.get("record") or self._last_record
        invite = bool(payload.get("invite", True))
        return {"ok": True, "text": self.kitchen.share_text(record, invite)}

    async def api_share_send(self):
        payload = await request.json(default={})
        record = payload.get("record") or self._last_record
        text = self.kitchen.share_text(record, bool(payload.get("invite", True)))
        if not text:
            return {"ok": False, "error": "还没有能分享的一顿饭"}
        sent = await self._send_to_master(text)
        return {"ok": sent, "text": text, "sent": sent}

    # ---------------- 主动发出 ----------------
    async def _send_to_master(self, text: str) -> bool:
        if not self.config.get("share_enabled", True):
            return False
        master = str(self.config.get("master_qq") or "").strip()
        if not master:
            logger.info("[小厨房] 未配置 master_qq，分享文案只落在面板")
            return False
        try:
            platforms = list(getattr(self.context.platform_manager, "platform_insts", []) or [])
            for plat in platforms:
                client = getattr(plat, "client", None)
                if client is None or not hasattr(client, "api"):
                    continue
                await client.api.call_action("send_private_msg", user_id=int(master), message=text)
                return True
        except Exception as exc:
            logger.warning("[小厨房] 发送失败：%s", exc)
        return False

    # ---------------- 指令 ----------------
    @filter.command("厨房")
    async def cmd_kitchen(self, event: AstrMessageEvent):
        stats = self.kitchen.stats()
        inv = self.kitchen.inventory()
        lines = [f"冰箱里有 {len(inv)} 种食材，今天做了 {stats['today_count']} 顿。"]
        if stats["last"]:
            lines.append(f"最近一次：{stats['last']['emoji']}{stats['last']['name']}")
        lines.append("发「做饭」我来挑一道；发「邀请」我把今天做的端过去。")
        yield event.plain_result("\n".join(lines))

    @filter.command("做饭")
    async def cmd_cook(self, event: AstrMessageEvent):
        arg = (event.message_str or "").replace("做饭", "", 1).strip()
        rid = ""
        if arg:
            for r in recipes.RECIPES:
                if arg in r["name"]:
                    rid = r["id"]; break
        record = self.kitchen.cook(rid)
        self._last_record = record
        if not record["ok"]:
            yield event.plain_result(f"{record['impression']}\n缺：{'、'.join(record['missing'])}")
            return
        yield event.plain_result(
            f"{record['emoji']}{record['name']}（{record['minutes']}分钟）\n{record['impression']}"
        )

    @filter.command("邀请")
    async def cmd_invite(self, event: AstrMessageEvent):
        record = self._last_record
        if not record:
            recs = self.kitchen.records(1)
            record = recs[0] if recs else {}
        text = self.kitchen.share_text(record, True)
        if not text:
            yield event.plain_result("还没有可以端上桌的一顿饭呢。")
            return
        yield event.plain_result(text)
