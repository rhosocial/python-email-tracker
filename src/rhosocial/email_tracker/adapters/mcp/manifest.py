# src/rhosocial/email_tracker/adapters/mcp/manifest.py

"""The document this application publishes to the management plane.

``GET /.well-known/agent-app.json`` answers the platform's ``AppManifest``:
what this service is (its stable ``app_id``, version, source and languages),
where its ends are reachable, which permissions it can judge, and how a caller
is identified.  The document is unauthenticated by design, so nothing here is
a secret -- it names the scopes a token may carry, never a credential.

The model mirrors the platform contract but is declared here rather than
imported from ``rhosocial.agentplane.registry``: the manifest endpoint is served
by this adapter, not by the MCP shell, so the document stays a local model.
Field names and validation follow the published contract, and a test pins them.

Permission labels (machine-readable) are declared here in the six UN working
languages. The human-readable declaration (what each scope allows, who should
hold it, risk, enforcement) lives in :mod:`.catalog` and is rendered by the
``/admin/permissions`` page. Both are derived from the same ``SCOPES`` /
``TOOL_SCOPES`` vocabulary.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from rhosocial.email_tracker import __version__
from rhosocial.email_tracker.adapters.mcp.config import MailServerSettings
from rhosocial.email_tracker.adapters.mcp.scopes import (
    APP_ID,
    MESSAGE_READ,
    MESSAGE_SEND,
    MESSAGE_WRITE,
    SCOPES,
)

APP_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_-]*$")
LANGUAGE_PATTERN = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")
URL_PATTERN = re.compile(r"^https?://\S+$")


class ManifestModel(BaseModel):
    """Base for manifest entries: closed to unknown fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class OwnerView(ManifestModel):
    """Who runs the application, for the operator reading the catalogue."""

    name: str = "Rho Social"
    contact: str = ""


class PermissionView(ManifestModel):
    """One permission the application can judge, with its translated label."""

    name: str
    label: dict[str, str] = Field(default_factory=dict)


class IdentityView(ManifestModel):
    """How a caller's credential is bound to this application."""

    binding: str = "service_token"
    audience: str
    scopes: tuple[str, ...] = ()


class WidgetView(ManifestModel):
    """One dashboard card the application offers."""

    id: str
    kind: str
    title: dict[str, str] = Field(default_factory=dict)
    url: str = ""
    required_permission: str | None = None
    size: str = "normal"
    refresh_seconds: int | None = None


class FeedView(ManifestModel):
    """One recurring digest the application can hand the management plane."""

    id: str
    title: dict[str, str] = Field(default_factory=dict)
    url: str
    required_permission: str | None = None


