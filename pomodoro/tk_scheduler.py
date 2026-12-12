# -*- coding: utf-8 -*-
"""Tk after 调度适配器:实现 ports.Scheduler。"""
import tkinter as tk


class TkScheduler:
    def __init__(self, root: tk.Tk):
        self.root = root

    def schedule(self, ms: int, callback):
        return self.root.after(ms, callback)

    def cancel(self, handle):
        try:
            self.root.after_cancel(handle)
        except (ValueError, tk.TclError):
            pass  # 已触发/已取消的句柄