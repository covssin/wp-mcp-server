"""Symmetric encryption helpers for storing WordPress credentials safely."""

from cryptography.fernet import Fernet, InvalidToken


class SecretBox:
    """Fernet wrapper for encrypting/decrypting site credentials."""

    def __init__(self, key: str) -> None:
        if not key or key.startswith("CHANGE_ME"):
            raise ValueError(
                "WP_MCP_ENCRYPTION_KEY is missing or uninitialized. "
                "Generate one with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
            )
        self._fernet = Fernet(key.encode("utf-8"))

    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext:
            return ""
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Failed to decrypt stored credential (invalid encryption key)") from exc


def mask_secret(value: str) -> str:
    """Return a masked representation that never leaks the full secret."""
    if not value:
        return ""
    if len(value) <= 4:
        return "****"
    return f"{'*' * 8}{value[-4:]}"
