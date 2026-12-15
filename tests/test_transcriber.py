from src.transcriber import Segment, format_timestamp, render_transcript, to_traditional


def test_format_timestamp():
    assert format_timestamp(0) == "[00:00]"
    assert format_timestamp(75.9) == "[01:15]"
    assert format_timestamp(3599) == "[59:59]"
    assert format_timestamp(3600) == "[1:00:00]"
    assert format_timestamp(3725) == "[1:02:05]"


def test_render_transcript_one_line_per_segment_skips_blank():
    segs = [Segment(0, 1, " 你好 "), Segment(1, 2, "  "), Segment(3700, 3701, "尾")]
    assert render_transcript(segs, convert=lambda s: s) == "[00:00] 你好\n[1:01:40] 尾\n"


def test_opencc_s2twp():
    assert to_traditional("软件") == "軟體"
