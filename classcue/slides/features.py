"""Lossless scratch features and bounded views for long-held slide pages.
为长时间停留的 PPT 页面无损暂存画面特征，并限制加载和缓存的特征数量。
"""

from collections import OrderedDict
from collections.abc import Mapping
import hashlib
from pathlib import Path
import tempfile

import numpy as np


def feature_bytes(feature):
    return sum(array.nbytes for array in feature.values())


class FeatureReference(Mapping):
    def __init__(self, store, key):
        self.store, self.key = store, key

    def __getitem__(self, name):
        return self.store.read(self.key)[name]

    def __iter__(self):
        return iter(("rgb", "gray", "edges", "valid"))

    def __len__(self):
        return 4


class FeatureStore:
    def __init__(self, directory, *, memory_budget_bytes):
        self.temporary = tempfile.TemporaryDirectory(
            prefix="features-", dir=Path(directory).resolve())
        self.directory = Path(self.temporary.name)
        self.memory_budget_bytes = memory_budget_bytes
        self.recent = OrderedDict()
        self.recent_bytes = 0
        self.references = {}

    def store(self, feature):
        digest = hashlib.sha256()
        for name in ("rgb", "gray", "edges", "valid"):
            value = feature[name]
            digest.update(repr((name, value.shape, value.dtype.str)).encode())
            digest.update(memoryview(value) if value.flags.c_contiguous else value.tobytes())
        key = digest.hexdigest()
        if key not in self.references:
            np.savez_compressed(self.directory / f"{key}.npz", **feature)
            self.references[key] = FeatureReference(self, key)
        self._remember(key, feature)
        return self.references[key]

    def _remember(self, key, feature):
        if key in self.recent:
            self.recent.move_to_end(key)
            return
        size = feature_bytes(feature)
        # A single large feature can still be read losslessly without keeping
        # it in the cache after the caller is done with it.
        if size > self.memory_budget_bytes:
            return
        while self.recent and (len(self.recent) >= 16 or
                               self.recent_bytes + size > self.memory_budget_bytes):
            _, removed = self.recent.popitem(last=False)
            self.recent_bytes -= feature_bytes(removed)
        self.recent[key] = feature
        self.recent_bytes += size

    def read(self, key):
        if key in self.recent:
            self.recent.move_to_end(key)
            return self.recent[key]
        with np.load(self.directory / f"{key}.npz", allow_pickle=False) as archive:
            feature = {name: archive[name] for name in archive.files}
        self._remember(key, feature)
        return feature

    def close(self):
        self.recent.clear()
        self.recent_bytes = 0
        self.references.clear()
        self.temporary.cleanup()


class MaskedFeature(Mapping):
    def __init__(self, original, band_start, rows, cache):
        self.original, self.band_start, self.rows = original, band_start, rows
        self.cache = cache

    def __getitem__(self, name):
        key = id(self)
        if key not in self.cache:
            feature = {name: value.copy() for name, value in self.original.items()}
            for value in feature.values():
                value[self.band_start:][self.rows] = 0
            self.cache[key] = feature
            while len(self.cache) > 16:
                self.cache.popitem(last=False)
        self.cache.move_to_end(key)
        return self.cache[key][name]

    def __iter__(self):
        return iter(self.original)

    def __len__(self):
        return len(self.original)
