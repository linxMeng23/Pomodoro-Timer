# -*- coding: utf-8 -*-
"""端口接口(方案第3节)。控制器只认识这些接口,不导入 Tk/pygame/文件代码。"""
from typing import Callable, Optional, Protocol, Any


class Clock(Protocol):
    def now_ns(self) -> int:
        """单调时钟整数纳秒"""
        ...

    def today_iso(self) -> str:
        """本地日期 ISO 字符串(仅用于每日计数归属)"""
        ...


class Scheduler(Protocol):
    def schedule(self, ms: int, callback: Callable[[], None]) -> Any:
        """安排一次性回调,返回句柄"""
        ...

    def cancel(self, handle: Any) -> None:
        ...


class SettingsStore(Protocol):
    def load(self) -> dict:
        """读取并校验配置;损坏时回退默认值"""
        ...

    def save(self, config: dict) -> bool:
        """原子保存;失败返回 False(内存数据保留)"""
        ...


class Audio(Protocol):
    def play(self, kind: str, path: Optional[str] = None) -> None:
        """kind: 'preview' | 'interval' | 'complete';实现负责降级"""
        ...

    def shutdown(self) -> None:
        ...