class AppManifestDocument(ManifestModel):
    """The ``/.well-known/agent-app.json`` document.

    Field order matters where a validator reads an earlier field, so
    ``app_id`` precedes ``permissions`` and ``languages`` precedes
    ``default_language``.
    """

    schema_version: int = Field(default=1, ge=1)
    app_id: str
    name: str = Field(min_length=1)
    version: str
    source: str = ""
    license: str = ""
    owner: OwnerView = Field(default_factory=OwnerView)
    build: dict[str, str] = Field(default_factory=dict)
    languages: tuple[str, ...]
    default_language: str
    entry_points: dict[str, str] = Field(default_factory=dict)
    health: dict[str, str] = Field(default_factory=dict)
    identity: IdentityView
    permissions: tuple[PermissionView, ...] = ()
    widgets: tuple[WidgetView, ...] = ()
    feeds: tuple[FeedView, ...] = ()
    capabilities: dict[str, Any] = Field(default_factory=dict)

    @field_validator("app_id")
    @classmethod
    def check_app_id(cls, value: str) -> str:
        """The app id is the permission namespace prefix."""
        if not APP_ID_PATTERN.match(value):
            raise ValueError(f"not an app id: {value!r}")
        return value

    @field_validator("languages")
    @classmethod
    def check_languages(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """At least one BCP 47 tag; ``zh_CN`` is normalized to ``zh-CN``."""
        if not value:
            raise ValueError("languages must be a non-empty list")
        normalized = tuple(item.replace("_", "-") for item in value)
        for language in normalized:
            if not LANGUAGE_PATTERN.match(language):
                raise ValueError(f"not a language tag: {language!r}")
        return normalized

    @field_validator("default_language")
    @classmethod
    def check_default_language(cls, value: str, info: Any) -> str:
        """The default must be one of the declared languages."""
        normalized = value.replace("_", "-")
        languages = info.data.get("languages", ())
        if normalized not in languages:
            raise ValueError("default_language must be one of the declared languages")
        return normalized

    @field_validator("entry_points", "health")
    @classmethod
    def check_url_map(cls, value: dict[str, str]) -> dict[str, str]:
        """Every advertised end must be an absolute http(s) URL."""
        for name, url in value.items():
            if not URL_PATTERN.match(url):
                raise ValueError(f"{name} is not an http(s) URL: {url!r}")
        return value

    @field_validator("permissions")
    @classmethod
    def check_permissions(
        cls, value: tuple[PermissionView, ...], info: Any
    ) -> tuple[PermissionView, ...]:
        """A permission outside the app id's namespace cannot be granted."""
        app_id = info.data.get("app_id", "")
        for permission in value:
            if not permission.name.startswith(f"{app_id}."):
                raise ValueError(f"permission {permission.name!r} is outside {app_id!r}")
        return value

    def permission_label(self, scope: str) -> dict[str, str]:
        """The translated label for *scope*, or the scope name when unknown."""
        for permission in self.permissions:
            if permission.name == scope:
                return dict(permission.label)
        return {"en": scope}

    def label_for_locale(self, scope: str, locale: str) -> str:
        """One locale's label, falling back across zh_CN/zh-CN then to English."""
        labels = self.permission_label(scope)
        value = labels.get(locale)
        if value:
            return value
        alt = locale.replace("-", "_") if "-" in locale else locale.replace("_", "-")
        value = labels.get(alt)
        if value:
            return value
        return labels.get("en", scope)

    def related_systems(self, *, login_url: str = "", identity_system: str = "") -> dict[str, str]:
        """Non-secret deployment coordinates shown on the permissions page."""
        related: dict[str, str] = {}
        if identity_system:
            related["Identity system"] = identity_system
        if login_url:
            related["Sign-in"] = login_url
        mcp = self.entry_points.get("mcp", "")
        if mcp:
            related["MCP endpoint"] = mcp
        manifest = self.entry_points.get("manifest", "")
        if manifest:
            related["Manifest"] = manifest
        return related


class MailManifestBuilder:
    """Build this service's :class:`AppManifestDocument` from its settings."""

    NAME = "Email Tracker"
    SOURCE = "https://github.com/rhosocial/python-email-tracker"
    LICENSE = "Apache-2.0"
    LANGUAGES = ("en", "zh-CN", "ar", "fr", "ru", "es")
    DEFAULT_LANGUAGE = "en"
    BINDING = "service_token"
    # Machine-readable labels for each scope (six UN working languages).
    PERMISSION_LABELS: dict[str, dict[str, str]] = {
        MESSAGE_READ: {
            "en": "Read messages",
            "zh_CN": "读取邮件",
            "ar": "قراءة الرسائل",
            "fr": "Lire les messages",
            "ru": "Чтение сообщений",
            "es": "Leer mensajes",
        },
        MESSAGE_WRITE: {
            "en": "Write and classify messages",
            "zh_CN": "写入与整理邮件",
            "ar": "كتابة الرسائل وتصنيفها",
            "fr": "Écrire et classer les messages",
            "ru": "Запись и классификация сообщений",
            "es": "Escribir y clasificar mensajes",
        },
        MESSAGE_SEND: {
            "en": "Send messages",
            "zh_CN": "发送邮件",
            "ar": "إرسال الرسائل",
            "fr": "Envoyer des messages",
            "ru": "Отправка сообщений",
            "es": "Enviar mensajes",
        },
    }

    def __init__(self, settings: MailServerSettings) -> None:
        self.settings = settings

    def permissions(self) -> tuple[PermissionView, ...]:
        """One permission per scope, labelled in the six working languages."""
        return tuple(
            PermissionView(
                name=scope,
                label=self.PERMISSION_LABELS.get(scope, {"en": scope}),
            )
            for scope in SCOPES
        )

    def identity(self) -> IdentityView:
        """How a caller's token is bound: the vocabulary this service judges.

        Which credential *is* accepted belongs to the selected identity system
        (an opaque local token or a Keycloak JWT); the manifest states the
        permission vocabulary and the logical audience, never a credential.
        """
        return IdentityView(
            binding=self.BINDING,
            audience=APP_ID,
            scopes=SCOPES,
        )

    def entry_points(self) -> dict[str, str]:
        """The ends this deployment can name."""
        return {
            "mcp": self.settings.mcp_url,
            "manifest": f"{self.settings.public_url}/.well-known/agent-app.json",
        }

    def health(self) -> dict[str, str]:
        """The probe URLs, on the same host as the MCP end."""
        return {
            "live": f"{self.settings.public_url}/livez",
            "ready": f"{self.settings.public_url}/readyz",
        }

    def build(self) -> AppManifestDocument:
        """Assemble the document; call once per application, not per request."""
        return AppManifestDocument(
            app_id=APP_ID,
            name=self.NAME,
            version=__version__,
            source=self.SOURCE,
            license=self.LICENSE,
            languages=self.LANGUAGES,
            default_language=self.DEFAULT_LANGUAGE,
            entry_points=self.entry_points(),
            health=self.health(),
            identity=self.identity(),
            permissions=self.permissions(),
            widgets=(),
            feeds=(),
            capabilities={"directory_snapshot": False},
        )
