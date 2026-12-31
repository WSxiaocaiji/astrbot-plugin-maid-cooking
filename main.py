# -*- coding: utf-8 -*-
"""小元的小厨房：菜谱库 + 冰箱 + 做饭活动 + 邀请主人吃饭。"""
from __future__ import annotations

import asyncio
import base64
import json
import random
from datetime import datetime
from pathlib import Path

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.api.web import request

from .cooking import chef as chef_mod, covers, engine, photo, recipes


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
        try:
            self._resume_cooking()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[小厨房] 恢复锅上状态失败：%s", exc)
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
            ("page/cook_state", self.api_cook_state, ["GET"], "小厨房：锅上状态"),
            ("page/cook/cancel", self.api_cook_cancel, ["POST"], "小厨房：关火"),
            ("page/prep", self.api_start_prep, ["POST"], "小厨房：开始备料"),
            ("page/rate", self.api_rate, ["POST"], "小厨房：给这顿评价"),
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
        inv_names = {it["name"] for it in inv if float(it.get("qty") or 0) > 0}
        ready_count = 0
        for item in catalog:
            r = recipes.BY_ID.get(item["id"]) or {}
            ok_ready = all(i["name"] in inv_names or i["name"] in engine.PANTRY for i in (r.get("ingredients") or []))
            need_prep, _ready_at = self.kitchen.prep_status(r) if r else (False, "")
            item["ready"] = bool(ok_ready and not need_prep)
            if item["ready"]:
                ready_count += 1
        cooking = self.kitchen.cooking_state()
        if cooking:
            try:
                due = datetime.strptime(str(cooking.get("done_ts")), "%Y-%m-%d %H:%M:%S")
                cooking["remaining_seconds"] = max(0, int((due - datetime.now()).total_seconds()))
            except Exception:
                cooking["remaining_seconds"] = 0
        rank = {q: i for i, q in enumerate(chef_mod.QUALITY_ORDER)}
        best = None
        for rec in self.kitchen.records(120):
            if not rec.get("ok"):
                continue
            score = rank.get(str(rec.get("quality") or "ok"), -1)
            if best is None or score > rank.get(str(best.get("quality") or "ok"), -1):
                best = {"name": rec.get("name"), "emoji": rec.get("emoji"),
                        "quality_word": rec.get("quality_word") or chef_mod.QUALITY_WORD.get(str(rec.get("quality") or "ok"), ""),
                        "ts": rec.get("ts"), "chance": rec.get("chance")}
        return {"ok": True, "stats": stats, "inventory": inv, "low_stock": low,
                "game": game, "catalog": catalog, "ready_count": ready_count,
                "purse": self.kitchen.purse(), "cooking": cooking or None, "recent_best": best,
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
        deferred = bool(payload.get("deferred"))
        recipe = self.kitchen.peek(rid)
        if deferred:
            need_prep, ready_at = self.kitchen.prep_status(recipe)
            if need_prep:
                return {"ok": False, "need_prep": True, "recipe": recipe["name"],
                        "prep_hours": self.kitchen.prep_hours(recipe), "prep_ready_at": ready_at}
            if self.kitchen.missing(recipe):
                return {"ok": False, "missing": self.kitchen.missing(recipe)}
            if self.kitchen.cooking_state():
                return {"ok": False, "busy": True, "cooking": self.kitchen.cooking_state()}
            state = self.kitchen.begin_cooking(recipe, int(payload.get("portions") or 1), mood)
            asyncio.create_task(self._cook_timer(dict(state), want_photo))
            return {"ok": True, "deferred": True, "cook": state}
        image_name, image_url, source, photo_error = "", "", "", ""
        if want_photo:
            image_name, image_url, source, photo_error = await self._picture(recipe)
        record = self.kitchen.cook(recipe["id"], int(payload.get("portions") or 1), mood, image_name)
        if record.get("need_prep"):
            return {"ok": False, "need_prep": True, "record": record,
                    "prep_hours": record.get("prep_hours"), "prep_ready_at": record.get("prep_ready_at")}
        self._last_record = record
        record["image_url"] = image_url
        record["image_source"] = source
        if source == "cover":
            record["style"] = "效果图"
        return {"ok": True, "record": record, "share_text": self.kitchen.share_text(record),
                "photo_error": photo_error}

    async def _cook_timer(self, state: dict, want_photo: bool = True) -> None:
        """慢炖计时：到点出菜（补拍照片），并发消息告诉主人。"""
        try:
            minutes = int(state.get("minutes") or 1)
            await asyncio.sleep(max(5, minutes * 60))
            recipe = recipes.BY_ID.get(str(state.get("id") or "")) or {}
            image_name, image_url, source, photo_error = "", "", "", ""
            if want_photo and self.config.get("photo_enabled", True):
                try:
                    image_name, image_url, source, photo_error = await self._picture(recipe)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[小厨房] 慢炖出菜拍照失败：%s", exc)
            record = self.kitchen.finish_cooking(image_name)
            if not record:
                return
            self._last_record = record
            if source == "cover":
                record["style"] = "效果图"
            text = self.kitchen.share_text(record, invite=bool(record.get("ok")))
            if text:
                await self._send_to_master(text, str(self.data_dir / "photos" / image_name) if image_name else "")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("[小厨房] 慢炖计时失败：%s", exc)

    def _resume_cooking(self) -> None:
        """重启后把锅里的事接回来：到点就出菜，没到点就继续计时。"""
        state = self.kitchen.cooking_state()
        if not state:
            return
        try:
            due = datetime.strptime(str(state.get("done_ts")), "%Y-%m-%d %H:%M:%S")
            left = int((due - datetime.now()).total_seconds())
        except Exception:
            left = 0
        if left <= 0:
            record = self.kitchen.finish_cooking("")
            if record:
                self._last_record = record
            return
        scaled = max(5, left)
        asyncio.create_task(self._cook_timer(dict(state, minutes=max(1, int(left // 60) + 1)), True))

    async def api_cook_state(self):
        state = self.kitchen.cooking_state()
        if state:
            try:
                due = datetime.strptime(str(state.get("done_ts")), "%Y-%m-%d %H:%M:%S")
                state["remaining_seconds"] = max(0, int((due - datetime.now()).total_seconds()))
            except Exception:
                state["remaining_seconds"] = 0
        return {"ok": True, "cooking": state or None}

    async def api_cook_cancel(self):
        payload = await request.json(default={})
        record = self.kitchen.cancel_cooking(str(payload.get("reason") or "关火了"))
        return {"ok": bool(record), "record": record}

    async def api_start_prep(self):
        payload = await request.json(default={})
        rid = str(payload.get("id") or "").strip()
        recipe = recipes.BY_ID.get(rid)
        if not recipe:
            return {"ok": False, "error": "没有这道菜"}
        hours = float(payload.get("hours") or 0)
        ready_at = self.kitchen.start_prep(recipe, hours)
        return {"ok": True, "id": rid, "prep_hours": self.kitchen.prep_hours(recipe) or hours,
                "prep_ready_at": ready_at}

    async def api_rate(self):
        payload = await request.json(default={})
        rid = str(payload.get("id") or "").strip()
        good = int(payload.get("good", 0))
        dish_id = rid or str((self._last_record or {}).get("id") or "")
        if not dish_id:
            return {"ok": False, "error": "还没有能评价的一顿饭"}
        data = self.kitchen.chef.rate(dish_id, good)
        return {"ok": True, **data}

    def _pick_by_gap(self, pool=None) -> dict:
        """按图鉴缺口挑：优先没做过、难度在手能够得着的菜。"""
        game = self.kitchen.chef.summary()
        dm = game.get("dish_map") or {}
        level = int(game.get("level") or 1)
        cand = []
        for r in (pool or recipes.RECIPES):
            if self.kitchen.missing(r):
                continue
            need_prep, _ready = self.kitchen.prep_status(r)
            if need_prep:
                continue
            ch = 0.0
            try:
                ch = float(self.kitchen.chef.chance(r))
            except Exception:
                pass
            uncooked = r["id"] not in dm
            if uncooked and int(r.get("difficulty") or 3) <= level + 1 and ch >= 0.35:
                cand.append(r)
        if not cand:
            cooked_unready = [r for r in (pool or recipes.RECIPES)
                              if r["id"] not in dm and not self.kitchen.missing(r)]
            cand = cooked_unready
        return random.choice(cand) if cand else {}

    def _shop_for(self, recipe: dict) -> dict:
        """缺什么就买什么，从伙食费里扣。"""
        missing = self.kitchen.missing(recipe)
        if not missing:
            return {"bought": [], "cost": 0.0, "balance": self.kitchen.purse().get("balance")}
        cost = self.kitchen.restock_cost(missing)
        balance = float(self.kitchen.purse().get("balance") or 0)
        if cost > balance:
            return {"bought": [], "cost": cost, "balance": balance, "short": round(cost - balance, 2)}
        self.kitchen.restock([{"name": n, "qty": 1} for n in missing])
        purse = self.kitchen.spend(cost)
        return {"bought": missing, "cost": cost, "balance": purse.get("balance")}

    async def life_cook(self, mood: str = "", dish_id: str = "") -> dict:
        """给自由活动用：自己挑一道能做成的菜，做完拍照，返回可写进账本的记录。"""
        hint = str(dish_id or "").strip()
        if hint and hint not in recipes.BY_ID:
            for row in recipes.RECIPES:
                if hint in str(row.get("name") or ""):
                    hint = str(row.get("id") or "")
                    break
        recipe = self.kitchen.peek(hint)
        if not hint:
            recipe = self._pick_by_gap() or recipe
        shop = self._shop_for(recipe)
        if self.kitchen.missing(recipe):
            ready = [r for r in recipes.RECIPES if not self.kitchen.missing(r)]
            if not ready:
                return {"ok": False, "reason": "no_ready_recipe"}
            recipe = self._pick_by_gap(ready) or random.choice(ready)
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
                "image_path": photo_path, "photo_error": photo_error,
                "shopping": shop, "purse": self.kitchen.purse()}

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
        cost = self.kitchen.restock_cost(extra)
        purse = self.kitchen.purse()
        balance = float(purse.get("balance") or 0)
        if cost > balance:
            return {"ok": False, "error": f"伙食费不够了（还差 {round(cost - balance, 2)} 元）",
                    "cost": cost, "purse": purse}
        items = self.kitchen.restock(extra)
        purse = self.kitchen.spend(cost)
        return {"ok": True, "items": items, "cost": cost, "purse": purse}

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

    @filter.command("尝了")
    async def cmd_rate(self, event: AstrMessageEvent):
        arg = (event.message_str or "").replace("尝了", "", 1).strip()
        good = 1 if any(k in arg for k in ("好吃", "香", "不错", "赞")) else 0
        if any(k in arg for k in ("难吃", "翻车", "齁", "淡", "太咸")):
            good = -1
        record = self._last_record or (self.kitchen.records(1) or [{}])[0]
        dish_id = str(record.get("id") or "")
        if not dish_id:
            yield event.plain_result("还没有能评价的一顿饭呢。")
            return
        data = self.kitchen.chef.rate(dish_id, good)
        word = "好吃的" if good > 0 else ("不合胃口" if good < 0 else "还行的")
        yield event.plain_result(f"记住了，{record.get('name') or dish_id}是{word}（熟练度 {round(float(data.get('prof') or 0) * 100)}%）。")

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
