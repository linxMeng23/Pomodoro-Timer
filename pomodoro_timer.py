"""
番茄钟应用 (Pomodoro Timer)
=========================
一个简洁的个人番茄钟应用，支持自定义倒计时时间和提示铃声。

功能：
- 自定义倒计时时间（分钟）
- 开始/暂停/重置功能
- 倒计时结束后播放自定义铃声
- 每隔指定时间播放提示音
- 内置多种铃声可选
- 保存用户设置
- 今日专注计数（按天自动重置）

作者：Antigravity AI
日期：2026-01-02
"""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import threading
import time
import math
import os
import sys
import json
import tempfile
from datetime import date

# 导入内置铃声模块
from sounds import get_builtin_sounds, get_ding_sound, get_alarm_sound, get_sound_generator

# 音频后端选择：
# 1. pygame（推荐；pygame-ce 是其兼容分支，支持新版 Python）
# 2. winsound（Windows 标准库兜底：WAV 可直接播放，其他格式用系统提示音）
pygame = None
try:
    import pygame
except ImportError:
    pass

AUDIO_BACKEND = None
if pygame is not None:
    try:
        pygame.mixer.init()
        AUDIO_BACKEND = "pygame"
    except Exception as e:
        # 无声卡/驱动异常时 pygame.error 不是 ImportError，必须单独捕获，
        # 否则整个程序在导入阶段就会崩溃
        print(f"pygame 音频初始化失败: {e}")

if AUDIO_BACKEND is None and sys.platform == "win32":
    AUDIO_BACKEND = "winsound"


def get_app_dir():
    """程序目录：打包后为 exe 所在目录，源码运行时为脚本目录"""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _dir_writable(directory):
    """实际写一个临时文件探测可写性（os.access 在 Windows ACL 下不可靠）"""
    try:
        os.makedirs(directory, exist_ok=True)
        probe = os.path.join(directory, ".write_test")
        with open(probe, "w"):
            pass
        os.remove(probe)
        return True
    except OSError:
        return False


def get_config_path():
    """获取配置文件路径：优先程序目录（便携用法），不可写时回退用户目录。

    与 sounds.py 的目录策略一致：exe 放在 Program Files 等只读位置时，
    设置保存到 %LOCALAPPDATA%\\PomodoroTimer，避免静默丢失修改。
    已有旧配置的程序目录即使不可写也继续从那里读取。
    """
    app_path = os.path.join(get_app_dir(), "pomodoro_config.json")
    if os.path.exists(app_path) or _dir_writable(get_app_dir()):
        return app_path
    fallback_dir = os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "PomodoroTimer"
    )
    os.makedirs(fallback_dir, exist_ok=True)
    return os.path.join(fallback_dir, "pomodoro_config.json")


def _clamp_int(value, default, lo, hi):
    """把任意输入安全地转换为 [lo, hi] 范围内的整数"""
    try:
        v = int(value)
    except (TypeError, ValueError, OverflowError):
        # OverflowError：JSON 允许 Infinity/1e999 等字面量，int(inf) 会溢出
        return default
    return v if lo <= v <= hi else default


