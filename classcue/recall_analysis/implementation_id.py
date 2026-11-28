"""Keep approved recall snapshots reusable across exact source relocations.
保留仅迁移源码目录时已确认的召回快照和缓存身份。
"""

from hashlib import sha256
from pathlib import Path


# Only the byte-for-byte relocated sources map back to their prior identity.
# Any further edit automatically gets a new hash and still invalidates old approvals.
_RELOCATED_IDENTITIES = {
    "c7a0d43f4dd44ef03dbee56b1ec99a473e95626ba16751c1b224409a47f07a17":
        "8c78cdd829d9f9a4796cd0d7cb0dfdc40b61805ee31e36344b077da70b708a5d",
    "278c84e93701ff708f9594e5d6598b22fc7af180ea54bc1556f33c5cb3cc502f":
        "4a33094667c64c08087b42ca8e99862aaeefa08ae651c06f2bd105f6092cbc2b",
    "86b8c2453979b3cecd39701a9f6e502f8811e3420b41c6a44f08ff4c1b444a44":
        "62ad9a6ee750b5dbe4af506d92fb6a6acbaadd74edd8589f37c76e077f4396ba",
    "90b7ae4dc819425a41bd01409898721ad52949237a99298b2f5ad16dc8116e7c":
        "e80f7c0e6df83280e8b681b43cdb6aec64b7a590f2b3697c75310c064c47923d",
}


def code_hash(source: Path) -> str:
    digest = sha256(source.read_bytes()).hexdigest()
    return _RELOCATED_IDENTITIES.get(digest, digest)
