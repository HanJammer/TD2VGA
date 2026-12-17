# -----------------------------------------------------------------------
# Test Drive 2: The Duel Editor, Han Jammer, Rusty Bits 2026
# -----------------------------------------------------------------------
"""AI graphics generation with a swappable backend. AI provides a starting point - the result always
goes through `td2edit.gfx.convert` (scaling to the slot, quantization to the game palette, mask).

Backends:

* `OpenAIImagesBackend` - OpenAI-compatible API ``POST {base_url}/images/generations`` (model
  and address configurable - also fits local servers compatible with this API). The response may
  have ``b64_json`` or ``url`` (the image is fetched without the key header).
* `ComfyUIBackend` - local ComfyUI (default ``http://127.0.0.1:8188``): workflow in the
  API format (JSON) with substituted fields ``{{prompt}}``, ``{{negative}}``, ``{{width}}``,
  ``{{height}}``, ``{{seed}}``, ``{{batch}}``, ``{{checkpoint}}``, ``{{steps}}``, ``{{cfg}}``;
  a built-in simple txt2img (`DEFAULT_COMFY_WORKFLOW`) or a custom file.
* `NullBackend` - no network: simple shapes (car from the side/rear/front, cactus, tree, rock)
  on a solid magenta background. For tests and demos.

Configuration (`load_config`): file ``td2edit_config.json`` in the home directory (path overridden by
``TD2EDIT_CONFIG``), section ``"gfx"``, overridden by environment variables::

    {"gfx": {"backend": "openai" | "comfyui" | "null",
             "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-image-1",
                        "api_key_env": "OPENAI_API_KEY", "sizes": ["1024x1024", "1536x1024", "1024x1536"],
                        "extra": {}, "timeout": 180},
             "comfyui": {"url": "http://127.0.0.1:8188", "checkpoint": "sd_xl_base_1.0.safetensors",
                         "workflow": null, "steps": 25, "cfg": 7.0, "megapixels": 1.0, "timeout": 600}}}

Variables: ``TD2EDIT_GFX_BACKEND``, ``TD2EDIT_OPENAI_BASE_URL``, ``TD2EDIT_OPENAI_MODEL``,
``TD2EDIT_OPENAI_API_KEY`` (or the variable named by ``api_key_env``, default
``OPENAI_API_KEY``), ``TD2EDIT_COMFYUI_URL``, ``TD2EDIT_COMFYUI_CHECKPOINT``,
``TD2EDIT_COMFYUI_WORKFLOW``. The key may also be in the file as ``"api_key"`` - the file lives outside
the repository. Keys never end up in logs, `repr`, `info()` or API responses.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import logging
import math
import os
import random
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import httpx
from PIL import Image, ImageDraw

from td2edit.fmt.sprite import Sprite
from td2edit.i18n import tr

from . import convert as cv

__all__ = [
    "GenerateError", "Backend", "NullBackend", "OpenAIImagesBackend", "ComfyUIBackend",
    "PROMPTS", "STYLE", "NEGATIVE", "BG_KEY", "build_prompt", "config_path", "load_config",
    "make_backend", "pick_size", "Candidate", "generate_for_slot", "DEFAULT_COMFY_WORKFLOW",
]

log = logging.getLogger("td2edit.gfx")

CONFIG_NAME = "td2edit_config.json"
BG_KEY = (255, 0, 255)
"""Background we ask the model for (magenta) - later removed by keying from the image border."""

STYLE = ("late-1980s DOS PC game sprite, 16-color EGA pixel art style, flat colors, crisp hard "
         "edges, strong silhouette, no text, no ground shadow, centered, isolated on a plain "
         "solid flat magenta (#FF00FF) background")
NEGATIVE = ("photo, photorealistic, blur, gradient background, scenery background, text, "
            "watermark, frame, border, cropped, multiple objects")

PROMPTS: dict[str, str] = {
    "car_side": "side view of a {subject}, exact profile facing right, whole car visible",
    "car_rear": "rear view of a {subject}, seen straight from behind, slightly from above, "
                "whole car visible, tail lights",
    "car_rear_crash": "rear view of a crashed, dented, smoking {subject}, seen from behind",
    "car_front": "front view of a {subject}, seen head-on, slightly from above, headlights",
    "car_front_crash": "front view of a crashed, dented {subject} with a smashed hood, head-on",
    "traffic_front": "front view of an ordinary {subject}, seen head-on, headlights",
    "traffic_rear": "rear view of an ordinary {subject}, seen straight from behind",
    "police_front": "front view of a {subject} police car with a light bar, head-on",
    "police_rear": "rear view of a {subject} police car with a light bar, from behind",
    "scenery_object": "a single roadside object: {subject}, front view, standing upright",
    "horizon": "a wide distant {subject} silhouette panorama, flat bands of color",
    "clouds": "a few flat stylized {subject}",
    "wheel": "a car wheel with {subject} rim, exact side view, circular",
    "logo": "the word {subject} as a bold car brand logo, flat lettering",
    "cockpit": "a {subject} dashboard seen from the driver seat, gauges, steering wheel",
    "hood": "the hood of a {subject} seen from the driver seat, wide and flat",
    "scenery_icon": "a postcard illustration of {subject}",
}
"""Prompt templates per slot role (`slots.Slot.prompt_role`); `{subject}` - the user's description."""

