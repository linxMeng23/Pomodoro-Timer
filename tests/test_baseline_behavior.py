# -*- coding: utf-8 -*-
"""M0 基线行为测试:锁定当前(071e6a1)用户可感知行为。

这些测试在基线提交上必须全部通过;后续每个阶段重构后仍须通过,
有意变更的行为(暂停精度、错过间隔、缺失文件处理)在对应阶段单独更新。
需要 Windows 桌面环境(真实 Tk 窗口,短暂显示)。
"""
import json
import os
import sys
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

import tkinter as tk  # noqa: E402
import pomodoro_timer as pt  # noqa: E402


@pytest.fixture()
def app(tmp_path, monkeypatch):
    """每个测试独立的 Tk 实例与配置文件,弹窗全部拦截。"""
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


def pump(root, ms):
    """运行事件循环 ms 毫秒(测试里唯一的真实等待,用于 after 回调)。"""
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        root.update()
        time.sleep(0.01)


def start_minutes(application, minutes):
    application.time_entry.delete(0, tk.END)
    application.time_entry.insert(0, str(minutes))
    application.start_timer()


class TestNormalFlow:
    def test_initial_display_follows_config(self, app, tmp_path):
        # 默认 25 分钟
        assert app.timer_label.cget("text") == "25:00"
        assert app.time_entry.get() == "25"

    def test_start_pause_resume_reset(self, app):
        start_minutes(app, 1)
        assert app.is_running and not app.is_paused
        pump(app.root, 1200)
        assert app.remaining_seconds < 60
        app.start_timer()  # 暂停
        assert app.is_paused
        frozen = app.remaining_seconds
        pump(app.root, 600)
        assert app.remaining_seconds == frozen
        app.start_timer()  # 继续
        assert app.is_running and not app.is_paused
        app.reset_timer()
        assert not app.is_running
        assert app.timer_label.cget("text") == "01:00"
        assert app.status_label.cget("text") == "准备就绪"

    def test_completion_increments_and_persists_count(self, app, tmp_path):
        start_minutes(app, 1)
        app.end_at_ns = time.monotonic_ns() + 200_000_000
        pump(app.root, 900)
        assert not app.is_running
        assert app.config["completed_count"] == 1
        saved = json.loads((tmp_path / "pomodoro_config.json").read_text(encoding="utf-8"))
        assert saved["completed_count"] == 1
        assert app.status_label.cget("text") == "🎉 时间到！"

    def test_reset_prevents_ghost_completion(self, app):
        start_minutes(app, 1)
        app.end_at_ns = time.monotonic_ns() + 100_000_000
        app.reset_timer()
        pump(app.root, 600)
        assert app.config["completed_count"] == 0
        assert not app.is_running

    def test_interval_reminder_fires(self, app, monkeypatch):
        played = []
        monkeypatch.setattr(app, "_play_sound", lambda p: played.append(p))
        app.interval_entry.delete(0, tk.END)
        app.interval_entry.insert(0, "1")
        start_minutes(app, 5)
        app.last_interval_time = app.total_seconds
        app.remaining_seconds = app.total_seconds - 60
        app.check_interval_reminder()
        assert len(played) == 1
        assert "已专注" in app.status_label.cget("text")

    def test_quick_buttons_disabled_while_running(self, app):
        start_minutes(app, 1)
        assert all(str(b.cget("state")) == "disabled" for b in app.quick_buttons)
        app.set_quick_time(45)
        assert app.time_entry.get() == "1"
        app.reset_timer()
        assert all(str(b.cget("state")) == "normal" for b in app.quick_buttons)

    def test_space_guarded_in_entry(self, app):
        start_minutes(app, 1)
        ev = tk.Event()
        ev.widget = app.time_entry
        app._on_space_shortcut(ev)
        assert not app.is_paused
        ev.widget = app.root
        app._on_space_shortcut(ev)
        assert app.is_paused


class TestConfig:
    def test_dirty_config_self_heals(self, tmp_path, monkeypatch):
        cfg = tmp_path / "pomodoro_config.json"
        cfg.write_text('{"default_minutes": Infinity, "interval_minutes": -3}', encoding="utf-8")
        monkeypatch.setattr(pt, "get_config_path", lambda: str(cfg))
        monkeypatch.setattr(pt.messagebox, "showinfo", lambda *a, **k: None)
        root = tk.Tk()
        application = pt.PomodoroTimer(root)
        try:
            assert application.config["default_minutes"] == 25
            assert application.config["interval_minutes"] == 3
        finally:
            application.on_closing()

    def test_settings_roundtrip(self, app, tmp_path):
        app.config["default_minutes"] = 42
        app.save_config()
        saved = json.loads((tmp_path / "pomodoro_config.json").read_text(encoding="utf-8"))
        assert saved["default_minutes"] == 42

    def test_daily_rollover(self, app):
        app.config["completed_date"] = "2000-01-01"
        app.config["completed_count"] = 7
        app._roll_daily_count()
        assert app.config["completed_count"] == 0


class TestSounds:
    def test_all_five_sounds_generated(self, tmp_path):
        import sounds as snd
        gen = snd.SoundGenerator()
        gen.sounds_dir = str(tmp_path)
        t0 = time.perf_counter()
        paths = gen.generate_all_sounds()
        elapsed = time.perf_counter() - t0
        assert len(paths) == 5
        assert all(os.path.exists(p) for p in paths.values())
        assert elapsed < 2.0