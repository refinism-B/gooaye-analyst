from src.llm import GeminiClient, pick_latest_model

NAMES = [
    "models/gemini-1.5-flash", "models/gemini-2.5-flash", "models/gemini-2.5-flash-lite",
    "models/gemini-3-flash-preview", "models/gemini-2.0-flash-exp", "models/gemini-2.5-pro",
    "models/gemini-2.5-pro-preview-06-05", "models/gemini-2.10-flash", "models/gemini-embedding-001",
    "models/gemini-2.5-flash-image",
]


def test_pick_flash_highest_stable_numeric_version():
    assert pick_latest_model(NAMES, "flash") == "gemini-2.10-flash"  # 2.10 > 2.5，數值比較而非字串


def test_pick_pro_skips_preview():
    assert pick_latest_model(NAMES, "pro") == "gemini-2.5-pro"


def test_pick_ignores_preview_exp_lite_only_lists():
    assert pick_latest_model(["models/gemini-3-flash-preview", "models/gemini-2.5-flash-lite"], "flash") is None


def _client(models=None, boom=None):
    c = GeminiClient.__new__(GeminiClient)

    class M:
        def __init__(self, n):
            self.name = n

    class Models:
        def list(self_):
            if boom:
                raise boom
            return [M(n) for n in models]

    c._client = type("C", (), {"models": Models()})()
    return c


def test_pick_model_override_wins_without_listing():
    assert _client(boom=RuntimeError()).pick_model("flash", "my-model", "fb") == "my-model"


def test_pick_model_falls_back_on_list_failure_and_no_match():
    assert _client(boom=RuntimeError("x")).pick_model("flash", "", "gemini-2.5-flash") == "gemini-2.5-flash"
    assert _client(models=["models/foo"]).pick_model("pro", "", "gemini-2.5-pro") == "gemini-2.5-pro"


def test_pick_model_auto():
    assert _client(models=NAMES).pick_model("pro", "", "fb") == "gemini-2.5-pro"


def test_requests_omit_deprecated_sampling_params():
    """temperature/top_p/top_k 已淘汰，未來模型會回 400。"""
    from pydantic import BaseModel

    class S(BaseModel):
        a: int

    configs = []

    class Models:
        def generate_content(self, model, contents, config):
            configs.append(config)
            return type("R", (), {"text": '{"a": 1}', "candidates": []})()

    c = GeminiClient.__new__(GeminiClient)
    c._client = type("C", (), {"models": Models()})()
    c.generate_structured("m", "p", S)
    c.generate_text("m", "p")
    c.generate_grounded("m", "p")
    assert len(configs) == 3
    for cfg in configs:
        assert cfg.temperature is None and cfg.top_p is None and cfg.top_k is None
