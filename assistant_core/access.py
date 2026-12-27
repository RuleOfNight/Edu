import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Annotated, Literal
from uuid import UUID

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


def valid_identifier(name: str) -> bool:
    """Allow a single physical name. Separators and SQL punctuation are forbidden."""
    return bool(name.strip()) and all(
        ch in "_ " or ch.isalnum() or unicodedata.category(ch) in ("Mn", "Mc") for ch in name
    )


TenantType = Literal["string", "integer"]
SourceType = Literal["sqlite", "clickhouse", "postgres", "mysql"]
SourceId = Annotated[str, StringConstraints(strip_whitespace=False, pattern=r"^[a-z][a-z0-9_]{0,31}$")]


class SourceSpec(Strict):
    source: SourceType
    database: Annotated[str, StringConstraints(strip_whitespace=False, min_length=1)]

    @model_validator(mode="after")
    def check_database(self):
        if self.database != self.database.strip():
            raise ValueError("Unexpected whitespace around database name")
        if self.source == "sqlite":
            # Check both separator styles even when compiling on a non-Windows host.
            path = PureWindowsPath(self.database)
            if (path.anchor or not path.parts or re.search(r'[\x00-\x1f:?#%<>|"*]', self.database)
                    or any(part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()
                           for part in path.parts)):
                raise ValueError("Expected a relative SQLite file under the configuration directory")
        elif not valid_identifier(self.database.replace("-", "_")):
            raise ValueError("Expected a database name without connection parameters")
        return self


class JoinStep(Strict):
    table: str
    schema_name: str | None = None
    tenant_column: str = "tenant_id"
    tenant_type: TenantType = "string"
    local: list[str] = Field(min_length=1)
    remote: list[str] = Field(min_length=1)

    def identifiers(self):
        names = {self.table, self.tenant_column, *self.local, *self.remote}
        if self.schema_name is not None:
            names.add(self.schema_name)
        return names

    @model_validator(mode="after")
    def check_columns(self):
        if not all(map(valid_identifier, self.identifiers())):
            raise ValueError("Invalid join identifier")
        if (len(self.local) != len(self.remote) or len(set(self.local)) != len(self.local)
                or len(set(self.remote)) != len(self.remote)):
            raise ValueError("Expected equally sized lists of distinct join columns")
        return self


class Lookup(Strict):
    column: str
    path: list[JoinStep] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def check_column(self):
        if not valid_identifier(self.column):
            raise ValueError("Invalid lookup column")
        return self


class Resource(Strict):
    source_id: SourceId | None = None
    schema_name: str | None = None
    tenant_column: str = "tenant_id"
    tenant_type: TenantType = "string"
    table: str
    dimensions: dict[str, Literal["string", "integer"]] = Field(min_length=1)
    scope_columns: list[str] = Field(default_factory=list)
    dimension_labels: dict[str, str] = Field(default_factory=dict)
    dimension_domains: dict[str, str] = Field(default_factory=dict)
    lookups: dict[str, Lookup] = Field(default_factory=dict)
    columns: list[str] = Field(min_length=1)
    metric: Literal["sum", "avg", "min", "max", "count", "count_distinct", "document"]
    value: str
    label: str = Field(min_length=1)
    unit: str = ""
    grain: str = Field(min_length=1)
    keywords: list[str] = Field(min_length=1)
    date_column: str | None = None

    def identifiers(self):
        names = {self.table, self.tenant_column, self.value, *self.dimensions, *self.columns}
        if self.date_column is not None:
            names.add(self.date_column)
        if self.schema_name is not None:
            names.add(self.schema_name)
        for lookup in self.lookups.values():
            names.add(lookup.column)
            for step in lookup.path:
                names.update(step.identifiers())
        return names

    def tenant_value(self, tenant_id: str) -> str | int:
        """Convert the host identity only at the boundary of a typed resource."""
        if self.tenant_type == "string":
            return tenant_id
        if not re.fullmatch(r"0|-?[1-9][0-9]{0,18}", tenant_id):
            raise ValueError("Expected a canonical integer tenant_id")
        value = int(tenant_id)
        if not -(2**63) <= value < 2**63:
            raise ValueError("Expected a signed 64-bit tenant_id")
        return value

    @model_validator(mode="after")
    def check_references(self):
        if not all(map(valid_identifier, self.identifiers())):
            raise ValueError("Invalid physical identifier")
        if self.value not in self.columns or len(set(self.columns)) != len(self.columns):
            raise ValueError("Expected distinct columns including the metric value")
        if not self.dimension_labels.keys() <= self.dimensions.keys():
            raise ValueError("Unknown dimension label")
        if not self.dimension_domains.keys() <= self.dimensions.keys() or not all(self.dimension_domains.values()):
            raise ValueError("Expected a nonempty domain for a known dimension")
        if not self.lookups.keys() <= self.dimensions.keys():
            raise ValueError("Unknown lookup dimension")
        required = set(self.scope_columns)
        if len(required) != len(self.scope_columns) or not required <= self.dimensions.keys() - self.lookups.keys():
            raise ValueError("Expected distinct physical dimensions for scope_columns")
        if self.lookups.keys() & {self.value, self.tenant_column, self.date_column}:
            raise ValueError("Lookup dimension conflicts with a reserved column")
        for lookup in self.lookups.values():
            seen = {(self.schema_name, self.table)}
            tenant = self.tenant_column
            for step in lookup.path:
                target = (step.schema_name, step.table)
                if step.tenant_type != self.tenant_type:
                    raise ValueError("Mismatched tenant types in lookup")
                if target in seen or any((x == tenant) != (y == step.tenant_column)
                                         for x, y in zip(step.local, step.remote)):
                    raise ValueError("Cyclic lookup or mismatched tenant keys")
                seen.add(target)
                tenant = step.tenant_column
            if lookup.column == tenant:
                raise ValueError("Cannot expose a parent tenant as a lookup")
        if not all(self.keywords) or not all(self.dimension_labels.values()):
            raise ValueError("Empty keyword or dimension label")
        return self


