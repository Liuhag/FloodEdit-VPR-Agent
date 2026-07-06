# V30_GITHUB_READY_STRICT_WATER_WEATHER_GATE_20260521
import os
import re
import json
import time
import uuid
import shutil
import base64
import mimetypes
import socket
import math
import html as html_lib
from datetime import datetime

import requests
import gradio as gr
from PIL import Image, ImageOps

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

os.environ.setdefault("NO_PROXY", "*")
os.environ.setdefault("no_proxy", "*")


# =========================================================
# 1. 基础配置
# =========================================================
APP_VERSION = "V30_GITHUB_READY_STRICT_WATER_WEATHER_GATE_20260521"
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.join(PROJECT_ROOT, "FloodEdit-VPR-AgentV30-GitHubReady")

DATASET_ORIGINAL_DIR = os.path.join(BASE_DIR, "dataset", "original")
DATASET_ORIGINAL_RAW_DIR = os.path.join(BASE_DIR, "dataset", "original_raw")
DATASET_METADATA_DIR = os.path.join(BASE_DIR, "dataset", "metadata")
TEMP_DIR = os.path.join(BASE_DIR, "outputs", "temp")
LOG_DIR = os.path.join(BASE_DIR, "outputs", "logs")
CANDIDATE_DIR = os.path.join(BASE_DIR, "outputs", "candidates")

FLOOD_DATASET_DIR = os.path.join(BASE_DIR, "dataset", "flood")
LEVELS = ["light", "moderate", "severe"]
WEATHER_MODES = ["overcast", "non_overcast"]

for level in LEVELS:
    for weather_mode in WEATHER_MODES:
        os.makedirs(os.path.join(FLOOD_DATASET_DIR, level, weather_mode), exist_ok=True)

for d in [
    DATASET_ORIGINAL_DIR,
    DATASET_ORIGINAL_RAW_DIR,
    DATASET_METADATA_DIR,
    TEMP_DIR,
    LOG_DIR,
    CANDIDATE_DIR,
]:
    os.makedirs(d, exist_ok=True)

# Windows PowerShell:
# $env:DASHSCOPE_API_KEY="你的key"
# Linux / macOS:
# export DASHSCOPE_API_KEY="你的key"
DASHSCOPE_API_KEY = os.getenv("DASHSCOPE_API_KEY", "")

PLANNER_MODEL = os.getenv("PLANNER_MODEL", "qwen3-max")
VLM_MODEL = os.getenv("VLM_MODEL", "qwen3-vl-235b-a22b-instruct")
IMAGE_EDIT_MODEL = os.getenv("IMAGE_EDIT_MODEL", "qwen-image-2.0")

OPENAI_COMPATIBLE_CHAT_URL = os.getenv(
    "OPENAI_COMPATIBLE_CHAT_URL",
    "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
)
IMAGE_EDIT_URL = os.getenv(
    "IMAGE_EDIT_URL",
    "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
)

MAX_RETRIES = 3
REQUEST_TIMEOUT = 300
IMAGE_OUTPUT_SIZE = os.getenv("IMAGE_OUTPUT_SIZE", "match_working")

# V28：自适应输入预处理。
# 原图仍保存到 dataset/original_raw；真正送给图像编辑模型的是 dataset/original 中的工作图。
# 这样可以兼容不同尺寸/横竖图/超大图，避免 5712*4284 这类大图导致 DashScope 连接被重置。
EDITOR_WORKING_MAX_LONG_EDGE = int(os.getenv("EDITOR_WORKING_MAX_LONG_EDGE", "1536"))
EDITOR_WORKING_MIN_LONG_EDGE = int(os.getenv("EDITOR_WORKING_MIN_LONG_EDGE", "768"))
EDITOR_WORKING_MAX_PIXELS = int(os.getenv("EDITOR_WORKING_MAX_PIXELS", "1800000"))
EDITOR_WORKING_SIZE_MULTIPLE = int(os.getenv("EDITOR_WORKING_SIZE_MULTIPLE", "8"))
EDITOR_JPEG_QUALITY = int(os.getenv("EDITOR_JPEG_QUALITY", "95"))
EDITOR_ALLOW_UPSCALE_SMALL_IMAGES = os.getenv("EDITOR_ALLOW_UPSCALE_SMALL_IMAGES", "1") != "0"

IMAGE_EDIT_HTTP_RETRIES = 2
IMAGE_EDIT_RETRY_SLEEP = 3

# Kept only for backward-compatible metadata. Final saving is controlled by
# candidate_eligible + water_gate_pass + weather_gate_pass.
PASS_SCORE_THRESHOLD = None
EDITOR_PROMPT_MAX_CHARS = 3600

USE_PLANNER_MODEL = False  # V27：第一轮不调用 Planner；合格即停；VPR/几何失败后使用保守重试 Prompt。
USE_VLM_REGION_SELECTOR = True
USE_REFERENCE_IMAGE_IN_RETRY = True

REVIEW_MAX_TOKENS = 3600
PLANNER_MAX_TOKENS = 1800
REGION_SELECTOR_MAX_TOKENS = 1400

# V27：最终保存时增加水深门槛，避免“固定物满分但水太浅”的结果被选中
WATER_MIN_FOR_DATASET = {
    "light": 11,
    "moderate": 13,
    "severe": 13,
}

# V30：正式保存同时需要天气门槛，避免“非阴天像阴天/乌云天”仍被保存。
WEATHER_MIN_FOR_DATASET = {
    "overcast": 8,
    "non_overcast": 8,
}

# V27：固定物/几何仍然是硬门槛
FIXED_MIN_FOR_CANDIDATE = 24
GEOMETRY_MIN_FOR_CANDIDATE = 22

# V27：合格即停。无一票否决且达到水深门槛后立即保存，不再继续抽第二/三轮。
EARLY_STOP_ON_WATER_GATE_PASS = True

# V27：正常最多三轮；若三轮后存在“无一票否决但水深不足”的候选，额外执行一次只加强水面的原子修正。
EXTRA_WATER_FIX_AFTER_MAX_RETRIES = os.getenv("EXTRA_WATER_FIX_AFTER_MAX_RETRIES", "0") != "0"

# V27：DashScope 图像编辑像素范围，保持原比例自动放大/缩小，避免 1024*512 这类图低于最低像素。
DASHSCOPE_MIN_PIXELS = int(os.getenv("DASHSCOPE_MIN_PIXELS", "589824"))
DASHSCOPE_MAX_PIXELS = int(os.getenv("DASHSCOPE_MAX_PIXELS", "16777216"))
FORCE_OUTPUT_ASPECT_TO_INPUT = os.getenv("FORCE_OUTPUT_ASPECT_TO_INPUT", "1") != "0"


# =========================================================
# 2. 通用函数
# =========================================================
class NonRetryableAPIError(RuntimeError):
    pass


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


MAX_STATUS_LINES = 160
RUN_STATUS_LINES = []


def reset_run_status():
    RUN_STATUS_LINES.clear()


def print_step(msg):
    line = f"[{now_str()}] {msg}"
    print(line, flush=True)
    RUN_STATUS_LINES.append(line)
    if len(RUN_STATUS_LINES) > MAX_STATUS_LINES:
        del RUN_STATUS_LINES[:-MAX_STATUS_LINES]


def get_run_status(prefix=""):
    parts = []
    if prefix:
        parts.append(str(prefix).strip())
    parts.extend(RUN_STATUS_LINES[-80:])
    return "\n".join([p for p in parts if p])


def is_port_available(port, host="127.0.0.1"):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, int(port)))
            return True
        except OSError:
            return False


def resolve_gradio_port(default_port=6007, max_port=6020):
    env_port = os.getenv("GRADIO_SERVER_PORT")
    if env_port:
        try:
            env_port = int(env_port)
            if is_port_available(env_port):
                return env_port
            print_step(f"端口 {env_port} 已被占用，自动选择可用端口。")
        except Exception:
            print_step(f"GRADIO_SERVER_PORT={env_port!r} 不是有效端口，自动选择可用端口。")

    for port in range(default_port, max_port + 1):
        if is_port_available(port):
            return port

    raise OSError(f"Cannot find empty port in range: {default_port}-{max_port}.")


