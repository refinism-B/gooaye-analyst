"""state.json 載入與原子寫入（暫存檔 -> os.replace）。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .schemas import ProcessedEpisode, State

STATE_FILE = "state.json"


def atomic_write_text(path: Path, text: str) -> None:
    """先寫同目錄暫存檔再 os.replace，避免半截檔被當成完成。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_state(data_dir: Path) -> State:
    """檔案不存在時回傳預設 State（不寫檔）；欄位缺漏套預設值。"""
    p = data_dir / STATE_FILE
    if not p.exists():
        return State()
    return State.model_validate_json(p.read_text(encoding="utf-8"))


def save_state(data_dir: Path, state: State) -> None:
    atomic_write_text(data_dir / STATE_FILE, state.model_dump_json(indent=2) + "\n")


def mark_processed(state: State, ep: ProcessedEpisode) -> None:
    """冪等：同 guid 取代，pending 不重複加入。"""
    state.processed_episodes = [e for e in state.processed_episodes if e.guid != ep.guid] + [ep]
    if ep.episode_code not in state.pending_for_biweekly:
        state.pending_for_biweekly.append(ep.episode_code)
