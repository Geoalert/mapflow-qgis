"""Credentials live in the plugin's own QGIS settings, per environment, never in the QGIS authentication database.

The authentication database asks for its master password (or the system keychain) the first time a secret is
written or read in a QGIS session, which made every sign-in, and every start of QGIS, stop on a password prompt.
The plugin keeps its two secrets in its settings instead, as the 3.x plugin did:

- API token: the token itself; requests carry it as `Authorization: Basic <token>`.
- Browser sign-in: the refresh token, so the sign-in survives a QGIS restart. Access tokens stay in memory.

Signing out removes them. Neither is ever logged.
"""
from __future__ import annotations

import base64
import binascii
from typing import Tuple

from ..config import Config
from ..settings import Settings


def _settings() -> Settings:
    return Settings()


def decode_token(token: str) -> Tuple[str, str]:
    """A Mapflow API token is base64("login:password"); padding is optional."""
    token = (token or "").strip()
    if token.lower().startswith("basic "):
        token = token[6:].strip()
    padded = token + "=" * (-len(token) % 4)
    try:
        login, password = base64.b64decode(padded, validate=True).decode("utf-8").split(":", 1)
    except (binascii.Error, UnicodeDecodeError, ValueError) as error:
        raise ValueError("This doesn't look like a Mapflow API token.") from error
    if not login or not password:
        raise ValueError("This doesn't look like a Mapflow API token.")
    return login, password


def normalize_token(token: str) -> str:
    """The token as it goes into the `Authorization: Basic` header: without a `Basic ` prefix, padded."""
    login, password = decode_token(token)
    return base64.b64encode(f"{login}:{password}".encode("utf-8")).decode("ascii")


def token_login(token: str) -> str:
    """The login inside a token, or "" when there is none."""
    try:
        return decode_token(token)[0]
    except ValueError:
        return ""


def store_token(config: Config, token: str) -> str:
    """Keep the API token for next time (replacing an older one). Returns it normalized. ValueError when it is
    not a Mapflow API token."""
    token = normalize_token(token)
    _settings().setValue(config.token_key, token)
    return token


def load_token(config: Config) -> str:
    return str(_settings().value(config.token_key, "") or "")


def forget_token(config: Config) -> None:
    """Sign out of a token sign-in: delete the stored API token."""
    _settings().remove(config.token_key)


def store_refresh_token(config: Config, token: str) -> bool:
    """Keep the browser sign-in for next time."""
    _settings().setValue(config.refresh_token_key, token)
    return True


def load_refresh_token(config: Config) -> str:
    return str(_settings().value(config.refresh_token_key, "") or "")


def forget_refresh_token(config: Config) -> None:
    _settings().remove(config.refresh_token_key)
