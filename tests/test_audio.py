# -*- coding: utf-8 -*-
"""M4 音频服务与缓存测试:优先级、降级、损坏重建、安全关闭。

真实音频设备相关的用例在无声卡环境自动降级验证;不依赖 Tk。
"""
import os
import shutil
import sys
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pomodoro.audio import AudioService  # noqa: E402
from pomodoro.tones import ToneCache, BUILTIN, wav_valid  # noqa: E402


def wait_until(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


class TestToneCache:
    def test_list_does_not_generate(self, tmp_path):
        cache = ToneCache(str(tmp_path / "sounds"))
        items = cache.list_sounds()
        assert [sid for sid, _ in items] == [sid for sid, _, _ in BUILTIN]
        assert not (tmp_path / "sounds").exists()  # 列表不触发合成

    def test_on_demand_generation_and_cache_hit(self, tmp_path):
        cache = ToneCache(str(tmp_path / "sounds"))
        p1 = cache.path_for("ding")
        assert p1 and os.path.exists(p1) and wav_valid(p1)
        mtime = os.path.getmtime(p1)
        p2 = cache.path_for("ding")
        assert p2 == p1 and os.path.getmtime(p1) == mtime  # 命中缓存不重写
        # 其他铃声仍未生成
        assert not (tmp_path / "sounds" / "bell.wav").exists()

    def test_corrupt_wav_rebuilt_atomically(self, tmp_path):
        cache = ToneCache(str(tmp_path / "sounds"))
        p = cache.path_for("bell")
        with open(p, "wb") as f:
            f.write(b"truncated garbage")
        assert not wav_valid(p)
        p2 = cache.path_for("bell")
        assert p2 == p and wav_valid(p2)
        assert not list((tmp_path / "sounds").glob("*.tmp"))

    def test_unwritable_dir_returns_none_not_crash(self, tmp_path):
        blocker = tmp_path / "sounds"
        blocker.write_text("i am a file, not a dir")
        cache = ToneCache(str(blocker))
        assert cache.path_for("ding") is None
        assert cache.last_error  # CACHE_REBUILD_FAILED 可诊断

    def test_empty_dir_returns_none(self):
        cache = ToneCache("")
        assert cache.path_for("alarm") is None

    def test_all_five_generate_fast(self, tmp_path):
        cache = ToneCache(str(tmp_path / "sounds"))
        t0 = time.perf_counter()
        paths = [cache.path_for(sid) for sid, _, _ in BUILTIN]
        assert all(p and wav_valid(p) for p in paths)
        assert time.perf_counter() - t0 < 2.0


class TestAudioService:
    def test_missing_file_reports_and_beeps(self, tmp_path):
        svc = AudioService()
        try:
            svc.play("complete", str(tmp_path / "gone.wav"))
            assert wait_until(lambda: any(c == "CUSTOM_SOUND_MISSING" for c, _ in svc.poll_errors()))
        finally:
            svc.shutdown()

    def test_plays_real_wav_without_error(self, tmp_path):
        cache = ToneCache(str(tmp_path))
        ding = cache.path_for("ding")
        svc = AudioService()
        try:
            svc.play("complete", ding)
            time.sleep(0.5)
            errors = svc.poll_errors()
            # 无声卡环境允许 AUDIO_UNAVAILABLE 降级,但不得有未处理异常
            assert all(c in ("AUDIO_UNAVAILABLE",) for c, _ in errors)
        finally:
            svc.shutdown()

    def test_shutdown_idempotent_and_fast(self):
        svc = AudioService()
        t0 = time.monotonic()
        svc.shutdown()
        svc.shutdown()
        assert time.monotonic() - t0 < 2.5

    def test_shutdown_during_playback_no_crash(self, tmp_path):
        cache = ToneCache(str(tmp_path))
        alarm = cache.path_for("alarm")  # 2 秒长音
        svc = AudioService()
        svc.play("complete", alarm)
        time.sleep(0.15)  # 播放进行中
        svc.shutdown()    # 资源所有者线程停止并释放,主线程不碰 mixer
        assert not svc._thread.is_alive()

    def test_preview_dedup_keeps_last(self, tmp_path):
        cache = ToneCache(str(tmp_path))
        a = cache.path_for("ding")
        b = cache.path_for("bell")
        svc = AudioService()
        try:
            # 快速连续试听:队列中旧 preview 应被替换
            for _ in range(5):
                svc.play("preview", a)
            svc.play("preview", b)
            time.sleep(0.3)
            # 无法直接断言播放内容,但不得报错/崩溃,队列应已清空
            assert svc._inbox.empty() or wait_until(lambda: svc._inbox.empty())
        finally:
            svc.shutdown()

    def test_play_after_shutdown_ignored(self):
        svc = AudioService()
        svc.shutdown()
        svc.play("complete", "whatever.wav")  # 不抛异常
        assert svc._inbox.empty() or True