# -*- coding: utf-8 -*-
"""WAV 合成与缓存(从 sounds.py 迁入,方案第2/6节)。

- 列表只读名称与稳定 ID,不触发合成
- 按需生成;缓存有效性检查 WAV 结构,损坏时原子重建
- 缓存目录不可写:跳过合成返回 None,绝不阻塞启动
"""
import math
import os
import struct
import tempfile
import wave

SAMPLE_RATE = 44100
CHANNELS = 1
SAMPLE_WIDTH = 2

# 稳定 ID -> (显示名称, 文件名);顺序与旧版下拉框一致,但选择不再依赖顺序
BUILTIN = [
    ("ding", "🔔 叮 (Ding)", "ding.wav"),
    ("bell", "🔔 钟声 (Bell)", "bell.wav"),
    ("alarm", "⏰ 闹钟 (Alarm)", "alarm.wav"),
    ("chime", "🎐 风铃 (Chime)", "chime.wav"),
    ("double_beep", "📢 双响 (Double Beep)", "double_beep.wav"),
]
DISPLAY_NAMES = {sid: name for sid, name, _ in BUILTIN}
FILENAMES = {sid: fn for sid, _, fn in BUILTIN}


def _decay_tone(frequency, duration, volume=0.8, decay=3.0):
    n = int(SAMPLE_RATE * duration)
    return [int(volume * math.exp(-decay * i / SAMPLE_RATE)
                * math.sin(2 * math.pi * frequency * i / SAMPLE_RATE) * 32767)
            for i in range(n)]


def _samples_ding():
    return _decay_tone(1200, 0.3, 0.7, 8.0)


def _samples_bell():
    freqs = [523, 659, 784]
    n = int(SAMPLE_RATE * 1.5)
    out = []
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-2.0 * t)
        out.append(int(sum(0.3 * env * math.sin(2 * math.pi * f * t) for f in freqs) * 32767))
    return out


def _samples_alarm():
    n = int(SAMPLE_RATE * 2.0)
    out = []
    for i in range(n):
        t = i / SAMPLE_RATE
        env = 1.0 if t < 1.5 else math.exp(-3 * (t - 1.5))
        freq = 800 if int(t / 0.15) % 2 == 0 else 1000
        out.append(int(0.6 * env * math.sin(2 * math.pi * freq * t) * 32767))
    return out


def _samples_chime():
    notes = [(880, 0.0, 0.3), (784, 0.15, 0.3), (659, 0.30, 0.4)]
    n = int(SAMPLE_RATE * 1.0)
    out = []
    for i in range(n):
        t = i / SAMPLE_RATE
        value = 0.0
        for freq, start, dur in notes:
            if t >= start and t - start < dur:
                nt = t - start
                value += 0.4 * math.exp(-5 * nt) * math.sin(2 * math.pi * freq * nt)
        out.append(int(value * 32767))
    return out


def _samples_double_beep():
    n = int(SAMPLE_RATE * 0.6)
    out = []
    for i in range(n):
        t = i / SAMPLE_RATE
        value = 0.0
        if 0 <= t < 0.1:
            value = 0.6 * math.exp(-10 * t) * math.sin(2 * math.pi * 1000 * t)
        elif 0.2 <= t < 0.3:
            t2 = t - 0.2
            value = 0.6 * math.exp(-10 * t2) * math.sin(2 * math.pi * 1000 * t2)
        out.append(int(value * 32767))
    return out


GENERATORS = {
    "ding": _samples_ding,
    "bell": _samples_bell,
    "alarm": _samples_alarm,
    "chime": _samples_chime,
    "double_beep": _samples_double_beep,
}


def wav_valid(path: str) -> bool:
    """检查缓存 WAV 是否完整:头部参数正确且实际帧数与头部声明一致。

    仅查头部会放过尾部截断(头部完好、数据缺失),故实际读回全部帧核对长度。
    """
    try:
        with wave.open(path, "rb") as w:
            if not (w.getnchannels() == CHANNELS
                    and w.getsampwidth() == SAMPLE_WIDTH
                    and w.getframerate() == SAMPLE_RATE):
                return False
            n = w.getnframes()
            if n <= 0:
                return False
            return len(w.readframes(n)) == n * CHANNELS * SAMPLE_WIDTH
    except Exception:
        return False


class ToneCache:
    def __init__(self, sounds_dir: str):
        self.sounds_dir = sounds_dir
        self.last_error = ""

    def list_sounds(self):
        """只返回 (稳定ID, 显示名称),不触发任何合成"""
        return [(sid, name) for sid, name, _ in BUILTIN]

    def path_for(self, sound_id: str):
        """按需生成并返回路径;缓存损坏原子重建;不可写返回 None"""
        if sound_id not in GENERATORS or not self.sounds_dir:
            return None
        filepath = os.path.join(self.sounds_dir, FILENAMES[sound_id])
        if os.path.exists(filepath) and wav_valid(filepath):
            return filepath
        try:
            os.makedirs(self.sounds_dir, exist_ok=True)
            samples = GENERATORS[sound_id]()
            clamped = [max(-32768, min(32767, s)) for s in samples]
            data = struct.pack(f"<{len(clamped)}h", *clamped)
            fd, tmp = tempfile.mkstemp(dir=self.sounds_dir, suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as f:
                    with wave.open(f, "wb") as w:
                        w.setnchannels(CHANNELS)
                        w.setsampwidth(SAMPLE_WIDTH)
                        w.setframerate(SAMPLE_RATE)
                        w.writeframes(data)
                os.replace(tmp, filepath)
            except Exception:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
            return filepath
        except OSError as e:
            self.last_error = str(e)  # CACHE_REBUILD_FAILED:跳过合成,不阻塞
            return None