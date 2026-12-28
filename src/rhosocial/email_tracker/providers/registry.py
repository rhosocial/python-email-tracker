# src/rhosocial/email_tracker/providers/registry.py

"""Provider registry and built-in provider metadata.

This is configuration metadata, not a live connector. Real connectors implement
protocol-family contracts and are registered separately.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProviderDescriptor:
    """Static metadata for a known mail provider."""

    id: str
    name: str
    region: str
    protocols: tuple[str, ...]
    auth_modes: tuple[str, ...]
    notes: str = ""


class ProviderRegistry:
    """Known providers. New providers can be added without core changes."""

    _providers: dict[str, ProviderDescriptor] = {}

    @classmethod
    def register(cls, provider: ProviderDescriptor) -> None:
        cls._providers[provider.id] = provider

    @classmethod
    def get(cls, provider_id: str) -> ProviderDescriptor | None:
        return cls._providers.get(provider_id)

    @classmethod
    def list(cls) -> tuple[ProviderDescriptor, ...]:
        return tuple(sorted(cls._providers.values(), key=lambda item: (item.region, item.id)))


def _builtin() -> None:
    for item in [
        ProviderDescriptor("qqmail", "QQ Mail", "cn", ("imap", "smtp", "pop3"), ("app_password",), "Authorization code; may require ID command."),
        ProviderDescriptor("netease163", "NetEase 163/126/Yeah", "cn", ("imap", "smtp", "pop3"), ("app_password",), "Authorization code; anti-abuse limits."),
        ProviderDescriptor("tencent_exmail", "Tencent Exmail", "cn", ("imap", "smtp", "pop3"), ("password", "app_password"), "Enterprise policy controlled."),
        ProviderDescriptor("aliyun_exmail", "Aliyun Mail", "cn", ("imap", "smtp", "pop3"), ("password", "app_password"), "Enterprise policy controlled."),
        ProviderDescriptor("netease_qiye", "NetEase Enterprise Mail", "cn", ("imap", "smtp", "pop3"), ("password", "app_password"), "Enterprise policy controlled."),
        ProviderDescriptor("coremail", "Coremail/Generic", "cn", ("imap", "smtp", "pop3"), ("password", "app_password", "oauth2"), "Self-hosted/custom endpoints."),
        ProviderDescriptor("gmail", "Gmail", "us", ("imap", "smtp", "pop3"), ("oauth2", "app_password"), "OAuth2 preferred; labels/X-GM-RAW quirks."),
        ProviderDescriptor("outlook", "Microsoft 365 / Outlook.com", "us", ("imap", "smtp", "pop3"), ("oauth2",), "Modern auth/OAuth2; Graph is separate family."),
        ProviderDescriptor("yahoo", "Yahoo Mail", "us", ("imap", "smtp", "pop3"), ("oauth2", "app_password"), "Rate limits apply."),
        ProviderDescriptor("icloud", "iCloud Mail", "us", ("imap", "smtp"), ("app_password",), "App-specific password."),
        ProviderDescriptor("fastmail", "Fastmail", "us", ("imap", "smtp"), ("app_password", "oauth2"), "JMAP possible future family."),
        ProviderDescriptor("proton", "Proton Mail", "us", (), ("app_password",), "Special access (Bridge/proprietary); not plain IMAP."),
        ProviderDescriptor("generic", "Generic IMAP/SMTP", "global", ("imap", "smtp", "pop3"), ("password", "app_password", "oauth2"), "User-supplied endpoints."),
    ]:
        ProviderRegistry.register(item)


_builtin()
