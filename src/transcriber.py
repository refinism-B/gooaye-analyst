"""階段 2：faster-whisper 轉錄 + OpenCC 繁中轉換 + 時間戳。
對外介面：Transcriber.transcribe(音檔路徑) -> list[Segment]。"""
from __future__ import annotations

import ctypes
import gc
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import Config
from .rss_fetcher import Episode, audio_tmp_path, download_audio
from .state_manager import atomic_write_text

log = logging.getLogger(__name__)

INITIAL_PROMPT = (
    "以下是台灣投資 Podcast「股癌」的節目內容，使用台灣繁體中文。"
    "常見詞彙：股癌、台積電、CoWoS、法說會、毛利率、輝達、博通、美光、FOMC、CPI、PCE、"
    "AI 伺服器、GB200、ASIC、美股、台股、ETF、半導體供應鏈、"
    "謝孟恭、櫃買、台指期、期貨、融資、斷頭、違約交割、可轉債、CB 拆解、達康泡沫。"
)


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str


def format_timestamp(seconds: float) -> str:
    """[mm:ss]；滿一小時用 [h:mm:ss]。"""
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"[{h}:{m:02d}:{sec:02d}]" if h else f"[{m:02d}:{sec:02d}]"


def to_traditional(text: str) -> str:
    """簡轉台灣繁體（s2tw）。不用 s2twp：它會換詞（設備→裝置、對象→物件），無法回查原話。"""
    return _opencc()(text)


_converter = None


def _opencc() -> Callable[[str], str]:
    global _converter
    if _converter is None:
        from opencc import OpenCC  # 延遲 import

        _converter = OpenCC("s2tw").convert
    return _converter


def render_transcript(segments: list[Segment], convert: Callable[[str], str] = to_traditional) -> str:
    """每個 segment 一行：`[mm:ss] 文字`。"""
    lines = [f"{format_timestamp(s.start)} {convert(s.text.strip())}" for s in segments if s.text.strip()]
    return "\n".join(lines) + "\n"


def transcript_path(cfg: Config, episode_code: str) -> Path:
    return cfg.transcripts_dir / f"{episode_code}_transcript.txt"


def _preload_cublas() -> None:
    """先載入 pip 版 cuBLAS 12；pip 套件目錄不在系統搜尋路徑，CTranslate2 自己找不到。"""
    try:
        import nvidia.cublas

        ctypes.CDLL(str(Path(nvidia.cublas.__path__[0]) / "lib" / "libcublas.so.12"), mode=ctypes.RTLD_GLOBAL)
    except (ImportError, OSError) as e:
        log.warning("無法載入 pip 版 cuBLAS 12，改用系統函式庫：%s", e)


class Transcriber:
    """只在第一次 transcribe 時載入 WhisperModel；close() 釋放。"""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._model = None

    def _load(self):
        from faster_whisper import WhisperModel  # 延遲 import

        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            device, compute = "cuda", "float16"
            _preload_cublas()
        else:
            device, compute = "cpu", "int8"
            log.warning("未偵測到 GPU，改用 CPU int8（很慢）")
        log.info("載入 Whisper 模型 %s（%s/%s）", self.model_name, device, compute)
        self._model = WhisperModel(self.model_name, device=device, compute_type=compute)

    def transcribe(self, audio_path: Path) -> list[Segment]:
        if self._model is None:
            self._load()
        segs, _info = self._model.transcribe(
            str(audio_path),
            language="zh",
            vad_filter=True,
            condition_on_previous_text=False,
            initial_prompt=INITIAL_PROMPT,
        )
        return [Segment(s.start, s.end, s.text) for s in segs]

    def close(self) -> None:
        if self._model is not None:
            del self._model
            self._model = None
        gc.collect()

    def __enter__(self) -> "Transcriber":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def ensure_transcript(cfg: Config, ep: Episode, transcriber: Transcriber) -> Path:
    """逐字稿已存在就直接沿用（不下載、不轉錄）；否則下載→轉錄→原子寫入，MP3 於 finally 刪除。"""
    out = transcript_path(cfg, ep.episode_code)
    if out.exists():
        log.info("%s 逐字稿已存在，跳過轉錄", ep.episode_code)
        return out
    mp3 = audio_tmp_path(ep.episode_code)
    try:
        log.info("%s 下載音檔", ep.episode_code)
        download_audio(ep.audio_url, mp3)
        log.info("%s 轉錄中", ep.episode_code)
        segments = transcriber.transcribe(mp3)
        text = render_transcript(segments)
        if not text.strip():  # 空逐字稿若落檔，之後會被當成「已完成」而永久跳過
            raise RuntimeError(f"{ep.episode_code} 轉錄結果為空（0 個有效 segment），不寫入逐字稿")
        atomic_write_text(out, text)
    finally:
        mp3.unlink(missing_ok=True)
    log.info("%s 逐字稿完成：%s", ep.episode_code, out)
    return out
