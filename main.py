# -*- coding: utf-8 -*-
"""小元的小厨房：菜谱库 + 冰箱 + 做饭活动 + 邀请主人吃饭。"""
from __future__ import annotations

import base64
import json
import random
from pathlib import Path

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.api.web import request

from .cooking import covers, engine, photo, recipes


PLUGIN_NAME = "astrbot_plugin_maid_cooking"

@register("astrbot_plugin_maid_cooking", "lead", "小元的小厨房：菜谱、冰箱与做饭", "0.1.0")
class MaidCooking(Star):
    def __init__(self, context: Context, config: dict | None = None):
        super().__init__(context)
        self.config = config or {}
        self.data_dir = Path(StarTools.get_data_dir("astrbot_plugin_maid_cooking"))
        self.kitchen = engine.Kitchen(self.data_dir)
        self.covers = covers.CoverBook(self.data_dir)
        self._last_record: dict = {}

    def _studio(self) -> photo.PhotoStudio:
        return photo.PhotoStudio(
            self.data_dir,
            base_url=str(self.config.get("comfy_url") or "").strip(),
            checkpoint=str(self.config.get("photo_checkpoint") or "").strip(),
            steps=int(self.config.get("photo_steps") or 26),
            cfg=float(self.config.get("photo_cfg") or 5.0),
            timeout=float(self.config.get("photo_timeout") or 240),
            style=str(self.config.get("image_style") or ""),
            preset=str(self.config.get("photo_preset") or "classic"),
        )

    def _image_source(self) -> str:
        return str(self.config.get("image_source") or "cover").strip().lower()

    def _use_cover(self, recipe: dict) -> bool:
        src = self._image_source()
        if src == "local":
            return False
        return self.covers.exists(str(recipe.get("id") or ""))

    def _stage_cover(self, recipe: dict) -> str:
        """把菜谱效果图复制进 photos/，让既有的取图/分享逻辑直接能用。"""
        rid = str(recipe.get("id") or "")
        src = self.covers.path(rid)
        if src is None:
            return ""
        dst = Path(self.data_dir) / "photos" / f"cover-{rid}.jpg"
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists() or dst.stat().st_size != src.stat().st_size:
                dst.write_bytes(src.read_bytes())
            return dst.name
        except OSError as exc:
            logger.warning("[小厨房] 复制效果图失败：%s", exc)
            return ""

    async def _picture(self, recipe: dict) -> tuple[str, str, str, str]:
        """给她做的这道菜配一张图；返回 (文件名, data_url, 来源, 失败原因)。"""
        if self._use_cover(recipe):
            name = self._stage_cover(recipe)
            if name:
                return name, self._photo_data_url(name), "cover", ""
        studio = self._studio()
        if not studio.enabled:
            return "", "", "", ("没有这张菜的效果图" if self._image_source() == "cover" else "未配置 ComfyUI 地址")
        try:
            media = await studio.render(recipe)
            return media["name"], media.get("data_url", ""), "local", ""
        except Exception as exc:
            logger.warning("[小厨房] 随手拍失败：%s", exc)
            return "", "", "", str(exc)

    def _photo_data_url(self, name: str) -> str:
        """把已拍好的照片转成 data url，供页面直接显示。"""
        if not name:
            return ""
        path = Path(self.data_dir) / "photos" / name
        try:
            if not path.exists():
                return ""
            return photo._data_url(path.read_bytes())
        except Exception as exc:  # 页面显示失败不该影响接口
            logger.warning("[小厨房] 读取照片失败：%s", exc)
            return ""

    async def initialize(self):
        self._register_apis()
        logger.info("[小厨房] 已就绪：%s 道菜，冰箱 %s 种食材，效果图 %s 张",
                    len(recipes.RECIPES), len(self.kitchen.inventory()), self.covers.count())

    # ---------------- Web API ----------------
    def _register_apis(self) -> None:
        register = getattr(self.context, "register_web_api", None)
        if register is None:
            logger.warning("[小厨房] 当前 AstrBot 不支持 register_web_api")
            return
        routes = (
            ("page/overview", self.api_overview, ["GET"], "小厨房：概览"),
            ("page/recipes", self.api_recipes, ["GET"], "小厨房：菜谱库"),
            ("page/covers", self.api_covers, ["GET"], "小厨房：菜谱效果图"),
            ("page/cook", self.api_cook, ["POST"], "小厨房：做一道菜"),
            ("page/life_cook", self.api_life_cook, ["POST"], "小厨房：让她自己挑一道做"),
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
        last = stats.get("last") if isinstance(stats, dict) else None
        if isinstance(last, dict):
            last["image_url"] = self._photo_data_url(str(last.get("image") or ""))
        game = self.kitchen.chef.summary()
        dm = game.get("dish_map") or {}
        catalog = []
        for r in recipes.RECIPES:
            d = dm.get(r["id"]) or {}
            catalog.append({
                "id": r["id"], "name": r["name"], "emoji": r["emoji"],
                "cuisine": r["cuisine"], "difficulty": r["difficulty"],
                "cooked": bool(d), "best_word": d.get("best_word", ""),
                "first_ok": d.get("first_ok", ""), "prof": d.get("prof", 0.0),
            })
        return {"ok": True, "stats": stats, "inventory": inv, "low_stock": low,
                "game": game, "catalog": catalog,
                "recipes": len(recipes.RECIPES), "cuisines": recipes.CUISINES, "tags": recipes.TAGS}

    async def api_recipes(self):
        q = request.query.get("q") or ""
        tag = request.query.get("tag") or ""
        cuisine = request.query.get("cuisine") or ""
        items = recipes.search(q, tag, cuisine)
        inv_names = {it["name"] for it in self.kitchen.inventory() if float(it.get("qty") or 0) > 0}
        for it in items:
            it["ready"] = all(i["name"] in inv_names for i in it["ingredients"])
            it["has_cover"] = self.covers.exists(it.get("id") or "")
            try:
                it["chance"] = round(self.kitchen.chef.chance(it), 3)
            except Exception:
                it["chance"] = None
        return {"ok": True, "items": items, "total": len(items)}

    async def api_covers(self):
        """按 id 批量取效果图（data url）；不传 ids 时只回报有哪些。"""
        raw = str(request.query.get("ids") or "").strip()
        ids = [x for x in (raw.split(",") if raw else []) if x][:20]
        if not ids:
            have = [r["id"] for r in recipes.RECIPES if self.covers.exists(r["id"])]
            return {"ok": True, "available": have, "count": len(have)}
        items = {rid: self.covers.data_url(rid) for rid in ids}
        return {"ok": True, "items": {k: v for k, v in items.items() if v}}

    async def api_cook(self):
        payload = await request.json(default={})
        rid = str(payload.get("id") or "").strip()
        mood = str(payload.get("mood") or "").strip()
        want_photo = bool(payload.get("photo", True))
        recipe = self.kitchen.peek(rid)
        image_name, image_url, source, photo_error = "", "", "", ""
        if want_photo:
            image_name, image_url, source, photo_error = await self._picture(recipe)
        record = self.kitchen.cook(recipe["id"], int(payload.get("portions") or 1), mood, image_name)
        self._last_record = record
        record["image_url"] = image_url
        record["image_source"] = source
        if source == "cover":
            record["style"] = "效果图"
        return {"ok": True, "record": record, "share_text": self.kitchen.share_text(record),
                "photo_error": photo_error}

    async def life_cook(self, mood: str = "", dish_id: str = "") -> dict:
        """给自由活动用：自己挑一道能做成的菜，做完拍照，返回可写进账本的记录。"""
        hint = str(dish_id or "").strip()
        if hint and hint not in recipes.BY_ID:
            for row in recipes.RECIPES:
                if hint in str(row.get("name") or ""):
                    hint = str(row.get("id") or "")
                    break
        recipe = self.kitchen.peek(hint)
        if self.kitchen.missing(recipe):
            ready = [r for r in recipes.RECIPES if not self.kitchen.missing(r)]
            if not ready:
                return {"ok": False, "reason": "no_ready_recipe"}
            recipe = random.choice(ready)
        if self.config.get("photo_enabled", True):
            image_name, image_url, source, photo_error = await self._picture(recipe)
        else:
            image_name, image_url, source, photo_error = "", "", "", ""
        record = self.kitchen.cook(recipe["id"], 1, mood, image_name)
        self._last_record = record
        record["image_url"] = image_url
        record["image_source"] = source
        if source == "cover":
            record["style"] = "效果图"
        photo_path = ""
        if image_name:
            photo_path = str(self.data_dir / "photos" / image_name)
        return {"ok": bool(record.get("ok")), "record": record,
                "share_text": self.kitchen.share_text(record),
                "image_path": photo_path, "photo_error": photo_error}

    async def api_life_cook(self):
        payload = await request.json(default={})
        data = await self.life_cook(str(payload.get("mood") or ""), str(payload.get("dish_id") or ""))
        return {"ok": bool(data.get("ok")), **data}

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
        image_path = ""
        name = str((record or {}).get("image") or "").strip()
        if name:
            cand = self.data_dir / "photos" / name
            if cand.exists():
                image_path = str(cand)
        sent = await self._send_to_master(text, image_path)
        return {"ok": sent, "text": text, "sent": sent}

    # ---------------- 主动发出 ----------------
    async def _send_to_master(self, text: str, image_path: str = "") -> bool:
        if not self.config.get("share_enabled", True):
            return False
        master = str(self.config.get("master_qq") or "").strip()
        if not master:
            logger.info("[小厨房] 未配置 master_qq，分享文案只落在面板")
            return False
        message: object = text
        if image_path:
            try:
                import base64
                data = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
                message = [
                    {"type": "text", "data": {"text": text}},
                    {"type": "image", "data": {"file": "base64://" + data}},
                ]
            except Exception as exc:
                logger.warning("[小厨房] 附图失败，只发文字：%s", exc)
                message = text
        # 优先走 AstrBot 的会话发送（不依赖具体平台客户端实现）
        try:
            from astrbot.core.message.message_event_result import MessageChain
            from astrbot.core.message.components import Image, Plain

            chain = MessageChain()
            chain.chain.append(Plain(text))
            if image_path:
                data = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
                chain.chain.append(Image(file="base64://" + data))
            platforms = list(getattr(self.context.platform_manager, "platform_insts", []) or [])
            for plat in platforms:
                try:
                    pid = plat.meta().id
                except Exception:  # noqa: BLE001
                    continue
                for message_type in ("FriendMessage", "GroupMessage"):
                    umo = f"{pid}:{message_type}:{master}"
                    try:
                        if await self.context.send_message(umo, chain):
                            return True
                    except Exception as exc:  # noqa: BLE001
                        logger.info("[小厨房] 会话 %s 发送失败：%s", umo, exc)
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
