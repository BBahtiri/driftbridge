"""Pure-Python Eclipse Sparkplug B v1.0 binary Protobuf wire encoder and decoder (zero protoc dependency)."""

from __future__ import annotations

import struct
from enum import IntEnum
from typing import Any


class SparkplugProtobufError(ValueError):
    """Raised when a binary Sparkplug B Protobuf wire frame is truncated or malformed."""


class SparkplugDataType(IntEnum):
    """Official Eclipse Sparkplug B v1.0 DataType enum values."""

    UNKNOWN = 0
    INT8 = 1
    INT16 = 2
    INT32 = 3
    INT64 = 4
    UINT8 = 5
    UINT16 = 6
    UINT32 = 7
    UINT64 = 8
    FLOAT = 9
    DOUBLE = 10
    BOOLEAN = 11
    STRING = 12
    DATETIME = 13
    TEXT = 14


def _encode_varint(value: int) -> bytes:
    if value < 0:
        value &= (1 << 64) - 1
    out = bytearray()
    while True:
        chunk = value & 0x7F
        value >>= 7
        if value:
            out.append(chunk | 0x80)
        else:
            out.append(chunk)
            break
    return bytes(out)


def _decode_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    length = len(buf)
    while True:
        if pos >= length:
            raise SparkplugProtobufError("Truncated varint in Sparkplug B wire frame.")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
        if shift >= 70:
            raise SparkplugProtobufError("Overlong varint (>10 bytes) in Sparkplug B wire frame.")


def _encode_tag(field_number: int, wire_type: int) -> bytes:
    return _encode_varint((field_number << 3) | wire_type)


def _encode_len_delim(field_number: int, data: bytes) -> bytes:
    return _encode_tag(field_number, 2) + _encode_varint(len(data)) + data


def _read_field(buf: bytes, pos: int) -> tuple[int, int, Any, int]:
    tag, pos = _decode_varint(buf, pos)
    field_number = tag >> 3
    wire_type = tag & 0x07
    if field_number == 0:
        raise SparkplugProtobufError("Invalid Protobuf field number 0.")

    if wire_type == 0:
        val, pos = _decode_varint(buf, pos)
        return field_number, wire_type, val, pos
    if wire_type == 1:
        if pos + 8 > len(buf):
            raise SparkplugProtobufError("Truncated 64-bit fixed field in Sparkplug B wire frame.")
        return field_number, wire_type, buf[pos : pos + 8], pos + 8
    if wire_type == 2:
        size, pos = _decode_varint(buf, pos)
        if pos + size > len(buf):
            raise SparkplugProtobufError("Truncated length-delimited field in Sparkplug B wire frame.")
        return field_number, wire_type, buf[pos : pos + size], pos + size
    if wire_type == 5:
        if pos + 4 > len(buf):
            raise SparkplugProtobufError("Truncated 32-bit fixed field in Sparkplug B wire frame.")
        return field_number, wire_type, buf[pos : pos + 4], pos + 4

    raise SparkplugProtobufError(f"Unsupported Protobuf wire type {wire_type}.")


def _encode_property_value(val: Any) -> bytes:
    buf = bytearray()
    if val is None:
        buf.extend(_encode_tag(1, 0) + _encode_varint(int(SparkplugDataType.STRING)))
        buf.extend(_encode_tag(2, 0) + _encode_varint(1))
        return bytes(buf)
    if isinstance(val, bool):
        buf.extend(_encode_tag(1, 0) + _encode_varint(int(SparkplugDataType.BOOLEAN)))
        buf.extend(_encode_tag(7, 0) + _encode_varint(1 if val else 0))
        return bytes(buf)
    if isinstance(val, int):
        buf.extend(_encode_tag(1, 0) + _encode_varint(int(SparkplugDataType.INT64)))
        buf.extend(_encode_tag(4, 0) + _encode_varint(val))
        return bytes(buf)
    if isinstance(val, float):
        buf.extend(_encode_tag(1, 0) + _encode_varint(int(SparkplugDataType.DOUBLE)))
        buf.extend(_encode_tag(6, 1) + struct.pack("<d", val))
        return bytes(buf)
    text = str(val).encode("utf-8")
    buf.extend(_encode_tag(1, 0) + _encode_varint(int(SparkplugDataType.STRING)))
    buf.extend(_encode_len_delim(8, text))
    return bytes(buf)