DEFAULT_SUBJECT = {
    "car_side": "1989 red sports car", "car_rear": "1989 red sports car",
    "car_rear_crash": "1989 red sports car", "car_front": "1989 red sports car",
    "car_front_crash": "1989 red sports car", "traffic_front": "1980s family sedan",
    "traffic_rear": "1980s family sedan", "police_front": "1980s", "police_rear": "1980s",
    "scenery_object": "desert cactus", "horizon": "mountain range", "clouds": "white clouds",
    "wheel": "five-spoke alloy", "logo": "TURBO", "cockpit": "1989 sports car",
    "hood": "red 1989 sports car", "scenery_icon": "a desert highway",
}


def build_prompt(role: str | None, subject: str | None = None, extra: str | None = None) -> str:
    """Prompt for a slot role: template + description + style. Without a role - just description + style."""
    role = role if role in PROMPTS else None
    subj = (subject or "").strip() or DEFAULT_SUBJECT.get(role or "", "object")
    body = PROMPTS[role].format(subject=subj) if role else subj
    parts = [body, STYLE]
    if extra:
        parts.append(extra.strip())
    return ", ".join(parts)


class GenerateError(RuntimeError):
    """Generation backend error (message without keys)."""


# -- sizes ------------------------------------------------------------------------------------------

def pick_size(width: int, height: int, sizes: list[str] | None = None,
              megapixels: float = 1.0, multiple: int = 64) -> tuple[int, int]:
    """Request size for the model for a `width`x`height` slot (not the slot size!): the closest
    aspect ratio from the `sizes` list ("WxH"), and without a list - about `megapixels`, sides x `multiple`."""
    aspect = max(width, 1) / max(height, 1)
    if sizes:
        def parse(s):
            a, b = s.lower().split("x")
            return int(a), int(b)
        cands = [parse(s) for s in sizes if s.lower() != "auto"]
        if cands:
            return min(cands, key=lambda wh: abs(math.log((wh[0] / wh[1]) / aspect)))
    aspect = min(max(aspect, 1 / 3), 3.0)          # fit will crop extreme aspect ratios anyway
    area = megapixels * 1024 * 1024
    h = math.sqrt(area / aspect)
    w = h * aspect
    rnd = lambda v: max(multiple, int(round(v / multiple)) * multiple)  # noqa: E731
    return rnd(w), rnd(h)


# -- backends ---------------------------------------------------------------------------------------

