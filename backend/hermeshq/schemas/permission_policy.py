import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

_DOMINIO_RE = re.compile(r"^\.?[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def _validate_domains(value: list) -> list:
    if not isinstance(value, list):
        raise ValueError("must be a list of domains")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError("must be a list of domains")
        domain = item.strip().lower().rstrip(".")
        if domain.startswith("*."):
            domain = domain[1:]
        if not _DOMINIO_RE.fullmatch(domain):
            raise ValueError(f"{item!r} is not a domain (use example.com or .example.com for subdomains)")
        if domain not in normalized:
            normalized.append(domain)
    return normalized


def _validate_rule_object(
    value: dict | None,
    list_fields: tuple[str, ...],
    boolean_fields: tuple[str, ...] = (),
) -> dict | None:
    if value is None:
        return value
    for field in list_fields:
        configured = value.get(field)
        if configured is not None and (
            not isinstance(configured, list) or any(not isinstance(item, str) for item in configured)
        ):
            raise ValueError(f"{field} must be a list of strings")
    for field in boolean_fields:
        configured = value.get(field)
        if configured is not None and not isinstance(configured, bool):
            raise ValueError(f"{field} must be a boolean")
    return value


class PermissionPolicyBase(BaseModel):
    name: str = Field(..., max_length=255)
    description: str | None = None
    tool_rules: dict = Field(default_factory=lambda: {"allow": ["*"], "deny": []})
    path_rules: dict = Field(default_factory=lambda: {"allow_paths": ["/workspace/**"], "deny_paths": []})
    command_rules: dict = Field(default_factory=lambda: {"allow": [], "deny": []})
    network_rules: dict = Field(default_factory=lambda: {"deny_all": False})
    approval_rules: dict = Field(
        default_factory=lambda: {"require_approval_for": [], "auto_approve_threshold": "medium"}
    )

    @field_validator("tool_rules", "command_rules")
    @classmethod
    def validate_allow_deny_rules(cls, value: dict) -> dict:
        return _validate_rule_object(value, ("allow", "deny")) or {}

    @field_validator("path_rules")
    @classmethod
    def validate_path_rules(cls, value: dict) -> dict:
        return _validate_rule_object(value, ("allow_paths", "deny_paths")) or {}

    @field_validator("network_rules")
    @classmethod
    def validate_network_rules(cls, value: dict) -> dict:
        rules = _validate_rule_object(value, ("allow_domains", "deny_domains"), ("deny_all",)) or {}
        for field in ("allow_domains", "deny_domains"):
            if rules.get(field) is not None:
                rules[field] = _validate_domains(rules[field])
        return rules

    @field_validator("approval_rules")
    @classmethod
    def validate_approval_rules(cls, value: dict) -> dict:
        return _validate_rule_object(value, ("require_approval_for",)) or {}


class PermissionPolicyCreate(PermissionPolicyBase):
    pass


class PermissionPolicyUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    tool_rules: dict | None = None
    path_rules: dict | None = None
    command_rules: dict | None = None
    network_rules: dict | None = None
    approval_rules: dict | None = None

    @field_validator("tool_rules", "command_rules")
    @classmethod
    def validate_allow_deny_rules(cls, value: dict | None) -> dict | None:
        return _validate_rule_object(value, ("allow", "deny"))

    @field_validator("path_rules")
    @classmethod
    def validate_path_rules(cls, value: dict | None) -> dict | None:
        return _validate_rule_object(value, ("allow_paths", "deny_paths"))

    @field_validator("network_rules")
    @classmethod
    def validate_network_rules(cls, value: dict | None) -> dict | None:
        rules = _validate_rule_object(value, ("allow_domains", "deny_domains"), ("deny_all",))
        if rules is None:
            return None
        for field in ("allow_domains", "deny_domains"):
            if rules.get(field) is not None:
                rules[field] = _validate_domains(rules[field])
        return rules

    @field_validator("approval_rules")
    @classmethod
    def validate_approval_rules(cls, value: dict | None) -> dict | None:
        return _validate_rule_object(value, ("require_approval_for",))


class PermissionPolicyRead(PermissionPolicyBase):
    id: str
    is_system: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PermissionTestRequest(BaseModel):
    tool: str
    input: dict = Field(default_factory=dict)


class PermissionTestResult(BaseModel):
    allowed: bool
    reason: str | None = None
    policy_name: str | None = None
    requires_approval: bool = False
    tool_loaded: bool | None = None


class EffectiveNetworkRead(BaseModel):
    mode: Literal["open", "closed", "installation"]
    allow_domains: list[str] = Field(default_factory=list)
    deny_domains: list[str] = Field(default_factory=list)
    source: str


class EffectivePermissionsRead(BaseModel):
    network: EffectiveNetworkRead
    toolsets: list[str] = Field(default_factory=list)
    disabled_toolsets: list[str] = Field(default_factory=list)
    full_access: bool = False
