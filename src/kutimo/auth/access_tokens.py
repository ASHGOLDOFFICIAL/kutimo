from dataclasses import dataclass, field
from typing import Annotated, Literal
from uuid import UUID

import jwt
from cryptography.hazmat.primitives.asymmetric.ec import (
    SECP256R1,
    EllipticCurvePublicKey,
)
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from pydantic import BaseModel, StrictInt, StringConstraints, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

type NonEmptyString = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1)
]


class AccessTokenSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AUTH_", hide_input_in_errors=True)

    algorithm: Literal["ES256"]
    issuer: NonEmptyString
    access_public_key_pem: NonEmptyString

    @classmethod
    def from_environment(cls) -> "AccessTokenSettings":
        return cls()  # pyright: ignore[reportCallIssue]


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    user_id: UUID
    access_token: str = field(repr=False)


class InvalidAccessToken(Exception):
    pass


class _Claims(BaseModel):
    sub: UUID
    exp: StrictInt
    iat: StrictInt
    nbf: StrictInt | None = None


class AccessTokenVerifier:
    def __init__(self, settings: AccessTokenSettings) -> None:
        pem = settings.access_public_key_pem
        if not pem.startswith("-----BEGIN PUBLIC KEY-----"):
            raise ValueError("Access verification key must be an SPKI public key")
        key = load_pem_public_key(pem.encode())
        if not isinstance(key, EllipticCurvePublicKey) or not isinstance(
            key.curve, SECP256R1
        ):
            raise ValueError("Access verification key must be a P-256 public key")
        self._key = key
        self._algorithm = settings.algorithm
        self._issuer = settings.issuer

    def verify(self, token: str) -> AuthenticatedUser:
        try:
            decoded = jwt.decode(
                token,
                self._key,
                algorithms=[self._algorithm],
                issuer=self._issuer,
                options={
                    "require": ["iss", "sub", "exp", "iat"],
                    "verify_aud": False,
                },
            )
            claims = _Claims.model_validate(decoded)
        except (
            jwt.InvalidTokenError,
            ValidationError,
            TypeError,
            ValueError,
            OverflowError,
        ):
            raise InvalidAccessToken from None
        if claims.exp <= claims.iat:
            raise InvalidAccessToken
        return AuthenticatedUser(claims.sub, token)
