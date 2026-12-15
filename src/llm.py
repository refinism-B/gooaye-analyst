"""Gemini 薄封裝：模型自動選擇、重試、結構化輸出、Google Search Grounding。
google.genai 於函式內延遲 import。"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Iterable, TypeVar

from pydantic import BaseModel

from .utils import with_retry

log = logging.getLogger(__name__)
M = TypeVar("M", bound=BaseModel)


class GroundingUnavailable(RuntimeError):
    """Grounding 因額度（429）或權限／方案限制（403）無法使用；code 為 HTTP 狀態碼。"""

    def __init__(self, msg: str = "", code: int | None = None) -> None:
        super().__init__(msg)
        self.code = code


@dataclass
class GroundedResult:
    text: str
    sources: list[tuple[str, str]] = field(default_factory=list)  # (title, uri)


def pick_latest_model(names: Iterable[str], tier: str) -> str | None:
    """從 models.list() 名稱挑 gemini-<版本>-<tier> 的最高穩定版；排除 preview/exp/lite。
    tier 為 "flash" 或 "pro"。回傳不含 `models/` 前綴的 ID；沒命中回 None。"""
    pat = re.compile(rf"^models/gemini-(\d+(?:\.\d+)?)-{re.escape(tier)}$")
    best: tuple[tuple[int, ...], str] | None = None
    for n in names:
        m = pat.match(n)
        if not m or any(x in n for x in ("preview", "exp", "lite")):
            continue
        ver = tuple(int(x) for x in m.group(1).split("."))
        if best is None or ver > best[0]:
            best = (ver, n.removeprefix("models/"))
    return best[1] if best else None


def _status(exc: Exception) -> int | None:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    return code if isinstance(code, int) else None


def _is_overloaded(exc: Exception) -> bool:
    return _status(exc) in (429, 503)


# 429／503 用較長退避（15、30、60、120 秒，最多 5 次）；其他錯誤維持 3 次短退避
_SLOW = dict(slow=_is_overloaded, slow_attempts=5, slow_base_delay=15.0)


def _checked_text(resp) -> str:
    """回應為空或因 MAX_TOKENS 被截斷時拋錯（交給重試／呼叫端），不回傳殘缺內容。"""
    text = resp.text
    try:
        finish = str(resp.candidates[0].finish_reason)
    except (AttributeError, IndexError, TypeError):
        finish = ""
    if not text or not text.strip():
        raise ValueError(f"Gemini 回傳空內容（finish_reason={finish}）")
    if "MAX_TOKENS" in finish:
        raise ValueError("Gemini 輸出被 MAX_TOKENS 截斷")
    return text


class GeminiClient:
    def __init__(self, api_key: str) -> None:
        from google import genai  # 延遲 import

        self._client = genai.Client(api_key=api_key)

    def pick_model(self, tier: str, override: str, fallback: str) -> str:
        """override 有值就用；否則 models.list() 挑最高版；失敗或沒命中用 fallback。"""
        if override:
            log.info("使用指定的 %s 模型：%s", tier, override)
            return override
        try:
            chosen = pick_latest_model((m.name or "" for m in self._client.models.list()), tier)
        except Exception as e:  # noqa: BLE001
            log.warning("models.list() 失敗（%s），%s 使用 fallback %s", e, tier, fallback)
            return fallback
        if chosen is None:
            log.warning("models.list() 無符合的 %s 模型，使用 fallback %s", tier, fallback)
            return fallback
        log.info("自動選擇 %s 模型：%s", tier, chosen)
        return chosen

    def generate_structured(self, model: str, prompt: str, schema: type[M], system: str = "") -> M:
        from google.genai import types

        cfg = types.GenerateContentConfig(
            system_instruction=system or None,
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0.2,
            max_output_tokens=32768,
        )

        def _call() -> M:
            resp = self._client.models.generate_content(model=model, contents=prompt, config=cfg)
            return schema.model_validate_json(_checked_text(resp))  # 格式錯進重試

        # MAX_TOKENS 截斷重試也是同樣結果，直接放棄以免重燒整集逐字稿的輸入 token
        return with_retry(
            _call, f"Gemini 結構化輸出（{model}）", giveup=lambda e: "MAX_TOKENS" in str(e), **_SLOW
        )

    def generate_text(self, model: str, prompt: str, system: str = "") -> str:
        from google.genai import types

        cfg = types.GenerateContentConfig(
            system_instruction=system or None, temperature=0.3, max_output_tokens=65536
        )
        return with_retry(
            lambda: _checked_text(self._client.models.generate_content(model=model, contents=prompt, config=cfg)),
            f"Gemini 生成（{model}）",
            **_SLOW,
        )

    def generate_grounded(self, model: str, prompt: str, system: str = "") -> GroundedResult:
        """啟用 Google Search Grounding（不與結構化輸出併用）。429／403 拋 GroundingUnavailable。"""
        from google.genai import types

        cfg = types.GenerateContentConfig(
            system_instruction=system or None,
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.3,
            max_output_tokens=65536,
        )
        try:
            resp = with_retry(
                lambda: self._grounded_once(model, prompt, cfg),
                f"Gemini Grounding（{model}）",
                giveup=lambda e: _status(e) in (429, 403),  # 429 由呼叫端決定等多久再試
                slow=lambda e: _status(e) == 503,
            )
        except Exception as e:  # noqa: BLE001
            if _status(e) in (429, 403):
                raise GroundingUnavailable(str(e), _status(e)) from e
            raise
        return GroundedResult(_checked_text(resp), _grounding_sources(resp))

    def _grounded_once(self, model: str, prompt: str, cfg):
        resp = self._client.models.generate_content(model=model, contents=prompt, config=cfg)
        _checked_text(resp)  # 空內容／截斷 → 進重試
        return resp


def _grounding_sources(resp) -> list[tuple[str, str]]:
    seen: dict[str, str] = {}
    try:
        for c in resp.candidates[0].grounding_metadata.grounding_chunks or []:
            if c.web and c.web.uri:
                seen.setdefault(c.web.uri, c.web.title or c.web.uri)
    except (AttributeError, IndexError, TypeError):
        pass
    return [(t, u) for u, t in seen.items()]