class Backend:
    name = "base"

    def generate(self, prompt: str, width: int, height: int, n: int = 1,
                 negative: str | None = None, seed: int | None = None) -> list[Image.Image]:
        raise NotImplementedError

    def request_size(self, width: int, height: int) -> tuple[int, int]:
        """Image size the backend will request for a width x height slot."""
        return pick_size(width, height)

    def info(self) -> dict:
        """Description for the GUI - no secrets."""
        return {"backend": self.name}

    def __repr__(self) -> str:
        return "%s(%s)" % (type(self).__name__, ", ".join(
            "%s=%r" % kv for kv in self.info().items() if kv[0] != "backend"))


class NullBackend(Backend):
    """Simple shapes without network; solid magenta background (as we ask real models)."""
    name = "null"

    def __init__(self, size: tuple[int, int] | None = None):
        self.size = size

    def request_size(self, width, height):
        return self.size or pick_size(width, height, megapixels=0.25)

    def generate(self, prompt, width, height, n=1, negative=None, seed=None):
        out = []
        base = int(hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:8], 16)
        for i in range(max(1, n)):
            rnd = random.Random((seed if seed is not None else base) + i)
            out.append(_null_draw(prompt.lower(), width, height, rnd))
        return out


def _shade(c, f):
    return tuple(max(0, min(255, int(v * f))) for v in c)


