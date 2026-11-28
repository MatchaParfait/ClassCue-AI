"""SQLite transactions that also release their connection on scope exit.
管理 SQLite 连接关闭和数值边界。
"""

import sqlite3


MAX_SQLITE_INTEGER = (1 << 63) - 1


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()
