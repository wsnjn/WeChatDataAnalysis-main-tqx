"""调用线上大模型 API（OpenAI 兼容的 /chat/completions）。

设计取舍：
  * 只做「本机 → 你配置的 API」这一条链路，不内置任何第三方密钥，也不偷偷上报；
  * 配置（含 API Key）保存在本机 output/ai_settings.json，接口永不回传 Key 明文；
  * 超时、鉴权、配额等错误翻译成中文提示，避免甩一堆英文栈给用户。

后续要做成 agent 时，工具调用（tool/function calling）就在 `chat()` 里加
tools 参数即可，其余（配置、超时、错误映射）不用改。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from .app_paths import get_output_dir
from .logging_config import get_logger

logger = get_logger(__name__)

SETTINGS_FILENAME = "ai_settings.json"
DEFAULT_TIMEOUT_SECONDS = 60.0
MAX_MESSAGES = 50
MAX_CONTENT_CHARS = 200_000


class AiConfigError(RuntimeError):
    """配置缺失或不合法。"""


class AiRequestError(RuntimeError):
    """调用模型失败（网络 / 鉴权 / 配额 / 服务端错误）。"""


def settings_path() -> Path:
    return get_output_dir() / SETTINGS_FILENAME


def load_settings() -> dict[str, Any]:
    path = settings_path()
    data: dict[str, Any] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8") or "{}")
            if isinstance(raw, dict):
                data = raw
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ai] 读取配置失败，按未配置处理: %s", exc)
    return {
        "base_url": str(data.get("base_url") or "").strip().rstrip("/"),
        "api_key": str(data.get("api_key") or "").strip(),
        "model": str(data.get("model") or "").strip(),
        "system_prompt": str(data.get("system_prompt") or "").strip(),
        "persona": str(data.get("persona") or "").strip(),
        "knowledge": str(data.get("knowledge") or ""),
        "personas": data.get("personas") if isinstance(data.get("personas"), dict) else {},
        "temperature": data.get("temperature"),
        "timeout_seconds": float(data.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS),
    }


def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    current = load_settings()
    base_url = str(payload.get("base_url", current["base_url"]) or "").strip().rstrip("/")
    model = str(payload.get("model", current["model"]) or "").strip()
    system_prompt = str(payload.get("system_prompt", current["system_prompt"]) or "").strip()
    persona = str(payload.get("persona", current["persona"]) or "").strip()
    knowledge = str(payload.get("knowledge", current["knowledge"]) or "")
    personas = payload.get("personas", current["personas"])
    if not isinstance(personas, dict):
        personas = current["personas"]
    api_key = current["api_key"]
    if payload.get("clear_key"):
        api_key = ""
    elif str(payload.get("api_key") or "").strip():
        api_key = str(payload["api_key"]).strip()

    if not base_url:
        raise AiConfigError("请填写 API Base URL，例如 https://api.deepseek.com/v1")
    if not base_url.lower().startswith(("http://", "https://")):
        raise AiConfigError("Base URL 必须以 http:// 或 https:// 开头")
    if not model:
        raise AiConfigError("请填写模型名，例如 deepseek-chat")
    if len(knowledge) > 200_000:
        raise AiConfigError("知识库太长（上限 20 万字符），建议拆成要点。")

    data = {
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "system_prompt": system_prompt,
        "persona": persona,
        "knowledge": knowledge,
        "personas": personas,
        "temperature": payload.get("temperature", current.get("temperature")),
        "timeout_seconds": float(payload.get("timeout_seconds") or current["timeout_seconds"]),
        "updated_at": int(time.time()),
    }
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    logger.info("[ai] 配置已保存 base_url=%s model=%s key_set=%s", base_url, model, bool(api_key))
    return data


def public_config() -> dict[str, Any]:
    cfg = load_settings()
    key = cfg["api_key"]
    masked = ""
    if key:
        masked = f"{key[:4]}…{key[-4:]}" if len(key) > 10 else "已设置"
    return {
        "base_url": cfg["base_url"],
        "model": cfg["model"],
        "system_prompt": cfg["system_prompt"],
        "persona": cfg["persona"],
        "knowledge": cfg["knowledge"],
        "personas": {
            name: {
                "text": str((value or {}).get("text") or "")[:2000],
                "updated_at": (value or {}).get("updated_at"),
            }
            for name, value in cfg["personas"].items()
            if isinstance(value, dict)
        },
        "temperature": cfg["temperature"],
        "has_key": bool(key),
        "key_hint": masked,
        "configured": bool(cfg["base_url"] and cfg["model"] and key),
        "settings_path": str(settings_path()),
    }


def _endpoint(cfg: dict[str, Any]) -> str:
    base = cfg["base_url"]
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _normalize_messages(messages: list[dict[str, Any]], system_prompt: str) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    for item in messages or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip()
        content = item.get("content")
        if role not in {"user", "assistant", "system"}:
            continue
        if not isinstance(content, str) or not content.strip():
            continue
        cleaned.append({"role": role, "content": content})
    if not cleaned:
        raise AiConfigError("没有可发送的消息内容。")
    if len(cleaned) > MAX_MESSAGES:
        cleaned = cleaned[-MAX_MESSAGES:]
    total = sum(len(item["content"]) for item in cleaned)
    if total > MAX_CONTENT_CHARS:
        raise AiConfigError("对话内容过长，请清空会话或减少上下文。")
    if system_prompt and not any(item["role"] == "system" for item in cleaned):
        cleaned.insert(0, {"role": "system", "content": system_prompt})
    return cleaned


def _translate_error(status: int, body: str) -> str:
    text = (body or "").strip()
    if status == 401:
        return "API Key 无效或已过期（401）。请到「设置 → AI 模型」更新。"
    if status == 403:
        return "API 拒绝了这次请求（403），可能是区域限制或模型未开通。"
    if status == 404:
        return f"接口或模型不存在（404）。请检查 Base URL 与模型名。原始返回：{text[:200]}"
    if status == 429:
        return "请求过于频繁或额度不足（429）。稍后再试或检查账户余额。"
    if status >= 500:
        return f"模型服务端错误（{status}）。稍后再试。原始返回：{text[:200]}"
    return f"调用失败（{status}）：{text[:300] or '无返回内容'}"


async def chat(
    messages: list[dict[str, Any]],
    *,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    extra_body: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    cfg = load_settings()
    if not cfg["base_url"] or not cfg["model"]:
        raise AiConfigError("还没有配置模型。请到「设置 → AI 模型」填写 Base URL 和模型名。")
    if not cfg["api_key"]:
        raise AiConfigError("还没有填写 API Key。请到「设置 → AI 模型」填写。")

    payload: dict[str, Any] = {
        "model": cfg["model"],
        "messages": _normalize_messages(messages, cfg["system_prompt"]),
        "stream": False,
    }
    temp = temperature if temperature is not None else cfg.get("temperature")
    if temp is not None:
        try:
            payload["temperature"] = float(temp)
        except (TypeError, ValueError):
            pass
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    if extra_body:
        payload.update(extra_body)

    started = time.time()
    try:
        async with httpx.AsyncClient(timeout=cfg["timeout_seconds"]) as client:
            response = await client.post(
                _endpoint(cfg),
                json=payload,
                headers={
                    "Authorization": f"Bearer {cfg['api_key']}",
                    "Content-Type": "application/json",
                },
            )
    except httpx.TimeoutException as exc:
        raise AiRequestError(f"请求超时（{cfg['timeout_seconds']:.0f} 秒）。可以调大超时或换个模型。") from exc
    except httpx.HTTPError as exc:
        raise AiRequestError(f"连不上模型服务：{exc}") from exc

    if response.status_code >= 400:
        detail = ""
        try:
            detail = response.text
        except Exception:  # noqa: BLE001
            detail = ""
        raise AiRequestError(_translate_error(response.status_code, detail))

    try:
        body = response.json()
    except Exception as exc:  # noqa: BLE001
        raise AiRequestError("模型返回的不是 JSON，可能 Base URL 不是 OpenAI 兼容接口。") from exc

    choices = body.get("choices") or []
    if not choices:
        raise AiRequestError(f"模型没有返回内容：{str(body)[:200]}")
    message = choices[0].get("message") or {}
    reply = message.get("content")
    if isinstance(reply, list):
        reply = "".join(part.get("text", "") for part in reply if isinstance(part, dict))
    if not isinstance(reply, str) or not reply.strip():
        raise AiRequestError("模型返回了空内容。")

    usage = body.get("usage") or {}
    logger.info(
        "[ai] 调用成功 model=%s elapsed=%.1fs prompt_tokens=%s completion_tokens=%s",
        body.get("model") or cfg["model"],
        time.time() - started,
        usage.get("prompt_tokens"),
        usage.get("completion_tokens"),
    )
    return {
        "ok": True,
        "reply": reply,
        "model": body.get("model") or cfg["model"],
        "usage": usage,
        "elapsed_ms": int((time.time() - started) * 1000),
    }


__all__ = [
    "AiConfigError",
    "AiRequestError",
    "chat",
    "load_settings",
    "public_config",
    "save_settings",
    "settings_path",
]
