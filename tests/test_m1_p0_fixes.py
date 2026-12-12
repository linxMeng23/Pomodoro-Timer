# -*- coding: utf-8 -*-
"""M1 三个 P0 的回归测试(方案第2节/第8节)。

核心样例(方案第9节"建议第一项工作"):
- "在第 10.8 秒暂停":验证时间与显示分离
- "两个目录存在同名铃声":验证数据与控件分离
"""
import json
import os
import shutil
import sys
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import tkinter as tk  # noqa: E402
import pomodoro_timer as pt  # noqa: E402


@pytest.fixture()
def app(tmp_path, monkeypatch):
    cfg = tmp_path / "pomodoro_config.json"
    monkeypatch.setattr(pt, "get_config_path", lambda: str(cfg))
    monkeypatch.setattr(pt.messagebox, "showinfo", lambda *a, **k: None)
    monkeypatch.setattr(pt.messagebox, "showwarning", lambda *a, **k: None)
    root = tk.Tk()
    application = pt.PomodoroTimer(root)
    yield application
    try:
        application.on_closing()
    except tk.TclError:
        pass


class TestP0SoundPath:
    """P0-1:真实路径与展示名分离;同名文件不得错播。"""

    def test_same_name_in_cwd_not_played(self, app, tmp_path, monkeypatch):
        # 音乐目录放真实选择;工作目录放同名不同内容文件
        music = tmp_path / "music"
        music.mkdir()
        real = music / "notify.wav"
        shutil.copy(os.path.join(REPO, "sounds", "bell.wav"), real)
        cwd = tmp_path / "cwd"
        cwd.mkdir()
        shutil.copy(os.path.join(REPO, "sounds", "ding.wav"), cwd / "notify.wav")
        monkeypatch.chdir(cwd)

        app.config["sound_path"] = str(real)
        app.selected_sound_var.set("自定义...")
        app._show_sound_name(str(real))  # 输入框只显示文件名

        assert app.sound_entry.get() == "notify.wav"
        resolved = app.get_current_end_sound_path()
        assert os.path.abspath(resolved) == os.path.abspath(str(real))

    def test_restart_uses_full_path_from_config(self, tmp_path, monkeypatch):
        cfg = tmp_path / "pomodoro_config.json"
        real = tmp_path / "bell_copy.wav"
        shutil.copy(os.path.join(REPO, "sounds", "bell.wav"), real)
        cfg.write_text(json.dumps({
            "selected_builtin_sound": 0, "sound_path": str(real),
        }), encoding="utf-8")
        monkeypatch.setattr(pt, "get_config_path", lambda: str(cfg))
        monkeypatch.setattr(pt.messagebox, "showinfo", lambda *a, **k: None)
        root = tk.Tk()
        application = pt.PomodoroTimer(root)
        try:
            assert application.sound_entry.get() == "bell_copy.wav"
            assert os.path.abspath(application.get_current_end_sound_path()) == os.path.abspath(str(real))
        finally:
            application.on_closing()

    def test_missing_custom_falls_back_without_clearing_path(self, app, tmp_path):
        gone = str(tmp_path / "gone.wav")
        app.config["sound_path"] = gone
        app.selected_sound_var.set("自定义...")
        resolved = app.get_current_end_sound_path()
        assert os.path.exists(resolved)          # 回退到内置闹钟
        assert app.config["sound_path"] == gone  # 原路径保留

    def test_cancel_browse_keeps_config(self, app, monkeypatch):
        app.config["sound_path"] = r"C:\keep\original.wav"
        monkeypatch.setattr(pt.filedialog, "askopenfilename", lambda **k: "")
        app.browse_sound_file()
        assert app.config["sound_path"] == r"C:\keep\original.wav"


