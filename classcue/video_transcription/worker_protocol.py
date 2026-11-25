"""Read JSON events from model subprocesses.

读取模型子进程输出的 JSON 事件。
"""

import json


def read_event(line):
    try:
        value = json.loads(line)
        return value if isinstance(value, dict) else None
    except ValueError:
        return None
