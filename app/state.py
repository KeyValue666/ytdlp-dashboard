"""进程级共享状态（设置存储单例）。"""

from .db import SettingsStore

STORE = SettingsStore()
