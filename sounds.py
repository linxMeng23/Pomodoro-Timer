"""
内置铃声兼容层
==============
实现已迁入 pomodoro/tones.py;本模块保留旧 API 供外部脚本使用。
"""

import os

from pomodoro import paths
from pomodoro.tones import ToneCache, BUILTIN, DISPLAY_NAMES, FILENAMES


class SoundGenerator:
    """兼容旧接口:目录策略与 tones.ToneCache 一致"""

    SAMPLE_RATE = 44100
    CHANNELS = 1
    SAMPLE_WIDTH = 2

    def __init__(self):
        data_dir = paths.data_dir()
        self.sounds_dir = os.path.join(data_dir, "sounds") if data_dir else ""
        self._cache = ToneCache(self.sounds_dir)

    def _generate(self, sound_id):
        return self._cache.path_for(sound_id)

    def generate_ding(self):
        return self._generate("ding")

    def generate_bell(self):
        return self._generate("bell")

    def generate_alarm(self):
        return self._generate("alarm")

    def generate_soft_chime(self):
        return self._generate("chime")

    def generate_double_beep(self):
        return self._generate("double_beep")

    def generate_all_sounds(self):
        return {sid: self._generate(sid) for sid, _, _ in BUILTIN}

    def get_builtin_sounds(self):
        return [(name, self._generate(sid)) for sid, name, _ in BUILTIN]


_generator = None


def get_sound_generator():
    global _generator
    if _generator is None:
        _generator = SoundGenerator()
    return _generator


def get_builtin_sounds():
    return get_sound_generator().get_builtin_sounds()


def get_ding_sound():
    return get_sound_generator().generate_ding()


def get_alarm_sound():
    return get_sound_generator().generate_alarm()


if __name__ == "__main__":
    generator = SoundGenerator()
    sounds = generator.generate_all_sounds()
    print("已生成以下铃声:")
    for name, path in sounds.items():
        print(f"  - {name}: {path}")