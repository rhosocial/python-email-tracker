# tests/adapters/test_permissions_page_static.py
"""The permission declaration, checked against the tables it must mirror.

Two properties matter and neither needs a browser: every scope the service
defines is declared exactly once, and every tool is gated by a declared scope.
Rendering the page then proves the declaration reaches a person.
"""

from __future__ import annotations

from rhosocial.email_tracker.adapters.mcp.catalog import (
    INTERNAL_SCOPES,
    declarations,
)
from rhosocial.email_tracker.adapters.mcp.manifest import MailManifestBuilder
from rhosocial.email_tracker.adapters.mcp.scopes import SCOPES, TOOL_SCOPES
from rhosocial.email_tracker.adapters.web.i18n import (
    DEFAULT_LOCALE,
    normalize_locale,
    resolve_locale,
    translations,
)
from rhosocial.email_tracker.adapters.web.permissions import (
    ACCESS_RULE,
    render_permissions_page,
)
from tests.adapters.identity_support import LocalDeployment


def _manifest():
    return MailManifestBuilder(LocalDeployment.local()).build()


def test_every_scope_is_declared_exactly_once() -> None:
    declared = [item.scope for item in declarations()]
    assert len(declared) == len(set(declared))
    assert set(declared) == set(SCOPES) - INTERNAL_SCOPES


def test_every_tool_is_gated_by_a_declared_scope() -> None:
    declared = {item.scope for item in declarations()}
    # Tools with NO_SCOPE ("") are intentionally ungated (e.g. whoami).
    assert (set(TOOL_SCOPES.values()) - {""}) <= declared | INTERNAL_SCOPES
    for item in declarations():
        assert item.enforced_on or item.surfaces, f"{item.scope} gates nothing"


def test_the_page_names_the_application_its_risks_and_its_tools() -> None:
    page = render_permissions_page(manifest=_manifest(), locale="en")
    assert "mail.messages:read" in page
    assert "mail.messages:write" in page
    assert "list_messages" in page
    assert "append_message" in page
    assert "Not enumerated by this application" in page
    assert ACCESS_RULE in page
    # The declaration never leaks a credential-shaped value.
    assert "Bearer" not in page
    assert "super-secret" not in page


def test_the_arabic_page_declares_right_to_left() -> None:
    page = render_permissions_page(manifest=_manifest(), locale="ar")
    assert 'dir="rtl"' in page
    assert 'lang="ar"' in page


def test_locale_normalization_covers_six_un_languages() -> None:
    assert normalize_locale("en-US") == "en"
    assert normalize_locale("zh-CN") == "zh_CN"
    assert normalize_locale("zh-TW") == "zh_CN"
    assert normalize_locale("zh-Hant-HK") == "zh_CN"
    assert normalize_locale("ar-EG") == "ar"
    assert normalize_locale("fr-CA") == "fr"
    assert normalize_locale("ru-RU") == "ru"
    assert normalize_locale("es-419") == "es"
    # nearest-language mapping
    assert normalize_locale("pt-BR") == "es"
    assert normalize_locale("uk-UA") == "ru"
    assert normalize_locale("fa-IR") == "ar"
    # unrelated falls back to None (caller resolves to default)
    assert normalize_locale("de-DE") is None
    assert normalize_locale("ja-JP") is None


def test_resolve_locale_precedence() -> None:
    assert resolve_locale("fr", "ar") == "fr"
    assert resolve_locale(None, "ar-EG,en;q=0.5") == "ar"
    assert resolve_locale("zh-TW", "en-US") == "zh_CN"
    assert resolve_locale(None, "de-DE") == DEFAULT_LOCALE


def test_each_shipped_locale_catalog_loads_a_representative_string() -> None:
    # English is source (NullTranslations identity) ? gettext returns msgid.
    assert translations("en").gettext("Permissions") == "Permissions"
    # Each shipped translation has a non-empty representative string.
    expected = {
        "zh_CN": "??",
        "ar": "????????",
        "fr": "Autorisations",
        "ru": "??????????",
        "es": "Permisos",
    }
    for locale, text in expected.items():
        assert translations(locale).gettext("Permissions") == text