def _decode_property_value(buf: bytes) -> Any:
    pos = 0
    is_null = False
    value: Any = None
    while pos < len(buf):
        field_num, wire_type, raw, pos = _read_field(buf, pos)
        if field_num == 2 and wire_type == 0:
            is_null = bool(raw)
        elif field_num in (3, 4) and wire_type == 0:
            value = int(raw)
        elif field_num == 5 and wire_type == 5:
            value = struct.unpack("<f", raw)[0]
        elif field_num == 6 and wire_type == 1:
            value = struct.unpack("<d", raw)[0]
        elif field_num == 7 and wire_type == 0:
            value = bool(raw)
        elif field_num == 8 and wire_type == 2:
            value = raw.decode("utf-8", errors="replace")
    return None if is_null else value


def _encode_property_set(props: dict[str, Any]) -> bytes:
    buf = bytearray()
    for k, v in props.items():
        buf.extend(_encode_len_delim(1, str(k).encode("utf-8")))
        buf.extend(_encode_len_delim(2, _encode_property_value(v)))
    return bytes(buf)


def _decode_property_set(buf: bytes) -> dict[str, Any]:
    pos = 0
    keys: list[str] = []
    values: list[Any] = []
    while pos < len(buf):
        field_num, wire_type, raw, pos = _read_field(buf, pos)
        if field_num == 1 and wire_type == 2:
            keys.append(raw.decode("utf-8", errors="replace"))
        elif field_num == 2 and wire_type == 2:
            values.append(_decode_property_value(raw))
    return dict(zip(keys, values, strict=False))


def _encode_metric(metric: dict[str, Any]) -> bytes:
    buf = bytearray()
    name = metric.get("name")
    if isinstance(name, str) and name:
        buf.extend(_encode_len_delim(1, name.encode("utf-8")))

    alias = metric.get("alias")
    if isinstance(alias, int) and not isinstance(alias, bool):
        buf.extend(_encode_tag(2, 0) + _encode_varint(alias))

    ts = metric.get("timestamp")
    if isinstance(ts, int) and not isinstance(ts, bool):
        buf.extend(_encode_tag(3, 0) + _encode_varint(ts))

    is_null = bool(metric.get("is_null", False)) or metric.get("value") is None
    val = metric.get("value")
    datatype = metric.get("datatype")
    if datatype is None:
        if isinstance(val, bool):
            datatype = int(SparkplugDataType.BOOLEAN)
        elif isinstance(val, str):
            datatype = int(SparkplugDataType.STRING)
        elif isinstance(val, (int, float)):
            datatype = int(SparkplugDataType.DOUBLE)
        else:
            datatype = int(SparkplugDataType.DOUBLE)
    buf.extend(_encode_tag(4, 0) + _encode_varint(int(datatype)))

    if metric.get("is_historical"):
        buf.extend(_encode_tag(5, 0) + _encode_varint(1))
    if metric.get("is_transient"):
        buf.extend(_encode_tag(6, 0) + _encode_varint(1))
    if is_null:
        buf.extend(_encode_tag(7, 0) + _encode_varint(1))

    props = metric.get("properties")
    if isinstance(props, dict) and props:
        buf.extend(_encode_len_delim(9, _encode_property_set(props)))

    # Strict ⊥ safety: NEVER encode a numeric fallback (0.0) when is_null is True!
    if not is_null and val is not None:
        if isinstance(val, bool) or datatype == int(SparkplugDataType.BOOLEAN):
            buf.extend(_encode_tag(14, 0) + _encode_varint(1 if val else 0))
        elif isinstance(val, str) or datatype in (
            int(SparkplugDataType.STRING),
            int(SparkplugDataType.TEXT),
        ):
            buf.extend(_encode_len_delim(15, str(val).encode("utf-8")))
        elif datatype == int(SparkplugDataType.FLOAT):
            buf.extend(_encode_tag(12, 5) + struct.pack("<f", float(val)))
        elif datatype in (
            int(SparkplugDataType.INT8),
            int(SparkplugDataType.INT16),
            int(SparkplugDataType.INT32),
            int(SparkplugDataType.UINT8),
            int(SparkplugDataType.UINT16),
            int(SparkplugDataType.UINT32),
        ):
            buf.extend(_encode_tag(10, 0) + _encode_varint(int(val)))
        elif datatype in (int(SparkplugDataType.INT64), int(SparkplugDataType.UINT64)):
            buf.extend(_encode_tag(11, 0) + _encode_varint(int(val)))
        else:
            buf.extend(_encode_tag(13, 1) + struct.pack("<d", float(val)))

    return bytes(buf)