def _null_draw(p: str, W: int, H: int, rnd: random.Random) -> Image.Image:
    S = 2                                           # draw at 2x and downscale = smooth edges
    w, h = W * S, H * S
    im = Image.new("RGB", (w, h), BG_KEY)
    d = ImageDraw.Draw(im)
    body = rnd.choice([(200, 24, 24), (220, 200, 30), (30, 60, 200), (240, 240, 240), (20, 140, 60)])

    def car_side():
        x0, x1 = 0.06 * w, 0.94 * w
        yb, yt = 0.78 * h, 0.52 * h
        L = x1 - x0
        d.polygon([(x0, yb), (x0, yt + 0.06 * h), (x0 + 0.25 * L, yt), (x0 + 0.38 * L, yt - 0.02 * h),
                   (x0 + 0.48 * L, 0.30 * h), (x0 + 0.72 * L, 0.30 * h), (x0 + 0.86 * L, yt - 0.03 * h),
                   (x1, yt), (x1, yb)], fill=body)
        # shadow band in the lower part of the body (gradient for dithering)
        for k in range(12):
            y = yt + (yb - yt) * (0.55 + 0.04 * k)
            d.rectangle([x0, y, x1, y + (yb - yt) * 0.04], fill=_shade(body, 0.95 - 0.04 * k))
        d.polygon([(x0 + 0.42 * L, yt - 0.01 * h), (x0 + 0.50 * L, 0.33 * h), (x0 + 0.70 * L, 0.33 * h),
                   (x0 + 0.82 * L, yt - 0.02 * h)], fill=(40, 60, 90))
        d.line([(x0 + 0.60 * L, 0.33 * h), (x0 + 0.60 * L, yt)], fill=_shade(body, 0.6), width=max(1, S))
        r = 0.17 * h
        for cx in (x0 + 0.2 * L, x0 + 0.8 * L):
            d.ellipse([cx - r, yb - r, cx + r, yb + r], fill=(16, 16, 16))
            d.ellipse([cx - r * 0.55, yb - r * 0.55, cx + r * 0.55, yb + r * 0.55], fill=(175, 175, 175))
            d.ellipse([cx - r * 0.15, yb - r * 0.15, cx + r * 0.15, yb + r * 0.15], fill=(90, 90, 90))
        d.rectangle([x1 - 0.03 * L, yt + 0.02 * h, x1, yt + 0.08 * h], fill=(255, 220, 120))
        d.rectangle([x0, yt + 0.06 * h, x0 + 0.02 * L, yt + 0.12 * h], fill=(255, 60, 60))

    def car_end(rear: bool):
        x0, x1, y0, y1 = 0.12 * w, 0.88 * w, 0.30 * h, 0.80 * h
        d.rounded_rectangle([x0, y0 + 0.15 * h, x1, y1], radius=int(0.05 * h), fill=body)
        d.polygon([(x0 + 0.1 * w, y0 + 0.16 * h), (x0 + 0.18 * w, y0), (x1 - 0.18 * w, y0),
                   (x1 - 0.1 * w, y0 + 0.16 * h)], fill=(40, 60, 90))
        lc = (230, 30, 30) if rear else (255, 250, 200)
        d.rectangle([x0 + 0.02 * w, y0 + 0.28 * h, x0 + 0.16 * w, y0 + 0.36 * h], fill=lc)
        d.rectangle([x1 - 0.16 * w, y0 + 0.28 * h, x1 - 0.02 * w, y0 + 0.36 * h], fill=lc)
        d.rectangle([0.4 * w, y0 + 0.40 * h, 0.6 * w, y0 + 0.44 * h], fill=(60, 60, 60))
        for xx in (x0 + 0.02 * w, x1 - 0.12 * w):
            d.rectangle([xx, y1, xx + 0.1 * w, y1 + 0.06 * h], fill=(16, 16, 16))

    def cactus():
        g = (40, 150, 50)
        cx = w / 2
        d.rounded_rectangle([cx - 0.07 * w, 0.12 * h, cx + 0.07 * w, 0.92 * h], radius=int(0.07 * w), fill=g)
        d.rounded_rectangle([cx - 0.30 * w, 0.40 * h, cx - 0.18 * w, 0.62 * h], radius=int(0.05 * w), fill=g)
        d.rectangle([cx - 0.30 * w, 0.56 * h, cx, 0.64 * h], fill=g)
        d.rounded_rectangle([cx + 0.18 * w, 0.30 * h, cx + 0.30 * w, 0.55 * h], radius=int(0.05 * w), fill=g)
        d.rectangle([cx, 0.48 * h, cx + 0.30 * w, 0.56 * h], fill=g)
        d.line([(cx, 0.14 * h), (cx, 0.9 * h)], fill=_shade(g, 0.7), width=max(1, S))

    def tree():
        d.rectangle([0.45 * w, 0.55 * h, 0.55 * w, 0.95 * h], fill=(110, 70, 30))
        d.ellipse([0.15 * w, 0.05 * h, 0.85 * w, 0.65 * h], fill=(30, 130, 40))
        d.ellipse([0.30 * w, 0.12 * h, 0.60 * w, 0.35 * h], fill=(70, 180, 70))

    def rock():
        d.polygon([(0.1 * w, 0.9 * h), (0.25 * w, 0.4 * h), (0.55 * w, 0.25 * h), (0.85 * w, 0.5 * h),
                   (0.92 * w, 0.9 * h)], fill=(150, 120, 90))
        d.polygon([(0.3 * w, 0.45 * h), (0.55 * w, 0.3 * h), (0.6 * w, 0.6 * h)], fill=(190, 160, 120))

    if "side view" in p or "profile" in p:
        car_side()
    elif "rear view" in p:
        car_end(True)
    elif "front view" in p and ("car" in p or "sedan" in p):
        car_end(False)
    elif "cactus" in p:
        cactus()
    elif "tree" in p or "pine" in p or "palm" in p:
        tree()
    elif "rock" in p or "stone" in p or "boulder" in p:
        rock()
    else:
        d.ellipse([0.2 * w, 0.2 * h, 0.8 * w, 0.8 * h], fill=body)
    return im.resize((W, H), Image.Resampling.LANCZOS)


