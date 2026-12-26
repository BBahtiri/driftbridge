"""Confluent Kafka Schema Registry v1 client and 5-byte wire-frame codec (JSON Schema + optional Avro)."""

from __future__ import annotations

import base64
import io
import json
import struct
from dataclasses import dataclass
from typing import Any

import httpx

from driftbridge.connectors.base import OptionalDependencyError

CONFLUENT_MAGIC_BYTE = 0x00


class SchemaRegistryError(RuntimeError):
    """Raised when Schema Registry resolution or wire-frame decoding fails."""


@dataclass(frozen=True)
class RegisteredSchema:
    """Cached Confluent Schema Registry schema entry."""

    schema_id: int
    schema_type: str
    raw_schema: str
    parsed_schema: dict[str, Any]


class SchemaRegistryClient:
    """HTTP client for Confluent Schema Registry v1 with local ID caching and secret redaction."""

    def __init__(
        self,
        base_url: str,
        *,
        username: str | None = None,
        password: str | None = None,
        bearer_token: str | None = None,
        timeout_s: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._username = username
        self._password = password
        self._bearer_token = bearer_token
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout_s)
        self._cache: dict[int, RegisteredSchema] = {}

    def __repr__(self) -> str:
        auth_mode = (
            "bearer"
            if self._bearer_token
            else ("basic" if self._username is not None else "none")
        )
        return (
            f"SchemaRegistryClient(base_url={self.base_url!r}, "
            f"auth={auth_mode!r}, cached_schemas={len(self._cache)})"
        )

    def __str__(self) -> str:
        return repr(self)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> SchemaRegistryClient:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.schemaregistry.v1+json, application/json",
            "Content-Type": "application/vnd.schemaregistry.v1+json",
        }
        if self._bearer_token:
            headers["Authorization"] = f"Bearer {self._bearer_token}"
        elif self._username is not None:
            raw = f"{self._username}:{self._password or ''}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
        return headers

    def get_schema(self, schema_id: int) -> RegisteredSchema:
        """Fetch and cache a schema definition by numeric ID via `/schemas/ids/{id}`."""
        cached = self._cache.get(schema_id)
        if cached is not None:
            return cached

        resp = self._client.get(
            f"{self.base_url}/schemas/ids/{schema_id}",
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            raise SchemaRegistryError(
                f"Schema Registry lookup for id={schema_id} failed with HTTP {resp.status_code}."
            )
        doc = resp.json()
        raw_schema = doc.get("schema")
        if not isinstance(raw_schema, str) or not raw_schema.strip():
            raise SchemaRegistryError(f"Schema Registry id={schema_id} response missing schema body.")
        schema_type = str(doc.get("schemaType", "AVRO")).upper()
        try:
            parsed = json.loads(raw_schema)
        except json.JSONDecodeError as exc:
            raise SchemaRegistryError(
                f"Schema Registry id={schema_id} contains non-JSON schema definition."
            ) from exc
        if not isinstance(parsed, dict):
            raise SchemaRegistryError(f"Schema Registry id={schema_id} schema must be a JSON object.")

        entry = RegisteredSchema(
            schema_id=schema_id,
            schema_type=schema_type,
            raw_schema=raw_schema,
            parsed_schema=parsed,
        )
        self._cache[schema_id] = entry
        return entry

    def register_schema(
        self,
        subject: str,
        schema: str | dict[str, Any],
        *,
        schema_type: str = "AVRO",
    ) -> int:
        """Register a schema under a Schema Registry subject and return its assigned numeric ID."""
        schema_str = schema if isinstance(schema, str) else json.dumps(schema)
        resp = self._client.post(
            f"{self.base_url}/subjects/{subject}/versions",
            json={"schemaType": schema_type.upper(), "schema": schema_str},
            headers=self._headers(),
        )
        if resp.status_code >= 400:
            raise SchemaRegistryError(
                f"Schema Registry registration for {subject!r} failed with HTTP {resp.status_code}."
            )
        schema_id = resp.json().get("id")
        if not isinstance(schema_id, int):
            raise SchemaRegistryError("Schema Registry registration response missing integer id.")
        return schema_id


def encode_confluent_wire_frame(
    record: dict[str, Any],
    *,
    schema_id: int,
    schema_type: str = "JSON",
    schema: dict[str, Any] | None = None,
) -> bytes:
    """Encode a record with Confluent 5-byte wire framing (`0x00` + big-endian uint32 schema_id)."""
    if schema_id < 0 or schema_id > 0xFFFFFFFF:
        raise ValueError(f"schema_id must fit in unsigned 32-bit int, got {schema_id}.")
    header = struct.pack(">BI", CONFLUENT_MAGIC_BYTE, schema_id)
    kind = schema_type.upper()

    if kind == "JSON":
        return header + json.dumps(record).encode("utf-8")

    if kind == "AVRO":
        try:
            import fastavro
        except ImportError as exc:
            raise OptionalDependencyError("fastavro", "Confluent Avro wire framing") from exc
        if schema is None:
            raise ValueError("Avro schema dict is required when encoding schema_type='AVRO'.")
        parsed = fastavro.parse_schema(schema)
        buf = io.BytesIO()
        fastavro.schemaless_writer(buf, parsed, record)
        return header + buf.getvalue()

    raise SchemaRegistryError(f"Unsupported Schema Registry schema_type {schema_type!r}.")


def decode_confluent_wire_frame(
    payload: bytes,
    *,
    registry: SchemaRegistryClient,
) -> tuple[int, dict[str, Any]]:
    """Decode a Confluent 5-byte wire-framed Kafka value (`JSON` or `AVRO`) via Schema Registry."""
    if len(payload) < 5 or payload[0] != CONFLUENT_MAGIC_BYTE:
        raise SchemaRegistryError("Payload does not start with Confluent 5-byte magic header (0x00).")

    schema_id = struct.unpack(">I", payload[1:5])[0]
    body_bytes = payload[5:]
    reg = registry.get_schema(schema_id)

    if reg.schema_type == "JSON":
        try:
            decoded = json.loads(body_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SchemaRegistryError(
                f"Failed to decode JSON Schema payload for schema_id={schema_id}."
            ) from exc
    elif reg.schema_type == "AVRO":
        try:
            import fastavro
        except ImportError as exc:
            raise OptionalDependencyError("fastavro", "Confluent Avro wire decoding") from exc
        parsed = fastavro.parse_schema(reg.parsed_schema)
        try:
            decoded = fastavro.schemaless_reader(io.BytesIO(body_bytes), parsed)
        except Exception as exc:
            raise SchemaRegistryError(
                f"Failed to decode Avro payload for schema_id={schema_id}."
            ) from exc
    else:
        raise SchemaRegistryError(
            f"Unsupported Schema Registry schema_type {reg.schema_type!r} for schema_id={schema_id}."
        )

    if not isinstance(decoded, dict):
        raise SchemaRegistryError(
            f"Decoded Schema Registry payload for schema_id={schema_id} must be an object."
        )
    return schema_id, decoded