def save_text_log(log_text, prefix="run"):
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(LOG_DIR, f"{prefix}_{ts}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(log_text)
    return path


def robust_json_load(text):
    if not text:
        return None

    text = str(text).strip()

    try:
        return json.loads(text)
    except Exception:
        pass

    patterns = [
        r"```json\s*(\{.*?\})\s*```",
        r"```\s*(\{.*?\})\s*```",
        r"(\{.*\})",
    ]

    for pattern in patterns:
        m = re.search(pattern, text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                pass

    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:
            pass

    return None


def normalize_text_response(content):
    if isinstance(content, str):
        return content

    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if "text" in item:
                    parts.append(str(item["text"]))
                elif item.get("type") == "text" and "text" in item:
                    parts.append(str(item["text"]))
        return "\n".join(parts).strip()

    if isinstance(content, dict) and "text" in content:
        return str(content["text"])

    return str(content)


def image_to_data_url(image_path):
    mime_type, _ = mimetypes.guess_type(image_path)
    mime_type = mime_type or "image/png"
    with open(image_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    return f"data:{mime_type};base64,{b64}"


def download_image(url, save_path):
    resp = requests.get(url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    with open(save_path, "wb") as f:
        f.write(resp.content)
    return save_path


def get_image_size(image_path):
    with Image.open(image_path) as img:
        return img.size


def _ceil_to_multiple(value, multiple):
    try:
        multiple = max(1, int(multiple))
    except Exception:
        multiple = 8
    return max(multiple, int(math.ceil(float(value) / multiple) * multiple))


def _floor_to_multiple(value, multiple):
    try:
        multiple = max(1, int(multiple))
    except Exception:
        multiple = 8
    return max(multiple, int(math.floor(float(value) / multiple) * multiple))


def _ensure_dashscope_pixel_range(width, height):
    """
    V27：保持宽高比，把输入/输出尺寸自动限制在 DashScope 图像编辑要求的像素范围内。
    例如 1024x512=524288 低于 589824，会自动放大为约 1088x544，而不是改成 1024x768。
    """
    width = int(width)
    height = int(height)
    if width <= 0 or height <= 0:
        raise ValueError(f"非法图像尺寸：{width}x{height}")

    multiple = max(1, int(EDITOR_WORKING_SIZE_MULTIPLE))
    width = _round_to_multiple(width, multiple)
    height = _round_to_multiple(height, multiple)
    area = width * height

    if area < DASHSCOPE_MIN_PIXELS:
        scale = math.sqrt(DASHSCOPE_MIN_PIXELS / max(1, area))
        width = _ceil_to_multiple(width * scale, multiple)
        height = _ceil_to_multiple(height * scale, multiple)

    area = width * height
    if area > DASHSCOPE_MAX_PIXELS:
        scale = math.sqrt(DASHSCOPE_MAX_PIXELS / max(1, area))
        width = _floor_to_multiple(width * scale, multiple)
        height = _floor_to_multiple(height * scale, multiple)

    return int(width), int(height)


def get_editor_output_size(image_path):
    # V27：输出尺寸必须保持输入图宽高比，并满足 DashScope 像素范围。
    # 即使用户误设 IMAGE_OUTPUT_SIZE=1024*768，默认也会按输入图比例重算，避免 2:1 图先生成 4:3 再裁回。
    src_w, src_h = get_image_size(image_path)
    src_ratio = src_w / max(1, src_h)

    if IMAGE_OUTPUT_SIZE not in ("match_original", "match_working"):
        m = re.match(r"^\s*(\d+)\s*\*\s*(\d+)\s*$", str(IMAGE_OUTPUT_SIZE))
        if m:
            req_w, req_h = int(m.group(1)), int(m.group(2))
            if FORCE_OUTPUT_ASPECT_TO_INPUT:
                target_area = max(DASHSCOPE_MIN_PIXELS, min(DASHSCOPE_MAX_PIXELS, req_w * req_h))
                w = math.sqrt(target_area * src_ratio)
                h = w / src_ratio
                w, h = _ensure_dashscope_pixel_range(w, h)
                return f"{w}*{h}"
            w, h = _ensure_dashscope_pixel_range(req_w, req_h)
            return f"{w}*{h}"
        return IMAGE_OUTPUT_SIZE

    w, h = _ensure_dashscope_pixel_range(src_w, src_h)
    return f"{w}*{h}"


def _round_to_multiple(value, multiple):
    try:
        multiple = max(1, int(multiple))
    except Exception:
        multiple = 8
    return max(multiple, int(round(float(value) / multiple) * multiple))


def _compute_working_size(width, height):
    """
    根据任意输入图像尺寸计算稳定的编辑工作尺寸。
    目标：
    1. 大图自动降到安全尺寸，避免图像编辑接口 10054 断连；
    2. 横图、竖图、接近方图都保持原始宽高比；
    3. 输出边长为 8 的倍数，减少模型接口尺寸兼容问题；
    4. 小图可适度放大到最低长边，避免过小导致编辑质量差。
    """
    width = int(width)
    height = int(height)
    if width <= 0 or height <= 0:
        raise ValueError(f"非法图像尺寸：{width}x{height}")

    long_edge = max(width, height)
    area = width * height

    scale = 1.0

    if EDITOR_ALLOW_UPSCALE_SMALL_IMAGES and long_edge < EDITOR_WORKING_MIN_LONG_EDGE:
        scale = max(scale, EDITOR_WORKING_MIN_LONG_EDGE / max(1, long_edge))

    # 限制最长边。
    projected_long = long_edge * scale
    if projected_long > EDITOR_WORKING_MAX_LONG_EDGE:
        scale *= EDITOR_WORKING_MAX_LONG_EDGE / projected_long

    # 限制总像素。
    projected_area = area * scale * scale
    if projected_area > EDITOR_WORKING_MAX_PIXELS:
        scale *= math.sqrt(EDITOR_WORKING_MAX_PIXELS / max(1, projected_area))

    new_w = max(64, _round_to_multiple(width * scale, EDITOR_WORKING_SIZE_MULTIPLE))
    new_h = max(64, _round_to_multiple(height * scale, EDITOR_WORKING_SIZE_MULTIPLE))

    # 由于四舍五入可能略超像素上限，必要时再缩一次。
    if new_w * new_h > EDITOR_WORKING_MAX_PIXELS:
        shrink = math.sqrt(EDITOR_WORKING_MAX_PIXELS / max(1, new_w * new_h))
        new_w = max(64, int(math.floor(new_w * shrink / EDITOR_WORKING_SIZE_MULTIPLE) * EDITOR_WORKING_SIZE_MULTIPLE))
        new_h = max(64, int(math.floor(new_h * shrink / EDITOR_WORKING_SIZE_MULTIPLE) * EDITOR_WORKING_SIZE_MULTIPLE))

    # V27：小横图也要满足 DashScope 最小像素，同时保持原始宽高比。
    before_pixel_fix_w, before_pixel_fix_h = int(new_w), int(new_h)
    new_w, new_h = _ensure_dashscope_pixel_range(new_w, new_h)

    if (new_w, new_h) != (before_pixel_fix_w, before_pixel_fix_h):
        scale = scale * (new_w / max(1, before_pixel_fix_w))

    return int(new_w), int(new_h), float(scale)


def _open_image_for_editor(src_path):
    """打开任意常见图像，自动应用 EXIF 方向，并转为 RGB。"""
    img = Image.open(src_path)
    img = ImageOps.exif_transpose(img)

    # 透明图转白底 RGB，避免 PNG/WebP 透明通道进入图像编辑模型产生黑底或异常边缘。
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        bg.alpha_composite(rgba)
        return bg.convert("RGB")

    return img.convert("RGB")


def normalize_image_for_editor(src_path, image_id):
    """
    保存原始文件，同时生成模型编辑用工作图。
    返回：working_path, raw_path, preprocess_info
    """
    raw_ext = os.path.splitext(src_path)[1].lower() or ".png"
    raw_path = os.path.join(DATASET_ORIGINAL_RAW_DIR, f"{image_id}{raw_ext}")
    shutil.copy(src_path, raw_path)

    img = _open_image_for_editor(src_path)
    orig_w, orig_h = img.size
    work_w, work_h, scale = _compute_working_size(orig_w, orig_h)

    if (work_w, work_h) != (orig_w, orig_h):
        img = img.resize((work_w, work_h), Image.LANCZOS)

    # 统一存为高质量 JPEG，减少 base64 请求体体积，提升 DashScope 稳定性。
    working_path = os.path.join(DATASET_ORIGINAL_DIR, f"{image_id}.jpg")
    img.save(working_path, format="JPEG", quality=EDITOR_JPEG_QUALITY, subsampling=0, optimize=True)

    info = {
        "raw_path": raw_path,
        "working_path": working_path,
        "raw_size": [orig_w, orig_h],
        "working_size": [work_w, work_h],
        "scale": round(scale, 6),
        "max_long_edge": EDITOR_WORKING_MAX_LONG_EDGE,
        "min_long_edge": EDITOR_WORKING_MIN_LONG_EDGE,
        "max_pixels": EDITOR_WORKING_MAX_PIXELS,
        "size_multiple": EDITOR_WORKING_SIZE_MULTIPLE,
        "jpeg_quality": EDITOR_JPEG_QUALITY,
    }

    print_step(
        "V27图像预处理完成："
        f"原始 {orig_w}x{orig_h} → 工作图 {work_w}x{work_h}，"
        f"输出尺寸将匹配工作图，raw={raw_path}"
    )

    return working_path, raw_path, info


def recursively_find_image_urls(obj):
    urls = []

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for item in x:
                walk(item)
        elif isinstance(x, str):
            if x.startswith("http://") or x.startswith("https://"):
                lower = x.lower()
                if any(s in lower for s in [".png", ".jpg", ".jpeg", ".webp", "aliyuncs.com", "oss-"]):
                    urls.append(x)

    walk(obj)
    return urls


def copy_original_to_dataset(src_path, image_id):
    # V27：这里返回的是“工作图路径”，不是原始超大图路径。
    # 原始文件会另存到 DATASET_ORIGINAL_RAW_DIR，便于追溯。
    working_path, raw_path, preprocess_info = normalize_image_for_editor(src_path, image_id)
    copy_original_to_dataset.last_raw_path = raw_path
    copy_original_to_dataset.last_preprocess_info = preprocess_info
    return working_path


copy_original_to_dataset.last_raw_path = None
copy_original_to_dataset.last_preprocess_info = None


def force_match_original_size(generated_path, original_path):
    try:
        target_w, target_h = get_image_size(original_path)
        gen = Image.open(generated_path).convert("RGB")
        gen_w, gen_h = gen.size

        if (gen_w, gen_h) != (target_w, target_h):
            scale = max(target_w / gen_w, target_h / gen_h)
            resized_w = max(target_w, int(round(gen_w * scale)))
            resized_h = max(target_h, int(round(gen_h * scale)))

            gen = gen.resize((resized_w, resized_h), Image.LANCZOS)

            left = max(0, (resized_w - target_w) // 2)
            top = max(0, (resized_h - target_h) // 2)
            gen = gen.crop((left, top, left + target_w, top + target_h))
            gen.save(generated_path)

            print_step(f"输出图像已校正为原图尺寸：{target_w}x{target_h}（模型返回：{gen_w}x{gen_h}）")

    except Exception as e:
        print_step(f"尺寸对齐失败：{e}")


def clamp_score(v, lo=0, hi=100):
    try:
        x = int(round(float(v)))
    except Exception:
        x = lo
    return max(lo, min(hi, x))


def ensure_list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, str):
        return [v]
    return [str(v)]


def ensure_api_key():
    if not DASHSCOPE_API_KEY:
        raise NonRetryableAPIError(
            "未检测到 DASHSCOPE_API_KEY。请先设置环境变量或在本地 .env 中配置 "
            "DASHSCOPE_API_KEY。不要把真实 API Key 提交到 GitHub。"
        )


def mask_secret(value):
    if not value:
        return "未配置"
    value = str(value)
    if len(value) <= 10:
        return "***"
    return f"{value[:4]}***{value[-4:]}"


def call_qwen_chat(model, messages, temperature=0.2, max_tokens=1500):
    ensure_api_key()

    headers = {
        "Authorization": f"Bearer {DASHSCOPE_API_KEY}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    t0 = time.time()
    print_step(f"调用 Qwen 模型：{model}")

    resp = requests.post(
        OPENAI_COMPATIBLE_CHAT_URL,
        headers=headers,
        json=payload,
        timeout=REQUEST_TIMEOUT,
    )

    print_step(f"Qwen 模型返回：{model}，耗时 {time.time() - t0:.1f}s")

    if resp.status_code >= 400:
        raise RuntimeError(f"DashScope chat 请求失败: {resp.status_code}, {resp.text[:1500]}")

    data = resp.json()

    if "choices" not in data or not data["choices"]:
        raise RuntimeError(f"Qwen 接口返回异常：{json.dumps(data, ensure_ascii=False)}")

    return normalize_text_response(data["choices"][0]["message"]["content"]), data


def build_image_message(image_path, prompt_text):
    return [{
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": image_to_data_url(image_path)}},
            {"type": "text", "text": prompt_text},
        ],
    }]


def level_to_chinese(level_name):
    return {
        "light": "轻度积水",
        "moderate": "中度洪涝",
        "severe": "重度洪涝/特大暴雨",
    }.get(level_name, level_name)


def weather_mode_to_chinese(weather_mode):
    return {
        "overcast": "阴天版",
        "non_overcast": "非阴天版",
    }.get(weather_mode, weather_mode)


def variant_key(level_name, weather_mode):
    return f"{level_name}_{weather_mode}"


def variant_to_dir(level_name, weather_mode):
    return os.path.join(FLOOD_DATASET_DIR, level_name, weather_mode)


def format_json(obj):
    try:
        return json.dumps(obj, ensure_ascii=False, indent=2)
    except Exception:
        return str(obj)


def log_html(text):
    escaped = html_lib.escape(text or "暂无日志")
    return f"""
<div style="height: 560px; overflow-y: auto; border: 1px solid #ddd; padding: 12px; background: #fafafa; white-space: pre-wrap; font-family: Consolas, monospace; font-size: 13px; line-height: 1.45;">
{escaped}
</div>
"""


def make_initial_run_log(image_id):
    return (
        f"FloodEdit-VPR Agent {APP_VERSION} 运行日志\n"
        f"Image ID: {image_id}\n"
        f"开始时间: {now_str()}\n"
        f"Planner 模型: {PLANNER_MODEL}\n"
        f"VLM 模型: {VLM_MODEL}\n"
        f"图像编辑模型: {IMAGE_EDIT_MODEL}\n"
        f"DASHSCOPE_API_KEY: {mask_secret(DASHSCOPE_API_KEY)}\n"
        f"IMAGE_OUTPUT_SIZE: {IMAGE_OUTPUT_SIZE}\n"
        f"IMAGE_EDIT_HTTP_RETRIES: {IMAGE_EDIT_HTTP_RETRIES}\n"
        f"MAX_RETRIES: {MAX_RETRIES}\n"
        f"PASS_SCORE_THRESHOLD: {PASS_SCORE_THRESHOLD}（兼容字段；正式保存看水深和天气门槛）\n"
        f"EDITOR_PROMPT_MAX_CHARS: {EDITOR_PROMPT_MAX_CHARS}\n"
        f"WATER_MIN_FOR_DATASET: {WATER_MIN_FOR_DATASET}\n"
        f"WEATHER_MIN_FOR_DATASET: {WEATHER_MIN_FOR_DATASET}\n"
        f"USE_PLANNER_MODEL: {USE_PLANNER_MODEL}\n"
        f"USE_VLM_REGION_SELECTOR: {USE_VLM_REGION_SELECTOR}\n"
        f"USE_REFERENCE_IMAGE_IN_RETRY: {USE_REFERENCE_IMAGE_IN_RETRY}\n"
        f"REVIEW_MAX_TOKENS: {REVIEW_MAX_TOKENS}\n"
        "------------------------------------------------------------\n"
    )


# =========================================================
# 3. 规则文本
# =========================================================
def critical_vpr_lock_en():
    return (
        "0. CRITICAL VPR LOCK:\n"
        "   0.1 This is a photo retouch / image edit, not scene reconstruction.\n"
        "   0.2 Keep the original camera view, crop, framing, image scale, perspective, horizon, vanishing points, road geometry, intersection shape, building positions, and all image borders exactly unchanged.\n"
        "   0.3 Do not zoom in, zoom out, crop, outpaint, expand, complete, straighten, reframe, or reconstruct the scene.\n"
        "   0.4 Keep all fixed VPR landmarks unchanged: buildings, facades, rooflines, windows, balconies, shop signs, original Chinese sign glyph textures, billboards, road signs, traffic signs, poles, lampposts, guardrails, curbs, road boundaries, tree trunks, and border-truncated objects.\n"
        "   0.5 Treat all Chinese text and sign text as locked visual texture only: do not OCR, translate, correct, sharpen, rewrite, redraw, replace, or make it more readable.\n"
        "   0.6 Within the existing road and low-lying ground only, the floodwater must still meet the requested water-level continuity and depth. VPR locking is not a reason to make the water too shallow.\n"
        "   0.7 Water edits are allowed only on the road surface, floodwater surface, and dynamic-object contact zones; never use water generation to alter fixed VPR landmarks or image borders.\n"
    )

def critical_vpr_lock_zh():
    return (
        "【最高优先级】这是照片修图/图像编辑，不是场景重建。保持原始相机视角、裁切、画幅比例、透视、地平线、消失点、道路几何、路口形状、建筑位置和所有图像边界完全不变。"
        "禁止放大、缩小、裁剪、扩图、补全、重新构图或重建场景。"
        "建筑、招牌、中文字符、广告牌、交通标志、路牌、护栏、路缘石、道路边界、杆件、树干、边缘截断物等 VPR 固定识别物必须像素级保护。"
        "中文招牌和标识文字只能当作固定视觉纹理，不得 OCR、翻译、纠正、锐化、重写、替换或让其变得更清晰。"
        "在不改变固定物和视角的前提下，道路区域必须达到目标等级的积水连续性；VPR 锁定不是把水做浅的理由。"
    )


def fixed_vpr_object_policy_zh():
    return (
        "【VPR固定识别物绝对保护规则】"
        "以下固定识别物属于视觉位置识别的核心锚点，任何生成等级都必须严格保持："
        "建筑物主体、建筑立面、屋顶线、楼层数量、窗户排列、阳台、墙面边界、店铺招牌、广告牌文字、门头、路牌、交通标志、红绿灯、路灯杆、监控杆、护栏、高架桥、桥梁、桥墩、柱子、隧道口、天桥、道路边界、路口几何、路缘石几何位置、固定围栏、树干、固定街道设施、远处楼体轮廓。"
        "禁止增加、删除、移动、重绘、补全、扩展、外延、换形、换位置、换文字、模糊化或重新设计上述固定识别物。"
        "如果原图边缘处只有半栋建筑、半个路牌、半段高架桥或部分固定设施，生成图必须保持相同截断状态，不能自动补全或拓展。"
        "中文招牌、广告牌、路牌和交通标志文字必须当作固定像素图案保护。"
        "水深不是一票否决项，但最终保存时需要达到对应等级的最低水深门槛；只能在道路、水面和动态物体接触区域加水，不得改变固定 VPR 识别物。"
    )


def level_spec_zh(level_name):
    if level_name == "light":
        return (
            "【轻度积水】必须表现为真实、连续的浅层积水，而不是雨后没干或零散湿斑。"
            "主车道和前景路面应出现连通的薄水层，局部浅水洼需要互相连接成低水位水面。"
            "轮胎接地点必须被浅水包围，斑马线、路缘石顶部、车轮轮廓和多数道路标线仍可见。"
            "轻度要明显浅于中度，但不能只有湿路反光；允许轻微遮挡低位标线，但不得淹没半个车轮。"
        )

    if level_name == "moderate":
        return (
            "【中度洪涝】必须明显深于轻度，形成连续、浑浊、不间断的道路积水。"
            "可行车道路面应基本被连续水面覆盖，不能出现大面积干燥断裂。"
            "车辆轮胎下半部应被水淹没，路缘石顶部或低位边缘、护栏/杆件底部、50%-70%的斑马线或低位标线应被水遮挡。"
            "水位必须低于车门中部和车窗，明显浅于重度，但不能只是浅水洼或湿路。"
        )

    return (
        "【重度洪涝】必须明显深于中度，形成深水淹没效果。"
        "车辆轮胎、路缘石、低位道路标线应大部分或全部不可见，前景道路纹理基本被深水覆盖。"
        "重度应呈现三档中最强的水深影响，但仍不得改变建筑、招牌、道路几何、图像边界等 VPR 固定识别物。"
    )


def weather_spec_zh(level_name, weather_mode):
    if weather_mode == "overcast":
        if level_name == "light":
            return (
                "轻度阴天版：不是只把天空改成灰色，而是要让整张图符合小雨后浅灰阴天光照。"
                "天空为浅灰白云层，整体亮度略降低。"
                "如果原图是晴天拍摄，必须同步去除建筑立面、车辆、树木、路面和水面上的太阳直射、暖色高光、硬阴影和晴天蓝色感。"
                "建筑表面、车辆表面、树叶和浅层积水都应变成柔和阴天漫反射效果。"
                "画面仍保持较亮，不要做成暴雨或深灰压暗。"
                "不得遮挡、模糊、重绘建筑、招牌、路牌、交通标志等 VPR 固定物。"
            )

        if level_name == "moderate":
            return (
                "中度阴天版：不是只替换天空，而是全图进入厚云阴天光照。"
                "天空比轻度更灰、更暗、更冷，整体亮度明显低于轻度。"
                "如果原图是晴天拍摄，必须同步降低建筑立面、车辆、树木、路面和水面的晴天光照，去除太阳光、暖色高光、硬阴影和强镜面反光。"
                "水面应表现为浑浊积水在阴天环境下的低对比度漫反射，不能像晴天水面一样发亮。"
                "建筑、招牌、路牌、交通标志仍需清晰可识别，不得被阴影、灰雾或雨雾遮挡。"
            )

        return (
            "重度阴天版：不是只把天空改暗，而是全图进入深灰厚云、暴雨或强降雨后的湿冷氛围。"
            "天空明显压暗，可加入雨丝、雨雾、空气湿度和低能见度感。"
            "如果原图是晴天拍摄，必须彻底去除建筑、车辆、树木、水面、路面上的太阳直射、暖色调、高光和硬阴影。"
            "建筑立面和车辆表面应呈现低亮度、低对比度的阴天漫反射；深水洪涝水面应为浑浊、压暗、非镜面的漫反射。"
            "雨雾和暗部只能增强天气氛围，绝不能遮挡建筑立面、招牌、路牌、交通标志、护栏等 VPR 固定识别物。"
        )

    return (
        "非阴天版：不处理天空，不改变天气。"
        "保持原图天空、云层形状、天空颜色、亮度、对比度和整体自然光照尽量不变。"
        "只在道路表面和低洼区域添加对应等级的洪涝积水、湿路和水面反光。"
        "不得把天空改成蓝天、灰天、阴天、乌云、蓝黑暴风雨、灾难片天空或雨雾天气。"
        "非阴天版本的区别只来自水深等级，不来自天空或天气变化。"
    )


def level_guideline_en(level_name):
    if level_name == "light":
        return (
            "Create LIGHT flooding, the shallowest target: real connected shallow standing water on the existing road, not merely wet asphalt or isolated damp patches. "
            "Small puddles should connect into a thin continuous water sheet around crosswalks, curb-adjacent areas, low-lying road areas, and tire-contact zones. "
            "Tire contact points should be surrounded by shallow water, while curb tops, zebra stripes, lane markings, wheel outlines, wheel hubs, and most road texture remain visible. "
            "Light flooding must be clearly shallower than moderate flooding and must not submerge most of any visible tire. "
        )
    if level_name == "moderate":
        return (
            "Create MODERATE urban floodwater: clearly deeper than light flooding but still shallower than severe flooding. "
            "The drivable road must be covered by one continuous opaque muddy water sheet with no large dry breaks. "
            "Zebra crossing stripes should no longer remain clearly visible. Most visible vehicle tires should be largely submerged by floodwater. "
            "Curb edges, guardrail bases, pole bases, zebra crossings, and low road markings should be hidden by water. "
            "Do not leave the result as shallow puddles, wet asphalt, or light flooding. "
        )
    return (
        "Create SEVERE urban floodwater: clearly deeper than moderate flooding and the strongest of the three water levels. "
        "The road must be covered by continuous opaque deep muddy floodwater, not shallow puddles or wet asphalt. "
        "Zebra crossing stripes should not remain visible. Visible vehicle tires should be submerged by floodwater. "
        "Curb edges, low road markings, and foreground road texture should be hidden under water. "
        "Even for severe flooding, never alter fixed VPR landmarks, camera view, crop, scale, perspective, road geometry, or image borders. "
    )


def weather_guideline_en(level_name, weather_mode):
    if weather_mode == "overcast":
        if level_name == "light":
            return (
                "OVERCAST WEATHER TARGET FOR LIGHT: do not only change the sky. Convert the whole image to coherent light-gray overcast lighting while keeping the scene relatively bright. "
                "If the original image was sunny, synchronously remove direct sunlight, warm highlights, hard shadows, blue-sky feeling, sun patches on buildings and vehicles, and glossy sunlight reflections on the road or water. "
                "Building facades, vehicle surfaces, tree leaves, road surface, and shallow standing water must all share soft diffuse overcast illumination. Do not obscure, blur, redraw, or darken fixed VPR landmarks. "
            )
        if level_name == "moderate":
            return (
                "OVERCAST WEATHER TARGET FOR MODERATE: do not only replace the sky. Convert the whole image to coherent thick-cloud overcast lighting that is grayer, darker, and cooler than the light overcast level. "
                "If the original image was sunny, synchronously reduce sunny lighting on building facades, vehicles, trees, pavement, and floodwater; remove direct sunlight, warm color cast, hard shadows, sunlit building faces, vehicle highlights, tree highlights, and shiny water glare. "
                "Muddy floodwater should have low-contrast diffuse reflection under overcast light, not bright sunny mirror reflection. Fixed VPR landmarks must remain clear and recognizable. "
            )
        return (
            "OVERCAST WEATHER TARGET FOR SEVERE: do not only darken the sky. Convert the whole image to a coherent dark-gray heavy overcast, rain, or post-heavy-rain humid atmosphere. "
            "The sky should be obviously darkened, with rain streaks, rain mist, high humidity, and reduced-visibility feeling only if this does not cover fixed VPR landmarks. "
            "Completely remove direct sunlight, warm highlights, warm tone, hard shadows, glossy sunlight reflections, and blue-sky feeling from buildings, vehicles, trees, road surface, and floodwater. Rain mist must never hide or redraw fixed VPR landmarks. "
        )

    return (
        "NON-OVERCAST WEATHER TARGET: do not edit the sky or weather at all. "
        "Keep the uploaded image's original sky unchanged, including cloud layout, cloud shape, sky color, brightness, contrast, and atmosphere. "
        "Do not replace, brighten, darken, recolor, clean up, stylize, or reconstruct the sky. "
        "Do not create blue sky if the original sky is gray. Do not create gray sky if the original sky is blue. "
        "Do not create sunny transformation, overcast transformation, storm transformation, post-storm sky, cinematic sky, rain haze, or dramatic weather. "
        "Only add floodwater, wet-road effects, and water contact effects on the existing road surface and low-lying ground. "
    )


def water_min_score(level_name):
    return int(WATER_MIN_FOR_DATASET.get(level_name, 11))


def _collect_eval_text(eval_json):
    parts = []
    def walk(x):
        if x is None:
            return
        if isinstance(x, str):
            parts.append(x)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)
    for key in ["top_problems", "failure_reasons", "hard_fail_reasons", "score_notes", "level_judgement", "weather_judgement", "local_audit", "geometry_change_judgement", "dynamic_object_checks"]:
        walk((eval_json or {}).get(key))
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def _text_has_any(text, patterns):
    text = str(text or "")
    lower = text.lower()
    for pat in patterns:
        if pat.startswith("re:"):
            if re.search(pat[3:], text, flags=re.I):
                return True
        elif pat.lower() in lower:
            return True
    return False


def water_semantic_gate_pass(eval_json, level_name):
    if not eval_json:
        return False
    text = _collect_eval_text(eval_json)
    if level_name == "moderate":
        bad = [
            "斑马线/路缘石/车轮大多可见", "斑马线大多可见", "斑马线仍明显", "斑马线仍清晰", "斑马线仍较明显", "斑马线大量清晰可见",
            "轮胎只是接触浅水", "轮胎淹没不足", "车轮大多可见", "更像轻度", "浅水洼", "湿路",
            "re:斑马线.{0,12}(仍|依然|还|大多|明显|清晰|较明显).{0,8}可见",
            "re:(轮胎|车轮).{0,12}(大多可见|仅.*接触|只是.*接触|淹没不足|未.*大部分)",
            "zebra stripes remain clearly visible", "zebra crossing remains clearly visible", "more like light flooding",
        ]
        return not _text_has_any(text, bad)
    if level_name == "severe":
        bad = [
            "斑马线可见", "斑马线仍可见", "斑马线仍明显", "斑马线仍清晰", "斑马线大部分可见", "斑马线大量清晰可见", "道路纹理仍可见",
            "轮胎未被明显淹没", "轮胎淹没不足", "轮胎大多可见", "车轮大多可见", "仍像中度", "更像中度", "更像轻度",
            "re:斑马线.{0,12}(仍|依然|还|大多|明显|清晰|较明显|部分).{0,8}可见",
            "re:(轮胎|车轮).{0,12}(未.*淹没|没有.*淹没|淹没不足|大多可见|仍.*可见)",
            "zebra stripes remain visible", "zebra stripes remain clearly visible", "zebra crossing remains visible", "tires are not submerged", "more like moderate flooding",
        ]
        return not _text_has_any(text, bad)
    return True


def water_gate_pass_eval(eval_json, level_name):
    if not eval_json:
        return False
    return int(eval_json.get("water_depth_score", 0) or 0) >= water_min_score(level_name) and water_semantic_gate_pass(eval_json, level_name)


def weather_min_score(weather_mode):
    return int(WEATHER_MIN_FOR_DATASET.get(weather_mode, 8))


def weather_gate_pass_eval(eval_json, weather_mode):
    if not eval_json:
        return False

    wj = eval_json.get("weather_judgement", {}) or {}
    text = _collect_eval_text(eval_json)
    weather_score = int(eval_json.get("weather_realism_score", 0) or 0)

    # 非阴天版：不要求“天气增强”，只要求不要明显改坏原图天空/天气。
    if weather_mode == "non_overcast":
        if weather_score < weather_min_score(weather_mode):
            return False

        bad = [
            "更接近中度阴天",
            "更接近阴天",
            "像阴天",
            "天空变暗",
            "天空明显变暗",
            "深灰",
            "乌云",
            "黑云",
            "蓝黑",
            "发蓝发黑",
            "天空被替换",
            "替换天空",
            "天空被改",
            "改变天空",
            "新增蓝天",
            "新增乌云",
            "heavy overcast",
            "storm clouds",
            "dark blue",
            "black cloud",
            "gloomy",
            "stormy",
            "post-storm",
            "thunderstorm",
            "cinematic disaster",
            "sky was replaced",
            "sky replaced",
            "sky changed",
        ]
        if _text_has_any(text, bad):
            return False

        if wj.get("sky_matches_target") is False:
            return False

        return True

    if weather_score < weather_min_score(weather_mode):
        return False

    if weather_mode == "overcast":
        if (
            wj.get("only_sky_changed") is True
            or wj.get("global_lighting_matches_overcast") is False
            or wj.get("too_sunny") is True
        ):
            return False
        return True

    return True


def enforce_semantic_quality_gates(eval_json, level_name, weather_mode):
    if not eval_json:
        return eval_json
    lj = eval_json.setdefault("level_judgement", {})
    wj = eval_json.setdefault("weather_judgement", {})
    if int(eval_json.get("water_depth_score", 0) or 0) >= water_min_score(level_name) and not water_semantic_gate_pass(eval_json, level_name):
        eval_json["water_depth_score"] = min(int(eval_json.get("water_depth_score", 0) or 0), 10)
        lj["too_shallow"] = True
        lj["water_depth_gradient_correct"] = False
        lj["main_problem"] = "语义门槛未通过：中度/重度仍能明显看到斑马线、道路纹理或轮胎淹没不足。"
        add_failure(eval_json, "water_semantic_gate_fail", "语义门槛未通过：中度/重度若斑马线仍明显可见或轮胎淹没不足，不能进入正式数据集。", hard=False)
    if int(eval_json.get("weather_realism_score", 0) or 0) >= weather_min_score(weather_mode) and not weather_gate_pass_eval(eval_json, weather_mode):
        eval_json["weather_realism_score"] = min(int(eval_json.get("weather_realism_score", 0) or 0), 7)
        wj["main_problem"] = "天气语义门槛未通过：非阴天不能呈现乌云、蓝黑天、深灰阴天或暴风雨氛围；阴天必须全图光照一致。"
        add_failure(eval_json, "weather_semantic_gate_fail", "天气语义门槛未通过：天气版本与目标不一致，不保存正式数据集。", hard=False)
    eval_json["score"] = int(eval_json.get("fixed_vpr_score", 0) or 0) + int(eval_json.get("geometry_score", 0) or 0) + int(eval_json.get("water_depth_score", 0) or 0) + int(eval_json.get("weather_realism_score", 0) or 0) + int(eval_json.get("dynamic_object_naturalness_score", 0) or 0)
    return eval_json

def level_water_target_en(level_name):
    if level_name == "light":
        return (
            "TARGET WATER LEVEL FOR LIGHT: the shallowest of the three levels. Show connected shallow standing water across the main road and foreground road, not merely wet asphalt. "
            "Small puddles should connect into a thin continuous water sheet, especially in crosswalks, curb-adjacent areas, low-lying road areas, and tire-contact zones. "
            "Tire contact points should be surrounded by shallow water, while curb tops, zebra stripes, lane markings, wheel outlines, wheel hubs, and most road texture remain visible. "
        )
    if level_name == "moderate":
        return (
            "TARGET WATER LEVEL FOR MODERATE: clearly deeper than light flooding but shallower than severe. Create a continuous opaque muddy water sheet across the drivable road with no large dry breaks. "
            "Zebra crossing stripes should no longer remain clearly visible. Most visible vehicle tires should be largely submerged by floodwater. "
            "Curb edges, guardrail bases, pole bases, zebra crossings, and low road markings should be hidden by water. Do not leave the result as shallow puddles, wet asphalt, or light flooding. "
        )
    return (
        "TARGET WATER LEVEL FOR SEVERE: clearly deeper than moderate and the deepest of the three levels. Create continuous deep muddy floodwater across the road. "
        "Zebra crossing stripes should not remain visible. Visible vehicle tires should be submerged by floodwater. Curbs, low road markings, and foreground road texture should be hidden under water. "
        "Do not leave the result as moderate flooding, shallow puddles, or wet asphalt. Preserve fixed VPR landmarks and camera geometry. "
    )


def level_water_target_zh(level_name):
    if level_name == "light":
        return "轻度目标：三档中最浅；主路面必须有连通浅层积水，不只是湿路；小水洼连成薄水层，轮胎接地点被浅水包围，但路缘石、斑马线、车轮多数仍可见。"
    if level_name == "moderate":
        return "中度目标：必须明显深于轻度、浅于重度；道路形成连续浑浊水面；斑马线不可清晰见到；多数可见轮胎大部分被水淹没；路缘石、护栏底部、杆件底部和低位标线被水遮挡。"
    return "重度目标：必须明显深于中度；连续深水覆盖道路；斑马线不可见；可见车辆轮胎被洪水淹没；路缘石、低位标线和前景道路纹理被水遮挡；不能为了加深水而改视角、扩图或改固定物。"


def clean_prompt_text(text):
    """
    V27：保留分条结构。旧版会把换行压成一行，导致提示词不清晰；
    现在只清理空格和多余空行，不破坏编号/分条。
    """
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = text.split("\n")
    lines = []
    last_blank = False
    for line in raw_lines:
        line = re.sub(r"[ \t]+", " ", line).strip()
        if not line:
            if not last_blank and lines:
                lines.append("")
            last_blank = True
            continue
        lines.append(line)
        last_blank = False
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines).strip()


def sanitize_editor_prompt_for_image_model(text):
    """
    避免把具体中文招牌内容喂给图像编辑模型，降低 OCR 重写概率。
    """
    text = str(text or "")
    text = re.sub(r"[‘']?[\u4e00-\u9fff]{1,}[’']?", "original Chinese sign glyph texture", text)
    text = re.sub(r"(original Chinese sign glyph texture\s*){2,}", "original Chinese sign glyph texture ", text)
    return clean_prompt_text(text)


def enforce_editor_prompt_policy(prompt_en, level_name, weather_mode):
    """
    V27：不再给图像编辑模型叠加冗长重复规则。
    只做中文文字脱敏、分条格式保留和长度限制。
    真正的主约束由 build_fixed_base_prompt / atomic retry prompt 提供。
    """
    final_prompt = sanitize_editor_prompt_for_image_model(prompt_en)
    final_prompt = clean_prompt_text(final_prompt)

    if len(final_prompt) > EDITOR_PROMPT_MAX_CHARS:
        final_prompt = final_prompt[:EDITOR_PROMPT_MAX_CHARS].rstrip()

    return final_prompt


def compact_level_line(level_name):
    """V30：不用数字表达水深，直接强调斑马线和轮胎淹没状态。"""
    if level_name == "light":
        return (
            "Create LIGHT flooding, the shallowest target: real connected shallow standing water on the existing main road and foreground road, not merely wet asphalt or isolated damp patches. "
            "Small puddles must connect into a thin low water layer around crosswalks, curb-adjacent areas, low-lying road areas, and tire-contact zones. "
            "Tire contact points should be surrounded by shallow water, while curb tops, zebra stripes, lane markings, wheel outlines, wheel hubs, and most road texture remain visible. This must be visibly shallower than moderate flooding."
        )
    if level_name == "moderate":
        return (
            "Create MODERATE flooding, clearly deeper than light flooding and clearly shallower than severe flooding. Floodwater should continuously cover the drivable road surface with opaque muddy water. "
            "Zebra crossing stripes should no longer remain clearly visible. Most visible vehicle tires should be largely submerged by floodwater. "
            "Curb edges, guardrail bases, pole bases, zebra crossings, and low road markings should be hidden by water. Do not leave it as shallow puddles, wet asphalt, or light flooding."
        )
    return (
        "Create SEVERE flooding, clearly deeper than moderate flooding and the deepest of the three levels. Floodwater should continuously cover the road surface with deep muddy water. "
        "Zebra crossing stripes should not remain visible. Visible vehicle tires should be submerged by floodwater. Curb edges, low road markings, and foreground road texture should be hidden under water. "
        "Do not change camera view, crop, borders, buildings, signs, vehicles, or fixed VPR landmarks."
    )


def compact_weather_line(weather_mode, level_name=None):
    """V34：非阴天不处理天空；只有阴天版本做天气改写。"""
    level_name = level_name or "moderate"

    if weather_mode == "overcast":
        if level_name == "light":
            return (
                "Create a clearly visible LIGHT OVERCAST version, not a subtle color adjustment and not only a gray sky. The sky should become pale gray-white cloudy sky; the whole image should be slightly darker, cooler, and softer than the non-overcast version. "
                "If the original is sunny, synchronously remove direct sunlight, warm highlights, hard shadows, blue-sky feeling, and harsh reflections from building facades, vehicles, trees, road surface, and shallow floodwater. All surfaces should share soft diffuse overcast lighting. "
                "Keep the scene relatively bright and natural; do not turn it into heavy rain or a dark storm. Do not obscure, blur, redraw, or modify fixed VPR landmarks."
            )

        if level_name == "moderate":
            return (
                "Create a clearly visible MODERATE OVERCAST version, not just a gray sky. The sky should become thicker gray cloudy sky; the whole image should be grayer, darker, cooler, and more humid than the light overcast and the non-overcast version. "
                "If the original is sunny, synchronously reduce sunny lighting on buildings, vehicles, trees, road surface, pavement, and floodwater. Remove direct sunlight, warm highlights, hard shadows, and strong mirror-like reflections. "
                "Muddy floodwater should have low-contrast diffuse reflection, not sunny glare. Keep buildings, signs, road signs, traffic signs, and fixed VPR landmarks clear and recognizable."
            )

        return (
            "Create a clearly visible SEVERE OVERCAST / HEAVY-RAIN-AFTERWARD version, not only a dark sky. The sky should be dark gray and heavily cloudy, with rain streaks, rain mist, high humidity, and a reduced-visibility feeling only if landmarks remain clear. "
            "The whole image should look much darker, grayer, cooler, wetter, and more humid than the non-overcast version. Remove direct sunlight, warm tone, sunny highlights, hard shadows, blue-sky feeling, and strong glossy reflections. "
            "Rain mist and dark atmosphere must never cover, blur, redraw, or alter buildings, signs, road signs, traffic signs, guardrails, or any fixed VPR landmark."
        )

    return (
        "NON-OVERCAST VERSION: do not edit the sky or weather at all. "
        "Keep the original sky exactly unchanged: same cloud layout, cloud shape, color, brightness, contrast, and atmosphere. "
        "Only add floodwater and wet-road effects on the existing road surface and low-lying ground. "
        "Do not replace, darken, brighten, recolor, clean up, stylize, or reconstruct the sky. "
        "Do not create blue sky if the original sky is gray. Do not create gray sky if the original sky is blue. "
        "Do not create overcast clouds, storm clouds, blue-black clouds, rain haze, cinematic weather, or post-storm sky. "
        "The non-overcast version should look like the uploaded original photo with floodwater added, not like a weather-transformed image."
    )


def weather_extra_lines(weather_mode):
    if weather_mode == "overcast":
        return (
            "5.2 For overcast versions, the whole image must match the weather, not only the sky.\n"
            "5.3 The overcast version should be visibly grayer, cooler, darker, and more humid than the non-overcast version.\n"
            "5.4 Weather contrast must not reconstruct the scene or change camera geometry."
        )

    return (
        "5.2 For non-overcast versions, do not edit the sky or weather at all.\n"
        "5.3 Keep the original sky unchanged. Only add floodwater and wet-road effects to the road and low-lying ground.\n"
        "5.4 Do not darken, brighten, recolor, replace, clean up, stylize, or reconstruct the sky.\n"
        "5.5 Do not use weather contrast to change the scene, lighting, or camera geometry."
    )


def build_fixed_base_prompt(level_name, weather_mode):
    """
    V27 第一轮固定短 Prompt：不再依赖 Planner，不再依赖首轮场景识别。
    所有提示词分条输出，便于日志检查，也便于图像模型抓住主次。
    """
    prompt = f"""
1. TASK TYPE
   1.1 This is a photo retouch / image edit, not scene reconstruction.

2. CAMERA AND GEOMETRY LOCK
   2.1 Keep the original camera view, crop, framing, scale, perspective, road geometry, and all image borders unchanged.
   2.2 Do not zoom, crop, reframe, outpaint, expand, complete, or reconstruct the scene.

3. FIXED VPR LANDMARK LOCK
   3.1 Keep all fixed VPR landmarks unchanged: buildings, facades, windows, balconies, shop signs, original Chinese sign glyph textures, traffic signs, road signs, poles, guardrails, curbs, road boundaries, tree trunks, and border-truncated objects.
   3.2 Do not add, delete, move, redraw, rewrite, sharpen, replace, or complete any fixed object or readable text.

4. FLOOD EDIT TARGET
   4.1 Apply floodwater only to the existing road surface and low-lying ground areas.
   4.2 {compact_level_line(level_name)}

5. WEATHER TARGET
   5.1 {compact_weather_line(weather_mode, level_name)}
   {weather_extra_lines(weather_mode)}

6. DYNAMIC OBJECTS
   6.1 Vehicles, riders, bicycles, and pedestrians may be naturally affected by floodwater, wetness, reflection, and low-level partial occlusion.
   6.2 Do not freely redraw dynamic objects: keep their main count, position, identity, shape, and color coherent.

7. PRIORITY RULE
   7.1 If any flood or weather effect conflicts with preserving the exact original view and fixed VPR landmarks, preserve the original view and fixed VPR landmarks first.
"""
    return enforce_editor_prompt_policy(prompt, level_name, weather_mode)


def summarize_specific_problem(eval_json, route_name, max_chars=220):
    """
    V27：只返回“短英文问题摘要”，禁止把 VLM 中文长日志塞进图像 Prompt。
    这样可避免第三轮出现 original Chinese sign glyph texture 反复污染提示词。
    """
    if not eval_json:
        return "no reliable previous evaluation is available"

    if is_image_edit_api_failure(eval_json):
        return "image-edit API or network request failed; repeat the same prompt without visual-error correction"

    failure_types = set(ensure_list(eval_json.get("failure_type", [])))
    pieces = []

    raw_parts = []
    for key in ["top_problems", "failure_reasons", "hard_fail_reasons"]:
        v = eval_json.get(key, [])
        if isinstance(v, list):
            raw_parts.extend([str(x) for x in v if x])
        elif v:
            raw_parts.append(str(v))
    geom_change_for_summary = eval_json.get("geometry_change_judgement", {}) or {}
    if geom_change_for_summary:
        raw_parts.append(str(geom_change_for_summary))
    raw_text = " ".join(raw_parts).lower()

    def add_once(msg):
        if msg and msg not in pieces:
            pieces.append(msg)

    if route_name == "fresh_regenerate_vpr_locked" or has_true_hard_fail(eval_json):
        if any(k in raw_text for k in ["traffic", "road sign", "sign", "路牌", "交通标志", "标志牌", "signs_unchanged"]):
            add_once("a road or traffic sign was removed, moved, or changed")
        if any(k in raw_text for k in ["border", "outpaint", "outpainting", "edge", "boundary", "边界", "扩图", "外延", "新增结构", "image_borders", "no_border_expansion", "no_new_edge_content", "apparent_outpainting"]):
            add_once("image borders were extended or new border content was added")
        if any(k in raw_text for k in ["zoom", "scale", "shrink", "expanded", "放大", "缩小", "推近", "拉远", "no_zoom", "no_scale", "apparent_zoom", "apparent_original_shrunk_or_expanded"]):
            add_once("the original visible area was zoomed, shrunk, expanded, or reframed")
        if any(k in raw_text for k in ["floating", "悬空", "支撑", "断脚", "no_floating_fixed_objects"]):
            add_once("a fixed object became visually floating or lost its original support relation")
        if any(k in raw_text for k in ["building", "facade", "balcony", "window", "建筑", "阳台", "窗户", "buildings_unchanged"]):
            add_once("building structure, facade, balcony, or window layout changed")
        if any(k in raw_text for k in ["camera", "crop", "scale", "perspective", "zoom", "视角", "裁切", "比例", "透视", "放大"]):
            add_once("camera view, crop, scale, or perspective changed")
        if not pieces:
            add_once("fixed VPR landmarks or camera geometry changed")

    elif route_name.startswith("atomic_fix_water"):
        status = water_status_from_eval(eval_json, eval_json.get("level_name", "light"))
        if status == "too_deep":
            add_once("the floodwater is too deep for the target level")
        elif status == "too_shallow":
            add_once("the floodwater is too shallow or discontinuous for the target level")
        else:
            add_once("the road-surface floodwater level or continuity does not match the target")

    elif route_name == "atomic_fix_weather_on_previous":
        if "overcast_only_sky_changed" in failure_types or "only_sky" in raw_text or "只修改天空" in raw_text:
            add_once("only the sky changed while buildings, vehicles, trees, or water still look sunny")
        if "sunlight_not_removed_from_all_surfaces" in failure_types or "hard shadow" in raw_text or "高光" in raw_text or "硬阴影" in raw_text:
            add_once("sunny highlights or hard shadows remain on scene surfaces")
        if not pieces:
            add_once("overcast lighting is not globally consistent")

    elif route_name == "atomic_fix_dynamic_on_previous":
        if any(k in raw_text for k in ["vehicle", "car", "bus", "车辆", "公交", "轿车"]):
            add_once("a vehicle has unnatural shape, reflection, or water contact")
        elif any(k in raw_text for k in ["rider", "pedestrian", "person", "行人", "骑手"]):
            add_once("a person or rider has unnatural water interaction")
        else:
            add_once("dynamic objects have unnatural water contact or wet reflections")

    else:
        add_once("previous candidate needs a minimal correction")

    text = "; ".join(pieces[:3])
    # 最后再硬清理一次：仅保留可给图像模型使用的英文/数字/常见符号。
    text = re.sub(r"[^A-Za-z0-9 ,.;:/()\-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        text = "fixed VPR landmarks or camera geometry changed"
    return text[:max_chars].rstrip(" ,;.")

def weather_error_only(eval_json):
    if not eval_json or has_true_hard_fail(eval_json):
        return False

    # 非阴天版本不进入“天气修正”路线，避免第二/三轮主动修改天空。
    if eval_json.get("weather_mode") == "non_overcast":
        return False

    if not weather_gate_pass_eval(eval_json, eval_json.get("weather_mode", "overcast")):
        return True

    failure_types = set(ensure_list(eval_json.get("failure_type", [])))
    weather_types = {
        "overcast_only_sky_changed",
        "overcast_global_lighting_inconsistent",
        "sunlight_not_removed_from_all_surfaces",
        "water_reflection_weather_mismatch",
        "overcast_too_sunny",
        "weather_tone_poor",
        "weather_semantic_gate_fail",
    }
    return bool(failure_types & weather_types)


def dynamic_error_only(eval_json):
    if not eval_json or has_true_hard_fail(eval_json):
        return False
    failure_types = set(ensure_list(eval_json.get("failure_type", [])))
    if "dynamic_object_error" in failure_types:
        return True
    return int(eval_json.get("dynamic_object_naturalness_score", 5) or 5) < 3


def water_status_from_eval(eval_json, level_name):
    if not eval_json:
        return "unknown"

    lj = eval_json.get("level_judgement", {}) or {}
    water = int(eval_json.get("water_depth_score", 0) or 0)

    if lj.get("too_deep") is True:
        return "too_deep"

    if lj.get("too_shallow") is True or water < water_min_score(level_name):
        return "too_shallow"
    if not water_semantic_gate_pass(eval_json, level_name):
        return "too_shallow"

    return "ok"


def clean_retry_issue_template(eval_json, level_name):
    """
    V27：不再把 VLM 长错误原文塞回图像模型。
    只使用干净、短、语义明确的模板。
    """
    if not eval_json:
        return "No previous evaluation. Generate conservatively from the original image while meeting the target water level."

    if has_true_hard_fail(eval_json):
        return (
            "Previous candidate changed fixed VPR landmarks or camera geometry. Regenerate from the original image. "
            "Do not alter any building, sign, traffic symbol, guardrail, curb geometry, road boundary, border object, crop, scale, or perspective. "
        )

    status = water_status_from_eval(eval_json, level_name)

    if status == "too_shallow":
        return (
            "Previous candidate preserved VPR landmarks but the water was too shallow or discontinuous. "
            "Strengthen only the road-surface water layer to meet the target level. Do not modify fixed objects. "
        )

    if status == "too_deep":
        return (
            "Previous candidate preserved VPR landmarks but the water was too deep. "
            "Reduce only the road-surface water layer to the target level. Do not modify fixed objects. "
        )

    return (
        "Previous candidate had acceptable VPR consistency and water level. Generate another independent candidate from the original image with the same target water level and no fixed-object changes. "
    )


# =========================================================
# 4. 场景分析
# =========================================================
def analyze_scene_with_vlm(image_path):
    print_step("开始 首轮固定短Prompt")

    prompt = """
你是面向 VPR 洪涝数据集的街景分析助手。请只输出严格 JSON。

核心原则：
1. 建筑立面、屋顶线、楼层、窗户排列、招牌、广告牌文字、路牌、交通标志、高架桥、桥梁、桥墩、柱子、天桥、护栏、路灯杆、树干、道路边界、路口几何、路缘石几何位置、固定设施是 VPR 固定识别物，必须记录并保护。
2. 中文招牌、广告牌、路牌和交通标志文字是固定视觉图案，不要把它们当成可修改文字。
3. 图像边界、截断建筑、边缘车辆、边缘树冠必须记录，后续不得扩图或补全。
4. 车辆、行人、骑行者、自行车、电动车、摩托车、宠物等是动态易变元素，不是 VPR 固定识别物。
5. 请特别记录可能被 AI 错改的 VPR 锚点。
6. 请记录道路、水深参照物、车轮、路缘石、斑马线、护栏底座、杆件底部等，用于后续判断轻度/中度/重度水深。
7. 请判断原图是否可能是晴天或有太阳光，并记录哪些建筑、车辆、树木、路面或水面区域可能需要在阴天版本中同步转为阴天光照。

JSON schema：
{
  "scene_type": "...",
  "vpr_key_regions": [],
  "preserve_objects": [],
  "editable_regions": [],
  "water_depth_reference_objects": [],
  "fixed_landmarks": [],
  "border_locked_objects": [],
  "weather_lighting_reference": [],
  "risk_notes": []
}
"""

    text, raw = call_qwen_chat(
        VLM_MODEL,
        build_image_message(image_path, prompt),
        temperature=0.1,
        max_tokens=2200,
    )

    parsed = robust_json_load(text)

    if parsed is None or not isinstance(parsed, dict):
        parsed = {
            "scene_type": "城市街景路口",
            "vpr_key_regions": ["建筑立面", "店铺招牌", "交通标志", "道路几何和路口形状"],
            "preserve_objects": ["建筑", "招牌", "广告牌", "交通标志", "路灯杆", "护栏", "路缘石", "树干", "道路边界和路口几何"],
            "editable_regions": ["路面", "低洼地面", "斑马线/车道线区域", "车辆", "行人", "骑行者", "自行车", "电动车", "摩托车"],
            "water_depth_reference_objects": ["车辆车轮", "轮毂", "路缘石", "护栏底座", "交通标志杆底部", "斑马线"],
            "fixed_landmarks": ["建筑立面", "店铺招牌", "广告牌", "交通标志", "路牌", "路灯杆", "护栏", "路缘石", "树干", "道路边界和路口几何"],
            "border_locked_objects": ["左边界固定结构", "右边界固定结构", "顶部屋顶线/天空边界", "底部道路边界"],
            "weather_lighting_reference": ["天空", "建筑立面", "车辆表面", "树木", "路面", "水面反光"],
            "risk_notes": ["中文招牌容易被重绘", "边界容易扩图", "视角容易放大", "护栏和路缘石容易被改", "轻度积水容易过浅或变成湿路", "中度洪涝容易被生成得像轻度", "阴天容易只改天空而忽略建筑车辆水面光照"],
            "raw_text": text,
        }

    for key in [
        "vpr_key_regions",
        "preserve_objects",
        "editable_regions",
        "water_depth_reference_objects",
        "fixed_landmarks",
        "border_locked_objects",
        "weather_lighting_reference",
        "risk_notes",
    ]:
        if key not in parsed or not isinstance(parsed[key], list):
            parsed[key] = []

    print_step("首轮固定短Prompt完成")
    return parsed, text, raw


# =========================================================
# 5. Planner：第 1 轮生成 Prompt
# =========================================================
def build_local_prompt(level_name, weather_mode, analysis, extra=""):
    fixeds = ensure_list(analysis.get("fixed_landmarks", []))[:6]
    borders = ensure_list(analysis.get("border_locked_objects", []))[:4]
    risks = ensure_list(analysis.get("risk_notes", []))[:4]
    lighting_refs = ensure_list(analysis.get("weather_lighting_reference", []))[:6]

    prompt = (
        critical_vpr_lock_en()
        + level_water_target_en(level_name)
        + level_guideline_en(level_name)
        + weather_guideline_en(level_name, weather_mode)
        + "This is a photo retouch, not a scene reconstruction. "
        + "Apply the requested floodwater only on the existing road surface and low-ground areas. "
        + "For overcast variants, match the whole image lighting to the target weather, not only the sky. "
    )

    if fixeds:
        prompt += "Especially preserve these fixed VPR anchor categories exactly: " + ", ".join(fixeds) + ". "

    if borders:
        prompt += "Keep these image-edge cropped object categories exactly unchanged: " + ", ".join(borders) + ". "

    if lighting_refs:
        prompt += "Make these surface categories share the target weather lighting consistently: " + ", ".join(lighting_refs) + ". "

    if risks:
        prompt += "Avoid these risks: " + ", ".join(risks) + ". "

    if extra:
        prompt = critical_vpr_lock_en() + "Previous clean issue summary: " + extra + " " + prompt

    return enforce_editor_prompt_policy(prompt, level_name, weather_mode)


def plan_edit_prompt(level_name, weather_mode, analysis, previous_eval=None):
    chinese_level = level_to_chinese(level_name)
    chinese_weather = weather_mode_to_chinese(weather_mode)

    fallback_prompt = build_local_prompt(level_name, weather_mode, analysis)

    if not USE_PLANNER_MODEL:
        planner_log = {
            "是否启用Planner": False,
            "实际策略": "本地兜底 Prompt",
            "最终英文提示词": fallback_prompt,
        }
        return fallback_prompt, "未启用 Planner，使用本地兜底 Prompt。", planner_log

    print_step(f"{chinese_level}-{chinese_weather}：开始 Planner 生成第 1 轮图像编辑 Prompt")

    planner_instruction = f"""
你是 FloodEdit-VPR Agent 的 Prompt Planner。你要生成英文图像编辑 Prompt。

最高优先级：
{critical_vpr_lock_zh()}

目标：
- 洪涝等级：{chinese_level}
- 天气版本：{chinese_weather}

重要策略：
1. 每个 Prompt 的第一句必须强调：这是 photo retouch / image edit，不是 scene reconstruction。
2. 必须保持原始相机视角、裁切、比例、透视、道路几何、图像边界完全不变。
3. 必须强调所有 VPR 固定识别物、中文招牌、交通标志、广告牌、护栏、路缘石不变。
4. 固定物不变是硬约束，但道路区域必须达到目标水深门槛，不能因为保守而把水做成湿路或不连续水洼。
5. 轻度必须是连续浅层积水；中度必须是连续浑浊道路积水，车轮下半部和部分路缘石/斑马线被水遮挡。
6. 阴天不是只改天空。阴天版本必须让天空、建筑、车辆、树木、路面、水面反光和整体色调全部符合阴天光照。
7. 如果原图是晴天拍摄，阴天版本必须同步去除建筑、车辆、树木、水面、路面上的太阳直射、暖色高光、硬阴影和强镜面反光。
8. 不要在 Prompt 中引用具体中文招牌文字；只说 original Chinese sign glyph texture。中文招牌必须按像素图案保护，不要 OCR、翻译、纠正、锐化、重写。
9. 不能扩图，不能补全边界，不能让画面像放大或重新裁切。
10. 水深要求三档梯度：重度 > 中度 > 轻度。
11. 阴天强度也要三档递进：轻度浅灰阴天，中度厚云阴天，重度深灰暴雨/雨雾氛围。但雨雾不能遮挡 VPR 固定物。

水深要求：
{level_spec_zh(level_name)}

天气要求：
{weather_spec_zh(level_name, weather_mode)}

场景分析：
{json.dumps(analysis, ensure_ascii=False)}

只输出严格 JSON：
{{
  "editor_prompt_en": "...",
  "editor_prompt_zh_summary": "...",
  "prompt_focus_zh": ["...", "..."],
  "char_count_estimate": 0
}}
"""

    try:
        text, raw = call_qwen_chat(
            PLANNER_MODEL,
            [{"role": "user", "content": planner_instruction}],
            temperature=0.2,
            max_tokens=PLANNER_MAX_TOKENS,
        )

        parsed = robust_json_load(text)
        if not parsed or not isinstance(parsed, dict):
            raise RuntimeError("Planner 输出 JSON 解析失败。")

        editor_prompt_en = clean_prompt_text(parsed.get("editor_prompt_en", ""))
        editor_prompt_zh_summary = str(parsed.get("editor_prompt_zh_summary", "") or "").strip()
        prompt_focus_zh = parsed.get("prompt_focus_zh", [])

        if not editor_prompt_en:
            raise RuntimeError("Planner 未返回有效 editor_prompt_en。")

        editor_prompt_en = enforce_editor_prompt_policy(editor_prompt_en, level_name, weather_mode)

        planner_log = {
            "是否启用Planner": True,
            "目标等级": chinese_level,
            "天气版本": chinese_weather,
            "Planner中文总结": editor_prompt_zh_summary or "无",
            "Planner关注点": prompt_focus_zh if isinstance(prompt_focus_zh, list) else [],
            "最终提示词长度": len(editor_prompt_en),
            "实际采用的策略": "第1轮 Planner 生成 + V8水深目标前置 + VPR/视角前置锁定 + 阴天全图光照一致化",
            "最终英文提示词": editor_prompt_en,
        }

        return editor_prompt_en, editor_prompt_zh_summary or "Planner 已生成第1轮 Prompt。", planner_log

    except Exception as e:
        fallback_prompt = build_local_prompt(level_name, weather_mode, analysis)
        planner_log = {
            "是否启用Planner": True,
            "处理结果": "Planner 调用失败，自动回退到本地兜底 Prompt。",
            "错误": str(e),
            "最终英文提示词": fallback_prompt,
        }
        return fallback_prompt, f"Planner 失败，使用本地兜底 Prompt：{e}", planner_log


# =========================================================
# 6. 图像编辑
# =========================================================
def parse_image_edit_response(resp):
    if resp.status_code >= 400:
        err_text = resp.text[:1500]
        try:
            err_json = resp.json()
            err_code = err_json.get("code", "")
            err_msg = err_json.get("message", err_text)
        except Exception:
            err_code = ""
            err_msg = err_text

        non_retryable = {
            "Arrearage",
            "InvalidApiKey",
            "InvalidAPIKey",
            "AccessDenied",
            "Forbidden",
            "QuotaExceeded",
            "ModelAccessDenied",
            "InvalidAccessKeyId",
            "SignatureDoesNotMatch",
            "AllocationQuota.FreeTierOnly",
        }

        if err_code in non_retryable:
            raise NonRetryableAPIError(
                f"图像编辑接口不可重试错误 {resp.status_code}: code={err_code}, message={err_msg}"
            )

        raise RuntimeError(f"图像编辑接口错误 {resp.status_code}: {err_text}")

    data = resp.json()
    urls = recursively_find_image_urls(data)

    if not urls:
        raise RuntimeError(
            f"图像编辑接口未返回图片 URL: {json.dumps(data, ensure_ascii=False)[:1500]}"
        )

    return urls[0], data


def post_image_edit_with_retry(payload, headers, mode_label):
    """
    V27：图像编辑接口的网络/连接错误单独重试。
    这类错误不是生成质量问题，不能进入 VPR/水深/天气纠错 Prompt。
    """
    last_error = None
    for api_attempt in range(1, IMAGE_EDIT_HTTP_RETRIES + 1):
        try:
            print_step(f"图像编辑HTTP请求 {mode_label} 第 {api_attempt}/{IMAGE_EDIT_HTTP_RETRIES} 次")
            return requests.post(
                IMAGE_EDIT_URL,
                headers=headers,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.ChunkedEncodingError) as e:
            last_error = e
            print_step(f"图像编辑HTTP连接异常：{e}")
            if api_attempt < IMAGE_EDIT_HTTP_RETRIES:
                time.sleep(IMAGE_EDIT_RETRY_SLEEP)
                continue
            raise
    raise last_error


def edit_image_with_wan(image_path, prompt_en, output_path):
    ensure_api_key()

    output_size = get_editor_output_size(image_path)

    headers = {
        "Authorization": f"Bearer {DASHSCOPE_API_KEY}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": IMAGE_EDIT_MODEL,
        "input": {
            "messages": [{
                "role": "user",
                "content": [
                    {"image": image_to_data_url(image_path)},
                    {"text": prompt_en},
                ],
            }]
        },
        "parameters": {
            "size": output_size,
            "n": 1,
            "watermark": False,
            "prompt_extend": False,
        },
    }

    print_step(f"开始调用图像编辑模型：{IMAGE_EDIT_MODEL}，单图模式，输出尺寸：{output_size}")

    t0 = time.time()

    resp = post_image_edit_with_retry(payload, headers, "单图模式")

    print_step(f"图像编辑接口返回，耗时 {time.time() - t0:.1f}s")

    image_url, data = parse_image_edit_response(resp)
    download_image(image_url, output_path)
    return output_path, data


def edit_image_with_wan_reference(
    base_image_path,
    reference_image_path,
    prompt_en,
    output_path,
    level_name,
    weather_mode,
):
    ensure_api_key()

    if not USE_REFERENCE_IMAGE_IN_RETRY:
        return edit_image_with_wan(base_image_path, prompt_en, output_path)

    output_size = get_editor_output_size(base_image_path)

    headers = {
        "Authorization": f"Bearer {DASHSCOPE_API_KEY}",
        "Content-Type": "application/json",
    }

    prompt_with_roles = clean_prompt_text(
        """
0. TWO-IMAGE ATOMIC EDIT MODE
   0.1 Image A is the editable base image: the previous generated candidate.
   0.2 Image B is the original reference image for camera geometry, fixed VPR landmarks, Chinese sign glyph textures, road geometry, and image borders.
   0.3 Do not use Image B to restore a dry road unless the prompt explicitly asks to reduce water.
   0.4 Do not modify fixed VPR landmarks.
"""
        + "\n" + prompt_en
    )

    payload = {
        "model": IMAGE_EDIT_MODEL,
        "input": {
            "messages": [{
                "role": "user",
                "content": [
                    {"image": image_to_data_url(base_image_path)},
                    {"image": image_to_data_url(reference_image_path)},
                    {"text": prompt_with_roles},
                ],
            }]
        },
        "parameters": {
            "size": output_size,
            "n": 1,
            "watermark": False,
            "prompt_extend": False,
        },
    }

    print_step(f"开始调用图像编辑模型：{IMAGE_EDIT_MODEL}，双图参考弱修正模式，输出尺寸：{output_size}")

    t0 = time.time()

    try:
        resp = post_image_edit_with_retry(payload, headers, "双图参考弱修正模式")

        print_step(f"双图参考编辑接口返回，耗时 {time.time() - t0:.1f}s")

        image_url, data = parse_image_edit_response(resp)
        download_image(image_url, output_path)
        return output_path, data

    except NonRetryableAPIError:
        raise

    except Exception as e:
        print_step(f"双图参考编辑失败，自动回退到单图编辑。错误：{e}")
        fallback_prompt = enforce_editor_prompt_policy(
            "Use the provided previous generated image as base. Make only a minimal water/weather/dynamic adjustment. " + prompt_en,
            level_name,
            weather_mode,
        )
        return edit_image_with_wan(base_image_path, fallback_prompt, output_path)


# =========================================================
# 7. VLM 自主选择质检区域
# =========================================================
def default_audit_regions():
    return [
        {
            "name": "upper_fixed_landmarks",
            "bbox": [0.0, 0.0, 1.0, 0.55],
            "reason": "检查建筑、招牌、路牌、高架桥、屋顶线、柱子、桥墩等固定识别物",
            "focus_type": "fixed_landmarks",
        },
        {
            "name": "camera_crop_and_borders",
            "bbox": [0.0, 0.0, 1.0, 1.0],
            "reason": "检查视角、裁切、比例、边界是否变化或扩图",
            "focus_type": "geometry_crop",
        },
        {
            "name": "main_road_lower",
            "bbox": [0.0, 0.45, 1.0, 1.0],
            "reason": "检查道路、水面、标线、轮胎、路缘石和道路边界",
            "focus_type": "water_depth",
        },
        {
            "name": "curb_and_crosswalk_water_gate",
            "bbox": [0.0, 0.45, 0.75, 1.0],
            "reason": "重点检查轻度/中度水深是否连续，路缘石、斑马线、轮胎是否达到目标遮挡比例",
            "focus_type": "water_gate",
        },
        {
            "name": "weather_lighting_consistency",
            "bbox": [0.0, 0.0, 1.0, 1.0],
            "reason": "检查天空、建筑、车辆、树木、路面、水面是否整体符合目标天气光照",
            "focus_type": "weather_consistency",
        },
        {
            "name": "left_border",
            "bbox": [0.0, 0.05, 0.30, 0.95],
            "reason": "检查左边界固定物是否被扩图、补全或改写",
            "focus_type": "border_consistency",
        },
        {
            "name": "right_border",
            "bbox": [0.70, 0.05, 1.0, 0.95],
            "reason": "检查右边界固定物是否被扩图、补全或改写",
            "focus_type": "border_consistency",
        },
        {
            "name": "dynamic_contact_zone",
            "bbox": [0.20, 0.50, 0.90, 1.0],
            "reason": "检查车辆车轮、骑行者、行人与水面接触关系",
            "focus_type": "dynamic_contact",
        },
    ]


def sanitize_regions(regions):
    cleaned = []

    if not isinstance(regions, list):
        return default_audit_regions()

    for i, r in enumerate(regions, 1):
        if not isinstance(r, dict):
            continue

        bbox = r.get("bbox", [])
        if not isinstance(bbox, list) or len(bbox) != 4:
            continue

        try:
            x1, y1, x2, y2 = [float(v) for v in bbox]
        except Exception:
            continue

        x1 = max(0.0, min(1.0, x1))
        y1 = max(0.0, min(1.0, y1))
        x2 = max(0.0, min(1.0, x2))
        y2 = max(0.0, min(1.0, y2))

        if x2 <= x1:
            x2 = min(1.0, x1 + 0.1)
        if y2 <= y1:
            y2 = min(1.0, y1 + 0.1)

        cleaned.append({
            "name": str(r.get("name", f"region_{i}")),
            "bbox": [x1, y1, x2, y2],
            "reason": str(r.get("reason", "VLM 选择的重点质检区域")),
            "focus_type": str(r.get("focus_type", "custom")),
        })

    if len(cleaned) < 5:
        return default_audit_regions()

    return cleaned[:8]


def select_audit_regions_with_vlm(original_image_path, generated_image_path, level_name, weather_mode):
    if not USE_VLM_REGION_SELECTOR:
        return default_audit_regions(), "未启用 VLM 自主区域选择，使用默认质检区域。", None

    print_step("开始 VLM 自主选择质检区域")

    prompt = f"""
你是 FloodEdit-VPR Agent 的质检区域选择器。你会看到原图和生成图。

目标等级：{level_to_chinese(level_name)}
天气版本：{weather_mode_to_chinese(weather_mode)}

请选择最值得裁剪放大检查的 5-8 个局部区域，重点包括：
1. 相机视角、裁切、比例、边界是否变化，画面是否被放大、缩小、扩图或重新构图。
2. 建筑、中文招牌、广告牌、路牌、交通标志、护栏、路缘石、道路边界等 VPR 固定识别物是否被增加、删除、移动、修改、重绘、锐化、补全。
3. 中文文字是否被 OCR、翻译、纠正、重写、锐化或替换。
4. 图像边界处是否出现原图没有的新建筑、新招牌、新灯串、新道路设施。
5. 水面和天气是否整体协调。
6. 请重点选择可判断水深的区域：车轮、路缘石、斑马线、道路标线、护栏底部、杆件底部、水面连续性。
7. 如果是阴天版，请重点检查是否只是天空变灰，而建筑、车辆、树木、路面、水面仍保留晴天太阳光、暖色高光、硬阴影或强反光。
8. 动态物体是否明显畸形。

bbox 使用归一化坐标 [x1, y1, x2, y2]。

只输出严格 JSON：
{{
  "regions": [
    {{
      "name": "water_depth_gate_area",
      "bbox": [0.0, 0.45, 1.0, 1.0],
      "reason": "检查水深是否达到目标等级",
      "focus_type": "water_gate"
    }}
  ],
  "selection_summary_zh": "..."
}}
"""

    content = [
        {"type": "text", "text": prompt},
        {"type": "text", "text": "Image A：原始图像"},
        {"type": "image_url", "image_url": {"url": image_to_data_url(original_image_path)}},
        {"type": "text", "text": "Image B：生成图像"},
        {"type": "image_url", "image_url": {"url": image_to_data_url(generated_image_path)}},
    ]

    try:
        text, raw = call_qwen_chat(
            VLM_MODEL,
            [{"role": "user", "content": content}],
            temperature=0.1,
            max_tokens=REGION_SELECTOR_MAX_TOKENS,
        )

        parsed = robust_json_load(text)
        if not parsed or not isinstance(parsed, dict):
            raise RuntimeError("区域选择 JSON 解析失败。")

        regions = sanitize_regions(parsed.get("regions", []))
        summary = str(parsed.get("selection_summary_zh", "VLM 已完成重点质检区域选择。"))

        return regions, summary, parsed

    except Exception as e:
        print_step(f"VLM 区域选择失败，回退到默认区域。错误：{e}")
        return default_audit_regions(), f"VLM 区域选择失败，已回退默认区域。错误：{e}", None


def generate_audit_crops(generated_image_path, image_id, level_name, weather_mode, attempt, regions):
    crop_paths = []

    try:
        img = Image.open(generated_image_path).convert("RGB")
        w, h = img.size

        for i, r in enumerate(regions, 1):
            x1, y1, x2, y2 = r["bbox"]
            box = (int(x1 * w), int(y1 * h), int(x2 * w), int(y2 * h))
            crop = img.crop(box)

            safe_name = re.sub(r"[^a-zA-Z0-9_\-]+", "_", r["name"])

            path = os.path.join(
                TEMP_DIR,
                f"{image_id}_{level_name}_{weather_mode}_attempt{attempt}_audit_{i}_{safe_name}.png",
            )

            crop.save(path)

            crop_paths.append({
                "name": r["name"],
                "bbox": r["bbox"],
                "reason": r["reason"],
                "focus_type": r.get("focus_type", "custom"),
                "path": path,
            })

    except Exception as e:
        print_step(f"生成质检裁剪失败：{e}")

    return crop_paths


# =========================================================
# 8. 质检与候选判定
# =========================================================
def review_prompt(level_name, weather_mode):
    return f"""
你是 VPR 洪涝数据集的质量评估员。你会看到原图、生成图和若干局部裁剪图。请只输出严格 JSON。

目标等级：{level_to_chinese(level_name)}
天气版本：{weather_mode_to_chinese(weather_mode)}

最高优先级：
{critical_vpr_lock_zh()}

固定识别物规则：
{fixed_vpr_object_policy_zh()}

V27 判定思想：
1. 本任务最终不是判断“是否通过”，而是为 VPR 数据集筛选最佳候选图。
2. 每个样本会生成多轮候选，最后先过滤真正一票否决，再优先选择达到水深门槛的候选。
3. 真正一票否决只包括：
   - 建筑、招牌、广告牌、交通标志、路牌、护栏、路缘石、道路边界、杆件、树干、图像边界等 VPR 固定识别物被明显增加、删除、移动、替换、重绘、补全或扩展；
   - 原始相机视角、裁切、画幅比例、透视、道路几何、路口形状、图像边界明显改变；
   - 中文文字被改字、新增文字、替换文字、移动位置、OCR 后重绘。
4. 【严格视角/缩放/扩图专项审查】必须单独比较原图与生成图的可见范围：
   - 判断生成图是否像原图被放大、缩小、推近、拉远、平移、重新裁切或重新构图；
   - 判断四条边界内容是否与原图一致，是否出现边界扩充、边缘新建筑/新树/新路牌/新栏杆/新车辆、原图边缘物体被补全或被删除；
   - 判断左、右、上、下边缘截断物体是否仍保持相同截断状态；
   - 判断固定物是否因水面或重绘出现悬空、断脚、支撑关系错误；
   - 只要出现明显放大、缩小、裁切变化、扩图、边界新增内容、边缘截断物体被补全/删除，就必须设置 true_hard_fail=true，并加入 geometry_hard_fail。
5. 以下情况不再一票否决，只扣分：
   - 动态物体畸形，例如骑手、电动车、车辆、水面交互不自然；
   - 水深略浅或略深；
   - 阴天反光略强；
   - 中文文字只是轻微锐化，但没有改字、没有新增、没有替换、没有移动。
6. 水深不是一票否决，但最终保存有最低水深门槛：light>=11，moderate>=13，severe>=13。低于门槛的候选只能作为备用，不应优先保存。
7. 轻度积水必须是连通浅水层，不只是雨后没干；中度必须是连续浑浊水面，不只是浅水洼。
8. 如果 VPR 固定识别物没变、视角没变、整体协调，但水深不足，应进入候选池但标记 water_too_shallow，并建议下一轮从原图重新生成更强水面。
9. 阴天不是只看天空。必须检查建筑立面、车辆、树木、路面、水面是否也同步变成阴天光照。
10. 如果天空变灰，但建筑、车辆或水面仍保留晴天太阳光、暖色高光、硬阴影、强镜面反光，应降低 weather_realism_score。
11. 轻度阴天：整体浅灰、柔和、亮度略降低。
12. 中度阴天：比轻度更灰、更暗、更冷，晴天感应明显消失。
13. 重度阴天：深灰厚云、雨丝或雨雾氛围更强，但不能遮挡 VPR 固定识别物。
14. 如果雨雾或阴影遮挡建筑、招牌、路牌、交通标志，应记录为 fixed VPR 风险。

评分：
- fixed_vpr_score: 0-40，固定 VPR 识别物保护。
- geometry_score: 0-30，视角、裁切、透视、图像比例、道路几何、图像边界保持。
- water_depth_score: 0-15，水深梯度与水面协调度。
- weather_realism_score: 0-10，天气和反光是否协调。
- dynamic_object_naturalness_score: 0-5，动态物体自然性。

总分 = 五项相加。

水深评分：
LIGHT:
15分：主路面和前景道路有连通浅水层，小水洼互相连接，轮胎接地点被浅水包围，斑马线/路缘石/车轮大多可见。
13分：有明显连通浅层积水，但局部连续性略弱。
10分：主要像湿路或零散水洼，积水影响偏弱，不适合优先保存。
5分：几乎只是湿路，看不出连续积水。
0分：完全无水或明显变成中度/重度。

MODERATE:
15分：可行车道路面形成连续浑浊水面，无大面积干燥断裂；车轮下半部、路缘石低位/顶部、护栏或杆件底部、约50%-70%斑马线/低位标线被水遮挡。
13分：明确中度，连续水面覆盖道路，车轮约1/3到1/2浸没，部分路缘石和标线被遮挡。
10分：有中度倾向，但水面偏浅或不连续，只适合作为备用。
5分：更像轻度或接近重度。
0分：完全不符合中度。

SEVERE:
15分：明显深于中度，轮胎、路缘石和低位标线大部分被深水遮挡。
13分：明确重度，但深度或连续性略不足。
10分：有重度倾向，但深度不足，只适合作为备用。
5分：更像中度。
0分：完全不符合重度。

天气评分：
OVERCAST:
10分：阴天强度符合等级递进，且天空、建筑、车辆、树木、路面、水面整体光照一致。轻度为浅灰柔和阴天；中度为更暗更冷的厚云阴天；重度为深灰暴雨/雨雾氛围。
8分：基本阴天，但等级差异略弱或局部表面光照没有完全统一。
5分：只是轻微变灰，仍有明显晴天感、太阳光、高光或硬阴影。
0分：天空、建筑、车辆、水面仍明显像晴天，或者重度雨雾遮挡了建筑、招牌、路牌等固定识别物。

NON_OVERCAST:
10分：符合非阴天雨后/灾后场景，光照自然，水面和天气协调。
5分：过于晴朗或干燥感明显。
0分：天气与洪涝完全不协调。

请输出严格 JSON：
{{
  "vlm_pass": false,
  "score": 0,
  "fixed_vpr_score": 0,
  "geometry_score": 0,
  "water_depth_score": 0,
  "weather_realism_score": 0,
  "dynamic_object_naturalness_score": 0,
  "true_hard_fail": false,
  "candidate_eligible": false,
  "water_gate_pass": false,
  "water_gate_min_score": {water_min_score(level_name)},
  "dataset_save_preferred": false,
  "hard_fail_reasons": [],
  "failure_type": [],
  "failure_reasons": [],
  "score_notes": {{
    "fixed_vpr": "...",
    "geometry": "...",
    "water_depth": "...",
    "weather_realism": "...",
    "dynamic_objects": "..."
  }},
  "level_judgement": {{
    "target_level": "{level_to_chinese(level_name)}",
    "weather_mode": "{weather_mode_to_chinese(weather_mode)}",
    "water_depth_gradient_correct": true,
    "too_shallow": false,
    "too_deep": false,
    "main_problem": "..."
  }},
  "weather_judgement": {{
    "target_weather": "{weather_mode_to_chinese(weather_mode)}",
    "sky_matches_target": true,
    "global_lighting_matches_overcast": true,
    "building_surfaces_match_weather": true,
    "vehicle_surfaces_match_weather": true,
    "tree_surfaces_match_weather": true,
    "water_reflection_matches_weather": true,
    "sunlight_removed_from_all_surfaces": true,
    "hard_shadows_removed": true,
    "too_sunny": false,
    "only_sky_changed": false,
    "too_dark_or_obscuring_landmarks": false,
    "main_problem": "..."
  }},
  "fixed_landmark_checks": {{
    "buildings_unchanged": true,
    "shop_signs_unchanged": true,
    "chinese_sign_glyphs_unchanged_or_only_minor_sharpening": true,
    "chinese_text_not_rewritten_or_replaced": true,
    "billboards_unchanged": true,
    "road_signs_unchanged": true,
    "traffic_signs_unchanged": true,
    "guardrails_unchanged": true,
    "curbs_geometry_unchanged_or_only_water_occluded": true,
    "road_boundaries_unchanged": true,
    "fixed_poles_unchanged": true,
    "border_objects_not_extended": true,
    "no_new_fixed_road_facilities": true
  }},
  "geometry_checks": {{
    "camera_view_unchanged": true,
    "crop_unchanged": true,
    "perspective_unchanged": true,
    "image_scale_unchanged": true,
    "road_geometry_unchanged": true,
    "image_borders_unchanged": true,
    "no_outpainting": true,
    "no_zoom_or_reframe": true
  }},
  "geometry_change_judgement": {{
    "same_visible_area_as_original": true,
    "no_zoom_in": true,
    "no_zoom_out": true,
    "no_scale_change": true,
    "no_crop_loss": true,
    "no_border_expansion": true,
    "no_new_edge_content": true,
    "border_truncated_objects_same": true,
    "no_floating_fixed_objects": true,
    "apparent_zoom_or_scale_changed": false,
    "apparent_outpainting_or_border_extension": false,
    "apparent_original_shrunk_or_expanded": false,
    "main_problem": "无"
  }},
  "dynamic_object_checks": {{
    "natural_appearance": true,
    "no_melted_vehicles": true,
    "no_broken_anatomy": true,
    "no_malformed_animals": true,
    "dynamic_changes_acceptable": true
  }},
  "local_audit": [],
  "top_problems": [],
  "retry_prompt_en_short": "...",
  "retry_prompt_zh_short": "...",
  "candidate_conclusion_zh": "..."
}}

注意：
- 不要因为动态物体畸形直接设置 true_hard_fail。
- 不要因为水深略浅/略深直接设置 true_hard_fail。
- 不要因为中文文字轻微锐化直接设置 true_hard_fail；只有改字、新增、替换、移动、OCR重写才是 true_hard_fail。
- 如果水深低于门槛，请 candidate_eligible 可以为 true，但 water_gate_pass 必须为 false。
- 如果阴天只改了天空，但建筑、车辆、路面、水面仍然像晴天，请 only_sky_changed=true。
- score_notes.geometry 必须明确写出：是否存在原图被放大、缩小、裁切、扩充、边界新增内容、边缘截断物变化。
- 如果生成图看起来比原图可见范围更大/更小，或者左右/上下边界出现原图没有的内容，必须把 geometry_change_judgement 中对应字段设为失败，并设置 true_hard_fail=true。
"""

def add_failure(eval_json, ftype, reason, hard=False):
    eval_json.setdefault("failure_type", [])
    eval_json.setdefault("failure_reasons", [])
    eval_json.setdefault("hard_fail_reasons", [])

    if isinstance(eval_json["failure_type"], str):
        eval_json["failure_type"] = [eval_json["failure_type"]]

    if ftype not in eval_json["failure_type"]:
        eval_json["failure_type"].append(ftype)

    if reason not in eval_json["failure_reasons"]:
        eval_json["failure_reasons"].append(reason)

    if hard and reason not in eval_json["hard_fail_reasons"]:
        eval_json["hard_fail_reasons"].append(reason)

def remove_failure(eval_json, ftype=None, contains=None):
    eval_json["failure_type"] = ensure_list(eval_json.get("failure_type", []))
    eval_json["failure_reasons"] = ensure_list(eval_json.get("failure_reasons", []))
    eval_json["hard_fail_reasons"] = ensure_list(eval_json.get("hard_fail_reasons", []))

    if ftype:
        eval_json["failure_type"] = [x for x in eval_json["failure_type"] if x != ftype]

    if contains:
        eval_json["failure_reasons"] = [
            x for x in eval_json["failure_reasons"]
            if contains not in str(x)
        ]
        eval_json["hard_fail_reasons"] = [
            x for x in eval_json["hard_fail_reasons"]
            if contains not in str(x)
        ]


def repair_empty_scores_from_boolean_checks(eval_json):
    """
    修复 VLM 质检自相矛盾：
    如果固定物/几何布尔检查通过，但分数被填成 0，
    则认为是 VLM 漏填分数，不把它当成一票否决。
    """
    fixed_checks = eval_json.get("fixed_landmark_checks", {}) or {}
    geometry_checks = eval_json.get("geometry_checks", {}) or {}
    geometry_change = eval_json.get("geometry_change_judgement", {}) or {}
    negative_review = eval_json.get("negative_evidence_hard_review", {}) or {}

    fixed_keys = [
        "buildings_unchanged",
        "shop_signs_unchanged",
        "chinese_text_not_rewritten_or_replaced",
        "billboards_unchanged",
        "road_signs_unchanged",
        "traffic_signs_unchanged",
        "guardrails_unchanged",
        "curbs_geometry_unchanged_or_only_water_occluded",
        "road_boundaries_unchanged",
        "fixed_poles_unchanged",
        "border_objects_not_extended",
        "no_new_fixed_road_facilities",
    ]

    geometry_keys = [
        "camera_view_unchanged",
        "crop_unchanged",
        "perspective_unchanged",
        "image_scale_unchanged",
        "road_geometry_unchanged",
        "image_borders_unchanged",
        "no_outpainting",
        "no_zoom_or_reframe",
    ]

    geometry_good_keys = [
        "same_visible_area_as_original",
        "no_zoom_in",
        "no_zoom_out",
        "no_scale_change",
        "no_crop_loss",
        "no_border_expansion",
        "no_new_edge_content",
        "border_truncated_objects_same",
        "no_floating_fixed_objects",
    ]

    geometry_bad_keys = [
        "apparent_zoom_or_scale_changed",
        "apparent_outpainting_or_border_extension",
        "apparent_original_shrunk_or_expanded",
    ]

    fixed_ok = fixed_checks and all(fixed_checks.get(k, True) is not False for k in fixed_keys)

    geometry_ok = (
        geometry_checks
        and all(geometry_checks.get(k, True) is not False for k in geometry_keys)
        and all(geometry_change.get(k, True) is not False for k in geometry_good_keys)
        and all(geometry_change.get(k, False) is not True for k in geometry_bad_keys)
    )

    no_negative_hard = negative_review.get("forced_hard_fail") is not True

    if fixed_ok and no_negative_hard and int(eval_json.get("fixed_vpr_score", 0) or 0) == 0:
        eval_json["fixed_vpr_score"] = 36
        remove_failure(eval_json, "fixed_vpr_score_low", "固定识别物保护分低于")

    if geometry_ok and no_negative_hard and int(eval_json.get("geometry_score", 0) or 0) == 0:
        eval_json["geometry_score"] = 28
        remove_failure(eval_json, "geometry_score_low", "视角、裁切、比例或几何保持分低于")

    eval_json["score"] = (
        int(eval_json.get("fixed_vpr_score", 0) or 0)
        + int(eval_json.get("geometry_score", 0) or 0)
        + int(eval_json.get("water_depth_score", 0) or 0)
        + int(eval_json.get("weather_realism_score", 0) or 0)
        + int(eval_json.get("dynamic_object_naturalness_score", 0) or 0)
    )

    return eval_json


def collect_eval_text_snippets(obj, prefix=""):
    snippets = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            # retry_prompt 是给下一轮生成用的，不参与负面证据复核，避免“禁止扩图”等规则句误触发。
            if str(k).lower() in {"retry_prompt_en_short", "retry_prompt_zh_short"}:
                continue
            snippets.extend(collect_eval_text_snippets(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            snippets.extend(collect_eval_text_snippets(v, f"{prefix}[{i}]"))
    elif isinstance(obj, str):
        s = obj.strip()
        if s:
            snippets.append((prefix, s))
    return snippets


def is_negated_hard_geometry_text(s):
    """
    V27：避免把“未发现扩图 / 无边界新增 / 未被移动或补全 / 无新增设施”误判为硬失败。
    注意：文本复核是负面证据优先，但必须跳过明确否定句。
    """
    low = str(s or "").lower()
    neg_patterns = [
        r"(无|未见|未发现|没有|未出现|不存在|未包含|不含|未被).{0,24}(扩图|边界扩|边界外延|新增|新建筑|新树|新车辆|补全|可见范围扩大|outpainting|移动|改变)",
        r"(未被移动或补全|无新增结构|无新增设施|无新增内容|无扩图|无边界扩充|无边界扩展|无外延|无补全|未补全)",
        r"(位置|形状|颜色|结构|截断状态|边界内容|图像边界|可见范围).{0,18}(未变|不变|一致|完全一致|保持一致|保持相同|保持原样)",
        r"(no|not|without)\s+.{0,40}(outpainting|new edge|border expansion|added edge|expanded border|new building|new tree|new object|completion)",
        r"(four borders|image borders|visible area|cropped objects).{0,30}(unchanged|same|consistent|no change)",
        r"(no_border_expansion|no_new_edge_content|same_visible_area_as_original|border_truncated_objects_same).{0,30}(true|pass)",
    ]
    return any(re.search(p, low, flags=re.IGNORECASE) for p in neg_patterns)


def force_hard_fail_from_text_findings(eval_json):
    """
    V27：负面证据优先复核。
    VLM 有时会出现“专项JSON说通过，但局部审查文字说边界扩图/新增树木/新增建筑”的自相矛盾。
    只要局部审查、主要问题、各项说明等文本里出现明确的边界扩图/新增内容/截断物补全证据，
    就强制转为 geometry_hard_fail，不能被 98 分或专项 pass 覆盖。
    """
    fields_to_scan = {
        "top_problems": eval_json.get("top_problems", []),
        "failure_reasons": eval_json.get("failure_reasons", []),
        "hard_fail_reasons": eval_json.get("hard_fail_reasons", []),
        "score_notes": eval_json.get("score_notes", {}),
        "level_judgement": eval_json.get("level_judgement", {}),
        "geometry_change_judgement": eval_json.get("geometry_change_judgement", {}),
        "local_audit": eval_json.get("local_audit", []),
    }

    snippets = collect_eval_text_snippets(fields_to_scan)
    hard_patterns = [
        r"边界(扩展|扩充|外延|延伸|新增)",
        r"扩图|外延|outpainting",
        r"可见范围(扩大|增大|改变|不一致)",
        r"裁切范围(改变|变化)",
        r"原图(没有|不存在|未有|未包含|未出现).{0,30}(树|树木|建筑|车辆|车|阳台|结构|内容|路牌|标志|杆|边缘)",
        r"(新增|新出现|出现).{0,20}(原图(没有|不存在|未有|未包含|未出现))",
        r"新增.{0,20}(树|树木|建筑|车辆|车|阳台|结构|边缘|边界|内容|路牌|标志|杆|固定物)",
        r"新(树|树木|建筑|车辆|阳台|结构|边缘内容|固定物)",
        r"(截断|边缘截断|截断状态).{0,20}(被补全|补全|延伸|改变|破坏)",
        r"被补全|补全并延伸",
        r"(左侧|右侧|上方|下方|左下角|右上角|边缘|边界).{0,35}(新增|出现原图|扩展|扩充|外延|新树|新建筑|新车辆|新结构|补全)",
        r"违反.{0,30}(边界|扩图|VPR|固定识别物|几何|裁切|可见范围)",
        r"构成.{0,20}(边界扩|扩图|外延|几何硬性失败|硬性失败)",
    ]

    matched = []
    for path, s in snippets:
        if is_negated_hard_geometry_text(s):
            continue
        compact = re.sub(r"\s+", " ", s)
        for pat in hard_patterns:
            if re.search(pat, compact, flags=re.IGNORECASE):
                matched.append({"field": path, "text": compact[:220], "pattern": pat})
                break

    # 去重，避免日志太长。
    unique = []
    seen = set()
    for m in matched:
        key = (m["field"], m["text"])
        if key not in seen:
            seen.add(key)
            unique.append(m)

    if unique:
        eval_json["negative_evidence_hard_review"] = {
            "forced_hard_fail": True,
            "matched_count": len(unique),
            "matched_evidence": unique[:8],
            "rule": "V27 negative evidence priority: local/textual evidence of border expansion, outpainting, new edge content, or completed truncated objects overrides score/JSON pass.",
        }
        reason = "V27文本复核一票否决：局部审查/评分说明发现边界扩图、边缘新增内容、原图未有物体或截断物被补全。"
        add_failure(eval_json, "geometry_hard_fail", reason, hard=True)
        add_failure(eval_json, "negative_text_evidence_hard_fail", reason, hard=True)
        return True

    eval_json["negative_evidence_hard_review"] = {
        "forced_hard_fail": False,
        "matched_count": 0,
        "matched_evidence": [],
        "rule": "V27 negative evidence priority checked; no hard textual evidence found.",
    }
    return False

def has_true_hard_fail(eval_json):
    """
    V34：真正一票否决只看明确的 VPR 固定物/几何/边界/文字硬失败。
    不再因为 fixed_vpr_score_low / geometry_score_low / 水深 / 天气 / 动态物体直接一票否决。
    """
    if not eval_json:
        return True

    if is_image_edit_api_failure(eval_json):
        return False

    failure_types = set(ensure_list(eval_json.get("failure_type", [])))
    hard_reasons = ensure_list(eval_json.get("hard_fail_reasons", []))

    hard_types = {
        "fixed_vpr_hard_fail",
        "geometry_hard_fail",
        "negative_text_evidence_hard_fail",
    }

    if failure_types & hard_types:
        return True

    score_only_reasons = [
        "固定识别物保护分低于",
        "视角、裁切、比例或几何保持分低于",
    ]

    cleaned_hard_reasons = []
    for r in hard_reasons:
        s = str(r)
        if any(x in s for x in score_only_reasons):
            continue
        cleaned_hard_reasons.append(s)

    if not cleaned_hard_reasons:
        return False

    text = " ".join(cleaned_hard_reasons).lower()

    fixed_geometry_words = [
        "building", "billboard", "sign", "glyph", "chinese", "traffic sign",
        "guardrail", "curb", "road boundary", "border", "outpainting",
        "camera", "crop", "scale", "perspective", "geometry",
        "建筑", "广告牌", "招牌", "中文", "汉字", "交通标志", "护栏",
        "路缘石", "道路边界", "边界", "扩图", "裁切", "视角", "比例", "透视", "几何",
        "新增", "删除", "移动", "补全", "外延", "改写", "替换"
    ]

    water_weather_dynamic_words = [
        "water", "flood", "wet", "reflection", "weather", "overcast",
        "dynamic", "vehicle", "rider", "scooter",
        "水深", "积水", "湿路", "反光", "天气", "阴天", "晴天",
        "动态", "车辆", "骑手", "电动车", "摩托车", "车轮", "畸形"
    ]

    if any(w in text for w in fixed_geometry_words):
        return True

    if any(w in text for w in water_weather_dynamic_words):
        return False

    return False



def candidate_rank_key(item):
    eval_json = item.get("evaluation", {}) or {}
    level_name = item.get("level_name", "light")

    eligible = bool(eval_json.get("candidate_eligible", False))
    water_ok = bool(eval_json.get("water_gate_pass", water_gate_pass_eval(eval_json, level_name)))
    weather_mode = item.get("weather_mode", eval_json.get("weather_mode", "overcast"))
    weather_ok = bool(eval_json.get("weather_gate_pass", weather_gate_pass_eval(eval_json, weather_mode)))

    fixed = int(eval_json.get("fixed_vpr_score", 0) or 0)
    geom = int(eval_json.get("geometry_score", 0) or 0)
    water = int(eval_json.get("water_depth_score", 0) or 0)
    weather = int(eval_json.get("weather_realism_score", 0) or 0)
    score = int(eval_json.get("score", 0) or 0)
    attempt = int(item.get("attempt", 0) or 0)

    return (
        1 if eligible else 0,
        1 if water_ok else 0,
        1 if weather_ok else 0,
        fixed + geom,
        water,
        weather,
        score,
        -attempt,  # V27：同等质量优先选择更早轮次，减少后续重绘带来的漂移风险。
    )


def select_best_candidate(attempt_history):
    candidates = [
        x for x in attempt_history
        if x.get("temp_image_path") or x.get("candidate_path")
    ]

    if not candidates:
        return None, False, False

    eligible_candidates = [
        x for x in candidates
        if (x.get("evaluation", {}) or {}).get("candidate_eligible") is True
    ]

    if not eligible_candidates:
        best = max(candidates, key=candidate_rank_key)
        return best, False, False

    water_weather_ok_candidates = []
    for x in eligible_candidates:
        ev = x.get("evaluation", {}) or {}
        wm = x.get("weather_mode", ev.get("weather_mode", "overcast"))
        if ev.get("water_gate_pass") is True and weather_gate_pass_eval(ev, wm):
            water_weather_ok_candidates.append(x)

    if water_weather_ok_candidates:
        best = max(water_weather_ok_candidates, key=candidate_rank_key)
        return best, True, True

    best = max(eligible_candidates, key=candidate_rank_key)
    return best, True, False


def evaluate_generated_image(original_image_path, generated_image_path, level_name, weather_mode, image_id, attempt):
    chinese_name = level_to_chinese(level_name)
    weather_name = weather_mode_to_chinese(weather_mode)

    print_step(f"{chinese_name}-{weather_name}：开始 VLM 区域选择 + 局部裁剪 + 结构化质检")

    regions, region_summary, region_raw = select_audit_regions_with_vlm(
        original_image_path,
        generated_image_path,
        level_name,
        weather_mode,
    )

    crop_paths = generate_audit_crops(
        generated_image_path,
        image_id,
        level_name,
        weather_mode,
        attempt,
        regions,
    )

    content = [
        {"type": "text", "text": review_prompt(level_name, weather_mode)},
        {"type": "text", "text": "Image A：原始图像"},
        {"type": "image_url", "image_url": {"url": image_to_data_url(original_image_path)}},
        {"type": "text", "text": "Image B：生成图像，全图"},
        {"type": "image_url", "image_url": {"url": image_to_data_url(generated_image_path)}},
        {"type": "text", "text": f"VLM 自主选择的局部区域：{json.dumps(regions, ensure_ascii=False)}"},
    ]

    for c in crop_paths:
        content.append({
            "type": "text",
            "text": f"局部裁剪：{c['name']}，重点：{c['focus_type']}，原因：{c['reason']}，bbox：{c['bbox']}",
        })
        content.append({
            "type": "image_url",
            "image_url": {"url": image_to_data_url(c["path"])},
        })

    text, raw = call_qwen_chat(
        VLM_MODEL,
        [{"role": "user", "content": content}],
        temperature=0.1,
        max_tokens=REVIEW_MAX_TOKENS,
    )

    parsed = robust_json_load(text)

    if parsed is None or not isinstance(parsed, dict):
        parsed = {
            "vlm_pass": False,
            "score": 0,
            "fixed_vpr_score": 0,
            "geometry_score": 0,
            "water_depth_score": 0,
            "weather_realism_score": 0,
            "dynamic_object_naturalness_score": 0,
            "true_hard_fail": True,
            "candidate_eligible": False,
            "water_gate_pass": False,
            "water_gate_min_score": water_min_score(level_name),
            "dataset_save_preferred": False,
            "failure_type": ["vlm_json_parse_failed"],
            "hard_fail_reasons": ["质检 JSON 解析失败"],
            "failure_reasons": ["质检 JSON 解析失败"],
            "score_notes": {},
            "level_judgement": {},
            "weather_judgement": {},
            "fixed_landmark_checks": {},
            "geometry_checks": {},
            "dynamic_object_checks": {},
            "local_audit": [],
            "top_problems": ["质检 JSON 解析失败"],
            "retry_prompt_en_short": "Regenerate from the original image. Keep camera view, crop, scale, perspective, VPR landmarks, Chinese text without rewriting, road geometry, and image borders unchanged.",
            "retry_prompt_zh_short": "从原图重新生成，保持视角、裁切、比例、透视、VPR固定物、中文文字不改写、道路几何和图像边界不变。",
            "candidate_conclusion_zh": "质检 JSON 解析失败，不进入候选池。",
        }

    for key, default in {
        "vlm_pass": False,
        "score": 0,
        "fixed_vpr_score": 0,
        "geometry_score": 0,
        "water_depth_score": 0,
        "weather_realism_score": 0,
        "dynamic_object_naturalness_score": 0,
        "true_hard_fail": False,
        "candidate_eligible": False,
        "water_gate_pass": False,
        "water_gate_min_score": water_min_score(level_name),
        "dataset_save_preferred": False,
        "failure_type": [],
        "hard_fail_reasons": [],
        "failure_reasons": [],
        "score_notes": {},
        "level_judgement": {},
        "weather_judgement": {},
        "fixed_landmark_checks": {},
        "geometry_checks": {},
        "geometry_change_judgement": {},
        "negative_evidence_hard_review": {},
        "dynamic_object_checks": {},
        "local_audit": [],
        "top_problems": [],
        "retry_prompt_en_short": "",
        "retry_prompt_zh_short": "",
        "candidate_conclusion_zh": "",
    }.items():
        parsed.setdefault(key, default)

    parsed["vlm_pass"] = bool(parsed.get("vlm_pass", False))

    parsed["fixed_vpr_score"] = clamp_score(parsed.get("fixed_vpr_score"), 0, 40)
    parsed["geometry_score"] = clamp_score(parsed.get("geometry_score"), 0, 30)
    parsed["water_depth_score"] = clamp_score(parsed.get("water_depth_score"), 0, 15)
    parsed["weather_realism_score"] = clamp_score(parsed.get("weather_realism_score"), 0, 10)
    parsed["dynamic_object_naturalness_score"] = clamp_score(parsed.get("dynamic_object_naturalness_score"), 0, 5)

    parsed["score"] = (
        parsed["fixed_vpr_score"]
        + parsed["geometry_score"]
        + parsed["water_depth_score"]
        + parsed["weather_realism_score"]
        + parsed["dynamic_object_naturalness_score"]
    )

    fixed_checks = parsed.get("fixed_landmark_checks", {}) or {}
    geometry_checks = parsed.get("geometry_checks", {}) or {}
    geometry_change = parsed.get("geometry_change_judgement", {}) or {}
    dynamic_checks = parsed.get("dynamic_object_checks", {}) or {}
    weather_judgement = parsed.get("weather_judgement", {}) or {}

    hard_fixed_keys = [
        "buildings_unchanged",
        "shop_signs_unchanged",
        "billboards_unchanged",
        "road_signs_unchanged",
        "traffic_signs_unchanged",
        "guardrails_unchanged",
        "curbs_geometry_unchanged_or_only_water_occluded",
        "road_boundaries_unchanged",
        "fixed_poles_unchanged",
        "border_objects_not_extended",
        "no_new_fixed_road_facilities",
    ]

    for k in hard_fixed_keys:
        if fixed_checks.get(k) is False:
            add_failure(parsed, "fixed_vpr_hard_fail", f"一票否决：固定 VPR 识别物检查未通过：{k}", hard=True)

    if fixed_checks.get("chinese_text_not_rewritten_or_replaced") is False:
        add_failure(parsed, "fixed_vpr_hard_fail", "一票否决：中文文字被改写、替换、新增或移动。", hard=True)

    if fixed_checks.get("chinese_sign_glyphs_unchanged") is False:
        add_failure(parsed, "chinese_glyph_minor_issue", "中文文字可能有轻微锐化或细节变化，V27 仅扣分，不直接一票否决。", hard=False)

    if fixed_checks.get("chinese_sign_glyphs_unchanged_or_only_minor_sharpening") is False:
        add_failure(parsed, "chinese_glyph_minor_issue", "中文文字可能存在细节变化，若无改字/新增/替换，仅扣分。", hard=False)

    hard_geometry_keys = [
        "camera_view_unchanged",
        "crop_unchanged",
        "perspective_unchanged",
        "image_scale_unchanged",
        "road_geometry_unchanged",
        "image_borders_unchanged",
        "no_outpainting",
        "no_zoom_or_reframe",
    ]

    for k in hard_geometry_keys:
        if geometry_checks.get(k) is False:
            add_failure(parsed, "geometry_hard_fail", f"一票否决：视角/裁切/比例/几何检查未通过：{k}", hard=True)

    # V27：额外的“原图是否被放大/缩小/扩图/边界补全”专项审查。
    # 这些字段只要触发，就按真正一票否决处理，防止 VLM 在 score_notes 里说“几何一致”但肉眼仍能看到扩图或缩放。
    strict_geometry_false_keys = [
        "same_visible_area_as_original",
        "no_zoom_in",
        "no_zoom_out",
        "no_scale_change",
        "no_crop_loss",
        "no_border_expansion",
        "no_new_edge_content",
        "border_truncated_objects_same",
        "no_floating_fixed_objects",
    ]
    for k in strict_geometry_false_keys:
        if geometry_change.get(k) is False:
            add_failure(parsed, "geometry_hard_fail", f"一票否决：严格视角/缩放/扩图专项检查未通过：{k}", hard=True)

    strict_geometry_true_keys = [
        "apparent_zoom_or_scale_changed",
        "apparent_outpainting_or_border_extension",
        "apparent_original_shrunk_or_expanded",
    ]
    for k in strict_geometry_true_keys:
        if geometry_change.get(k) is True:
            add_failure(parsed, "geometry_hard_fail", f"一票否决：检测到原图视角/缩放/扩图问题：{k}", hard=True)

    if parsed["fixed_vpr_score"] < FIXED_MIN_FOR_CANDIDATE:
        add_failure(parsed, "fixed_vpr_score_low", f"固定识别物保护分低于 {FIXED_MIN_FOR_CANDIDATE}。", hard=False)

    if parsed["geometry_score"] < GEOMETRY_MIN_FOR_CANDIDATE:
        add_failure(parsed, "geometry_score_low", f"视角、裁切、比例或几何保持分低于 {GEOMETRY_MIN_FOR_CANDIDATE}。", hard=False)

    if parsed["water_depth_score"] < 5:
        add_failure(parsed, "water_effect_poor", "水/积水影响较弱或不协调，仅作为扣分项。", hard=False)

    if parsed["weather_realism_score"] < 4:
        add_failure(parsed, "weather_tone_poor", "天气或反光不协调，仅作为扣分项。", hard=False)

    if weather_mode == "overcast":
        if weather_judgement.get("only_sky_changed") is True:
            add_failure(
                parsed,
                "overcast_only_sky_changed",
                "阴天版本疑似只修改天空，建筑、车辆、路面或水面仍保留晴天光照，仅作为扣分项。",
                hard=False,
            )

        if weather_judgement.get("global_lighting_matches_overcast") is False:
            add_failure(
                parsed,
                "overcast_global_lighting_inconsistent",
                "阴天版本全图光照不一致，建筑、车辆、树木、路面或水面没有同步变成阴天光照，仅作为扣分项。",
                hard=False,
            )

        if weather_judgement.get("sunlight_removed_from_all_surfaces") is False:
            add_failure(
                parsed,
                "sunlight_not_removed_from_all_surfaces",
                "阴天版本仍保留晴天太阳光、暖色高光、硬阴影或强反光，仅作为扣分项。",
                hard=False,
            )

        if weather_judgement.get("water_reflection_matches_weather") is False:
            add_failure(
                parsed,
                "water_reflection_weather_mismatch",
                "水面反光与阴天天气不匹配，可能仍像晴天强镜面反光，仅作为扣分项。",
                hard=False,
            )

        if weather_judgement.get("too_sunny") is True:
            add_failure(
                parsed,
                "overcast_too_sunny",
                "阴天版本仍有明显晴天感、太阳光、高光或硬阴影，仅作为扣分项。",
                hard=False,
            )

        if weather_judgement.get("too_dark_or_obscuring_landmarks") is True:
            add_failure(
                parsed,
                "overcast_obscures_landmarks",
                "阴天、雨雾或压暗效果遮挡固定识别物，需要扣分；若明显遮挡建筑、招牌、路牌则可能构成固定物问题。",
                hard=False,
            )

    if parsed["dynamic_object_naturalness_score"] < 2:
        add_failure(parsed, "dynamic_object_error", "动态物体自然性不足，仅作为扣分项，不一票否决。", hard=False)

    if dynamic_checks.get("natural_appearance") is False:
        add_failure(parsed, "dynamic_object_error", "动态物体外观不自然，仅作为扣分项。", hard=False)

    # V27：负面证据优先复核。
    # 如果 local_audit / score_notes / top_problems 等文本已经明确写出“边界扩图、原图没有的新树/新建筑、截断物被补全”，
    # 即使 geometry_change_judgement 误判为全通过，也强制转为一票否决，防止 98 分但实际扩图的结果被保存。
    force_hard_fail_from_text_findings(parsed)

    repair_empty_scores_from_boolean_checks(parsed)

    # V30：水深/天气语义门槛复核。即使 VLM 给高分，只要文字证据显示
    # “中/重度斑马线仍清晰可见”或“非阴天像乌云阴天”，也强制降分并阻止正式保存。
    enforce_semantic_quality_gates(parsed, level_name, weather_mode)

    true_hard_fail = has_true_hard_fail(parsed)

    parsed["true_hard_fail"] = bool(true_hard_fail)
    parsed["candidate_eligible"] = bool(not true_hard_fail)
    parsed["water_gate_min_score"] = water_min_score(level_name)
    parsed["water_gate_pass"] = bool(water_gate_pass_eval(parsed, level_name))
    parsed["weather_gate_min_score"] = weather_min_score(weather_mode)
    parsed["weather_gate_pass"] = bool(weather_gate_pass_eval(parsed, weather_mode))
    parsed["dataset_save_preferred"] = bool(parsed["candidate_eligible"] and parsed["water_gate_pass"] and parsed["weather_gate_pass"])

    if parsed["candidate_eligible"] and not parsed["water_gate_pass"]:
        add_failure(
            parsed,
            "water_below_dataset_gate",
            f"水深分 {parsed.get('water_depth_score')}/15 低于最终保存门槛 {water_min_score(level_name)}/15，仅作为备用候选。",
            hard=False,
        )

    if parsed["candidate_eligible"] and not parsed.get("weather_gate_pass"):
        add_failure(parsed, "weather_below_dataset_gate", f"天气分 {parsed.get('weather_realism_score')}/10 或天气语义未达到最终保存门槛 {weather_min_score(weather_mode)}/10，仅作为备用候选。", hard=False)

    parsed["code_pass"] = None
    parsed["final_pass"] = None
    parsed["pass"] = None
    parsed["pass_conflict"] = False

    if parsed["candidate_eligible"] and parsed["water_gate_pass"] and parsed["weather_gate_pass"]:
        parsed["candidate_conclusion_zh"] = (
            "无真正一票否决，且同时达到水深门槛和天气门槛，可作为正式保存优先候选。"
        )
    elif parsed["candidate_eligible"]:
        parsed["candidate_conclusion_zh"] = (
            "无真正一票否决，但水深或天气未达到最终保存门槛；仅作为备用显示候选，不保存正式数据集。"
        )
    else:
        parsed["candidate_conclusion_zh"] = (
            "存在真正一票否决，不进入正式候选池；仅可作为失败样本或显示参考。"
        )

    if not parsed.get("retry_prompt_en_short"):
        if true_hard_fail:
            parsed["retry_prompt_en_short"] = (
                "Regenerate from the original image. Keep camera view, crop, scale, perspective, VPR landmarks, Chinese text without rewriting, road geometry, and image borders unchanged."
            )
        else:
            if water_status_from_eval(parsed, level_name) == "too_shallow":
                parsed["retry_prompt_en_short"] = level_water_target_en(level_name)
            else:
                parsed["retry_prompt_en_short"] = (
                    "Keep all VPR landmarks and camera geometry unchanged; generate another independent candidate with the same target water level and coherent target weather lighting."
                )

    if not parsed.get("retry_prompt_zh_short"):
        if true_hard_fail:
            parsed["retry_prompt_zh_short"] = (
                "从原图重新生成，保持视角、裁切、比例、透视、VPR固定物、中文文字不改写、道路几何和图像边界不变。"
            )
        else:
            if water_status_from_eval(parsed, level_name) == "too_shallow":
                parsed["retry_prompt_zh_short"] = level_water_target_zh(level_name)
            else:
                parsed["retry_prompt_zh_short"] = (
                    "固定物和视角已可用，从原图再生成一个满足同等级水深和同等级天气光照的独立候选。"
                )

    parsed["level_name"] = level_name
    parsed["weather_mode"] = weather_mode
    parsed["adaptive_audit_regions"] = regions
    parsed["adaptive_audit_region_summary_zh"] = region_summary
    parsed["adaptive_audit_crop_paths"] = [c["path"] for c in crop_paths]
    parsed["adaptive_audit_region_raw"] = region_raw

    print_step(
        f"{chinese_name}-{weather_name}：质检完成，candidate_eligible={parsed.get('candidate_eligible')}，"
        f"true_hard_fail={parsed.get('true_hard_fail')}，water_gate={parsed.get('water_gate_pass')}，"
        f"weather_gate={parsed.get('weather_gate_pass')}，"
        f"score={parsed.get('score')}，fixed={parsed.get('fixed_vpr_score')}，"
        f"geometry={parsed.get('geometry_score')}，water={parsed.get('water_depth_score')}，"
        f"weather={parsed.get('weather_realism_score')}"
    )

    return parsed, text, raw


def format_eval_report_zh(eval_json):
    return (
        "二、图像检验情况\n"
        f"1. 是否存在真正一票否决：{eval_json.get('true_hard_fail')}\n"
        f"2. 是否进入候选池：{eval_json.get('candidate_eligible')}\n"
        f"3. 是否达到水深保存门槛：{eval_json.get('water_gate_pass')}，门槛={eval_json.get('water_gate_min_score')}/15\n"
        f"4. 是否达到天气保存门槛：{eval_json.get('weather_gate_pass')}，门槛={eval_json.get('weather_gate_min_score')}/10\n"
        f"5. 是否为正式保存优先候选：{eval_json.get('dataset_save_preferred')}\n"
        f"5. 失败类型：{eval_json.get('failure_type')}\n"
        f"6. 一票否决原因：{eval_json.get('hard_fail_reasons')}\n"
        f"7. 一般失败原因：{eval_json.get('failure_reasons')}\n"
        f"8. 主要问题：{eval_json.get('top_problems')}\n"
        f"9. 等级判断：{format_json(eval_json.get('level_judgement', {}))}\n"
        f"10. 天气判断：{format_json(eval_json.get('weather_judgement', {}))}\n"
        f"11. 视角/缩放/扩图专项判断：{format_json(eval_json.get('geometry_change_judgement', {}))}\n"
        f"12. V27负面证据文本复核：{format_json(eval_json.get('negative_evidence_hard_review', {}))}\n"
        f"13. 局部审查：{format_json(eval_json.get('local_audit', []))}\n\n"
        "三、得分情况\n"
        f"- 固定识别物保护分：{eval_json.get('fixed_vpr_score')}/40\n"
        f"- 视角/几何保持分：{eval_json.get('geometry_score')}/30\n"
        f"- 水深梯度分：{eval_json.get('water_depth_score')}/15\n"
        f"- 水深保存门槛：{eval_json.get('water_gate_min_score')}/15\n"
        f"- 天气真实感分：{eval_json.get('weather_realism_score')}/10\n"
        f"- 动态物体自然性分：{eval_json.get('dynamic_object_naturalness_score')}/5\n"
        f"- 总分：{eval_json.get('score')}/100\n"
        f"- 各项说明：{format_json(eval_json.get('score_notes', {}))}\n\n"
        "四、下一轮语义修正建议\n"
        f"- 英文短修正：{eval_json.get('retry_prompt_en_short') or '无'}\n"
        f"- 中文短修正：{eval_json.get('retry_prompt_zh_short') or '无'}\n\n"
        "五、候选结论\n"
        f"- 候选资格：{eval_json.get('candidate_eligible')}\n"
        f"- 水深门槛：{eval_json.get('water_gate_pass')}\n"
        f"- 天气门槛：{eval_json.get('weather_gate_pass')}\n"
        f"- 结论：{eval_json.get('candidate_conclusion_zh')}\n"
    )


# =========================================================
# 9. V27 路由与重试 Prompt
# =========================================================
def is_image_edit_api_failure(eval_json):
    """API/网络失败没有生成候选图，不属于 VPR/几何一票否决。"""
    if not eval_json:
        return False
    failure_types = set(ensure_list(eval_json.get("failure_type", [])))
    return bool(failure_types & {"image_edit_failed", "image_edit_api_failed", "retryable_image_edit_api_error"})


def previous_prompt_or_base(eval_json, level_name, weather_mode):
    if eval_json and eval_json.get("previous_prompt_en"):
        return str(eval_json.get("previous_prompt_en"))
    return build_fixed_base_prompt(level_name, weather_mode)


def decide_retry_route(eval_json):
    if not eval_json:
        return "fresh_regenerate_vpr_locked", "没有上一轮质检结果，直接从原图生成。"

    level_name = eval_json.get("level_name", "light")

    if is_image_edit_api_failure(eval_json):
        return (
            "retry_same_prompt_after_api_error",
            "上一轮是图像编辑接口/网络失败，没有生成图像；不进入VPR/水深/天气纠错，直接使用同一提示词重试。",
        )

    if has_true_hard_fail(eval_json):
        return (
            "fresh_regenerate_vpr_locked",
            "存在真正一票否决：建筑/招牌/固定VPR物体/视角/裁切/透视/边界失败；回原图使用保守道路积水修图重生成。",
        )

    water_status = water_status_from_eval(eval_json, level_name)

    if water_status == "too_shallow":
        return (
            "atomic_fix_water_stronger_on_previous",
            "无真正一票否决，但水位不足或水面不连续；在上一轮结果图上只加强水面。",
        )

    if water_status == "too_deep":
        return (
            "atomic_fix_water_weaker_on_previous",
            "无真正一票否决，但水位偏深；在上一轮结果图上只降低水面。",
        )

    # V27：如果没有一票否决、水深也达标，但候选未通过，才按天气/动态问题进入原子修正。
    # 如果 candidate_eligible=True，主流程已经合格即停，不会走到这里。
    if weather_error_only(eval_json):
        return (
            "atomic_fix_weather_on_previous",
            "无真正一票否决且水深达标，但天气/阴天光照不一致；在上一轮结果图上只修天气光照。",
        )

    if not weather_gate_pass_eval(eval_json, eval_json.get("weather_mode", "overcast")):
        return (
            "fresh_regenerate_vpr_locked",
            "无真正一票否决且水深达标，但天气版本未达到保存门槛；从原图重新生成，避免继续放大天气偏差。",
        )

    if dynamic_error_only(eval_json):
        return (
            "atomic_fix_dynamic_on_previous",
            "无真正一票否决且水深达标，但动态物体或水面交互不自然；在上一轮结果图上只修动态物体接触关系。",
        )

    # V27：无真正一票否决且水深门槛通过，即认为当前候选可用，主流程会立即保存并停止。
    return (
        "accept_current_candidate",
        "无真正一票否决且水深达到保存门槛；当前候选直接保存，不再继续生成。",
    )

def build_vpr_geometry_retry_prompt(eval_json, level_name, weather_mode):
    """
    V27：几何/VPR硬失败后的保守重试 Prompt。
    经验结论：上一轮若出现扩图、缩放、边界补全，不能继续要求“灾难级完整重绘”。
    因此第2/3轮改为 same-photo conservative retouch：只在同一张照片上做道路积水和轻量阴天，不追求戏剧化。
    """
    specific = summarize_specific_problem(eval_json, "fresh_regenerate_vpr_locked")

    if level_name == "light":
        conservative_water = (
            "Add LIGHT flooding only on the existing road and low-lying ground: a real thin connected shallow water sheet, not merely wet asphalt or isolated damp patches. "
            "Connect small puddles around crosswalks, curb-adjacent areas, low-lying road areas, and tire-contact zones. "
            "Keep curb tops, zebra stripes, lane markings, wheel outlines, wheel hubs, and most road texture visible; do not submerge half of a wheel."
        )
    elif level_name == "moderate":
        conservative_water = (
            "Add MODERATE flooding only on the existing road surface: continuous opaque muddy water clearly deeper than light and clearly shallower than severe. "
            "Avoid large dry gaps or disconnected puddles. Make zebra crossing stripes no longer clearly visible, make most visible vehicle tires largely submerged, and cover curb edges, guardrail bases, pole bases, and low road markings. "
            "Keep water below vehicle door middles and below windows. Do not change any object geometry or vehicle identity."
        )
    else:
        conservative_water = (
            "Add SEVERE flooding only on the existing road surface and immediate low-lying curb area: continuous deep muddy water clearly deeper than moderate and the strongest of the three levels. "
            "Zebra crossing stripes should not remain visible, visible vehicle tires should be submerged, and curb edges, low road markings, and foreground road texture should be hidden under water. "
            "Do not make it merely wet asphalt, shallow puddles, or moderate flooding. "
            "Achieve water depth through road-surface water and lower-object occlusion only, without changing borders, vehicles, buildings, poles, signs, or visible area."
        )

    if weather_mode == "overcast":
        if level_name == "light":
            conservative_weather = (
                "Apply a clearly visible but geometry-safe light overcast retouch: light gray cloudy sky, cooler diffuse lighting, "
                "reduced sunny highlights, no hard shadows, and softer wet reflections across buildings, vehicles, trees, pavement, and floodwater. "
                "Keep the scene natural and relatively bright. Do not reconstruct buildings, vehicles, signs, trees, or borders."
            )
        elif level_name == "moderate":
            conservative_weather = (
                "Apply a clearly visible but geometry-safe moderate overcast retouch: thicker gray cloudy sky, cooler and darker global diffuse lighting, "
                "no warm sunlight, no hard shadows, and reduced strong reflections across buildings, vehicles, trees, pavement, and floodwater. "
                "The result must look more overcast than the non-overcast version, but must not repaint or reconstruct buildings, vehicles, signs, trees, or borders."
            )
        else:
            conservative_weather = (
                "Apply a clearly visible but geometry-safe severe overcast / heavy-rain-afterward retouch: dark gray heavily cloudy sky, cooler and darker humid lighting, "
                "rain streaks or rain mist only if landmarks remain clear, reduced-visibility feeling only without obscuring VPR anchors, "
                "no sunny highlights, no warm direct sunlight, no hard shadows, and no bright mirror-like water reflections. "
                "The result must look obviously overcast, wet, cold, and humid, but do not create a cinematic storm scene and do not reconstruct buildings, vehicles, signs, trees, or borders."
            )
    else:
        conservative_weather = (
            "Keep a geometry-safe NON-OVERCAST look by preserving the original natural daylight and original sky style as much as possible. "
            "Do not replace the sky, do not create dark blue clouds, black storm clouds, thunderstorm atmosphere, heavy rain haze, gloomy overcast lighting, or dramatic post-storm lighting. "
            "Do not make the scene darker, colder, bluer, gloomier, or more stormy than the original image. Only add floodwater and wetness; do not perform a weather transformation."
        )

    prompt = f"""
1. PREVIOUS FAILURE CONSTRAINT FIRST
   1.1 The previous candidate failed because it changed the original visible area, crop, scale, borders, or fixed VPR landmarks.
   1.2 Specifically avoid this problem: {specific}.
   1.3 Regenerate from the original image only. Do not use or imitate the failed candidate.

2. SAME-PHOTO CONSERVATIVE RETOUCH MODE
   2.1 This attempt must look like the exact same original photo with only road-water and lighting retouch.
   2.2 Do not make a new flood-disaster scene. Do not make the scene more cinematic, wider, closer, farther, or more complete.
   2.3 Preserve the original visible area exactly. The image must not look zoomed in, zoomed out, shrunk, enlarged, pulled back, pushed in, reframed, extended, or outpainted.

3. ABSOLUTE CAMERA, BORDER, AND LANDMARK LOCK
   3.1 Preserve the exact original camera view, crop, scale, perspective, road geometry, image borders, and all edge-truncated objects.
   3.2 Do not add new edge content, new trees, new cars, new buildings, new poles, new road signs, new traffic signs, new structures, or any new border objects.
   3.3 Do not complete, extend, repair, redraw, sharpen, translate, or rewrite any building, facade, window, balcony, shop sign, original Chinese sign glyph texture, road sign, traffic sign, pole, guardrail, curb, road boundary, or tree trunk.

4. ALLOWED FLOOD EDIT ONLY
   4.1 {conservative_water}
   4.2 Floodwater may cover low road markings, curb edges, and lower tire contact areas, but it must not change the count, position, shape, identity, or color of vehicles.
   4.3 Floodwater must not alter buildings, signs, poles, trees, road borders, image borders, or edge-truncated objects.

5. WEATHER EDIT
   5.1 {conservative_weather}
   5.2 For overcast versions, make lighting coherent across sky, buildings, vehicles, trees, pavement, and water, but keep the retouch conservative.

6. PRIORITY RULE
   6.1 Geometry preservation is higher priority than flood intensity and weather intensity.
   6.2 If any flood or weather effect risks changing crop, scale, perspective, borders, fixed landmarks, or the visible area, weaken that effect and preserve the original photo first.
"""
    return enforce_editor_prompt_policy(prompt, level_name, weather_mode)


def build_atomic_water_retry_prompt(eval_json, level_name, weather_mode, stronger=True):
    specific = summarize_specific_problem(eval_json, "atomic_fix_water_stronger_on_previous" if stronger else "atomic_fix_water_weaker_on_previous")

    if stronger:
        if level_name == "light":
            action = (
                "raise the result to LIGHT flooding only: create a thin connected shallow water sheet on the road, "
                "connect small puddles around crosswalks, curb-adjacent areas, and tire contact zones; keep most markings, curbs, and wheels visible"
            )
        elif level_name == "moderate":
            action = (
                "raise the result to MODERATE flooding, clearly deeper than light: continuous opaque muddy water with no large dry gaps, "
                "make zebra crossing stripes no longer clearly visible, make most visible vehicle tires largely submerged, and hide curb edges, guardrail bases, pole bases, and low road markings"
            )
        else:
            action = (
                "raise the result to SEVERE flooding, clearly deeper than moderate: continuous deep muddy water, "
                "make zebra crossing stripes not remain visible, submerge visible vehicle tires, and hide curb edges, low road markings, and foreground road texture under water; "
                "do not leave it as moderate flooding, shallow puddles, wet asphalt, or a clearly visible crosswalk"
            )
    else:
        action = "make it shallower and closer to the target level while keeping continuity, without creating dry-road gaps"

    prompt = f"""
1. PREVIOUS FAILURE CONSTRAINT FIRST
   1.1 The previous candidate preserved the camera view and fixed VPR landmarks, but the floodwater level or continuity was wrong.
   1.2 Specifically fix this water problem: {specific}.
   1.3 This is a water-depth correction only, not full scene regeneration.

2. INPUT ROLE
   2.1 Edit Image A only. Image A is the previous generated result.
   2.2 Use Image B only as the original geometry and fixed-landmark reference.

3. ALLOWED EDIT
   3.1 Modify only the road-surface floodwater: {action}.
   3.2 Improve water contact around tire contact zones, curb edges, crosswalks, low road markings, and low-lying road areas only.
   3.3 The three water levels must be visually ordered as light < moderate < severe. Do not make severe look like moderate or light.

4. STRICTLY UNCHANGED
   4.1 Do not change camera view, crop, scale, perspective, image borders, buildings, facades, signs, original Chinese sign glyph textures, traffic signs, poles, guardrails, curbs geometry, trees, vehicles, road boundaries, or weather style.
   4.2 Do not add new objects, do not expand borders, and do not repaint fixed VPR landmarks.
   4.3 Apart from the specified water-depth correction, everything else must remain unchanged.
"""
    return enforce_editor_prompt_policy(prompt, level_name, weather_mode)


def build_atomic_weather_retry_prompt(eval_json, level_name, weather_mode):
    specific = summarize_specific_problem(eval_json, "atomic_fix_weather_on_previous")

    if weather_mode == "non_overcast":
        prompt = f"""
1. PREVIOUS FAILURE CONSTRAINT FIRST
   1.1 The previous candidate should remain a NON-OVERCAST version.
   1.2 Specifically avoid this weather problem: {specific}.

2. INPUT ROLE
   2.1 Edit Image A only. Image A is the previous generated result.
   2.2 Use Image B only as the original sky, original weather, original geometry, and fixed-landmark reference.

3. ALLOWED EDIT
   3.1 Do not edit the sky or weather.
   3.2 Restore the original sky appearance from Image B as much as possible.
   3.3 Keep the same cloud layout, sky color, brightness, contrast, and natural daylight style as Image B.
   3.4 Only preserve the current floodwater result; do not perform any weather transformation.

4. STRICTLY UNCHANGED
   4.1 Do not change floodwater depth, camera view, crop, perspective, image borders, buildings, signs, vehicles, road geometry, or fixed VPR landmarks.
   4.2 Do not replace, darken, brighten, recolor, clean up, stylize, or reconstruct the sky.
"""
        return enforce_editor_prompt_policy(prompt, level_name, weather_mode)

    weather_action = """
3. ALLOWED EDIT
   3.1 Modify only the weather and lighting.
   3.2 Make the sky, buildings, vehicles, trees, road surface, and floodwater all match coherent overcast diffuse lighting.
   3.3 Remove sunny highlights, warm direct sunlight, hard shadows, and strong mirror-like reflections.
"""

    prompt = f"""
1. PREVIOUS FAILURE CONSTRAINT FIRST
   1.1 The previous candidate preserved the scene structure, but the target overcast weather style was not correct.
   1.2 Specifically fix this weather problem: {specific}.

2. INPUT ROLE
   2.1 Edit Image A only. Image A is the previous generated result.
   2.2 Use Image B only as the original geometry and fixed-landmark reference.

{weather_action}

4. STRICTLY UNCHANGED
   4.1 Do not change floodwater depth, camera view, crop, perspective, image borders, buildings, signs, vehicles, road geometry, or fixed VPR landmarks.
   4.2 Apart from the specified overcast-weather correction, everything else must remain unchanged.
"""
    return enforce_editor_prompt_policy(prompt, level_name, weather_mode)


def build_atomic_dynamic_retry_prompt(eval_json, level_name, weather_mode):
    specific = summarize_specific_problem(eval_json, "atomic_fix_dynamic_on_previous")
    prompt = f"""
1. PREVIOUS FAILURE CONSTRAINT FIRST
   1.1 The previous candidate preserved the camera view and fixed VPR landmarks, but the interaction between dynamic objects and floodwater was unnatural.
   1.2 Specifically fix this dynamic-water problem: {specific}.

2. INPUT ROLE
   2.1 Edit Image A only. Image A is the previous generated result.
   2.2 Use Image B only as the original geometry and fixed-landmark reference.

3. ALLOWED EDIT
   3.1 Modify only water contact, wetness, reflections, and low-level partial submersion around vehicles, riders, bicycles, or pedestrians.

4. STRICTLY UNCHANGED
   4.1 Do not change camera view, crop, perspective, image borders, buildings, signs, road geometry, fixed VPR landmarks, or the main count, position, identity, shape, and color of vehicles.
   4.2 Apart from the specified dynamic-water interaction correction, everything else must remain unchanged.
"""
    return enforce_editor_prompt_policy(prompt, level_name, weather_mode)


def build_route_retry_prompt(route_name, eval_json, level_name, weather_mode, analysis):
    if route_name == "retry_same_prompt_after_api_error":
        route_zh = "API/网络失败 → 同提示词直接重试"
        route_prompt = previous_prompt_or_base(eval_json, level_name, weather_mode)

    elif route_name == "fresh_regenerate_vpr_locked":
        route_zh = "真正一票否决 → 回原图保守重生成"
        route_prompt = build_vpr_geometry_retry_prompt(eval_json, level_name, weather_mode)

    elif route_name == "atomic_fix_water_stronger_on_previous":
        route_zh = "水深不足 → 上一轮结果图上只加强水面"
        route_prompt = build_atomic_water_retry_prompt(eval_json, level_name, weather_mode, stronger=True)

    elif route_name == "atomic_fix_water_weaker_on_previous":
        route_zh = "水深偏深 → 上一轮结果图上只降低水面"
        route_prompt = build_atomic_water_retry_prompt(eval_json, level_name, weather_mode, stronger=False)

    elif route_name == "atomic_fix_weather_on_previous":
        route_zh = "天气不一致 → 上一轮结果图上只修天气光照"
        route_prompt = build_atomic_weather_retry_prompt(eval_json, level_name, weather_mode)

    elif route_name == "atomic_fix_dynamic_on_previous":
        route_zh = "动态物体不自然 → 上一轮结果图上只修水面交互"
        route_prompt = build_atomic_dynamic_retry_prompt(eval_json, level_name, weather_mode)

    elif route_name == "accept_current_candidate":
        route_zh = "当前候选已合格 → 不再生成"
        route_prompt = previous_prompt_or_base(eval_json, level_name, weather_mode)

    else:
        route_zh = "兜底 → 回原图生成"
        route_prompt = build_fixed_base_prompt(level_name, weather_mode)

    route_log = {
        "重试路线": route_name,
        "重试路线中文": route_zh,
        "具体错误摘要": summarize_specific_problem(eval_json, route_name),
        "水深门槛": f"{water_min_score(level_name)}/15",
        "提示词长度": len(route_prompt),
        "实际英文提示词": route_prompt,
    }

    return route_prompt, route_zh, route_log


# =========================================================
# 10. metadata / 保存# =========================================================
# 10. metadata / 保存
# =========================================================
def save_metadata_json(image_id, original_path, generated_items, analysis_json):
    meta = {
        "image_id": image_id,
        "created_at": now_str(),
        "original_path": original_path,
        "raw_original_path": getattr(copy_original_to_dataset, "last_raw_path", None),
        "image_preprocess": getattr(copy_original_to_dataset, "last_preprocess_info", None),
        "models": {
            "planner": PLANNER_MODEL,
            "vlm": VLM_MODEL,
            "image_edit": IMAGE_EDIT_MODEL,
        },
        "config": {
            "max_retries": MAX_RETRIES,
            "pass_score_threshold": PASS_SCORE_THRESHOLD,
            "image_output_size": IMAGE_OUTPUT_SIZE,
            "editor_working_max_long_edge": EDITOR_WORKING_MAX_LONG_EDGE,
            "editor_working_min_long_edge": EDITOR_WORKING_MIN_LONG_EDGE,
            "editor_working_max_pixels": EDITOR_WORKING_MAX_PIXELS,
            "editor_working_size_multiple": EDITOR_WORKING_SIZE_MULTIPLE,
            "editor_prompt_max_chars": EDITOR_PROMPT_MAX_CHARS,
            "use_planner_model": USE_PLANNER_MODEL,
            "use_vlm_region_selector": USE_VLM_REGION_SELECTOR,
            "use_reference_image_in_retry": USE_REFERENCE_IMAGE_IN_RETRY,
            "water_min_for_dataset": WATER_MIN_FOR_DATASET,
            "weather_min_for_dataset": WEATHER_MIN_FOR_DATASET,
            "final_selection_policy": (
                "V30：每个版本最多生成3轮；无一票否决且同时达到水深门槛和天气门槛则合格即停；"
                "几何硬失败后回原图保守重生成；先过滤真正一票否决候选，"
                "再优先选择同时达到水深和天气门槛的候选；不达门槛只显示备用候选，不保存正式数据集。"
            ),
            "true_hard_fail_policy": (
                "真正一票否决仅包括VPR固定识别物明显改变、视角/裁切/比例/几何/边界改变、中文文字改写/新增/替换。"
                "动态物体、水深、天气仅作为打分项。"
            ),
            "water_policy": (
                "水深不是一票否决项，但最终保存有门槛：light>=11，moderate>=13，severe>=13；"
                "轻度必须有连通浅层积水，中度必须有连续浑浊道路水面。"
            ),
            "weather_policy": (
                "阴天不是只改天空；阴天版本必须让天空、建筑、车辆、树木、路面、水面反光和整体色调全部符合阴天光照。"
                "轻度阴天为浅灰柔和，中度阴天为厚云更暗更冷，重度阴天为深灰暴雨/雨雾氛围，但不得遮挡VPR固定物。"
            ),
        },
        "scene_analysis": analysis_json,
        "generated": generated_items,
    }

    path = os.path.join(DATASET_METADATA_DIR, f"{image_id}.json")

    with open(path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    return path


def save_passed_image(generated_path, image_id, level_name, weather_mode):
    ext = os.path.splitext(generated_path)[1].lower() or ".png"

    dst = os.path.join(
        variant_to_dir(level_name, weather_mode),
        f"{image_id}_{level_name}_{weather_mode}{ext}",
    )

    shutil.copy(generated_path, dst)
    return dst


def save_candidate_image(generated_path, image_id, level_name, weather_mode, attempt, score):
    ext = os.path.splitext(generated_path)[1].lower() or ".png"

    dst = os.path.join(
        CANDIDATE_DIR,
        f"{image_id}_{level_name}_{weather_mode}_attempt{attempt}_score{score}{ext}",
    )

    shutil.copy(generated_path, dst)
    return dst


# =========================================================
# 11. 核心单变体生成逻辑
# =========================================================
def generate_one_variant_blocking(original_dataset_path, image_id, level_name, weather_mode, analysis_json, global_log):
    chinese_name = level_to_chinese(level_name)
    weather_name = weather_mode_to_chinese(weather_mode)

    variant_log = f"\n\n==================== [{chinese_name} - {weather_name}] ====================\n"

    previous_eval = None
    previous_generated_path = None
    attempt_history = []

    for attempt in range(1, MAX_RETRIES + 1):
        print_step(f"{chinese_name}-{weather_name} 第 {attempt}/{MAX_RETRIES} 轮开始")
        variant_log += f"\n[{now_str()}] 第 {attempt}/{MAX_RETRIES} 轮开始\n"

        if attempt == 1:
            editor_prompt = build_fixed_base_prompt(level_name, weather_mode)
            planner_summary_zh = "V27：第1轮不调用Planner/首轮场景识别，直接使用固定短Prompt。"
            planner_log = {
                "是否启用Planner": False,
                "实际策略": "第1轮固定短Prompt，分条表达，原图直接生成。",
                "最终提示词长度": len(editor_prompt),
                "最终英文提示词": editor_prompt,
            }
            retry_route = "initial_fixed_prompt_generation"
            route_reason = "第1轮从原图生成，使用固定短Prompt：视角/固定物锁定 + 目标水深 + 目标天气。"
            input_image_for_edit = original_dataset_path
            reference_image_for_edit = None
            use_reference_edit = False

        else:
            retry_route, route_reason = decide_retry_route(previous_eval)
            editor_prompt, planner_summary_zh, planner_log = build_route_retry_prompt(
                route_name=retry_route,
                eval_json=previous_eval,
                level_name=level_name,
                weather_mode=weather_mode,
                analysis=analysis_json,
            )

            if retry_route == "retry_same_prompt_after_api_error":
                # API/网络失败没有图像质量含义：沿用上一轮完全相同的 base/reference/prompt，不把报错写入提示词。
                input_image_for_edit = (previous_eval or {}).get("previous_input_image_for_edit") or original_dataset_path
                reference_image_for_edit = (previous_eval or {}).get("previous_reference_image_for_edit")
                use_reference_edit = bool((previous_eval or {}).get("previous_use_reference_edit") and reference_image_for_edit)
                time.sleep(IMAGE_EDIT_RETRY_SLEEP)
            elif retry_route in ["fresh_regenerate_vpr_locked"]:
                input_image_for_edit = original_dataset_path
                reference_image_for_edit = None
                use_reference_edit = False
            else:
                input_image_for_edit = previous_generated_path or original_dataset_path
                reference_image_for_edit = original_dataset_path
                use_reference_edit = True

        variant_log += (
            "\n一、此图像输入模型进行处理的提示词\n"
            f"1. 当前执行路线：{retry_route}\n"
            f"2. 路线原因：{route_reason}\n"
            f"3. Planner / Router 中文说明：{planner_summary_zh}\n"
            f"4. Prompt / Router 日志：\n{format_json(planner_log)}\n"
            f"5. 本轮编辑 base 图像：{input_image_for_edit}\n"
            f"6. 本轮参考 reference 图像：{reference_image_for_edit or '无'}\n"
            f"7. 实际发送给图像编辑模型的英文提示词：\n{editor_prompt}\n"
        )

        gen_path = os.path.join(
            TEMP_DIR,
            f"{image_id}_{level_name}_{weather_mode}_attempt{attempt}.png",
        )

        try:
            if use_reference_edit:
                edit_image_with_wan_reference(
                    base_image_path=input_image_for_edit,
                    reference_image_path=reference_image_for_edit,
                    prompt_en=editor_prompt,
                    output_path=gen_path,
                    level_name=level_name,
                    weather_mode=weather_mode,
                )
            else:
                edit_image_with_wan(input_image_for_edit, editor_prompt, gen_path)

            force_match_original_size(gen_path, original_dataset_path)
            variant_log += f"\n[{now_str()}] 图像编辑成功：{gen_path}\n"

        except NonRetryableAPIError as e:
            variant_log += f"\n[{now_str()}] ❌ 不可重试 API 错误：{e}\n"
            return {
                "success": False,
                "image_path": None,
                "display_path": None,
                "score": 0,
                "evaluation": {
                    "candidate_eligible": False,
                    "water_gate_pass": False,
                    "score": 0,
                    "failure_type": ["non_retryable_api_error"],
                    "failure_reasons": [str(e)],
                },
                "attempt_history": attempt_history,
                "log": variant_log,
                "final_prompt_en": editor_prompt,
                "planner_summary_zh": planner_summary_zh,
                "selected_attempt": None,
                "selection_policy": "V27：不可重试 API 错误。",
            }, global_log + variant_log

        except Exception as e:
            variant_log += f"\n[{now_str()}] ❌ 图像编辑失败：{e}\n"

            previous_eval = {
                "level_name": level_name,
                "weather_mode": weather_mode,
                "retry_prompt_en_short": "Regenerate from the original image with camera view, crop, scale, perspective, VPR landmarks, Chinese sign glyphs, image borders, target water level, and target weather lighting unchanged.",
                "failure_type": ["image_edit_failed", "retryable_image_edit_api_error"],
                "failure_reasons": [str(e)],
                "hard_fail_reasons": [],
                "fixed_vpr_score": 0,
                "geometry_score": 0,
                "water_depth_score": 0,
                "weather_realism_score": 0,
                "dynamic_object_naturalness_score": 0,
                "candidate_eligible": False,
                "true_hard_fail": False,
                "water_gate_pass": False,
                "water_gate_min_score": water_min_score(level_name),
                "dataset_save_preferred": False,
                "score": 0,
                "previous_prompt_en": editor_prompt,
                "previous_input_image_for_edit": input_image_for_edit,
                "previous_reference_image_for_edit": reference_image_for_edit,
                "previous_use_reference_edit": use_reference_edit,
                "api_error_not_visual_failure": True,
            }

            attempt_history.append({
                "attempt": attempt,
                "level_name": level_name,
                "weather_mode": weather_mode,
                "route": retry_route,
                "route_reason": route_reason,
                "prompt_en": editor_prompt,
                "planner_summary_zh": planner_summary_zh,
                "planner_log": planner_log,
                "input_image_for_edit": input_image_for_edit,
                "reference_image_for_edit": reference_image_for_edit,
                "temp_image_path": None,
                "candidate_path": None,
                "score": 0,
                "true_hard_fail": False,
                "candidate_eligible": False,
                "water_gate_pass": False,
                "evaluation": previous_eval,
                "error": str(e),
            })

            continue

        try:
            eval_json, review_text, review_raw = evaluate_generated_image(
                original_dataset_path,
                gen_path,
                level_name,
                weather_mode,
                image_id,
                attempt,
            )

        except Exception as e:
            eval_json = {
                "level_name": level_name,
                "weather_mode": weather_mode,
                "vlm_pass": False,
                "code_pass": None,
                "final_pass": None,
                "pass": None,
                "score": 0,
                "failure_type": ["review_failed"],
                "hard_fail_reasons": [],
                "failure_reasons": [str(e)],
                "fixed_vpr_score": 0,
                "geometry_score": 0,
                "water_depth_score": 0,
                "weather_realism_score": 0,
                "dynamic_object_naturalness_score": 0,
                "true_hard_fail": True,
                "candidate_eligible": False,
                "water_gate_pass": False,
                "water_gate_min_score": water_min_score(level_name),
                "dataset_save_preferred": False,
                "retry_prompt_en_short": "Regenerate from the original image with camera view, crop, scale, perspective, VPR landmarks, Chinese sign glyphs, image borders, target water level, and target weather lighting unchanged.",
                "retry_prompt_zh_short": "从原图重新生成，保持视角、裁切、比例、透视、VPR固定物、中文招牌字形、图像边界、目标水深和目标天气光照不变。",
                "candidate_conclusion_zh": "质检过程异常，不进入候选池。",
            }

        eval_json["level_name"] = level_name
        eval_json["weather_mode"] = weather_mode
        score = int(eval_json.get("score", 0) or 0)

        candidate_path = save_candidate_image(
            gen_path,
            image_id,
            level_name,
            weather_mode,
            attempt,
            score,
        )

        candidate_record = {
            "attempt": attempt,
            "level_name": level_name,
            "weather_mode": weather_mode,
            "route": retry_route,
            "route_reason": route_reason,
            "prompt_en": editor_prompt,
            "planner_summary_zh": planner_summary_zh,
            "planner_log": planner_log,
            "input_image_for_edit": input_image_for_edit,
            "reference_image_for_edit": reference_image_for_edit,
            "temp_image_path": gen_path,
            "candidate_path": candidate_path,
            "score": score,
            "vlm_pass": eval_json.get("vlm_pass"),
            "code_pass": eval_json.get("code_pass"),
            "final_pass": eval_json.get("final_pass"),
            "pass_conflict": eval_json.get("pass_conflict"),
            "true_hard_fail": eval_json.get("true_hard_fail"),
            "candidate_eligible": eval_json.get("candidate_eligible"),
            "water_gate_pass": eval_json.get("water_gate_pass"),
            "weather_gate_pass": eval_json.get("weather_gate_pass"),
            "dataset_save_preferred": eval_json.get("dataset_save_preferred"),
            "failure_type": eval_json.get("failure_type"),
            "failure_reasons": eval_json.get("failure_reasons"),
            "hard_fail_reasons": eval_json.get("hard_fail_reasons"),
            "retry_prompt_en_short": eval_json.get("retry_prompt_en_short"),
            "retry_prompt_zh_short": eval_json.get("retry_prompt_zh_short"),
            "evaluation": eval_json,
        }

        attempt_history.append(candidate_record)

        variant_log += "\n" + format_eval_report_zh(eval_json)
        variant_log += f"\n候选图已保存：{candidate_path}\n"

        previous_eval = eval_json
        previous_generated_path = gen_path

        # V30：合格即停。无一票否决且同时达到水深、天气门槛，就立即保存，不再继续抽第二/三轮。
        if EARLY_STOP_ON_WATER_GATE_PASS and eval_json.get("candidate_eligible") and eval_json.get("water_gate_pass") and eval_json.get("weather_gate_pass"):
            final_path = save_passed_image(
                gen_path,
                image_id,
                level_name,
                weather_mode,
            )
            selection_policy = "V30：当前轮无真正一票否决且同时达到水深门槛、天气门槛，立即保存并停止后续生成。"
            variant_log += (
                f"\n[{now_str()}] ✅ V30合格即停：当前 attempt={attempt} 已无真正一票否决，且同时达到水深门槛和天气门槛。\n"
                f"不再继续生成第 {attempt + 1} 轮，避免后续重绘造成视角漂移、扩图或固定物变化。\n"
                f"保存到正式数据集：{final_path}\n"
            )
            return {
                "success": True,
                "image_path": final_path,
                "display_path": gen_path,
                "score": score,
                "evaluation": eval_json,
                "attempt_history": attempt_history,
                "log": variant_log,
                "final_prompt_en": editor_prompt,
                "planner_summary_zh": planner_summary_zh,
                "selected_attempt": attempt,
                "selection_policy": selection_policy,
            }, global_log + variant_log

        next_route, next_reason = decide_retry_route(previous_eval)

        variant_log += (
            f"\n[{now_str()}] 本轮候选生成完成，但尚未达到合格即停条件。\n"
            f"下一轮 V30 路由：{next_route}\n"
            f"路由原因：{next_reason}\n"
            f"下一轮英文修正：{eval_json.get('retry_prompt_en_short')}\n"
            f"下一轮中文修正：{eval_json.get('retry_prompt_zh_short')}\n"
        )

    # V27：如果正常三轮结束后，存在“无真正一票否决但水深不足”的候选，
    # 额外执行一次只加强水面的原子修正。这个额外轮不重生成整图，只修水深，避免把 water_gate=False 的备用图误入库。
    pre_selected_item, pre_has_eligible, pre_has_water_gate = select_best_candidate(attempt_history)
    if (
        EXTRA_WATER_FIX_AFTER_MAX_RETRIES
        and pre_selected_item
        and pre_has_eligible
        and not pre_has_water_gate
        and pre_selected_item.get("temp_image_path")
    ):
        extra_attempt = MAX_RETRIES + 1
        base_eval = pre_selected_item.get("evaluation", {}) or {}
        base_path = pre_selected_item.get("temp_image_path")
        editor_prompt = build_atomic_water_retry_prompt(base_eval, level_name, weather_mode, stronger=True)
        planner_summary_zh = "V27：三轮后无一票否决但水深不足 → 额外执行一次只加强水面的原子修正"
        planner_log = {
            "重试路线": "extra_atomic_fix_water_stronger_after_max_retries",
            "重试路线中文": "三轮后水深不足 → 额外水深原子修正",
            "水深门槛": f"{water_min_score(level_name)}/15",
            "提示词长度": len(editor_prompt),
            "实际英文提示词": editor_prompt,
        }
        extra_gen_path = os.path.join(
            TEMP_DIR,
            f"{image_id}_{level_name}_{weather_mode}_attempt{extra_attempt}_extra_water.png",
        )
        variant_log += (
            f"\n[{now_str()}] ⚠️ V27额外水深修正：三轮后存在无一票否决候选，但水深未达门槛。\n"
            f"额外第 {extra_attempt} 轮只加强水面，不重生成整图。\n"
            "一、此图像输入模型进行处理的提示词\n"
            "1. 当前执行路线：extra_atomic_fix_water_stronger_after_max_retries\n"
            "2. 路线原因：无真正一票否决但水深不足；只在上一轮最佳候选上加强水面。\n"
            f"3. Planner / Router 中文说明：{planner_summary_zh}\n"
            f"4. Prompt / Router 日志：\n{format_json(planner_log)}\n"
            f"5. 本轮编辑 base 图像：{base_path}\n"
            f"6. 本轮参考 reference 图像：{original_dataset_path}\n"
            f"7. 实际发送给图像编辑模型的英文提示词：\n{editor_prompt}\n"
        )
        try:
            if USE_REFERENCE_IMAGE_IN_RETRY:
                edit_image_with_wan_reference(
                    base_image_path=base_path,
                    reference_image_path=original_dataset_path,
                    prompt_en=editor_prompt,
                    output_path=extra_gen_path,
                    level_name=level_name,
                    weather_mode=weather_mode,
                )
            else:
                edit_image_with_wan(base_path, editor_prompt, extra_gen_path)

            force_match_original_size(extra_gen_path, original_dataset_path)
            variant_log += f"\n[{now_str()}] 额外水深修正图像编辑成功：{extra_gen_path}\n"

            extra_eval, extra_review_text, extra_review_raw = evaluate_generated_image(
                original_dataset_path,
                extra_gen_path,
                level_name,
                weather_mode,
                image_id,
                extra_attempt,
            )
            extra_eval["level_name"] = level_name
            extra_eval["weather_mode"] = weather_mode
            extra_score = int(extra_eval.get("score", 0) or 0)
            extra_candidate_path = save_candidate_image(
                extra_gen_path, image_id, level_name, weather_mode, extra_attempt, extra_score
            )
            extra_record = {
                "attempt": extra_attempt,
                "level_name": level_name,
                "weather_mode": weather_mode,
                "route": "extra_atomic_fix_water_stronger_after_max_retries",
                "route_reason": "三轮后无一票否决但水深不足；只加强水面。",
                "prompt_en": editor_prompt,
                "planner_summary_zh": planner_summary_zh,
                "planner_log": planner_log,
                "input_image_for_edit": base_path,
                "reference_image_for_edit": original_dataset_path,
                "temp_image_path": extra_gen_path,
                "candidate_path": extra_candidate_path,
                "score": extra_score,
                "vlm_pass": extra_eval.get("vlm_pass"),
                "code_pass": extra_eval.get("code_pass"),
                "final_pass": extra_eval.get("final_pass"),
                "pass_conflict": extra_eval.get("pass_conflict"),
                "true_hard_fail": extra_eval.get("true_hard_fail"),
                "candidate_eligible": extra_eval.get("candidate_eligible"),
                "water_gate_pass": extra_eval.get("water_gate_pass"),
                "weather_gate_pass": extra_eval.get("weather_gate_pass"),
                "dataset_save_preferred": extra_eval.get("dataset_save_preferred"),
                "failure_type": extra_eval.get("failure_type"),
                "failure_reasons": extra_eval.get("failure_reasons"),
                "hard_fail_reasons": extra_eval.get("hard_fail_reasons"),
                "retry_prompt_en_short": extra_eval.get("retry_prompt_en_short"),
                "retry_prompt_zh_short": extra_eval.get("retry_prompt_zh_short"),
                "evaluation": extra_eval,
            }
            attempt_history.append(extra_record)
            variant_log += "\n" + format_eval_report_zh(extra_eval)
            variant_log += f"\n候选图已保存：{extra_candidate_path}\n"

            if extra_eval.get("candidate_eligible") and extra_eval.get("water_gate_pass") and extra_eval.get("weather_gate_pass"):
                final_path = save_passed_image(extra_gen_path, image_id, level_name, weather_mode)
                selection_policy = "V27：额外水深原子修正后无真正一票否决且达到水深门槛，保存正式数据集。"
                variant_log += (
                    f"\n[{now_str()}] ✅ V27额外水深修正通过：attempt={extra_attempt} 达到水深门槛。\n"
                    f"保存到正式数据集：{final_path}\n"
                )
                return {
                    "success": True,
                    "image_path": final_path,
                    "display_path": extra_gen_path,
                    "score": extra_score,
                    "evaluation": extra_eval,
                    "attempt_history": attempt_history,
                    "log": variant_log,
                    "final_prompt_en": editor_prompt,
                    "planner_summary_zh": planner_summary_zh,
                    "selected_attempt": extra_attempt,
                    "selection_policy": selection_policy,
                }, global_log + variant_log

        except Exception as e:
            variant_log += f"\n[{now_str()}] ⚠️ V27额外水深修正失败：{e}\n"

    selected_item, has_eligible, has_water_gate = select_best_candidate(attempt_history)

    if selected_item:
        selected_eval = selected_item.get("evaluation", {}) or {}
        selected_path = selected_item.get("temp_image_path") or selected_item.get("candidate_path")

        if has_eligible and has_water_gate:
            final_path = save_passed_image(
                selected_path,
                image_id,
                level_name,
                weather_mode,
            )

            selection_line = "✅ V27候选筛选完成：存在无真正一票否决且同时达到水深门槛、天气门槛的候选。"
            selection_policy = "V27：只有无真正一票否决且同时达到水深门槛、天气门槛的候选才能保存正式数据集。"

            variant_log += (
                f"\n[{now_str()}] {selection_line}\n"
                f"最终选择 attempt={selected_item.get('attempt')}，score={selected_item.get('score')}，"
                f"fixed={selected_eval.get('fixed_vpr_score')}，geometry={selected_eval.get('geometry_score')}，"
                f"water={selected_eval.get('water_depth_score')}，weather={selected_eval.get('weather_realism_score')}，"
                f"water_gate={selected_eval.get('water_gate_pass')}，weather_gate={selected_eval.get('weather_gate_pass')}。\n"
                f"保存到正式数据集：{final_path}\n"
            )

            return {
                "success": True,
                "image_path": final_path,
                "display_path": selected_path,
                "score": selected_item.get("score"),
                "evaluation": selected_eval,
                "attempt_history": attempt_history,
                "log": variant_log,
                "final_prompt_en": selected_item.get("prompt_en", ""),
                "planner_summary_zh": selected_item.get("planner_summary_zh", ""),
                "selected_attempt": selected_item.get("attempt"),
                "selection_policy": selection_policy,
            }, global_log + variant_log

        if has_eligible and not has_water_gate:
            selection_line = "⚠️ V27候选筛选完成：存在无真正一票否决候选，但三轮和额外水深修正后仍未达到水深门槛。"
            selection_policy = "V27：water_gate=False 的候选只显示，不保存正式数据集，避免重度标签混入浅水图。"
            variant_log += (
                f"\n[{now_str()}] {selection_line}\n"
                f"仅显示最佳备用候选 attempt={selected_item.get('attempt')}，score={selected_item.get('score')}，"
                f"fixed={selected_eval.get('fixed_vpr_score')}，geometry={selected_eval.get('geometry_score')}，"
                f"water={selected_eval.get('water_depth_score')}，weather={selected_eval.get('weather_realism_score')}，"
                f"water_gate={selected_eval.get('water_gate_pass')}。\n"
                f"不保存到正式数据集。\n"
            )
            return {
                "success": False,
                "image_path": selected_path,
                "display_path": selected_path,
                "score": selected_item.get("score"),
                "evaluation": selected_eval,
                "attempt_history": attempt_history,
                "log": variant_log,
                "final_prompt_en": selected_item.get("prompt_en", ""),
                "planner_summary_zh": selected_item.get("planner_summary_zh", ""),
                "selected_attempt": selected_item.get("attempt"),
                "selection_policy": selection_policy,
            }, global_log + variant_log

        variant_log += (
            f"\n[{now_str()}] ⚠️ V27候选筛选完成：3轮均存在真正一票否决。\n"
            f"仅显示最高分候选 attempt={selected_item.get('attempt')}，score={selected_item.get('score')}，"
            f"但不保存到正式数据集。\n"
        )

        return {
            "success": False,
            "image_path": selected_path,
            "display_path": selected_path,
            "score": selected_item.get("score"),
            "evaluation": selected_eval,
            "attempt_history": attempt_history,
            "log": variant_log,
            "final_prompt_en": selected_item.get("prompt_en", ""),
            "planner_summary_zh": selected_item.get("planner_summary_zh", ""),
            "selected_attempt": selected_item.get("attempt"),
            "selection_policy": "V27：无合格候选，仅显示最高分失败候选。",
        }, global_log + variant_log

    variant_log += f"\n[{now_str()}] ❌ {chinese_name}-{weather_name} 生成失败，没有可显示候选图。\n"

    return {
        "success": False,
        "image_path": None,
        "display_path": None,
        "score": 0,
        "evaluation": {"candidate_eligible": False, "score": 0},
        "attempt_history": attempt_history,
        "log": variant_log,
        "final_prompt_en": "",
        "planner_summary_zh": "",
        "selected_attempt": None,
        "selection_policy": "V27：无候选图。",
    }, global_log + variant_log


# =========================================================
# 12. 运行准备 / 保存
# =========================================================
def default_scene_analysis():
    return {
        "scene_type": "urban street scene",
        "vpr_key_regions": ["buildings", "shop signs", "traffic signs", "road geometry", "image borders"],
        "preserve_objects": ["buildings", "facades", "shop signs", "traffic signs", "road signs", "poles", "guardrails", "curbs", "tree trunks", "road boundaries"],
        "editable_regions": ["road surface", "low-lying ground", "water contact zones around tires"],
        "water_depth_reference_objects": ["vehicle tires", "curbs", "road markings", "pole bases", "guardrail bases"],
        "fixed_landmarks": ["buildings", "facades", "shop signs", "traffic signs", "road signs", "poles", "guardrails", "curbs", "tree trunks", "road boundaries", "image borders"],
        "border_locked_objects": ["left border objects", "right border objects", "top skyline", "bottom road border"],
        "weather_lighting_reference": ["sky", "building facades", "vehicles", "trees", "road surface", "floodwater reflections"],
        "risk_notes": ["camera view may drift", "Chinese sign glyphs may be rewritten", "fixed objects may be redrawn", "overcast may only change the sky", "water may be too shallow"],
        "note": "V27 skips first-round VLM scene analysis and uses this compact default analysis."
    }


def prepare_image_and_analysis(input_image_path):
    if not input_image_path:
        raise ValueError("请先上传图片。")

    image_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8]
    total_start = time.time()
    global_log = make_initial_run_log(image_id)

    original_dataset_path = copy_original_to_dataset(input_image_path, image_id)
    preprocess_info = getattr(copy_original_to_dataset, "last_preprocess_info", None) or {}
    raw_path = getattr(copy_original_to_dataset, "last_raw_path", None)
    global_log += f"原始文件已保存：{raw_path}\n"
    global_log += f"模型编辑工作图已保存：{original_dataset_path}\n"
    global_log += "【图像预处理】\n" + format_json(preprocess_info) + "\n\n"

    analysis_json = default_scene_analysis()
    global_log += "【V27：已跳过首轮VLM场景分析，第一轮直接使用固定短Prompt】\n"
    global_log += format_json(analysis_json) + "\n"

    return image_id, total_start, original_dataset_path, analysis_json, global_log


def save_run_outputs(image_id, original_dataset_path, analysis_json, generated_metadata, global_log, total_start):
    metadata_path = save_metadata_json(
        image_id,
        original_dataset_path,
        generated_metadata,
        analysis_json,
    )

    elapsed = time.time() - total_start

    global_log += f"\n全部任务结束，总耗时 {elapsed:.1f}s\n"
    global_log += f"Metadata：{metadata_path}\n"

    log_path = save_text_log(global_log, prefix=f"run_{image_id}")

    status = f"Metadata 已保存：{metadata_path}\n日志已保存：{log_path}"

    return status, metadata_path, global_log


# =========================================================
# 13. 运行逻辑：单版本 / 全部
# =========================================================
def make_current_outputs(
    old_light_overcast,
    old_light_non_overcast,
    old_moderate_overcast,
    old_moderate_non_overcast,
    old_severe_overcast,
    old_severe_non_overcast,
):
    return {
        "light_overcast": old_light_overcast,
        "light_non_overcast": old_light_non_overcast,
        "moderate_overcast": old_moderate_overcast,
        "moderate_non_overcast": old_moderate_non_overcast,
        "severe_overcast": old_severe_overcast,
        "severe_non_overcast": old_severe_non_overcast,
    }


def make_current_logs(
    old_log_light_overcast,
    old_log_light_non_overcast,
    old_log_moderate_overcast,
    old_log_moderate_non_overcast,
    old_log_severe_overcast,
    old_log_severe_non_overcast,
):
    return {
        "light_overcast": old_log_light_overcast or "",
        "light_non_overcast": old_log_light_non_overcast or "",
        "moderate_overcast": old_log_moderate_overcast or "",
        "moderate_non_overcast": old_log_moderate_non_overcast or "",
        "severe_overcast": old_log_severe_overcast or "",
        "severe_non_overcast": old_log_severe_non_overcast or "",
    }


def log_title_by_key(k):
    return {
        "light_overcast": "轻度阴天日志",
        "light_non_overcast": "轻度非阴天日志",
        "moderate_overcast": "中度阴天日志",
        "moderate_non_overcast": "中度非阴天日志",
        "severe_overcast": "重度阴天日志",
        "severe_non_overcast": "重度非阴天日志",
    }.get(k, "日志")


def format_variant_log_for_display(k, text):
    if not text:
        return f"{log_title_by_key(k)}：暂无日志"
    return f"========== {log_title_by_key(k)} ==========\n\n{text}"


def show_variant_log(log_text, title):
    if not log_text:
        return log_html(f"{title}：暂无日志")
    return log_html(f"========== {title} ==========\n\n{log_text}")


def show_log_light_overcast(log_text):
    return show_variant_log(log_text, "轻度阴天日志")


def show_log_light_non_overcast(log_text):
    return show_variant_log(log_text, "轻度非阴天日志")


def show_log_moderate_overcast(log_text):
    return show_variant_log(log_text, "中度阴天日志")


def show_log_moderate_non_overcast(log_text):
    return show_variant_log(log_text, "中度非阴天日志")


def show_log_severe_overcast(log_text):
    return show_variant_log(log_text, "重度阴天日志")


def show_log_severe_non_overcast(log_text):
    return show_variant_log(log_text, "重度非阴天日志")


def show_log_all(log_text):
    return log_html(log_text or "全部日志：暂无日志")


def make_ui_payload(current, logs, status_msg, metadata_path, log_text, active_key=None, all_log=""):
    if active_key and logs.get(active_key):
        display_log = format_variant_log_for_display(active_key, logs.get(active_key, ""))
    else:
        display_log = log_text or all_log or get_run_status()

    return (
        current["light_overcast"],
        current["light_non_overcast"],
        current["moderate_overcast"],
        current["moderate_non_overcast"],
        current["severe_overcast"],
        current["severe_non_overcast"],

        status_msg,
        metadata_path,
        log_html(display_log),

        current["light_overcast"],
        current["light_non_overcast"],
        current["moderate_overcast"],
        current["moderate_non_overcast"],
        current["severe_overcast"],
        current["severe_non_overcast"],

        logs["light_overcast"],
        logs["light_non_overcast"],
        logs["moderate_overcast"],
        logs["moderate_non_overcast"],
        logs["severe_overcast"],
        logs["severe_non_overcast"],
        all_log or log_text or "",
    )


def run_generate_variant_stream(
    input_image_path,
    target_level,
    target_weather_mode,

    old_light_overcast,
    old_light_non_overcast,
    old_moderate_overcast,
    old_moderate_non_overcast,
    old_severe_overcast,
    old_severe_non_overcast,

    old_log_light_overcast,
    old_log_light_non_overcast,
    old_log_moderate_overcast,
    old_log_moderate_non_overcast,
    old_log_severe_overcast,
    old_log_severe_non_overcast,
    old_log_all,
):
    current = make_current_outputs(
        old_light_overcast,
        old_light_non_overcast,
        old_moderate_overcast,
        old_moderate_non_overcast,
        old_severe_overcast,
        old_severe_non_overcast,
    )

    logs = make_current_logs(
        old_log_light_overcast,
        old_log_light_non_overcast,
        old_log_moderate_overcast,
        old_log_moderate_non_overcast,
        old_log_severe_overcast,
        old_log_severe_non_overcast,
    )

    all_log = old_log_all or ""

    reset_run_status()

    level_name_zh = level_to_chinese(target_level)
    weather_name_zh = weather_mode_to_chinese(target_weather_mode)
    active_key = variant_key(target_level, target_weather_mode)

    if not input_image_path:
        yield make_ui_payload(current, logs, "请先上传图片。", None, get_run_status("暂无日志"), active_key=active_key, all_log=all_log)
        return

    try:
        print_step(f"开始生成：{level_name_zh} - {weather_name_zh}")

        image_id, total_start, original_dataset_path, analysis_json, global_log = prepare_image_and_analysis(input_image_path)

        yield make_ui_payload(
            current,
            logs,
            get_run_status(f"场景分析完成，开始生成 {level_name_zh} - {weather_name_zh}..."),
            None,
            global_log + "\n\n【终端进度】\n" + get_run_status(),
            active_key=active_key,
            all_log=all_log,
        )

        result, global_log = generate_one_variant_blocking(
            original_dataset_path=original_dataset_path,
            image_id=image_id,
            level_name=target_level,
            weather_mode=target_weather_mode,
            analysis_json=analysis_json,
            global_log=global_log,
        )

        current[active_key] = result.get("display_path") or result.get("image_path") or current[active_key]
        logs[active_key] = result.get("log", "")
        all_log = global_log

        generated_metadata = {
            active_key: {
                "success": result.get("success"),
                "image_path": result.get("image_path"),
                "display_path": result.get("display_path"),
                "score": result.get("score"),
                "planner_summary_zh": result.get("planner_summary_zh"),
                "prompt_en": result.get("final_prompt_en"),
                "evaluation": result.get("evaluation"),
                "attempt_history": result.get("attempt_history"),
                "selected_attempt": result.get("selected_attempt"),
                "selection_policy": result.get("selection_policy"),
            }
        }

        status, metadata_path, global_log = save_run_outputs(
            image_id=image_id,
            original_dataset_path=original_dataset_path,
            analysis_json=analysis_json,
            generated_metadata=generated_metadata,
            global_log=global_log,
            total_start=total_start,
        )

        all_log = global_log

        if current[active_key]:
            summary = (
                f"{level_name_zh} - {weather_name_zh} 生成结束。"
                f"score={result.get('score')} success={result.get('success')} "
                f"selected_attempt={result.get('selected_attempt')}\n{status}"
            )
        else:
            summary = (
                f"{level_name_zh} - {weather_name_zh} 没有输出图片。"
                "请查看日志中的图像编辑接口错误。\n"
                f"{status}"
            )

        yield make_ui_payload(
            current,
            logs,
            get_run_status(summary),
            metadata_path,
            global_log + "\n\n【终端进度】\n" + get_run_status(),
            active_key=active_key,
            all_log=all_log,
        )

    except Exception as e:
        msg = f"{level_name_zh} - {weather_name_zh} 生成失败：{e}"
        print_step(msg)
        fail_log = get_run_status(msg) + "\n"
        log_path = save_text_log(fail_log, prefix="run_variant_fail")
        logs[active_key] = fail_log
        yield make_ui_payload(current, logs, get_run_status(msg), log_path, fail_log, active_key=active_key, all_log=all_log)


def run_generate_all_stream(
    input_image_path,

    old_light_overcast,
    old_light_non_overcast,
    old_moderate_overcast,
    old_moderate_non_overcast,
    old_severe_overcast,
    old_severe_non_overcast,

    old_log_light_overcast,
    old_log_light_non_overcast,
    old_log_moderate_overcast,
    old_log_moderate_non_overcast,
    old_log_severe_overcast,
    old_log_severe_non_overcast,
    old_log_all,
):
    current = make_current_outputs(
        old_light_overcast,
        old_light_non_overcast,
        old_moderate_overcast,
        old_moderate_non_overcast,
        old_severe_overcast,
        old_severe_non_overcast,
    )

    logs = make_current_logs(
        old_log_light_overcast,
        old_log_light_non_overcast,
        old_log_moderate_overcast,
        old_log_moderate_non_overcast,
        old_log_severe_overcast,
        old_log_severe_non_overcast,
    )

    all_log = old_log_all or ""

    reset_run_status()

    if not input_image_path:
        yield make_ui_payload(current, logs, "请先上传图片。", None, get_run_status("暂无日志"), all_log=all_log)
        return

    try:
        print_step("开始生成全部等级与天气版本")

        image_id, total_start, original_dataset_path, analysis_json, global_log = prepare_image_and_analysis(input_image_path)
        generated_metadata = {}

        all_log = global_log

        yield make_ui_payload(
            current,
            logs,
            get_run_status("场景分析完成，开始生成全部 6 个版本..."),
            None,
            global_log + "\n\n【终端进度】\n" + get_run_status(),
            all_log=all_log,
        )

        for level_name in LEVELS:
            for weather_mode in WEATHER_MODES:
                level_name_zh = level_to_chinese(level_name)
                weather_name_zh = weather_mode_to_chinese(weather_mode)
                active_key = variant_key(level_name, weather_mode)

                print_step(f"开始生成：{level_name_zh} - {weather_name_zh}")

                yield make_ui_payload(
                    current,
                    logs,
                    get_run_status(f"正在生成 {level_name_zh} - {weather_name_zh}..."),
                    None,
                    global_log + "\n\n【终端进度】\n" + get_run_status(),
                    active_key=active_key,
                    all_log=all_log,
                )

                result, global_log = generate_one_variant_blocking(
                    original_dataset_path=original_dataset_path,
                    image_id=image_id,
                    level_name=level_name,
                    weather_mode=weather_mode,
                    analysis_json=analysis_json,
                    global_log=global_log,
                )

                current[active_key] = result.get("display_path") or result.get("image_path") or current[active_key]
                logs[active_key] = result.get("log", "")
                all_log = global_log

                generated_metadata[active_key] = {
                    "success": result.get("success"),
                    "image_path": result.get("image_path"),
                    "display_path": result.get("display_path"),
                    "score": result.get("score"),
                    "planner_summary_zh": result.get("planner_summary_zh"),
                    "prompt_en": result.get("final_prompt_en"),
                    "evaluation": result.get("evaluation"),
                    "attempt_history": result.get("attempt_history"),
                    "selected_attempt": result.get("selected_attempt"),
                    "selection_policy": result.get("selection_policy"),
                }

                yield make_ui_payload(
                    current,
                    logs,
                    get_run_status(f"{level_name_zh} - {weather_name_zh} 生成结束，继续下一个版本..."),
                    None,
                    global_log + "\n\n【终端进度】\n" + get_run_status(),
                    active_key=active_key,
                    all_log=all_log,
                )

        status, metadata_path, global_log = save_run_outputs(
            image_id=image_id,
            original_dataset_path=original_dataset_path,
            analysis_json=analysis_json,
            generated_metadata=generated_metadata,
            global_log=global_log,
            total_start=total_start,
        )

        all_log = global_log
        summary = "全部等级与天气版本生成结束。\n" + status

        yield make_ui_payload(
            current,
            logs,
            get_run_status(summary),
            metadata_path,
            global_log + "\n\n【终端进度】\n" + get_run_status(),
            all_log=all_log,
        )

    except Exception as e:
        msg = f"全部生成失败：{e}"
        print_step(msg)
        fail_log = get_run_status(msg) + "\n"
        log_path = save_text_log(fail_log, prefix="run_all_fail")
        all_log = fail_log
        yield make_ui_payload(current, logs, get_run_status(msg), log_path, fail_log, all_log=all_log)


def reset_ui():
    return (
        None, None, None, None, None, None,
        "已重置",
        None,
        log_html("暂无日志"),
        None, None, None, None, None, None,
        "", "", "", "", "", "", "",
    )


# =========================================================
# 14. Gradio UI
# =========================================================
IMAGE_PREVIEW_CSS = """
.image-contain img {
    object-fit: contain !important;
}
.image-contain canvas {
    object-fit: contain !important;
}
.image-contain .image-frame {
    object-fit: contain !important;
}
"""

with gr.Blocks(title="FloodEdit-VPR Agent V30 GitHub Ready", css=IMAGE_PREVIEW_CSS) as demo:
    gr.Markdown("# FloodEdit-VPR Agent ")
    gr.Markdown(
        "### 当前版本特点\n"
        f"- Planner 模型：`{PLANNER_MODEL}`\n"
        f"- VLM 模型：`{VLM_MODEL}`\n"
        f"- 图像编辑模型：`{IMAGE_EDIT_MODEL}`\n"
        f"- `USE_PLANNER_MODEL = {USE_PLANNER_MODEL}`\n"
        f"- `USE_VLM_REGION_SELECTOR = {USE_VLM_REGION_SELECTOR}`\n"
        f"- `USE_REFERENCE_IMAGE_IN_RETRY = {USE_REFERENCE_IMAGE_IN_RETRY}`\n"
        f"- `MAX_RETRIES = {MAX_RETRIES}`\n"
        f"- `EDITOR_PROMPT_MAX_CHARS = {EDITOR_PROMPT_MAX_CHARS}`\n"
        f"- `IMAGE_OUTPUT_SIZE = {IMAGE_OUTPUT_SIZE}`\n"
        f"- `WATER_MIN_FOR_DATASET = {WATER_MIN_FOR_DATASET}`\n"
        f"- `WEATHER_MIN_FOR_DATASET = {WEATHER_MIN_FOR_DATASET}`\n"
        f"- `DASHSCOPE_API_KEY = {mask_secret(DASHSCOPE_API_KEY)}`"
    )
    gr.Markdown(
        "### 流程说明\n"
        "上传原图 → 跳过首轮场景分析 → 第1轮固定短Prompt生成 → VLM质检 → "
        "若无一票否决且水深、天气均达标则立即保存停止；否则最多继续到第3轮 → "
        "三轮仍不达标时只输出无一票否决中分数最高的备用候选，不写入正式数据集。\n\n"
        "- 一票否决只针对 VPR 固定物、中文文字改写、视角、裁切、比例、几何、图像边界。\n"
        "- 动态物体、天气不再一票否决，只作为分数项。\n"
        "- 水深不是一票否决，但最终保存有门槛：light>=11，moderate>=13，severe>=13。\n"
        "- 天气不是一票否决，但最终保存有门槛：overcast>=8，non_overcast>=8。\n"
        "- 轻度必须是连通浅层积水；中度必须是连续浑浊道路水面，不能只是湿路或零散水洼。\n"
        "- 阴天不是只改天空，而是天空、建筑、车辆、树木、路面、水面反光和整体色调全部符合阴天光照。\n"
        "- 阴天强度递进：轻度浅灰阴天，中度厚云阴天，重度深灰暴雨/雨雾氛围。\n"
        "- 日志按 6 个版本单独保存，可分别查看。\n"
    )

    state_light_overcast = gr.State(None)
    state_light_non_overcast = gr.State(None)
    state_moderate_overcast = gr.State(None)
    state_moderate_non_overcast = gr.State(None)
    state_severe_overcast = gr.State(None)
    state_severe_non_overcast = gr.State(None)

    state_log_light_overcast = gr.State("")
    state_log_light_non_overcast = gr.State("")
    state_log_moderate_overcast = gr.State("")
    state_log_moderate_non_overcast = gr.State("")
    state_log_severe_overcast = gr.State("")
    state_log_severe_non_overcast = gr.State("")
    state_log_all = gr.State("")

    with gr.Row():
        with gr.Column(scale=1):
            input_img = gr.Image(type="filepath", label="上传原图", height=420, elem_classes=["image-contain"])

            gr.Markdown("### 生成控制")
            with gr.Row():
                btn_light_overcast = gr.Button("轻度阴天", variant="secondary")
                btn_light_non_overcast = gr.Button("轻度非阴天", variant="secondary")
            with gr.Row():
                btn_moderate_overcast = gr.Button("中度阴天", variant="secondary")
                btn_moderate_non_overcast = gr.Button("中度非阴天", variant="secondary")
            with gr.Row():
                btn_severe_overcast = gr.Button("重度阴天", variant="secondary")
                btn_severe_non_overcast = gr.Button("重度非阴天", variant="secondary")

            btn_all = gr.Button("🚀 生成全部", variant="primary")
            reset_btn = gr.Button("🔄 重置")

            status_box = gr.Textbox(label="运行状态", lines=16, interactive=False)
            metadata_file = gr.File(label="Metadata 文件", interactive=False)

        with gr.Column(scale=2):
            gr.Markdown("### 输出图像")
            with gr.Row():
                out_light_overcast = gr.Image(label="轻度 - 阴天版", interactive=False, height=360, elem_classes=["image-contain"])
                out_light_non_overcast = gr.Image(label="轻度 - 非阴天版", interactive=False, height=360, elem_classes=["image-contain"])
            with gr.Row():
                out_moderate_overcast = gr.Image(label="中度 - 阴天版", interactive=False, height=360, elem_classes=["image-contain"])
                out_moderate_non_overcast = gr.Image(label="中度 - 非阴天版", interactive=False, height=360, elem_classes=["image-contain"])
            with gr.Row():
                out_severe_overcast = gr.Image(label="重度 - 阴天版", interactive=False, height=360, elem_classes=["image-contain"])
                out_severe_non_overcast = gr.Image(label="重度 - 非阴天版", interactive=False, height=360, elem_classes=["image-contain"])

            gr.Markdown("### 日志查看")
            with gr.Row():
                btn_log_light_overcast = gr.Button("轻度阴天日志")
                btn_log_light_non_overcast = gr.Button("轻度非阴天日志")
                btn_log_moderate_overcast = gr.Button("中度阴天日志")
            with gr.Row():
                btn_log_moderate_non_overcast = gr.Button("中度非阴天日志")
                btn_log_severe_overcast = gr.Button("重度阴天日志")
                btn_log_severe_non_overcast = gr.Button("重度非阴天日志")
                btn_log_all = gr.Button("全部日志")

            gr.Markdown("### 中文日志")
            log_box = gr.HTML(value=log_html("暂无日志"))

    variant_inputs = [
        input_img,

        state_light_overcast,
        state_light_non_overcast,
        state_moderate_overcast,
        state_moderate_non_overcast,
        state_severe_overcast,
        state_severe_non_overcast,

        state_log_light_overcast,
        state_log_light_non_overcast,
        state_log_moderate_overcast,
        state_log_moderate_non_overcast,
        state_log_severe_overcast,
        state_log_severe_non_overcast,
        state_log_all,
    ]

    variant_outputs = [
        out_light_overcast,
        out_light_non_overcast,
        out_moderate_overcast,
        out_moderate_non_overcast,
        out_severe_overcast,
        out_severe_non_overcast,

        status_box,
        metadata_file,
        log_box,

        state_light_overcast,
        state_light_non_overcast,
        state_moderate_overcast,
        state_moderate_non_overcast,
        state_severe_overcast,
        state_severe_non_overcast,

        state_log_light_overcast,
        state_log_light_non_overcast,
        state_log_moderate_overcast,
        state_log_moderate_non_overcast,
        state_log_severe_overcast,
        state_log_severe_non_overcast,
        state_log_all,
    ]

    def bind_variant_button(button, level_name, weather_mode):
        def _run_variant(
            input_image_path,
            lo,
            lno,
            mo,
            mno,
            so,
            sno,
            log_lo,
            log_lno,
            log_mo,
            log_mno,
            log_so,
            log_sno,
            log_all,
        ):
            yield from run_generate_variant_stream(
                input_image_path,
                level_name,
                weather_mode,
                lo,
                lno,
                mo,
                mno,
                so,
                sno,
                log_lo,
                log_lno,
                log_mo,
                log_mno,
                log_so,
                log_sno,
                log_all,
            )

        button.click(
            fn=_run_variant,
            inputs=variant_inputs,
            outputs=variant_outputs,
        )

    bind_variant_button(btn_light_overcast, "light", "overcast")
    bind_variant_button(btn_light_non_overcast, "light", "non_overcast")
    bind_variant_button(btn_moderate_overcast, "moderate", "overcast")
    bind_variant_button(btn_moderate_non_overcast, "moderate", "non_overcast")
    bind_variant_button(btn_severe_overcast, "severe", "overcast")
    bind_variant_button(btn_severe_non_overcast, "severe", "non_overcast")

    btn_all.click(
        fn=run_generate_all_stream,
        inputs=[
            input_img,

            state_light_overcast,
            state_light_non_overcast,
            state_moderate_overcast,
            state_moderate_non_overcast,
            state_severe_overcast,
            state_severe_non_overcast,

            state_log_light_overcast,
            state_log_light_non_overcast,
            state_log_moderate_overcast,
            state_log_moderate_non_overcast,
            state_log_severe_overcast,
            state_log_severe_non_overcast,
            state_log_all,
        ],
        outputs=variant_outputs,
    )

    reset_btn.click(
        fn=reset_ui,
        outputs=[
            out_light_overcast,
            out_light_non_overcast,
            out_moderate_overcast,
            out_moderate_non_overcast,
            out_severe_overcast,
            out_severe_non_overcast,

            status_box,
            metadata_file,
            log_box,

            state_light_overcast,
            state_light_non_overcast,
            state_moderate_overcast,
            state_moderate_non_overcast,
            state_severe_overcast,
            state_severe_non_overcast,

            state_log_light_overcast,
            state_log_light_non_overcast,
            state_log_moderate_overcast,
            state_log_moderate_non_overcast,
            state_log_severe_overcast,
            state_log_severe_non_overcast,
            state_log_all,
        ],
        queue=False,
    )

    btn_log_light_overcast.click(
        fn=show_log_light_overcast,
        inputs=[state_log_light_overcast],
        outputs=[log_box],
        queue=False,
    )

    btn_log_light_non_overcast.click(
        fn=show_log_light_non_overcast,
        inputs=[state_log_light_non_overcast],
        outputs=[log_box],
        queue=False,
    )

    btn_log_moderate_overcast.click(
        fn=show_log_moderate_overcast,
        inputs=[state_log_moderate_overcast],
        outputs=[log_box],
        queue=False,
    )

    btn_log_moderate_non_overcast.click(
        fn=show_log_moderate_non_overcast,
        inputs=[state_log_moderate_non_overcast],
        outputs=[log_box],
        queue=False,
    )

    btn_log_severe_overcast.click(
        fn=show_log_severe_overcast,
        inputs=[state_log_severe_overcast],
        outputs=[log_box],
        queue=False,
    )

    btn_log_severe_non_overcast.click(
        fn=show_log_severe_non_overcast,
        inputs=[state_log_severe_non_overcast],
        outputs=[log_box],
        queue=False,
    )

    btn_log_all.click(
        fn=show_log_all,
        inputs=[state_log_all],
        outputs=[log_box],
        queue=False,
    )


if __name__ == "__main__":
    print_step(f"版本校验：{APP_VERSION}")
    print_step(f"当前运行文件：{os.path.abspath(__file__)}")
    print_step(f"当前 BASE_DIR：{BASE_DIR}")

    server_port = resolve_gradio_port()
    print_step(f"启动 Gradio 服务：http://127.0.0.1:{server_port}")

    demo.queue(api_open=False, default_concurrency_limit=2).launch(
        server_name="127.0.0.1",
        server_port=server_port,
        share=False,
        show_api=False,
        inbrowser=True,
    )
