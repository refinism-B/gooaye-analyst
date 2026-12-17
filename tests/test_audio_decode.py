"""faster-whisper 與已安裝 PyAV 的相容性：真的解碼一段音檔，不用 mock。"""
import wave


def test_installed_pyav_can_decode_audio(tmp_path):
    from faster_whisper.audio import decode_audio

    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\0\0" * 44100)

    assert 15900 <= len(decode_audio(str(path), sampling_rate=16000)) <= 16100