class Settings(Strict):
    version: Literal[1]
    tenant_id: Annotated[str, StringConstraints(strip_whitespace=False, min_length=1)]
    issuer: str = Field(min_length=1)
    audience: str = Field(min_length=1)
    keys: dict[str, str] = Field(min_length=1, max_length=2)
    resources: dict[str, Resource] = Field(min_length=1)
    period_start_day: int = Field(default=1, ge=1, le=28)
    timezone: str = "Asia/Ho_Chi_Minh"
    source: SourceType = "sqlite"
    sources: dict[SourceId, SourceSpec] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_resources(self):
        if not self.sources and "source" not in self.model_fields_set:
            raise ValueError("Expected source or nonempty sources")
        if "db" in self.sources:
            raise ValueError("Source id db is reserved for ASSISTANT_DB credentials")
        if self.tenant_id != self.tenant_id.strip():
            raise ValueError("Unexpected whitespace around tenant_id")
        for name, res in self.resources.items():
            res.tenant_value(self.tenant_id)
            if not re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", name):
                raise ValueError("Invalid resource id")
            dialect = self.source
            if self.sources:
                if res.source_id not in self.sources:
                    raise ValueError("Every resource must reference a configured source")
                dialect = self.sources[res.source_id].source
            elif res.source_id is not None:
                raise ValueError("source_id requires sources")
            if dialect == "clickhouse" and res.lookups:
                raise ValueError("ClickHouse does not support compiled lookups")
            # PostgreSQL silently truncates longer identifiers, even inside quotes.
            if dialect == "postgres" and any(len(i.encode("utf8")) > 63 for i in res.identifiers()):
                raise ValueError("PostgreSQL identifiers must fit in 63 bytes")
        return self


def valid_dimension_values(resource, field, values):
    expected = {"integer": int, "string": str}.get(resource.dimensions.get(field))
    return (1 <= len(values) <= 500 and
            all(type(x) is expected and (bool(x.strip()) if expected is str else -(2**63) <= x < 2**63)
                for x in values))


def valid_scope(resource, scope):
    if not scope or any(field not in scope for field in resource.scope_columns):
        return False
    return all(valid_dimension_values(resource, field, values) for field, values in scope.items())


class Grant(Strict):
    model_config = ConfigDict(str_strip_whitespace=False)
    resource: str
    action: Literal["read"]
    scope: dict[str, list[str | int]] = Field(min_length=1, max_length=32)


class Ticket(Strict):
    model_config = ConfigDict(str_strip_whitespace=False)
    ver: Literal[1]
    sub: str = Field(min_length=1, max_length=256)
    tenant_id: str
    iss: str
    aud: str
    iat: int
    exp: int
    jti: str
    grants: list[Grant] = Field(max_length=256)


@dataclass(frozen=True)
class Context:
    ticket: Ticket
    partition: str

    def scopes(self, name):
        return [g.scope for g in self.ticket.grants if g.resource == name]


class Authority:
    def __init__(self, path):
        path = Path(path)
        raw = path.read_bytes()
        self.cfg = Settings.model_validate_json(raw)
        self.version = hashlib.sha256(raw).hexdigest()
        self.keys = {}
        for kid, filename in self.cfg.keys.items():
            key = serialization.load_pem_public_key((path.parent / filename).read_bytes())
            if not kid or not isinstance(key, rsa.RSAPublicKey) or key.key_size < 2048:
                raise ValueError("Expected named RSA public key of at least 2048 bits")
            self.keys[kid] = key

    def verify(self, header: str, session: str) -> Context:
        try:
            kind, token = header.split(" ", 1)
            if kind.lower() != "bearer" or len(token) > 65536:
                raise ValueError()
            kid = jwt.get_unverified_header(token)["kid"]
            payload = jwt.decode(token, self.keys[kid], algorithms=["RS256"],
                                 issuer=self.cfg.issuer, audience=self.cfg.audience,
                                 options={"strict_aud": True, "require": list(Ticket.model_fields)})
            if (payload["tenant_id"] != self.cfg.tenant_id or type(payload["ver"]) is not int
                    or payload["ver"] != 1 or not 0 < payload["exp"] - payload["iat"] <= 300):
                raise ValueError()
            UUID(payload["jti"])
        except (jwt.InvalidTokenError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            raise HTTPException(401, "Vé không hợp lệ hoặc hết hạn.") from None
        try:
            ticket = Ticket.model_validate(payload)
            if not ticket.grants:
                raise ValueError()
            for grant in ticket.grants:
                resource = self.cfg.resources[grant.resource]
                if not valid_scope(resource, grant.scope):
                    raise ValueError()
        except (KeyError, ValueError, ValidationError):
            raise HTTPException(403, "Quyền dữ liệu không hợp lệ.") from None
        fields = [ticket.tenant_id, ticket.iss, ticket.sub, session, payload["grants"], self.version]
        return Context(ticket, hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest())