class OpenAIImagesBackend(Backend):
    """OpenAI Images compatible API (`/images/generations`)."""
    name = "openai"

    def __init__(self, api_key: str | None = None, base_url: str = "https://api.openai.com/v1",
                 model: str = "gpt-image-1", sizes: list[str] | None = None,
                 extra: dict | None = None, timeout: float = 180.0,
                 client: httpx.Client | None = None):
        self._key = api_key or None
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.sizes = list(sizes) if sizes else ["1024x1024", "1536x1024", "1024x1536"]
        self.extra = dict(extra or {})
        self.timeout = timeout
        self._client = client

    def info(self):
        return {"backend": self.name, "base_url": self.base_url, "model": self.model,
                "sizes": self.sizes, "api_key": tr("ustawiony", "set") if self._key else tr("brak", "none")}

    def request_size(self, width, height):
        return pick_size(width, height, self.sizes)

    def _http(self) -> httpx.Client:
        return self._client or httpx.Client(timeout=self.timeout)

    def generate(self, prompt, width, height, n=1, negative=None, seed=None):
        body = {"model": self.model, "prompt": prompt, "n": int(n), "size": "%dx%d" % (width, height)}
        body.update(self.extra)
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = "Bearer " + self._key
        client = self._http()
        try:
            try:
                r = client.post(self.base_url + "/images/generations", json=body, headers=headers,
                                timeout=self.timeout)
            except httpx.HTTPError as e:
                raise GenerateError(tr("brak połączenia z %s: %s",
                                       "no connection to %s: %s") % (self.base_url, type(e).__name__))
            if r.status_code >= 400:
                msg = _err_text(r)
                if self._key:
                    msg = msg.replace(self._key, "***")
                raise GenerateError(tr("API obrazów: HTTP %d - %s", "image API: HTTP %d - %s") % (r.status_code, msg))
            try:
                data = r.json().get("data") or []
            except ValueError:
                raise GenerateError(tr("API obrazów: odpowiedź nie jest JSON-em",
                                       "image API: the response is not JSON"))
            out = []
            for item in data:
                if item.get("b64_json"):
                    raw = base64.b64decode(item["b64_json"])
                elif item.get("url"):
                    # the URL in the response is usually a signed link to another host - no key
                    rr = client.get(item["url"], timeout=self.timeout)
                    if rr.status_code >= 400:
                        raise GenerateError(tr("pobranie obrazu: HTTP %d", "image download: HTTP %d") % rr.status_code)
                    raw = rr.content
                else:
                    continue
                out.append(Image.open(io.BytesIO(raw)).convert("RGBA"))
            if not out:
                raise GenerateError(tr("API obrazów nie zwróciło obrazów", "the image API returned no images"))
            return out
        finally:
            if self._client is None:
                client.close()


def _err_text(r: httpx.Response) -> str:
    try:
        j = r.json()
        msg = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("error")
        return str(msg or j)[:300]
    except ValueError:
        return r.text[:300]


DEFAULT_COMFY_WORKFLOW: dict = {
    "3": {"class_type": "KSampler", "inputs": {
        "seed": "{{seed}}", "steps": "{{steps}}", "cfg": "{{cfg}}", "sampler_name": "euler",
        "scheduler": "normal", "denoise": 1.0, "model": ["4", 0], "positive": ["6", 0],
        "negative": ["7", 0], "latent_image": ["5", 0]}},
    "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "{{checkpoint}}"}},
    "5": {"class_type": "EmptyLatentImage", "inputs": {
        "width": "{{width}}", "height": "{{height}}", "batch_size": "{{batch}}"}},
    "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{prompt}}", "clip": ["4", 1]}},
    "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{negative}}", "clip": ["4", 1]}},
    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
    "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "td2edit", "images": ["8", 0]}},
}
"""Simple txt2img in the ComfyUI API format with fields to substitute."""


def fill_workflow(wf, values: dict):
    """Copy of the workflow with ``{{pole}}`` substituted: whole string -> value (typed), fragment -> text."""
    def walk(v):
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str) and "{{" in v:
            for k, val in values.items():
                tok = "{{%s}}" % k
                if v == tok:
                    return val
                v = v.replace(tok, str(val))
        return v
    return walk(copy.deepcopy(wf))