def _decode_metric(buf: bytes) -> dict[str, Any]:
    pos = 0
    metric: dict[str, Any] = {"is_null": False, "value": None}
    while pos < len(buf):
        field_num, wire_type, raw, pos = _read_field(buf, pos)
        if field_num == 1 and wire_type == 2:
            metric["name"] = raw.decode("utf-8", errors="replace")
        elif field_num == 2 and wire_type == 0:
            metric["alias"] = int(raw)
        elif field_num == 3 and wire_type == 0:
            metric["timestamp"] = int(raw)
        elif field_num == 4 and wire_type == 0:
            metric["datatype"] = int(raw)
        elif field_num == 5 and wire_type == 0:
            metric["is_historical"] = bool(raw)
        elif field_num == 6 and wire_type == 0:
            metric["is_transient"] = bool(raw)
        elif field_num == 7 and wire_type == 0:
            metric["is_null"] = bool(raw)
        elif field_num == 9 and wire_type == 2:
            metric["properties"] = _decode_property_set(raw)
        elif field_num == 10 and wire_type == 0:
            val = int(raw)
            if metric.get("datatype") in (1, 2, 3):
                val &= 0xFFFFFFFF
                if val >= (1 << 31):
                    val -= 1 << 32
            metric["value"] = val
        elif field_num == 11 and wire_type == 0:
            val = int(raw)
            if metric.get("datatype") == 4 and val >= (1 << 63):
                val -= 1 << 64
            metric["value"] = val
        elif field_num == 12 and wire_type == 5:
            metric["value"] = struct.unpack("<f", raw)[0]
        elif field_num == 13 and wire_type == 1:
            metric["value"] = struct.unpack("<d", raw)[0]
        elif field_num == 14 and wire_type == 0:
            metric["value"] = bool(raw)
        elif field_num == 15 and wire_type == 2:
            metric["value"] = raw.decode("utf-8", errors="replace")

    if metric["is_null"]:
        metric["value"] = None
    return metric


def encode_sparkplug_payload(payload: dict[str, Any]) -> bytes:
    """Encode a Sparkplug B Payload dictionary to binary Protobuf wire bytes."""
    buf = bytearray()
    ts = payload.get("timestamp")
    if isinstance(ts, int) and not isinstance(ts, bool):
        buf.extend(_encode_tag(1, 0) + _encode_varint(ts))

    for metric in payload.get("metrics") or []:
        if isinstance(metric, dict):
            buf.extend(_encode_len_delim(2, _encode_metric(metric)))

    seq = payload.get("seq")
    if isinstance(seq, int) and not isinstance(seq, bool):
        buf.extend(_encode_tag(3, 0) + _encode_varint(seq))

    uuid_val = payload.get("uuid") or payload.get("traceparent")
    if isinstance(uuid_val, str) and uuid_val:
        buf.extend(_encode_len_delim(4, uuid_val.encode("utf-8")))

    body = payload.get("body")
    if isinstance(body, (bytes, bytearray)) and body:
        buf.extend(_encode_len_delim(5, bytes(body)))

    return bytes(buf)


def decode_sparkplug_payload(data: bytes) -> dict[str, Any]:
    """Decode binary Sparkplug B Protobuf wire bytes into a normalized Payload dictionary."""
    if not data:
        raise SparkplugProtobufError("Empty binary Sparkplug B payload.")
    pos = 0
    out: dict[str, Any] = {"metrics": []}
    while pos < len(data):
        field_num, wire_type, raw, pos = _read_field(data, pos)
        if field_num == 1 and wire_type == 0:
            out["timestamp"] = int(raw)
        elif field_num == 2 and wire_type == 2:
            out["metrics"].append(_decode_metric(raw))
        elif field_num == 3 and wire_type == 0:
            out["seq"] = int(raw)
        elif field_num == 4 and wire_type == 2:
            out["uuid"] = raw.decode("utf-8", errors="replace")
        elif field_num == 5 and wire_type == 2:
            out["body"] = bytes(raw)
    return out