class TestP0PausePrecision:
    """P0-2:暂停按点击时刻取样,内部精确保留,显示才取整。"""

    def test_pause_at_10_8s_of_60(self, app, monkeypatch):
        # 假时钟:60 秒计时,在 10.8 秒暂停
        fake_now = [1_000_000_000_000]  # ns
        monkeypatch.setattr(pt.time, "monotonic_ns", lambda: fake_now[0])
        app.time_entry.delete(0, tk.END)
        app.time_entry.insert(0, "1")
        app.start_timer()
        fake_now[0] += 10_800_000_000  # +10.8s
        app._tick()
        assert app.remaining_seconds == 50        # 显示 ceil(49.2)=50
        assert app.remaining_ns == 49_200_000_000  # 精确 49.2s
        app.start_timer()  # 暂停
        assert app.is_paused
        assert app.remaining_ns == 49_200_000_000
        fake_now[0] += 19_200_000_000  # 暂停到第 30 秒
        app.start_timer()  # 继续
        # 应在真实第 79.2 秒到期,而不是 80 秒
        expected_end = 1_000_000_000_000 + 79_200_000_000
        assert app.end_at_ns == expected_end

    def test_repeated_pauses_do_not_extend(self, app, monkeypatch):
        fake_now = [0]
        monkeypatch.setattr(pt.time, "monotonic_ns", lambda: fake_now[0])
        app.time_entry.delete(0, tk.END)
        app.time_entry.insert(0, "1")
        app.start_timer()
        for _ in range(10):
            fake_now[0] += 300_000_000  # 每 0.3s 暂停/继续一次
            app._tick()
            app.start_timer()  # pause
            app.start_timer()  # resume
        # 10 次非整秒暂停后,总时长仍应恰好 60s(不累积取整误差)
        assert app.end_at_ns == fake_now[0] + app.remaining_ns
        fake_now[0] = app.end_at_ns
        app._tick()
        assert not app.is_running  # 恰好到期完成

    def test_pause_after_expiry_settles_completion(self, app, monkeypatch):
        fake_now = [0]
        monkeypatch.setattr(pt.time, "monotonic_ns", lambda: fake_now[0])
        app.time_entry.delete(0, tk.END)
        app.time_entry.insert(0, "1")
        app.start_timer()
        fake_now[0] = 61_000_000_000  # 已到期,tick 尚未触发
        app.start_timer()  # 此时点击"暂停"
        assert not app.is_running      # 直接结算完成
        assert not app.is_paused
        assert app.config["completed_count"] == 1
        assert app.status_label.cget("text") == "🎉 时间到！"


class TestP0ConfigVisibility:
    """P0-3:保存失败可见;目录不可写时回退用户目录。"""

    def test_save_failure_visible_and_recoverable(self, app, tmp_path, monkeypatch):
        cfg = tmp_path / "pomodoro_config.json"
        app.save_config()
        assert cfg.exists()
        # 模拟写入失败:把配置路径换成目录
        cfg.unlink()
        cfg.mkdir()
        ok = app.save_config()
        assert ok is False
        assert app._save_failed is True
        assert "未保存" in app.root.title()
        assert app.status_label.cget("text") == "⚠ 本次设置未保存"
        # 内存数据保留,恢复可写后重试成功
        cfg.rmdir()
        ok = app.save_config()
        assert ok is True
        assert app._save_failed is False
        saved = json.loads(cfg.read_text(encoding="utf-8"))
        assert saved["default_minutes"] == app.config["default_minutes"]

    def test_unwritable_app_dir_falls_back_to_localappdata(self, tmp_path, monkeypatch):
        ro = tmp_path / "readonly"
        ro.mkdir()
        # 用目录占位 .write_test,使探测写入 open(w) 抛 OSError
        (ro / ".write_test").mkdir()
        local = tmp_path / "localappdata"
        monkeypatch.setattr(pt, "get_app_dir", lambda: str(ro))
        monkeypatch.setenv("LOCALAPPDATA", str(local))
        path = pt.get_config_path()
        assert path.startswith(str(local))
        assert os.path.isdir(os.path.dirname(path))

    def test_existing_config_in_readonly_dir_still_read(self, tmp_path, monkeypatch):
        ro = tmp_path / "readonly"
        ro.mkdir()
        (ro / "pomodoro_config.json").write_text('{"default_minutes": 33}', encoding="utf-8")
        (ro / ".write_test").mkdir()  # 探测失败
        monkeypatch.setattr(pt, "get_app_dir", lambda: str(ro))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
        path = pt.get_config_path()
        assert path == str(ro / "pomodoro_config.json")