class ComfyUIBackend(Backend):
    """Local ComfyUI: queue `/prompt`, result from `/history/<id>` and `/view`."""
    name = "comfyui"

    def __init__(self, url: str = "http://127.0.0.1:8188", checkpoint: str = "sd_xl_base_1.0.safetensors",
                 workflow: dict | str | None = None, steps: int = 25, cfg: float = 7.0,
                 megapixels: float = 1.0, timeout: float = 600.0, poll: float = 1.0,
                 client: httpx.Client | None = None):
        self.url = url.rstrip("/")
        self.checkpoint = checkpoint
        if isinstance(workflow, (str, Path)) and workflow:
            workflow = json.loads(Path(workflow).read_text(encoding="utf-8"))
        self.workflow = workflow or DEFAULT_COMFY_WORKFLOW
        self.custom_workflow = workflow is not None and workflow is not DEFAULT_COMFY_WORKFLOW
        self.steps, self.cfg, self.megapixels = steps, cfg, megapixels
        self.timeout, self.poll = timeout, poll
        self._client = client

    def info(self):
        return {"backend": self.name, "url": self.url, "checkpoint": self.checkpoint,
                "workflow": tr("własny",
                               "custom") if self.custom_workflow else tr("wbudowany txt2img", "built-in txt2img")}

    def request_size(self, width, height):
        return pick_size(width, height, None, self.megapixels)

    def generate(self, prompt, width, height, n=1, negative=None, seed=None):
        seed = seed if seed is not None else random.randrange(2 ** 31)
        wf = fill_workflow(self.workflow, {
            "prompt": prompt, "negative": negative if negative is not None else NEGATIVE,
            "width": int(width), "height": int(height), "batch": int(max(1, n)), "seed": int(seed),
            "checkpoint": self.checkpoint, "steps": int(self.steps), "cfg": float(self.cfg)})
        client = self._client or httpx.Client(timeout=60)
        try:
            try:
                r = client.post(self.url + "/prompt", json={"prompt": wf, "client_id": uuid.uuid4().hex})
            except httpx.HTTPError as e:
                raise GenerateError(tr("ComfyUI pod %s nie odpowiada (%s)",
                                       "ComfyUI at %s is not responding (%s)") % (self.url, type(e).__name__))
            if r.status_code >= 400:
                raise GenerateError(tr("ComfyUI odrzucił workflow: HTTP %d - %s",
                                       "ComfyUI rejected the workflow: HTTP %d - %s") % (r.status_code, _err_text(r)))
            pid = r.json().get("prompt_id")
            if not pid:
                raise GenerateError(tr("ComfyUI nie zwrócił prompt_id", "ComfyUI returned no prompt_id"))
            deadline = time.monotonic() + self.timeout
            outputs = None
            while time.monotonic() < deadline:
                h = client.get("%s/history/%s" % (self.url, pid))
                if h.status_code == 200:
                    entry = (h.json() or {}).get(pid)
                    if entry:
                        st = entry.get("status") or {}
                        if st.get("status_str") == "error":
                            raise GenerateError(tr("ComfyUI: błąd wykonania workflow",
                                                   "ComfyUI: workflow execution error"))
                        if entry.get("outputs"):
                            outputs = entry["outputs"]
                            break
                time.sleep(self.poll)
            if outputs is None:
                raise GenerateError(tr("ComfyUI: przekroczony czas oczekiwania (%d s)",
                                       "ComfyUI: timed out (%d s)") % self.timeout)
            out = []
            for node in outputs.values():
                for img in node.get("images", []):
                    v = client.get(self.url + "/view", params={
                        "filename": img["filename"], "subfolder": img.get("subfolder", ""),
                        "type": img.get("type", "output")})
                    if v.status_code == 200:
                        out.append(Image.open(io.BytesIO(v.content)).convert("RGBA"))
            if not out:
                raise GenerateError(tr("ComfyUI nie zwrócił obrazów", "ComfyUI returned no images"))
            return out
        finally:
            if self._client is None:
                client.close()


# -- configuration ----------------------------------------------------------------------------------

def config_path(env: dict | None = None) -> Path:
    env = os.environ if env is None else env
    p = env.get("TD2EDIT_CONFIG")
    return Path(p) if p else Path.home() / CONFIG_NAME


