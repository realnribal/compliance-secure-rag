from __future__ import annotations

import time

import jwt
import pytest

from compliance_rag.config import Settings
from compliance_rag.security.jwt_auth import AuthError, create_access_token, decode_access_token


@pytest.mark.parametrize("role", ["analyst", "auditor", "admin"])
def test_roundtrip_roles(settings: Settings, role: str) -> None:
    token = create_access_token(role, settings=settings)  # type: ignore[arg-type]
    principal = decode_access_token(token, settings)
    assert principal.role == role
    assert principal.subject == f"demo-{role}"


def test_unknown_role_rejected_at_creation(settings: Settings) -> None:
    with pytest.raises(ValueError):
        create_access_token("root", settings=settings)  # type: ignore[arg-type]


def test_tampered_signature_rejected(settings: Settings) -> None:
    token = create_access_token("analyst", settings=settings)
    other = Settings(_env_file=None, jwt_secret="another-secret-another-secret-another-secret")
    with pytest.raises(AuthError):
        decode_access_token(token, other)


def test_expired_token_rejected(settings: Settings) -> None:
    token = create_access_token("auditor", ttl_minutes=-1, settings=settings)
    with pytest.raises(AuthError, match="expiré"):
        decode_access_token(token, settings)


def test_role_escalation_in_payload_rejected(settings: Settings) -> None:
    forged = jwt.encode(
        {
            "sub": "x",
            "role": "admin",
            "iss": settings.jwt_issuer,
            "iat": int(time.time()),
            "exp": int(time.time()) + 60,
        },
        "attacker-secret",
        algorithm="HS256",
    )
    with pytest.raises(AuthError):
        decode_access_token(forged, settings)


def test_none_algorithm_rejected(settings: Settings) -> None:
    unsigned = jwt.encode({"sub": "x", "role": "admin"}, key="", algorithm="none")
    with pytest.raises(AuthError):
        decode_access_token(unsigned, settings)


def test_unknown_role_claim_rejected(settings: Settings) -> None:
    token = jwt.encode(
        {
            "sub": "x",
            "role": "superadmin",
            "iss": settings.jwt_issuer,
            "iat": int(time.time()),
            "exp": int(time.time()) + 60,
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )
    with pytest.raises(AuthError):
        decode_access_token(token, settings)
