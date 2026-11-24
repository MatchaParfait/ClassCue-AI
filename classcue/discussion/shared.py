"""Provide stable JSON encoding and errors shared by discussion bridges.

提供讨论桥接共用的稳定 JSON 编码和错误类型。
"""

import json


class BridgeFailure(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def encode(value) -> str:
    # The emitted text is used in stored bindings and hashed identifiers.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
