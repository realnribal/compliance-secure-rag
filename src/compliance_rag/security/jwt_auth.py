"""JWT signés HS256 portant un rôle (analyst | auditor | admin).

Le rôle du jeton est la seule source du rôle transmis à PostgreSQL (``app.role``).
Option Keycloak (profil Docker ``--profile sso``) : si ``KEYCLOAK_JWKS_URL`` est défini,
les jetons RS256 émis par Keycloak sont aussi acceptés et le rôle est lu dans le claim
configuré (``KEYCLOAK_ROLE_CLAIM``, par défaut ``realm_access.roles``).

CLI de démonstration :
    python -m compliance_rag.security.jwt_auth --role auditor
    compliance-rag-token --role analyst --ttl-minutes 120
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from typing import Any

import jwt

from compliance_rag.config import ROLES, Role, Settings, get_settings

ALGORITHM = "HS256"


class AuthError(Exception):
    """Jeton absent, invalide, expiré ou sans rôle autorisé."""


@dataclass(frozen=True)
class Principal:
    subject: str
    role: Role
    issuer: str


def create_access_token(
    role: Role,
    subject: str | None = None,
    ttl_minutes: int | None = None,
    settings: Settings | None = None,
) -> str:
    if role not in ROLES:
        raise ValueError(f"Rôle inconnu : {role!r}. Attendus : {', '.join(ROLES)}")
    settings = settings or get_settings()
    now = int(time.time())
    ttl = ttl_minutes if ttl_minutes is not None else settings.jwt_ttl_minutes
    payload = {
        "sub": subject or f"demo-{role}",
        "role": role,
        "iss": settings.jwt_issuer,
        "iat": now,
        "exp": now + ttl * 60,
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=ALGORITHM)


def _principal_from_claims(claims: dict[str, Any], role_value: object, issuer: str) -> Principal:
    roles: list[str]
    if isinstance(role_value, str):
        roles = [role_value]
    elif isinstance(role_value, list):
        roles = [str(r) for r in role_value]
    else:
        roles = []
    matched = [r for r in ROLES if r in roles]
    if not matched:
        raise AuthError("Le jeton ne porte aucun rôle autorisé (analyst, auditor, admin).")
    # Si plusieurs rôles applicatifs sont présents, on retient le plus privilégié.
    role = matched[-1]
    return Principal(subject=str(claims.get("sub", "")), role=role, issuer=issuer)


def _decode_keycloak(token: str, settings: Settings) -> Principal:
    assert settings.keycloak_jwks_url
    try:
        signing_key = jwt.PyJWKClient(settings.keycloak_jwks_url).get_signing_key_from_jwt(token)
        claims: dict[str, Any] = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=settings.keycloak_issuer,
            options={"verify_aud": False, "require": ["exp", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthError(f"Jeton Keycloak invalide : {exc}") from exc
    value: object = claims
    for part in settings.keycloak_role_claim.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return _principal_from_claims(claims, value, str(claims.get("iss", "")))


def decode_access_token(token: str, settings: Settings | None = None) -> Principal:
    settings = settings or get_settings()
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise AuthError("Jeton mal formé.") from exc

    if header.get("alg") == "RS256" and settings.keycloak_jwks_url:
        return _decode_keycloak(token, settings)
    if header.get("alg") != ALGORITHM:
        raise AuthError("Algorithme de signature non autorisé.")

    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[ALGORITHM],
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "iat", "sub", "role"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("Jeton expiré.") from exc
    except jwt.PyJWTError as exc:
        raise AuthError(f"Jeton invalide : {exc}") from exc
    return _principal_from_claims(claims, claims.get("role"), str(claims.get("iss", "")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Génère un JWT de démonstration.")
    parser.add_argument("--role", choices=ROLES, required=True)
    parser.add_argument("--subject", default=None)
    parser.add_argument("--ttl-minutes", type=int, default=None)
    args = parser.parse_args(argv)
    settings = get_settings()
    if settings.jwt_secret.get_secret_value().startswith("change-me"):
        print(
            "Attention : JWT_SECRET par défaut. Générez-en un avec 'openssl rand -hex 32'.",
            file=sys.stderr,
        )
    print(create_access_token(args.role, args.subject, args.ttl_minutes, settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
