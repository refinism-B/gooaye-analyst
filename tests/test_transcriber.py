import ctypes
import sys

import pytest

from src.transcriber import Segment, Transcriber, format_timestamp, render_transcript, to_traditional


def test_format_timestamp():
    assert format_timestamp(0) == "[00:00]"
    assert format_timestamp(75.9) == "[01:15]"
    assert format_timestamp(3599) == "[59:59]"
    assert format_timestamp(3600) == "[1:00:00]"
    assert format_timestamp(3725) == "[1:02:05]"


def test_render_transcript_one_line_per_segment_skips_blank():
    segs = [Segment(0, 1, " 你好 "), Segment(1, 2, "  "), Segment(3700, 3701, "尾")]
    assert render_transcript(segs, convert=lambda s: s) == "[00:00] 你好\n[1:01:40] 尾\n"


def test_to_traditional_converts_characters_but_keeps_spoken_words():
    assert to_traditional("设备股 實質受惠的對象") == "設備股 實質受惠的對象"


@pytest.mark.skipif(sys.platform != "linux", reason="cuBLAS 的 pip 套件只在 Linux 安裝")
def test_gpu_load_makes_cublas12_available(monkeypatch):
    """CTranslate2 用 dlopen("libcublas.so.12") 找函式庫；載入 GPU 模型時必須找得到。"""
    import ctranslate2
    import faster_whisper

    def fake_model(name, device, compute_type):
        assert (device, compute_type) == ("cuda", "float16")
        return ctypes.CDLL("libcublas.so.12")

    monkeypatch.setattr(ctranslate2, "get_cuda_device_count", lambda: 1)
    monkeypatch.setattr(faster_whisper, "WhisperModel", fake_model)
    t = Transcriber("tiny")
    t._load()
    assert t._model is not None