class PomodoroTimer:
    """番茄钟主应用类"""

    # 默认设置
    DEFAULT_MINUTES = 25
    DEFAULT_SOUND_PATH = ""
    DEFAULT_INTERVAL_MINUTES = 3
    DEFAULT_INTERVAL_ENABLED = True

    # 计时刷新间隔（毫秒）。倒计时本身基于 time.monotonic() 截止时间计算，
    # 刷新间隔只影响显示平滑度，不会累积误差
    TICK_MS = 200

    def __init__(self, root):
        """初始化番茄钟应用"""
        self.root = root
        self.root.title("🍅 番茄钟 - Pomodoro Timer")
        # 不固定窗口尺寸：高 DPI 下 tk scaling 会放大控件，
        # 固定 480x700 会裁掉底部按钮；由 center_window 按内容自适应
        self.root.resizable(False, False)
        self.root.configure(bg="#2C3E50")

        # 计时器状态（全部只在主线程读写；倒计时由 root.after 驱动，
        # 不再使用工作线程，避免跨线程访问 Tk 与竞态问题）
        self.is_running = False
        self.is_paused = False
        self.remaining_seconds = 0   # 仅用于显示（向上取整的秒数）
        self.remaining_ns = 0        # 精确剩余时长（整数纳秒）；暂停/继续只读写它
        self.total_seconds = 0
        self.end_at_ns = 0           # time.monotonic_ns() 截止时间
        self._after_id = None        # 当前 after 回调 id，用于取消
        self.last_interval_time = 0
        self.interval_seconds = self.DEFAULT_INTERVAL_MINUTES * 60
        self._reminder_after_id = None
        self._save_failed = False    # 配置保存失败标记（状态栏可见提示）

        # 生成内置铃声
        self.sound_generator = get_sound_generator()
        self.builtin_sounds = get_builtin_sounds()

        # 加载配置
        self.config = self.load_config()

        # 今日专注计数（跨天自动清零）
        self._roll_daily_count()

        # 创建界面
        self.create_widgets()

        # 每分钟检查一次跨天，长时间挂着也能及时清零"今日专注"
        self.root.after(60_000, self._check_daily_rollover)

        # 设置窗口关闭事件
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

        # 让窗口居中显示
        self.center_window()

    def center_window(self):
        """按内容所需尺寸自适应窗口并居中显示（兼容高 DPI 缩放）"""
        self.root.update_idletasks()
        width = max(480, self.root.winfo_reqwidth())
        height = self.root.winfo_reqheight()
        x = (self.root.winfo_screenwidth() // 2) - (width // 2)
        y = max(0, (self.root.winfo_screenheight() // 2) - (height // 2))
        self.root.geometry(f'{width}x{height}+{x}+{y}')

    def load_config(self):
        """加载用户配置（对每个字段做类型/范围校验，损坏时自动回退默认值）"""
        config = {
            "default_minutes": self.DEFAULT_MINUTES,
            "sound_path": self.DEFAULT_SOUND_PATH,
            "interval_minutes": self.DEFAULT_INTERVAL_MINUTES,
            "interval_enabled": self.DEFAULT_INTERVAL_ENABLED,
            "selected_builtin_sound": 3,
            "completed_date": date.today().isoformat(),
            "completed_count": 0,
        }

        try:
            config_path = get_config_path()
            if os.path.exists(config_path):
                with open(config_path, 'r', encoding='utf-8') as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    config.update(loaded)
        except Exception as e:
            print(f"加载配置文件失败: {e}")

        # 校验/修复加载到的值，防止脏数据导致启动崩溃
        config["default_minutes"] = _clamp_int(config.get("default_minutes"), self.DEFAULT_MINUTES, 1, 999)
        config["interval_minutes"] = _clamp_int(config.get("interval_minutes"), self.DEFAULT_INTERVAL_MINUTES, 1, 999)
        config["selected_builtin_sound"] = _clamp_int(config.get("selected_builtin_sound"), 3, 0, len(self.builtin_sounds))
        if not isinstance(config.get("sound_path"), str):
            config["sound_path"] = ""
        if not isinstance(config.get("interval_enabled"), bool):
            config["interval_enabled"] = self.DEFAULT_INTERVAL_ENABLED
        config["completed_count"] = _clamp_int(config.get("completed_count"), 0, 0, 10**9)
        if not isinstance(config.get("completed_date"), str):
            config["completed_date"] = date.today().isoformat()

        return config

    def save_config(self):
        """保存用户配置（先写临时文件再原子替换，避免写一半损坏配置）。

        失败时内存中的配置保持完整（下次保存重试即可），并在状态栏
        显示可见提示——console=False 的打包版里 print 用户看不到。
        """
        config_path = get_config_path()
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(
                dir=os.path.dirname(config_path) or ".", suffix=".tmp"
            )
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, config_path)
            tmp_path = None
            if self._save_failed:
                self._save_failed = False
                self._clear_save_warning()
            return True
        except Exception as e:
            print(f"保存配置文件失败: {e}")
            self._save_failed = True
            self._show_save_warning()
            return False
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def _show_save_warning(self):
        """状态栏显示"设置未保存"（计时状态文字不受影响，用窗口标题提示）"""
        if hasattr(self, "status_label"):
            # 不覆盖计时/暂停等核心状态文字；仅在空闲态直接显示
            if not self.is_running:
                self.status_label.config(text="⚠ 本次设置未保存", fg="#F39C12")
            self.root.title("🍅 番茄钟 ⚠ 设置未保存")

    def _clear_save_warning(self):
        """保存成功后清除提示"""
        if hasattr(self, "status_label"):
            if not self.is_running and self.status_label.cget("text") == "⚠ 本次设置未保存":
                self.status_label.config(text="准备就绪", fg="#95A5A6")
            if not self.is_running:
                self.root.title("🍅 番茄钟 - Pomodoro Timer")

    def _roll_daily_count(self):
        """跨天时把"今日专注"计数清零"""
        today = date.today().isoformat()
        if self.config.get("completed_date") != today:
            self.config["completed_date"] = today
            self.config["completed_count"] = 0

    def _check_daily_rollover(self):
        """周期性检查跨天（应用可能连续运行多天）"""
        before = self.config.get("completed_count", 0)
        self._roll_daily_count()
        if self.config.get("completed_count", 0) != before:
            self.count_label.config(text=f"今日专注: {self.config['completed_count']}")
            self.save_config()
        self.root.after(60_000, self._check_daily_rollover)

    def create_widgets(self):
        """创建界面组件"""
        style = ttk.Style()
        style.theme_use('clam')

        # ========== 标题区域 ==========
        title_frame = tk.Frame(self.root, bg="#2C3E50")
        title_frame.pack(pady=15)

        title_label = tk.Label(
            title_frame,
            text="🍅 番茄钟",
            font=("微软雅黑", 28, "bold"),
            fg="#ECF0F1",
            bg="#2C3E50"
        )
        title_label.pack()

        subtitle_label = tk.Label(
            title_frame,
            text="专注工作，高效生活",
            font=("微软雅黑", 11),
            fg="#BDC3C7",
            bg="#2C3E50"
        )
        subtitle_label.pack()

        # ========== 时间显示区域 ==========
        timer_frame = tk.Frame(self.root, bg="#34495E", padx=40, pady=25)
        timer_frame.pack(pady=15, padx=30, fill="x")

        # 初始显示跟随配置，而不是硬编码 25:00
        initial_minutes = self.config["default_minutes"]
        self.remaining_seconds = initial_minutes * 60
        self.remaining_ns = initial_minutes * 60 * 1_000_000_000
        self.total_seconds = initial_minutes * 60

        self.timer_label = tk.Label(
            timer_frame,
            text=f"{initial_minutes:02d}:00",
            font=("Consolas", 64, "bold"),
            fg="#E74C3C",
            bg="#34495E"
        )
        self.timer_label.pack()

        self.status_label = tk.Label(
            timer_frame,
            text="准备就绪",
            font=("微软雅黑", 13),
            fg="#95A5A6",
            bg="#34495E"
        )
        self.status_label.pack(pady=(5, 0))

        # 进度条
        self.progress = ttk.Progressbar(
            timer_frame,
            length=350,
            mode="determinate",
            maximum=100
        )
        self.progress.pack(pady=(10, 0))

        # ========== 时间设置区域 ==========
        settings_frame = tk.Frame(self.root, bg="#2C3E50")
        settings_frame.pack(pady=10, padx=30, fill="x")

        time_frame = tk.Frame(settings_frame, bg="#2C3E50")
        time_frame.pack(fill="x", pady=5)

        time_label = tk.Label(
            time_frame,
            text="⏱️ 设置时间（分钟）：",
            font=("微软雅黑", 11),
            fg="#ECF0F1",
            bg="#2C3E50"
        )
        time_label.pack(side="left")

        vcmd = (self.root.register(self.validate_time_input), '%P')

        self.time_entry = tk.Entry(
            time_frame,
            font=("Consolas", 14),
            width=6,
            justify="center",
            validate='key',
            validatecommand=vcmd
        )
        self.time_entry.pack(side="left", padx=10)
        self.time_entry.insert(0, str(initial_minutes))

        # 快捷时间按钮
        quick_frame = tk.Frame(settings_frame, bg="#2C3E50")
        quick_frame.pack(fill="x", pady=8)

        quick_times = [15, 20, 25, 30, 45, 60]
        self.quick_buttons = []
        for minutes in quick_times:
            btn = tk.Button(
                quick_frame,
                text=f"{minutes}分",
                font=("微软雅黑", 9),
                width=5,
                bg="#3498DB",
                fg="white",
                relief="flat",
                cursor="hand2",
                command=lambda m=minutes: self.set_quick_time(m)
            )
            btn.pack(side="left", padx=3)
            self.quick_buttons.append(btn)

        # ========== 间隔提醒设置 ==========
        interval_frame = tk.Frame(self.root, bg="#2C3E50")
        interval_frame.pack(pady=5, padx=30, fill="x")

        self.interval_enabled_var = tk.BooleanVar(value=self.config["interval_enabled"])

        interval_check = tk.Checkbutton(
            interval_frame,
            text="🔔 间隔提醒",
            font=("微软雅黑", 10),
            fg="#ECF0F1",
            bg="#2C3E50",
            selectcolor="#34495E",
            activebackground="#2C3E50",
            activeforeground="#ECF0F1",
            variable=self.interval_enabled_var,
            command=self.on_interval_toggle
        )
        interval_check.pack(side="left")

        interval_label = tk.Label(
            interval_frame,
            text=" 每",
            font=("微软雅黑", 10),
            fg="#ECF0F1",
            bg="#2C3E50"
        )
        interval_label.pack(side="left")

        ivcmd = (self.root.register(self.validate_interval_input), '%P')

        self.interval_entry = tk.Entry(
            interval_frame,
            font=("Consolas", 12),
            width=4,
            justify="center",
            validate='key',
            validatecommand=ivcmd
        )
        self.interval_entry.pack(side="left", padx=5)
        self.interval_entry.insert(0, str(self.config["interval_minutes"]))
        self.interval_seconds = self.config["interval_minutes"] * 60

        interval_unit = tk.Label(
            interval_frame,
            text="分钟提醒一次",
            font=("微软雅黑", 11),
            fg="#ECF0F1",
            bg="#2C3E50"
        )
        interval_unit.pack(side="left")

        # ========== 窗口置顶设置 ==========
        top_frame = tk.Frame(self.root, bg="#2C3E50")
        top_frame.pack(pady=0, padx=30, fill="x")

        self.always_on_top_var = tk.BooleanVar(value=False)

        top_check = tk.Checkbutton(
            top_frame,
            text="📌 始终置顶",
            font=("微软雅黑", 10),
            fg="#ECF0F1",
            bg="#2C3E50",
            selectcolor="#34495E",
            activebackground="#2C3E50",
            activeforeground="#ECF0F1",
            variable=self.always_on_top_var,
            command=self.toggle_always_on_top
        )
        top_check.pack(side="left")

        # 专注计数显示（按天持久化）
        self.count_label = tk.Label(
            top_frame,
            text=f"今日专注: {self.config['completed_count']}",
            font=("微软雅黑", 10),
            fg="#F1C40F",
            bg="#2C3E50"
        )
        self.count_label.pack(side="right")

        # 绑定快捷键（输入框聚焦时不触发，避免打字误操作）
        self.root.bind('<space>', self._on_space_shortcut)
        self.root.bind('<Escape>', self._on_escape_shortcut)

        # ========== 铃声设置区域 ==========
        sound_section = tk.LabelFrame(
            self.root,
            text=" 🔊 铃声设置 ",
            font=("微软雅黑", 11, "bold"),
            fg="#ECF0F1",
            bg="#2C3E50",
            padx=10,
            pady=10
        )
        sound_section.pack(pady=10, padx=30, fill="x")

        builtin_frame = tk.Frame(sound_section, bg="#2C3E50")
        builtin_frame.pack(fill="x", pady=5)

        builtin_label = tk.Label(
            builtin_frame,
            text="结束铃声：",
            font=("微软雅黑", 10),
            fg="#BDC3C7",
            bg="#2C3E50"
        )
        builtin_label.pack(side="left")

        self.sound_choices = ["自定义..."] + [name for name, _ in self.builtin_sounds]
        self.selected_sound_var = tk.StringVar()

        selected_idx = self.config["selected_builtin_sound"]
        custom_path = self.config["sound_path"]
        missing_custom = (selected_idx == 0 and custom_path
                          and not os.path.exists(custom_path))
        if selected_idx == 0 and custom_path and not missing_custom:
            self.selected_sound_var.set("自定义...")
        else:
            if 0 < selected_idx <= len(self.builtin_sounds):
                self.selected_sound_var.set(self.builtin_sounds[selected_idx - 1][0])
            else:
                fallback_idx = 3 if len(self.builtin_sounds) >= 3 else 1
                self.selected_sound_var.set(self.builtin_sounds[fallback_idx - 1][0])
            if missing_custom or selected_idx == 0:
                # 自定义文件丢失或未设置：回退到内置铃声并写回配置
                self.config["selected_builtin_sound"] = fallback_idx
                self.save_config()
                if missing_custom:
                    self.status_label.config(text="⚠ 自定义铃声文件不存在，已改用内置铃声", fg="#F39C12")

        self.sound_dropdown = ttk.Combobox(
            builtin_frame,
            textvariable=self.selected_sound_var,
            values=self.sound_choices,
            state="readonly",
            width=20,
            font=("微软雅黑", 10)
        )
        self.sound_dropdown.pack(side="left", padx=10)
        self.sound_dropdown.bind("<<ComboboxSelected>>", self.on_sound_selected)

        preview_btn = tk.Button(
            builtin_frame,
            text="▶ 试听",
            font=("微软雅黑", 9),
            bg="#9B59B6",
            fg="white",
            relief="flat",
            cursor="hand2",
            command=self.preview_sound
        )
        preview_btn.pack(side="left", padx=5)

        self.custom_sound_frame = tk.Frame(sound_section, bg="#2C3E50")
        self.custom_sound_frame.pack(fill="x", pady=5)

        # 真实路径只存 config["sound_path"]；输入框仅显示文件名，
        # 不再绑定保存完整路径的 StringVar（避免显示名覆盖真实路径）
        self.sound_path_var = tk.StringVar(value=custom_path)

        custom_label = tk.Label(
            self.custom_sound_frame,
            text="自定义文件：",
            font=("微软雅黑", 10),
            fg="#BDC3C7",
            bg="#2C3E50"
        )
        custom_label.pack(side="left")

        self.sound_entry = tk.Entry(
            self.custom_sound_frame,
            font=("微软雅黑", 9),
            width=22,
            state="readonly"
        )
        self.sound_entry.pack(side="left", padx=5)

        browse_btn = tk.Button(
            self.custom_sound_frame,
            text="浏览",
            font=("微软雅黑", 9),
            bg="#7F8C8D",
            fg="white",
            relief="flat",
            cursor="hand2",
            command=self.browse_sound_file
        )
        browse_btn.pack(side="left", padx=5)

        self._show_sound_name(custom_path)

        if self.selected_sound_var.get() != "自定义...":
            self.custom_sound_frame.pack_forget()

        # ========== 控制按钮区域 ==========
        button_frame = tk.Frame(self.root, bg="#2C3E50")
        button_frame.pack(pady=20)

        self.start_btn = tk.Button(
            button_frame,
            text="▶ 开始",
            font=("微软雅黑", 14, "bold"),
            width=10,
            height=2,
            bg="#27AE60",
            fg="white",
            relief="flat",
            cursor="hand2",
            command=self.start_timer
        )
        self.start_btn.pack(side="left", padx=10)

        self.reset_btn = tk.Button(
            button_frame,
            text="⟲ 重置",
            font=("微软雅黑", 14, "bold"),
            width=10,
            height=2,
            bg="#E74C3C",
            fg="white",
            relief="flat",
            cursor="hand2",
            command=self.reset_timer
        )
        self.reset_btn.pack(side="left", padx=10)

        # ========== 音频后端状态 ==========
        if AUDIO_BACKEND == "pygame":
            backend_text = "音频引擎: pygame"
            backend_color = "#27AE60"
        elif AUDIO_BACKEND == "winsound":
            backend_text = "音频引擎: winsound（建议安装 pygame 获得更好体验）"
            backend_color = "#F39C12"
        else:
            backend_text = "⚠ 无可用音频引擎"
            backend_color = "#E74C3C"

        backend_label = tk.Label(
            self.root,
            text=backend_text,
            font=("微软雅黑", 9),
            fg=backend_color,
            bg="#2C3E50"
        )
        backend_label.pack(side="bottom", pady=10)

    def validate_time_input(self, new_value):
        """验证倒计时时间输入（1-999 分钟，允许暂时清空）"""
        if new_value == "":
            return True
        try:
            value = int(new_value)
            return 1 <= value <= 999
        except ValueError:
            return False

    def validate_interval_input(self, new_value):
        """验证间隔提醒输入（1-999 分钟，允许暂时清空）"""
        if new_value == "":
            return True
        try:
            value = int(new_value)
            return 1 <= value <= 999
        except ValueError:
            return False

    def set_quick_time(self, minutes):
        """设置快捷时间（计时进行中禁用，防止显示与实际倒计时不一致）"""
        if self.is_running:
            return
        self.time_entry.delete(0, tk.END)
        self.time_entry.insert(0, str(minutes))
        self.total_seconds = minutes * 60
        self.remaining_seconds = minutes * 60
        self.remaining_ns = minutes * 60 * 1_000_000_000
        self.update_timer_display(minutes * 60)

    def _set_controls_running(self, running):
        """统一切换输入框/快捷按钮的可用状态"""
        state = "disabled" if running else "normal"
        self.time_entry.config(state=state)
        self.interval_entry.config(state=state)
        for btn in self.quick_buttons:
            btn.config(state=state)

    def on_interval_toggle(self):
        """间隔提醒开关切换"""
        self.config["interval_enabled"] = self.interval_enabled_var.get()
        self.save_config()

    def toggle_always_on_top(self):
        """切换窗口置顶状态"""
        is_top = self.always_on_top_var.get()
        self.root.attributes('-topmost', is_top)

    def on_sound_selected(self, event=None):
        """铃声选择变更"""
        selected = self.selected_sound_var.get()

        if selected == "自定义...":
            self.custom_sound_frame.pack(fill="x", pady=5)
            self.config["selected_builtin_sound"] = 0
        else:
            self.custom_sound_frame.pack_forget()
            for i, (name, _) in enumerate(self.builtin_sounds):
                if name == selected:
                    self.config["selected_builtin_sound"] = i + 1
                    break

        self.save_config()

    def get_current_end_sound_path(self):
        """获取当前结束铃声的真实完整路径。

        自定义路径只从 config 读取（唯一权威来源），绝不从只读输入框
        反推——输入框里只有文件名，按它查找会命中工作目录的同名文件。
        文件丢失时临时回退内置闹钟声，但不清除配置里的原路径。
        """
        selected = self.selected_sound_var.get()

        if selected == "自定义...":
            path = self.config.get("sound_path", "")
            if path and os.path.exists(path):
                return path
            return get_alarm_sound()
        else:
            for name, path in self.builtin_sounds:
                if name == selected:
                    return path

        return get_alarm_sound()

    def preview_sound(self):
        """试听当前选择的铃声"""
        sound_path = self.get_current_end_sound_path()

        if sound_path and os.path.exists(sound_path):
            threading.Thread(target=self._play_sound, args=(sound_path,), daemon=True).start()
        else:
            self.fallback_system_sound()

    def browse_sound_file(self):
        """浏览并选择铃声文件"""
        filetypes = [
            ("音频文件", "*.mp3 *.wav *.ogg *.flac"),
            ("MP3文件", "*.mp3"),
            ("WAV文件", "*.wav"),
            ("所有文件", "*.*")
        ]

        filepath = filedialog.askopenfilename(
            title="选择提示铃声",
            filetypes=filetypes,
            initialdir=os.path.join(os.path.expanduser("~"), "Music")
        )

        if filepath:
            # 真实路径只写 config；输入框仅显示文件名
            self.config["sound_path"] = filepath
            self.sound_path_var.set(filepath)
            self.save_config()
            self._show_sound_name(filepath)
        # 取消选择不修改已有配置

    def _show_sound_name(self, path):
        """在只读输入框中显示文件名（仅展示，不作为路径来源）"""
        self.sound_entry.config(state="normal")
        self.sound_entry.delete(0, tk.END)
        if path:
            self.sound_entry.insert(0, os.path.basename(path))
        self.sound_entry.config(state="readonly")

    def update_timer_display(self, seconds):
        """更新计时器显示"""
        minutes = seconds // 60
        secs = seconds % 60
        time_str = f"{minutes:02d}:{secs:02d}"
        self.timer_label.config(text=time_str)
        self.root.title(f"🍅 {time_str} - Pomodoro Timer")

        if self.total_seconds > 0:
            progress = ((self.total_seconds - seconds) / self.total_seconds) * 100
            self.progress["value"] = progress

    def _cancel_tick(self):
        """取消挂起的计时/提醒回调"""
        if self._after_id is not None:
            self.root.after_cancel(self._after_id)
            self._after_id = None
        if self._reminder_after_id is not None:
            self.root.after_cancel(self._reminder_after_id)
            self._reminder_after_id = None

    def start_timer(self):
        """开始、暂停或继续计时器"""
        if not self.is_running:
            minutes = _clamp_int(self.time_entry.get(), 0, 1, 999)
            if minutes <= 0:
                messagebox.showwarning("输入错误", "请输入 1-999 之间的分钟数！", parent=self.root)
                return

            interval = _clamp_int(self.interval_entry.get(), self.DEFAULT_INTERVAL_MINUTES, 1, 999)
            self.config["default_minutes"] = minutes
            self.config["interval_minutes"] = interval
            self.save_config()

            self.remaining_seconds = minutes * 60
            self.remaining_ns = minutes * 60 * 1_000_000_000
            self.total_seconds = minutes * 60
            self.last_interval_time = self.total_seconds
            self.interval_seconds = interval * 60
            self.is_running = True
            self.is_paused = False
            self.end_at_ns = time.monotonic_ns() + self.remaining_ns

            self.start_btn.config(text="⏸ 暂停", bg="#F39C12")
            self.status_label.config(text="计时中...", fg="#E74C3C")
            self._set_controls_running(True)
            self.update_timer_display(self.remaining_seconds)

            self._after_id = self.root.after(self.TICK_MS, self._tick)

        elif self.is_paused:
            # 继续：用暂停时保存的精确余量重建截止时间（不读显示秒数）
            self.is_paused = False
            self.end_at_ns = time.monotonic_ns() + self.remaining_ns
            self.start_btn.config(text="⏸ 暂停", bg="#F39C12")
            self.status_label.config(text="计时中...", fg="#E74C3C")
            self._after_id = self.root.after(self.TICK_MS, self._tick)

        else:
            # 暂停：按点击时刻重新取样精确余量，绝不沿用显示秒数
            now_ns = time.monotonic_ns()
            if now_ns >= self.end_at_ns:
                # 已到期但刷新回调尚未触发：先结算完成，不允许"暂停"复活会话
                self._cancel_tick()
                self.remaining_ns = 0
                self.remaining_seconds = 0
                self.timer_complete()
                return
            self.remaining_ns = self.end_at_ns - now_ns
            self.is_paused = True
            self._cancel_tick()
            self.start_btn.config(text="▶ 继续", bg="#27AE60")
            self.status_label.config(text="已暂停", fg="#F39C12")

    def _tick(self):
        """主线程计时回调：基于单调时钟截止时间计算剩余量，无累积误差"""
        self._after_id = None
        if not self.is_running or self.is_paused:
            return

        self.remaining_ns = max(0, self.end_at_ns - time.monotonic_ns())
        # 显示秒数只在渲染时向上取整；内部状态始终保留精确余量
        remaining = (self.remaining_ns + 999_999_999) // 1_000_000_000
        if remaining != self.remaining_seconds:
            self.remaining_seconds = remaining
            self.update_timer_display(remaining)
            if self.interval_enabled_var.get():
                self.check_interval_reminder()

        if self.remaining_ns <= 0:
            self.timer_complete()
        else:
            self._after_id = self.root.after(self.TICK_MS, self._tick)

    def check_interval_reminder(self):
        """检查并播放间隔提醒"""
        if self.interval_seconds <= 0:
            return

        elapsed_since_last = self.last_interval_time - self.remaining_seconds

        if elapsed_since_last >= self.interval_seconds and self.remaining_seconds > 0:
            ding_path = get_ding_sound()
            threading.Thread(target=self._play_sound, args=(ding_path,), daemon=True).start()
            self.last_interval_time = self.remaining_seconds

            elapsed_total = self.total_seconds - self.remaining_seconds
            elapsed_min = elapsed_total // 60
            if self.is_running and not self.is_paused:
                self.status_label.config(text=f"已专注 {elapsed_min} 分钟 🔔", fg="#3498DB")
                if self._reminder_after_id is not None:
                    self.root.after_cancel(self._reminder_after_id)
                self._reminder_after_id = self.root.after(1500, self._restore_status)

    def _restore_status(self):
        """提醒文字展示 1.5 秒后恢复（仅在仍正常计时时恢复，避免覆盖暂停等状态）"""
        self._reminder_after_id = None
        if self.is_running and not self.is_paused:
            self.status_label.config(text="计时中...", fg="#E74C3C")

    def timer_complete(self):
        """计时完成处理"""
        self._cancel_tick()
        self.is_running = False
        self.is_paused = False

        self.start_btn.config(text="▶ 开始", bg="#27AE60")
        self.status_label.config(text="🎉 时间到！", fg="#27AE60")
        self._set_controls_running(False)
        self.progress["value"] = 100

        self.play_notification_sound()

        # 更新专注次数（按天持久化）
        self._roll_daily_count()
        self.config["completed_count"] += 1
        self.count_label.config(text=f"今日专注: {self.config['completed_count']}")
        self.save_config()

        # 窗口恢复并显示提示
        if self.root.state() == 'iconic':
            self.root.deiconify()
        self.root.attributes('-topmost', True)  # 临时置顶确保看到提示
        try:
            messagebox.showinfo("番茄钟", "🍅 时间到！\n\n休息一下吧！", parent=self.root)
        finally:
            self.root.attributes('-topmost', self.always_on_top_var.get())

    def _play_sound(self, sound_path):
        """播放音频文件；任何失败都回退到系统提示音，保证用户能听到提醒"""
        if not sound_path or not os.path.exists(sound_path):
            self.fallback_system_sound()
            return

        if AUDIO_BACKEND == "pygame":
            try:
                sound = pygame.mixer.Sound(sound_path)
                channel = sound.play()
                if channel is None:
                    # 所有声道都在忙（已有铃声在播放），无需回退提示音
                    return
                # 等待播放结束：保持 Sound 引用存活，并让失败有机会被检测到
                while channel.get_busy():
                    time.sleep(0.05)
                return
            except Exception as e:
                print(f"pygame播放失败: {e}")
                self.fallback_system_sound()

        elif AUDIO_BACKEND == "winsound":
            try:
                import winsound
                if sound_path.lower().endswith(".wav"):
                    winsound.PlaySound(sound_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
                else:
                    # winsound 只支持 WAV，其他格式用系统提示音兜底
                    winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                return
            except Exception as e:
                print(f"winsound播放失败: {e}")
                self.fallback_system_sound()
        else:
            self.fallback_system_sound()

    def play_notification_sound(self):
        """播放结束提示铃声"""
        sound_path = self.get_current_end_sound_path()

        if sound_path and os.path.exists(sound_path):
            threading.Thread(target=self._play_sound, args=(sound_path,), daemon=True).start()
        else:
            self.fallback_system_sound()

    def fallback_system_sound(self):
        """使用Windows系统提示音"""
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception as e:
            print(f"系统提示音播放失败: {e}")

    def reset_timer(self):
        """重置计时器"""
        self._cancel_tick()
        self.is_running = False
        self.is_paused = False

        minutes = _clamp_int(self.time_entry.get(), self.config["default_minutes"], 1, 999)

        self.remaining_seconds = minutes * 60
        self.remaining_ns = minutes * 60 * 1_000_000_000
        self.total_seconds = minutes * 60
        self.update_timer_display(self.remaining_seconds)

        self.start_btn.config(text="▶ 开始", bg="#27AE60")
        self.status_label.config(text="准备就绪", fg="#95A5A6")
        self._set_controls_running(False)
        self.progress["value"] = 0
        self.root.title("🍅 番茄钟 - Pomodoro Timer")

    def _on_space_shortcut(self, event):
        """空格快捷键：输入框/按钮聚焦时让位给控件本身，避免误触发"""
        w = event.widget
        if isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Button, tk.Checkbutton)):
            return
        self.start_timer()
        return "break"

    def _on_escape_shortcut(self, event):
        """ESC 重置：输入框聚焦时不触发"""
        w = event.widget
        if isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox)):
            return
        self.reset_timer()
        return "break"

    def on_closing(self):
        """窗口关闭处理"""
        self._cancel_tick()
        self.is_running = False

        minutes = _clamp_int(self.time_entry.get(), self.config["default_minutes"], 1, 999)
        self.config["default_minutes"] = minutes
        interval = _clamp_int(self.interval_entry.get(), self.config["interval_minutes"], 1, 999)
        self.config["interval_minutes"] = interval
        self.config["interval_enabled"] = self.interval_enabled_var.get()
        self.save_config()

        # 注意：不要在这里调用 pygame.mixer.quit()——可能仍有播放线程在
        # mixer 内部，并发 quit 会导致原生层崩溃；进程退出会自动释放音频设备
        self.root.destroy()


def main():
    """主函数"""
    # DPI 感知必须在创建 Tk 窗口之前设置，否则 Tk 按错误 DPI 初始化导致模糊
    if sys.platform == "win32":
        try:
            from ctypes import windll, c_void_p, c_bool
            ok = False
            try:
                # Windows 10 1703+：Per-Monitor v2。
                # -4 是 64 位伪句柄，必须声明 argtypes 做符号扩展，
                # 否则按 32 位 int 传参会静默失败（返回 0，不抛异常）
                set_ctx = windll.user32.SetProcessDpiAwarenessContext
                set_ctx.argtypes = [c_void_p]
                set_ctx.restype = c_bool
                ok = bool(set_ctx(c_void_p(-4)))
            except (AttributeError, OSError):
                ok = False
            if not ok:
                # 旧系统回退：系统级 DPI 感知
                windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()

    # 按实际 DPI 同步 Tk 缩放，保证高 DPI 屏下字体/控件清晰
    try:
        dpi = root.winfo_fpixels('1i')
        if dpi > 0:
            root.tk.call('tk', 'scaling', dpi / 72.0)
    except Exception:
        pass

    app = PomodoroTimer(root)
    root.mainloop()


if __name__ == "__main__":
    main()