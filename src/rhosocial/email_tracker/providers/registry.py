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


@dataclass(frozen=True, slots=True)
class ServerPreset:
    """A preset server endpoint for a provider."""

    role: str
    host: str
    port: int
    tls_mode: str = "ssl"
    auth_mode: str = "app_password"


class ProviderRegistry:
    """Known providers. New providers can be added without core changes."""

    _providers: dict[str, ProviderDescriptor] = {}
    _presets: dict[str, tuple[ServerPreset, ...]] = {}

    @classmethod
    def register(cls, provider: ProviderDescriptor, *, presets: tuple[ServerPreset, ...] = ()) -> None:
        cls._providers[provider.id] = provider
        cls._presets[provider.id] = presets

    @classmethod
    def get(cls, provider_id: str) -> ProviderDescriptor | None:
        return cls._providers.get(provider_id)

    @classmethod
    def list(cls) -> tuple[ProviderDescriptor, ...]:
        return tuple(sorted(cls._providers.values(), key=lambda item: (item.region, item.id)))

    @classmethod
    def presets(cls, provider_id: str) -> tuple[ServerPreset, ...]:
        return cls._presets.get(provider_id, ())


def _builtin() -> None:
    for item, presets in [
        (ProviderDescriptor("qqmail", "QQ Mail", "cn", ("imap", "smtp", "pop3"), ("app_password",), "Authorization code; may require ID command."),
         (ServerPreset("imap", "imap.qq.com", 993, "ssl", "app_password"),
          ServerPreset("smtp", "smtp.qq.com", 465, "ssl", "app_password"),
          ServerPreset("pop3", "pop.qq.com", 995, "ssl", "app_password"))),
        (ProviderDescriptor("netease163", "NetEase 163/126/Yeah", "cn", ("imap", "smtp", "pop3"), ("app_password",), "Authorization code; anti-abuse limits."),
         (ServerPreset("imap", "imap.163.com", 993, "ssl", "app_password"),
          ServerPreset("smtp", "smtp.163.com", 465, "ssl", "app_password"),
          ServerPreset("pop3", "pop.163.com", 995, "ssl", "app_password"))),
        (ProviderDescriptor("tencent_exmail", "Tencent Exmail", "cn", ("imap", "smtp", "pop3"), ("password", "app_password"), "Enterprise policy controlled."),
         (ServerPreset("imap", "imap.exmail.qq.com", 993, "ssl", "password"),
          ServerPreset("smtp", "smtp.exmail.qq.com", 465, "ssl", "password"),
          ServerPreset("pop3", "pop.exmail.qq.com", 995, "ssl", "password"))),
        (ProviderDescriptor("aliyun_exmail", "Aliyun Mail", "cn", ("imap", "smtp", "pop3"), ("password", "app_password"), "Enterprise policy controlled."),
         (ServerPreset("imap", "imap.qiye.aliyun.com", 993, "ssl", "password"),
          ServerPreset("smtp", "smtp.qiye.aliyun.com", 465, "ssl", "password"),
          ServerPreset("pop3", "pop.qiye.aliyun.com", 995, "ssl", "password"))),
        (ProviderDescriptor("netease_qiye", "NetEase Enterprise Mail", "cn", ("imap", "smtp", "pop3"), ("password", "app_password"), "Enterprise policy controlled."),
         (ServerPreset("imap", "imap.qiye.163.com", 993, "ssl", "password"),
          ServerPreset("smtp", "smtp.qiye.163.com", 994, "ssl", "password"),
          ServerPreset("pop3", "pop.qiye.163.com", 995, "ssl", "password"))),
        (ProviderDescriptor("coremail", "Coremail/Generic", "cn", ("imap", "smtp", "pop3"), ("password", "app_password", "oauth2"), "Self-hosted/custom endpoints."), ()),
        (ProviderDescriptor("gmail", "Gmail", "us", ("imap", "smtp", "pop3"), ("oauth2", "app_password"), "OAuth2 preferred; labels/X-GM-RAW quirks."),
         (ServerPreset("imap", "imap.gmail.com", 993, "ssl", "app_password"),
          ServerPreset("smtp", "smtp.gmail.com", 465, "ssl", "app_password"),
          ServerPreset("pop3", "pop.gmail.com", 995, "ssl", "app_password"))),
        (ProviderDescriptor("outlook", "Microsoft 365 / Outlook.com", "us", ("imap", "smtp", "pop3"), ("oauth2",), "Modern auth/OAuth2; Graph is separate family."),
         (ServerPreset("imap", "outlook.office365.com", 993, "ssl", "oauth2"),
          ServerPreset("smtp", "smtp.office365.com", 587, "starttls", "oauth2"),
          ServerPreset("pop3", "outlook.office365.com", 995, "ssl", "oauth2"))),
        (ProviderDescriptor("yahoo", "Yahoo Mail", "us", ("imap", "smtp", "pop3"), ("oauth2", "app_password"), "Rate limits apply."),
         (ServerPreset("imap", "imap.mail.yahoo.com", 993, "ssl", "app_password"),
          ServerPreset("smtp", "smtp.mail.yahoo.com", 465, "ssl", "app_password"),
          ServerPreset("pop3", "pop.mail.yahoo.com", 995, "ssl", "app_password"))),
        (ProviderDescriptor("icloud", "iCloud Mail", "us", ("imap", "smtp"), ("app_password",), "App-specific password."),
         (ServerPreset("imap", "imap.mail.me.com", 993, "ssl", "app_password"),
          ServerPreset("smtp", "smtp.mail.me.com", 587, "starttls", "app_password"))),
        (ProviderDescriptor("fastmail", "Fastmail", "us", ("imap", "smtp"), ("app_password", "oauth2"), "JMAP possible future family."),
         (ServerPreset("imap", "imap.fastmail.com", 993, "ssl", "app_password"),
          ServerPreset("smtp", "smtp.fastmail.com", 465, "ssl", "app_password"))),
        (ProviderDescriptor("proton", "Proton Mail", "us", (), ("app_password",), "Special access (Bridge/proprietary); not plain IMAP."), ()),
        (ProviderDescriptor("generic", "Generic IMAP/SMTP", "global", ("imap", "smtp", "pop3"), ("password", "app_password", "oauth2"), "User-supplied endpoints."), ()),
    ]:
        ProviderRegistry.register(item, presets=presets)


_builtin()
