from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ec import SECP256R1, generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from kutimo.auth.access_tokens import (
    AccessTokenSettings,
    AccessTokenVerifier,
    InvalidAccessToken,
)


@pytest.mark.parametrize(
    ("scenario", "accepted"),
    [
        ("access", True),
        ("refresh_key", False),
        ("id_key", False),
        ("issuer", False),
        ("expired", False),
        ("future", False),
        ("subject", False),
    ],
)
def test_only_valid_tokens_signed_by_the_access_key_identify_users(
    scenario: str, accepted: bool
) -> None:
    # Given
    key = generate_private_key(SECP256R1())
    issuer = "https://autentigo.example"
    user = uuid4()
    now = datetime.now(UTC)
    claims: dict[str, object] = {
        "iss": issuer,
        "sub": str(user),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
    }
    if scenario == "issuer":
        claims["iss"] = "https://different.example"
    elif scenario == "expired":
        claims["exp"] = int((now - timedelta(minutes=1)).timestamp())
    elif scenario == "future":
        claims["nbf"] = int((now + timedelta(minutes=1)).timestamp())
    elif scenario == "subject":
        claims["sub"] = "invalid"
    signing_key = (
        generate_private_key(SECP256R1())
        if scenario in {"refresh_key", "id_key"}
        else key
    )
    token = jwt.encode(claims, signing_key, algorithm="ES256")
    verifier = AccessTokenVerifier(
        AccessTokenSettings(
            algorithm="ES256",
            issuer=issuer,
            access_public_key_pem=key.public_key()
            .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
            .decode(),
        )
    )

    if not accepted:
        # When / Then
        with pytest.raises(InvalidAccessToken):
            verifier.verify(token)
        return

    # When
    identity = verifier.verify(token)

    # Then
    assert identity.user_id == user
    assert identity.access_token == token
    assert token not in repr(identity)
