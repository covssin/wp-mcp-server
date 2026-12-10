"""Tests for Fernet credential encryption and masking."""

import pytest
from cryptography.fernet import Fernet

from wp_mcp.crypto import SecretBox, mask_secret


def test_secret_box_roundtrip():
    key = Fernet.generate_key().decode()
    box = SecretBox(key)
    token = box.encrypt("super-secret-app-pw")
    assert token != "super-secret-app-pw"
    assert box.decrypt(token) == "super-secret-app-pw"


def test_secret_box_rejects_placeholder_or_wrong_key():
    with pytest.raises(ValueError):
        SecretBox("CHANGE_ME_GENERATE_FERNET_KEY")

    box1 = SecretBox(Fernet.generate_key().decode())
    box2 = SecretBox(Fernet.generate_key().decode())
    cipher = box1.encrypt("abc")
    with pytest.raises(ValueError):
        box2.decrypt(cipher)


def test_mask_secret():
    assert mask_secret("") == ""
    assert mask_secret("1234") == "****"
    assert mask_secret("abcd-efgh-1234") == "********1234"
