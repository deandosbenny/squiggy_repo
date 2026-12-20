"""Minimal, stdlib-only reader for AT Protocol repository exports (CAR v1).

What it does
  * reads every block in a .car file
  * decodes DAG-CBOR records (posts, reposts, likes, profile)
  * walks the repository's Merkle Search Tree to recover each record's key
    (collection/rkey), which is needed to build bsky.app links
  * keeps raw blocks (images are stored as raw blobs) keyed by CID

Nothing here touches the network.
"""
import base64
import struct
from dataclasses import dataclass, field


# ----------------------------------------------------------------- varints
def read_varint(buf, pos):
    shift, value = 0, 0
    while True:
        b = buf[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if not b & 0x80:
            return value, pos
        shift += 7


# ------------------------------------------------------------------- CBOR
class CborError(ValueError):
    pass


def _cbor(buf, pos):
    """Decode one DAG-CBOR item at pos. Returns (value, new_pos)."""
    if pos >= len(buf):
        raise CborError("truncated")
    ib = buf[pos]
    major, info = ib >> 5, ib & 0x1F
    pos += 1

    def arg(pos, info):
        if info < 24:
            return info, pos
        if info == 24:
            return buf[pos], pos + 1
        if info == 25:
            return struct.unpack(">H", buf[pos:pos + 2])[0], pos + 2
        if info == 26:
            return struct.unpack(">I", buf[pos:pos + 4])[0], pos + 4
        if info == 27:
            return struct.unpack(">Q", buf[pos:pos + 8])[0], pos + 8
        raise CborError("unsupported length encoding")

    if major == 0:  # unsigned int
        return arg(pos, info)
    if major == 1:  # negative int
        n, pos = arg(pos, info)
        return -1 - n, pos
    if major == 2:  # bytes
        n, pos = arg(pos, info)
        return bytes(buf[pos:pos + n]), pos + n
    if major == 3:  # text
        n, pos = arg(pos, info)
        return buf[pos:pos + n].decode("utf-8", "replace"), pos + n
    if major == 4:  # array
        n, pos = arg(pos, info)
        out = []
        for _ in range(n):
            v, pos = _cbor(buf, pos)
            out.append(v)
        return out, pos
    if major == 5:  # map
        n, pos = arg(pos, info)
        out = {}
        for _ in range(n):
            k, pos = _cbor(buf, pos)
            v, pos = _cbor(buf, pos)
            out[k] = v
        return out, pos
    if major == 6:  # tag
        tag, pos = arg(pos, info)
        v, pos = _cbor(buf, pos)
        if tag == 42 and isinstance(v, bytes):  # CID link
            return {"$link": cid_to_string(v[1:])}, pos
        return v, pos
    if major == 7:  # simple / float
        if info == 20:
            return False, pos
        if info == 21:
            return True, pos
        if info == 22:
            return None, pos
        if info == 26:
            return struct.unpack(">f", buf[pos:pos + 4])[0], pos + 4
        if info == 27:
            return struct.unpack(">d", buf[pos:pos + 8])[0], pos + 8
        raise CborError("unsupported simple value")
    raise CborError("unknown major type")


def decode_cbor(data: bytes):
    value, pos = _cbor(data, 0)
    return value


# ------------------------------------------------------------------- CIDs
def cid_to_string(cid_bytes: bytes) -> str:
    """CIDv1 bytes -> multibase base32 string ('b...'), as used in blob refs."""
    return "b" + base64.b32encode(cid_bytes).decode().lower().rstrip("=")


def parse_cid(buf, pos):
    """Return (cid_bytes, codec, new_pos) for a CIDv1 starting at pos."""
    start = pos
    version, pos = read_varint(buf, pos)
    if version != 1:
        raise ValueError("only CIDv1 is supported")
    codec, pos = read_varint(buf, pos)
    _hash_fn, pos = read_varint(buf, pos)
    digest_len, pos = read_varint(buf, pos)
    pos += digest_len
    return bytes(buf[start:pos]), codec, pos


# -------------------------------------------------------------------- CAR
RAW_CODEC = 0x55
DAG_CBOR_CODEC = 0x71


@dataclass
class Car:
    roots: list
    blocks: dict = field(default_factory=dict)   # cid string -> (codec, data bytes)


def read_car(path) -> Car:
    buf = open(path, "rb").read()
    header_len, pos = read_varint(buf, 0)
    header = decode_cbor(buf[pos:pos + header_len])
    pos += header_len
    car = Car(roots=[r["$link"] for r in header.get("roots", [])])
    while pos < len(buf):
        block_len, pos = read_varint(buf, pos)
        end = pos + block_len
        cid_bytes, codec, data_start = parse_cid(buf, pos)
        car.blocks[cid_to_string(cid_bytes)] = (codec, buf[data_start:end])
        pos = end
    return car


# ------------------------------------------------------- repository walk
def _mst_entries(node):
    """Yield (full_key, value_cid_string) and child links from one MST node."""
    left = node.get("l")
    entries = node.get("e", [])
    prev = b""
    out_entries = []
    for e in entries:
        prefix = e.get("p", 0)
        suffix = e.get("k", b"")
        key = prev[:prefix] + suffix
        prev = key
        out_entries.append((key.decode("utf-8", "replace"), e["v"]["$link"], e.get("t")))
    return left, out_entries


def walk_records(car: Car):
    """Yield (collection, rkey, cid_string) for every record in the repository."""
    commit_root = car.roots[0]
    codec, data = car.blocks[commit_root]
    commit = decode_cbor(data)
    stack = [commit["data"]["$link"]]
    while stack:
        cid = stack.pop()
        if cid not in car.blocks:
            continue
        node = decode_cbor(car.blocks[cid][1])
        left, entries = _mst_entries(node)
        if left:
            stack.append(left["$link"])
        for key, value_cid, tree in entries:
            collection, _, rkey = key.partition("/")
            yield collection, rkey, value_cid
            if tree:
                stack.append(tree["$link"])


def load_records(car: Car, wanted=("app.bsky.feed.post", "app.bsky.feed.repost",
                                   "app.bsky.feed.like", "app.bsky.actor.profile")):
    """Return a list of dicts: collection, rkey, cid, record (decoded)."""
    out = []
    for collection, rkey, cid in walk_records(car):
        if cid not in car.blocks:
            continue
        record = decode_cbor(car.blocks[cid][1])
        if record.get("$type") in wanted or collection in wanted:
            out.append({"collection": collection, "rkey": rkey, "cid": cid, "record": record})
    return out
