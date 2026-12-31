# -*- coding: utf-8 -*-
"""随手拍：用本地 ComfyUI + 真实系底模，给她做的菜拍一张手机照片。

设计原则：
- 只依赖 ComfyUI 的 /prompt /history /view 三个接口，不引入额外库；
- 提示词全部英文（SDXL 系的 CLIP 对中文基本无效）；
- 失败一律降级成"没有照片"，绝不影响做饭记录本身。
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import random
import time
import uuid
from pathlib import Path

import aiohttp

# 菜名 → 英文主体描述（底模只认英文；没收录的走通用兜底）
DISH_EN = {
    "tomato-egg": "stir-fried tomato and scrambled eggs",
    "cola-wings": "cola braised chicken wings",
    "mapo-tofu": "mapo tofu with chili oil",
    "garlic-broccoli": "garlic sauteed broccoli",
    "steam-fish": "steamed sea bass with scallion and soy sauce",
    "hotpot-veg": "tomato tofu claypot stew",
    "pepper-pork": "shredded pork with green peppers",
    "egg-fried-rice": "egg fried rice in a bowl",
    "pumpkin-soup": "creamy pumpkin soup in a bowl",
    "dumplings": "homemade pork cabbage dumplings on a plate",
    "braised-ribs": "braised pork ribs glazed in soy sauce",
    "curry-chicken": "japanese curry chicken with rice",
    "cold-noodle": "cold sesame noodles with cucumber",
    "sweet-soup": "snow pear and white fungus sweet soup",
    "toast-egg": "thick egg toast cut in half",
    "oat-bowl": "greek yogurt oat bowl with blueberries",
    "beef-noodle": "tomato beef noodle soup",
    "stir-fry-noodle": "soy sauce fried noodles",
    "exp-lotus-duck": "steamed duck wrapped in lotus leaf",
    "exp-eggplant-pot": "claypot eggplant with minced pork",
    "exp-sesame-noodle": "sesame paste cold noodles",
    "exp-wintermelon-soup": "winter melon meatball soup",
    "exp-miso-cod": "miso glazed cod fillet",
    "exp-beef-noodle": "taiwanese braised beef noodle soup",
    "exp-osmanthus-yam": "osmanthus honey yam slices",
    "exp-pumpkin-milk": "pumpkin milk pudding",
    "exp-garlic-shrimp": "steamed prawns with garlic and vermicelli",
    "exp-mala-pot": "spicy mala stir fry pot",
    "exp-coconut-chicken": "coconut curry chicken",
}

CUISINE_EN = {
    "家常": "home-style chinese",
    "川": "sichuan",
    "川式": "sichuan",
    "粤": "cantonese",
    "粤式": "cantonese",
    "西式": "western",
    "日式": "japanese",
    "台式": "taiwanese",
    "甜点": "dessert",
    "江南": "jiangnan",
    "东南亚": "southeast asian",
    "北方面食": "northern chinese noodle",
}

NEGATIVE = (
    "anime, cartoon, illustration, painting, drawing, cgi, 3d render, plastic, "
    "oversaturated, neon, studio light, perfect plating, text, watermark, logo, "
    "extra fingers, deformed, lowres"
)

NEGATIVE_CANDID = (
    NEGATIVE
    + ", professional food photography, props, styled table, garnish art, clean background, "
      "letters, label, brand name, packaged goods, induction cooktop, fork, knife, western cutlery, "
      "divided plate, fried egg on top, sunny side up egg, herbs garnish, parsley, cup, saucer"
)

CANDID_TEMPLATE = (
    "candid phone photo of {subject} tossed together in one chipped white plate, wok-tossed and "
    "mixed thoroughly, glistening oily sheen, chopsticks resting on the plate rim, faint steam rising, "
    "cluttered kitchen counter with a stained cloth and scattered bits, harsh overhead phone flash, "
    "uneven white balance, slightly tilted framing, realistic amateur photo, one plate only, "
    "no garnish, no props, no packaging, no text, no watermark"
)


class PhotoError(RuntimeError):
    pass


class PhotoStudio:
    """极简 ComfyUI 客户端：一次 /prompt、轮询 /history、/view 取图。"""

    def __init__(self, data_dir: Path | str, base_url: str = "", checkpoint: str = "",
                 steps: int = 26, cfg: float = 5.0, timeout: float = 240.0,
                 style: str = "", size: int = 1024, preset: str = "classic"):
        self.dir = Path(data_dir) / "photos"
        self.base_url = (base_url or "").rstrip("/")
        self.checkpoint = checkpoint or "RealVisXL_V5.0_fp16.safetensors"
        self.steps = int(steps)
        self.cfg = float(cfg)
        self.timeout = float(timeout)
        self.style = style or ""
        self.size = int(size)
        self.preset = (preset or "classic").strip().lower()
        self.negative = NEGATIVE_CANDID if self.preset == "candid" else NEGATIVE

    @property
    def enabled(self) -> bool:
        return bool(self.base_url)

    # ---------------- 提示词 ----------------
    def build_prompt(self, recipe: dict) -> str:
        rid = str(recipe.get("id") or "")
        name = str(recipe.get("name") or "")
        subject = DISH_EN.get(rid) or (f"a plate of {name}" if name.isascii() else "a plate of homemade chinese food")
        cuisine = CUISINE_EN.get(str(recipe.get("cuisine") or ""), "chinese")
        desc = str(recipe.get("desc") or "").strip()
        if self.preset == "candid":
            subject_short = DISH_EN.get(rid) or "stir-fried home-style chinese dish"
            return CANDID_TEMPLATE.format(subject=subject_short)
        parts = [
            f"amateur smartphone photo taken by hand of {subject},",
            f"{cuisine} home cooking, on a plain white ceramic plate,",
            "a few scattered ingredients and chopsticks on a wooden counter,",
            "faint steam, warm window light in the evening,",
            "shallow depth of field, slight motion blur, imperfect framing,",
            "realistic food photography, natural colors",
        ]
        if self.style and self.style.isascii():
            parts.append(self.style)
        if desc and len(desc) <= 40:
            parts.append(desc)
        parts.append("no text, no watermark")
        return " ".join(parts)

    # ---------------- HTTP ----------------
    async def _json(self, session: aiohttp.ClientSession, method: str, path: str, payload=None):
        url = f"{self.base_url}{path}"
        try:
            async with session.request(method, url, json=payload, timeout=self.timeout) as resp:
                body = await resp.text()
                if resp.status != 200:
                    raise PhotoError(f"ComfyUI {path} 返回 {resp.status}: {body[:160]}")
                return json.loads(body) if body.strip() else {}
        except aiohttp.ClientError as exc:
            raise PhotoError(f"连不上 ComfyUI（{self.base_url}）：{exc}") from exc
        except asyncio.TimeoutError as exc:
            raise PhotoError(f"ComfyUI 响应超时（{path}）") from exc

    async def checkpoints(self) -> list:
        async with aiohttp.ClientSession() as session:
            info = await self._json(session, "GET", "/object_info/CheckpointLoaderSimple")
        node = info.get("CheckpointLoaderSimple") or {}
        options = ((node.get("input") or {}).get("required") or {}).get("ckpt_name") or [[]]
        try:
            return list(options[0])
        except Exception:
            return []

    # ---------------- 渲染 ----------------
    def _workflow(self, prompt: str, seed: int) -> dict:
        w = self.size
        return {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": self.checkpoint}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": self.negative, "clip": ["1", 1]}},
            "4": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": w, "batch_size": 1}},
            "5": {"class_type": "KSampler", "inputs": {
                "seed": seed, "steps": self.steps, "cfg": self.cfg,
                "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 1.0,
                "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
            }},
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "xiaoyuan_snap"}},
        }

    async def render(self, recipe: dict, seed: int = -1) -> dict:
        """返回 {name, path, data_url, prompt}；调用方负责降级。"""
        if not self.enabled:
            raise PhotoError("没有配置 ComfyUI 地址")
        ckpts = await self.checkpoints()
        if self.checkpoint not in ckpts:
            raise PhotoError(f"ComfyUI 里没有底模「{self.checkpoint}」，现有：{', '.join(ckpts[:4]) or '空'}")

        prompt = self.build_prompt(recipe)
        seed = seed if seed >= 0 else random.randint(1, 2 ** 31 - 1)
        workflow = self._workflow(prompt, seed)
        client_id = uuid.uuid4().hex

        async with aiohttp.ClientSession() as session:
            out = await self._json(session, "POST", "/prompt", {"prompt": workflow, "client_id": client_id})
            prompt_id = str(out.get("prompt_id") or "")
            if not prompt_id:
                raise PhotoError("ComfyUI 没有返回 prompt_id")

            deadline = time.monotonic() + self.timeout
            entry = None
            while time.monotonic() < deadline:
                await asyncio.sleep(1.0)
                hist = await self._json(session, "GET", f"/history/{prompt_id}")
                entry = (hist or {}).get(prompt_id)
                if entry:
                    break
            if not entry:
                raise PhotoError("等图超时（ComfyUI 还在排队）")

            status = str((entry.get("status") or {}).get("status_str") or "")
            if status == "error":
                raise PhotoError("ComfyUI 采样失败（看图里可能有报错节点）")
            images = []
            for node_out in (entry.get("outputs") or {}).values():
                images.extend(node_out.get("images") or [])
            if not images:
                raise PhotoError("ComfyUI 没有输出图片")

            img = images[0]
            async with session.get(f"{self.base_url}/view", params={
                "filename": img.get("filename", ""),
                "subfolder": img.get("subfolder", ""),
                "type": img.get("type", "output"),
            }, timeout=self.timeout) as resp:
                if resp.status != 200:
                    raise PhotoError(f"取图失败：HTTP {resp.status}")
                png = await resp.read()

        self.dir.mkdir(parents=True, exist_ok=True)
        rid = str(recipe.get("id") or "dish")
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{rid}.png"
        path = self.dir / name
        path.write_bytes(png)
        return {"name": name, "path": str(path), "data_url": _data_url(png), "prompt": prompt, "seed": seed}


def _data_url(png: bytes, max_side: int = 900, quality: int = 82) -> str:
    """页面只需要看个大概，压成 JPEG 省带宽；没有 Pillow 就直接给原 PNG。"""
    try:
        from PIL import Image  # type: ignore

        img = Image.open(io.BytesIO(png)).convert("RGB")
        img.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return "data:image/png;base64," + base64.b64encode(png).decode("ascii")
