# tests/test_configuration_shape.py
"""Deployment values are configuration by SHAPE, not by value.

Three structural invariants (see deploy/CONFIGURATION-POLICY.md):

1. One reader: `os.environ` / `os.getenv` appears only in the modules that own
   configuration (settings / config / serve).
2. No default outside settings: a parameter that carries a deployment value
   (cookie, issuer, audience, resource, login/public URL, domain, bind
   host/port, schema, secret, certificate path) may not have a default unless
   it is declared in a settings module.
3. Names are owned by the platform: every variable is `<BRAND>_MAIL_<FIELD>`,
   the brand comes from the one bootstrap variable `APP_BRAND`, and the
   pre-brand names survive as an alias of EVERY key for one release.

All three are independent of the literal, so a future hardcoded value fails
the guard wherever it appears, whatever it says.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from rhosocial.email_tracker.adapters.mcp.config import MailServerSettings

SRC = Path(__file__).resolve().parents[1] / "src"

#: Modules allowed to read the environment (rule 1).
ENV_READERS = ("config", "settings", "serve", "cli")

#: Parameter names that carry a deployment value (rule 2).
VALUE_NAME_PARTS = (
    "cookie",
    "issuer",
    "audience",
    "resource",
    "jwks",
    "login_url",
    "public_url",
    "domain",
    "bind_host",
    "bind_port",
    "schema",
    "secret",
    "cert",
    "samesite",
)

#: The bootstrap variable that names the brand (rule 3).
BRAND_VARIABLE = "APP_BRAND"

#: The brand a deployment gets when it says nothing (rule 3).
DEFAULT_BRAND = "RHOSOCIAL"

#: The application segment of every name this service reads (rule 3).
APP_CODE = "MAIL"

#: The one settings module that owns the namespace (rule 3).
CONFIG = SRC / "rhosocial" / "email_tracker" / "adapters" / "mcp" / "config.py"


class Module:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.text = path.read_text(encoding="utf-8-sig")
        self.tree = ast.parse(self.text)

    @property
    def is_env_reader(self) -> bool:
        return self.path.stem.startswith(ENV_READERS)

    def environment_reads(self) -> list[int]:
        accesses: list[int] = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Attribute) and node.attr in ("environ", "getenv"):
                if isinstance(node.value, ast.Name) and node.value.id == "os":
                    accesses.append(node.lineno)
            elif isinstance(node, ast.Name) and node.id == "environ":
                accesses.append(node.lineno)
        return accesses

    def environment_names(self) -> list[tuple[str, int]]:
        """The literals handed to the environment, by name and line."""
        names: list[tuple[str, int]] = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Subscript):
                if self._is_the_environment(node.value):
                    key = node.slice
                    if isinstance(key, ast.Constant) and isinstance(key.value, str):
                        names.append((key.value, node.lineno))
                continue
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            reads = (isinstance(function, ast.Attribute) and function.attr == "getenv") or (
                isinstance(function, ast.Attribute)
                and function.attr == "get"
                and self._is_the_environment(function.value)
            )
            if not reads or not node.args:
                continue
            key = node.args[0]
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                names.append((key.value, node.lineno))
        return names

    def branded_name_literals(self) -> list[tuple[str, int]]:
        """String constants that spell a whole `<BRAND>_MAIL_<FIELD>` name.

        A complete name in code is the compiled-in brand the rule forbids; the
        brand belongs in one bootstrap read, and every name is composed from
        it.  Docstrings are skipped: prose may show an example name, code may
        not use one.
        """
        docstrings = self._docstrings()
        return [
            (node.value, node.lineno)
            for node in ast.walk(self.tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and self._is_a_whole_name(node.value)
        ]

    def methods_reading_values(self, class_name: str) -> list[str]:
        """The methods of *class_name* that reach into the attribute's mapping."""
        readers: list[str] = []
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.ClassDef) or node.name != class_name:
                continue
            for item in node.body:
                if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if any(self._reads_the_mapping(inner) for inner in ast.walk(item)):
                    readers.append(item.name)
        return readers

    def defaulted_deployment_parameters(self) -> list[tuple[str, int]]:
        found: list[tuple[str, int]] = []
        for node in ast.walk(self.tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            arguments = node.args
            positional = list(arguments.posonlyargs) + list(arguments.args)
            defaults = [None] * (len(positional) - len(arguments.defaults))
            defaults += list(arguments.defaults)
            for parameter, default in zip(positional, defaults, strict=True):
                if self._carries_a_value(default) and self._is_deployment_value(parameter.arg):
                    found.append((parameter.arg, parameter.lineno))
            for parameter, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True):
                if self._carries_a_value(default) and self._is_deployment_value(parameter.arg):
                    found.append((parameter.arg, parameter.lineno))
        return found

    def _docstrings(self) -> set[int]:
        found: set[int] = set()
        for node in ast.walk(self.tree):
            if not isinstance(
                node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                continue
            body = node.body
            if not body or not isinstance(body[0], ast.Expr):
                continue
            value = body[0].value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                found.add(id(value))
        return found

    @staticmethod
    def _is_the_environment(node: ast.expr) -> bool:
        return (
            isinstance(node, ast.Attribute)
            and node.attr == "environ"
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
        )

    @staticmethod
    def _reads_the_mapping(node: ast.AST) -> bool:
        """Whether *node* reads `self.values`, the environment mapping."""
        if not isinstance(node, ast.Call):
            return False
        function = node.func
        return (
            isinstance(function, ast.Attribute)
            and isinstance(function.value, ast.Attribute)
            and function.value.attr == "values"
        )

    @staticmethod
    def _is_a_whole_name(value: str) -> bool:
        parts = value.split("_")
        return len(parts) >= 3 and parts[1] == APP_CODE and parts[0].isupper()

    @staticmethod
    def _carries_a_value(default) -> bool:
        """A default counts when it is a real value, not "unset"."""
        if isinstance(default, ast.Constant):
            return default.value not in (None, "", Ellipsis)
        return default is not None

    @staticmethod
    def _is_deployment_value(name: str) -> bool:
        return any(part in name for part in VALUE_NAME_PARTS)


class SourceScan:
    def __init__(self, path: Path = SRC) -> None:
        self._path = path

    def modules(self) -> list[Module]:
        return [
            Module(item) for item in self._path.rglob("*.py") if "__pycache__" not in item.parts
        ]


class TestConfigurationShape:
    def test_only_a_settings_module_reads_the_environment(self) -> None:
        offenders = [
            (module.path, module.environment_reads())
            for module in SourceScan().modules()
            if not module.is_env_reader and module.environment_reads()
        ]

        assert offenders == [], f"environment read outside a settings module: {offenders}"

    def test_no_deployment_parameter_has_a_default_outside_settings(self) -> None:
        offenders = [
            (module.path, name, line)
            for module in SourceScan().modules()
            if not module.is_env_reader
            for name, line in module.defaulted_deployment_parameters()
        ]

        assert offenders == [], f"defaulted deployment parameter: {offenders}"


class TestBrandedNames:
    """Rule 3: the brand is read once, and every name is composed from it."""

    def test_only_the_bootstrap_variable_is_spelled_by_name(self) -> None:
        """A literal name handed to the environment is the bootstrap or branded."""
        offenders = [
            (module.path, name, line)
            for module in SourceScan().modules()
            if module.is_env_reader
            for name, line in module.environment_names()
            if name != BRAND_VARIABLE and not name.startswith(f"{DEFAULT_BRAND}_")
        ]

        assert offenders == [], f"environment name outside the brand: {offenders}"

    def test_no_module_compiles_the_brand_into_a_name(self) -> None:
        offenders = [
            (module.path, name, line)
            for module in SourceScan().modules()
            for name, line in module.branded_name_literals()
        ]

        assert offenders == [], f"a whole environment name in code: {offenders}"

    def test_every_key_goes_through_the_alias_funnel(self) -> None:
        """One lookup method owns the mapping, so the alias covers every key.

        A reader that reached into `self.values` directly would silently drop
        the pre-brand alias for its key, which is the failure this pins.
        """
        readers = Module(CONFIG).methods_reading_values("EnvironmentTable")

        assert readers == ["lookup"], f"key readers bypassing the alias: {readers}"


class TestBrandedSettings:
    """Rule 3 end to end: `APP_BRAND` rebrands every key, the alias still works."""

    ISSUER = "https://id.example.com/realms/acme"
    PUBLIC_URL = "https://mail.acme.example"
    SECRET = "branded-session-secret"

    def test_app_brand_renames_the_identity_block(self) -> None:
        settings = MailServerSettings.from_env(
            {
                "APP_BRAND": "ACME",
                "ACME_MAIL_IDENTITY_SYSTEM": "agentplane",
                "ACME_MAIL_IDENTITY_OAUTH_ISSUER": self.ISSUER,
                "ACME_MAIL_PUBLIC_URL": self.PUBLIC_URL,
            }
        )

        assert settings.identity_system.value == "agentplane"
        assert settings.identity_oauth is not None
        assert settings.identity_oauth.issuer == self.ISSUER
        assert settings.public_url == self.PUBLIC_URL
        assert settings.resource_url == f"{self.PUBLIC_URL}/mcp"

    def test_the_branded_names_cover_every_key(self) -> None:
        settings = MailServerSettings.from_env(
            {
                "APP_BRAND": "ACME",
                "ACME_MAIL_IDENTITY_SESSION_SECRET": self.SECRET,
                "ACME_MAIL_IDENTITY_SESSION_COOKIE": "ACME_SESSION",
                "ACME_MAIL_IDENTITY_SESSION_SECURE": "true",
                "ACME_MAIL_IDENTITY_SESSION_TTL_SECONDS": "3600",
                "ACME_MAIL_IDENTITY_CSRF_COOKIE": "ACME_CSRF",
                "ACME_MAIL_IDENTITY_LOCALE_COOKIE": "ACME_LOCALE",
                "ACME_MAIL_BIND_HOST": "0.0.0.0",
                "ACME_MAIL_BIND_PORT": "9443",
                "ACME_MAIL_PUBLIC_URL": self.PUBLIC_URL,
                "ACME_MAIL_ALLOWED_HOSTS": "mail.acme.example:*",
                "ACME_MAIL_ALLOWED_ORIGINS": self.PUBLIC_URL,
                "ACME_MAIL_LOG_LEVEL": "DEBUG",
            }
        )

        assert settings.bind_host == "0.0.0.0"
        assert settings.bind_port == 9443
        assert settings.identity_session_secret is not None
        assert settings.identity_session_secret.get_secret_value() == self.SECRET
        assert settings.identity_session_cookie == "ACME_SESSION"
        assert settings.identity_session_secure is True
        assert settings.identity_session_ttl_seconds == 3600
        assert settings.identity_csrf_cookie == "ACME_CSRF"
        assert settings.identity_locale_cookie == "ACME_LOCALE"
        assert settings.effective_allowed_hosts() == ["mail.acme.example:*"]
        assert settings.effective_allowed_origins() == [self.PUBLIC_URL]
        assert settings.log_level == "DEBUG"

    def test_the_alias_works_alone(self) -> None:
        """A deployment that has not renamed yet starts on the pre-brand names."""
        settings = MailServerSettings.from_env(
            {
                "EMAIL_TRACKER_IDENTITY_SYSTEM": "agentplane",
                "EMAIL_TRACKER_IDENTITY_OAUTH_ISSUER": self.ISSUER,
                "EMAIL_TRACKER_PUBLIC_URL": self.PUBLIC_URL,
            }
        )

        assert settings.identity_system.value == "agentplane"
        assert settings.identity_oauth is not None
        assert settings.identity_oauth.issuer == self.ISSUER

    def test_the_alias_works_under_another_brand(self) -> None:
        """The alias is brand-independent: an `ACME` deployment may mix in old names."""
        settings = MailServerSettings.from_env(
            {
                "APP_BRAND": "ACME",
                "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": "old-name-secret",
                "ACME_MAIL_PUBLIC_URL": self.PUBLIC_URL,
            }
        )

        assert settings.identity_session_secret is not None
        assert settings.identity_session_secret.get_secret_value() == "old-name-secret"
        assert settings.public_url == self.PUBLIC_URL

    def test_the_branded_name_wins_over_the_alias(self) -> None:
        settings = MailServerSettings.from_env(
            {
                "APP_BRAND": "ACME",
                "ACME_MAIL_IDENTITY_SESSION_SECRET": self.SECRET,
                "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": "old-name-secret",
                "ACME_MAIL_BIND_PORT": "9443",
                "EMAIL_TRACKER_BIND_PORT": "8000",
            }
        )

        assert settings.identity_session_secret is not None
        assert settings.identity_session_secret.get_secret_value() == self.SECRET
        assert settings.bind_port == 9443

    def test_the_retired_static_token_is_ignored_and_reported(self, caplog: Any) -> None:
        """`local` dropped ``TOKEN``/``TOKEN_FILE``; a leftover value is reported, not used."""
        settings = MailServerSettings.from_env(
            {
                "EMAIL_TRACKER_TOKEN": "retired-operator-token",
                "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": self.SECRET,
            }
        )

        assert not hasattr(settings, "bearer_token")
        assert settings.identity_session_secret is not None
        assert "EMAIL_TRACKER_TOKEN" in caplog.text
        assert "retired" in caplog.text

    def test_the_defaults_are_unchanged(self) -> None:
        """Unset brand and `RHOSOCIAL` are the same deployment, defaults included."""
        blocks = (
            {"EMAIL_TRACKER_IDENTITY_SESSION_SECRET": self.SECRET},
            {"APP_BRAND": "RHOSOCIAL", "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": self.SECRET},
            {
                "APP_BRAND": "RHOSOCIAL",
                "RHOSOCIAL_MAIL_IDENTITY_SESSION_SECRET": self.SECRET,
            },
        )
        for block in blocks:
            settings = MailServerSettings.from_env(block)
            assert settings.identity_system.value == "local"
            assert settings.identity_oauth is None
            assert settings.bind_host == "127.0.0.1"
            assert settings.bind_port == 8000
            assert settings.public_url == "http://127.0.0.1:8000"
            assert settings.identity_session_cookie == "RHOSOCIAL_SESSION"
            assert settings.identity_session_secure is False
            assert settings.identity_session_ttl_seconds == 28800
            assert settings.identity_csrf_cookie == "RHOSOCIAL_CSRF"
            assert settings.identity_locale_cookie == "RHOSOCIAL_LOCALE"
            assert settings.log_level == "WARNING"
            assert settings.allowed_hosts == ()
            assert settings.allowed_origins == ()