def load_config(path: str | Path | None = None, env: dict | None = None) -> dict:
    """``gfx`` section from the config file (no file = defaults) + environment variables."""
    env = os.environ if env is None else env
    p = Path(path) if path is not None else config_path(env)
    cfg: dict = {}
    if p.is_file():
        try:
            cfg = (json.loads(p.read_text(encoding="utf-8")) or {}).get("gfx") or {}
        except (OSError, ValueError) as e:
            log.warning("nie wczytano konfiguracji %s: %s", p, type(e).__name__)
            cfg = {}
    cfg = copy.deepcopy(cfg)
    oa = cfg.setdefault("openai", {})
    cu = cfg.setdefault("comfyui", {})
    if env.get("TD2EDIT_GFX_BACKEND"):
        cfg["backend"] = env["TD2EDIT_GFX_BACKEND"]
    for var, sec, key in (("TD2EDIT_OPENAI_BASE_URL", oa, "base_url"),
                          ("TD2EDIT_OPENAI_MODEL", oa, "model"),
                          ("TD2EDIT_OPENAI_API_KEY", oa, "api_key"),
                          ("TD2EDIT_COMFYUI_URL", cu, "url"),
                          ("TD2EDIT_COMFYUI_CHECKPOINT", cu, "checkpoint"),
                          ("TD2EDIT_COMFYUI_WORKFLOW", cu, "workflow")):
        if env.get(var):
            sec[key] = env[var]
    if not oa.get("api_key"):
        key_env = oa.get("api_key_env", "OPENAI_API_KEY")
        if env.get(key_env):
            oa["api_key"] = env[key_env]
    cfg.setdefault("backend", "null")
    return cfg


def make_backend(cfg: dict | None = None, name: str | None = None,
                 client: httpx.Client | None = None) -> Backend:
    """Backend from the config (`load_config`); `name` overrides the choice."""
    cfg = load_config() if cfg is None else cfg
    name = (name or cfg.get("backend") or "null").lower()
    if name == "null":
        return NullBackend()
    if name == "openai":
        o = cfg.get("openai") or {}
        return OpenAIImagesBackend(api_key=o.get("api_key"),
                                   base_url=o.get("base_url", "https://api.openai.com/v1"),
                                   model=o.get("model", "gpt-image-1"), sizes=o.get("sizes"),
                                   extra=o.get("extra"), timeout=float(o.get("timeout", 180)),
                                   client=client)
    if name == "comfyui":
        c = cfg.get("comfyui") or {}
        return ComfyUIBackend(url=c.get("url", "http://127.0.0.1:8188"),
                              checkpoint=c.get("checkpoint", "sd_xl_base_1.0.safetensors"),
                              workflow=c.get("workflow"), steps=int(c.get("steps", 25)),
                              cfg=float(c.get("cfg", 7.0)), megapixels=float(c.get("megapixels", 1.0)),
                              timeout=float(c.get("timeout", 600)), client=client)
    raise ValueError(tr("nieznany backend %r (openai|comfyui|null)", "unknown backend %r (openai|comfyui|null)") % name)


# -- generation for a slot --------------------------------------------------------------------------

@dataclass
class Candidate:
    image: Image.Image              # raw image from the model
    sprite: Sprite                  # after conversion to the slot
    mask: Sprite | None = None
    prompt: str = ""


def generate_for_slot(backend: Backend, template: Sprite, *, role: str | None = None,
                      subject: str | None = None, prompt: str | None = None, n: int = 1,
                      mask_template: Sprite | None = None, seed: int | None = None,
                      negative: str | None = None, **convert_kw) -> list[Candidate]:
    """Candidates for a slot: prompt (given, or from the role template + `subject`) -> backend ->
    `convert_pair` (magenta background removed by keying from the border unless `bg_key` is given)."""
    text = prompt if prompt else build_prompt(role, subject)
    w, h = backend.request_size(template.width, template.height)
    images = backend.generate(text, w, h, n=n, negative=negative, seed=seed)
    convert_kw.setdefault("bg_key", "auto")
    convert_kw.setdefault("dither", "bayer")
    out = []
    for im in images[:max(1, n)]:
        s, m = cv.convert_pair(im, template, mask_template, **convert_kw)
        out.append(Candidate(im, s, m, text))
    return out
