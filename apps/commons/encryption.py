"""
Encryption of secrets stored in the database, with AES-256-GCM.

AES-256 is the symmetric algorithm required by CNSA 2.0: it is considered
post-quantum (and post-AI) safe, unlike AES-128 (used by Fernet for example).
Asymmetric post-quantum algorithms (ML-KEM, ML-DSA) do not apply here: there is no
key exchange nor signature, the same application encrypts and decrypts.

Keys are set in `settings.FIELD_ENCRYPTION_KEYS` (env var `FIELD_ENCRYPTION_KEYS`,
comma separated, each key is 32 random bytes encoded in urlsafe base64). The first
key encrypts new values. Each stored value records which key encrypted it and is
only decrypted with that key. Old keys are only kept until
`rotate_encryption_keys` has re-encrypted their values.

Encrypted values are stored as `v1:<key_id>:<urlsafe base64(nonce + ciphertext + tag)>`:
    - v1: format version, to allow changing the algorithm later
    - key_id: fingerprint of the key used, to find the key to decrypt with and to
      know which values must be rotated
The prefix `v1:<key_id>` is authenticated as associated data.

Rotate the keys:
    1. Generate a new key: `python manage.py generate_encryption_key`
    2. Put it first and keep the old one: `FIELD_ENCRYPTION_KEYS=<new>,<old>`,
       then deploy and wait until every process (web, celery workers) runs with
       it: a process with only the old key cannot read the values encrypted with
       the new one
    3. Re-encrypt the values encrypted with old keys:
       `python manage.py rotate_encryption_keys`
    4. Check that no value depends on old keys anymore:
       `python manage.py rotate_encryption_keys --check`
    5. Remove the old key: `FIELD_ENCRYPTION_KEYS=<new>`, then deploy

If a key leaks:
    1. Rotate the keys immediately (steps above)
    2. Remove the leaked key as soon as `--check` passes: while it is configured,
       someone with write access to the database could insert values encrypted
       with it
    3. Revoke and regenerate the secrets themselves at their source (e.g. Moodle
       tokens): a copy of the database taken before the rotation can be decrypted
       with the leaked key, re-encrypting does not protect it
"""

import base64
import binascii
import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models
from django.db.models.functions import Cast

VERSION = "v1"
KEY_SIZE = 32  # AES-256
NONCE_SIZE = 12  # 96 bits, recommended for GCM


class DecryptionError(Exception):
    """Raised when a value cannot be decrypted with the configured keys."""


def generate_key() -> str:
    """Generate a new key for FIELD_ENCRYPTION_KEYS (32 random bytes, urlsafe
    base64)."""
    return base64.urlsafe_b64encode(os.urandom(KEY_SIZE)).decode()


def get_key_id(key: bytes) -> str:
    """Public fingerprint of a key: the first 16 hex characters of its SHA-256."""
    return hashlib.sha256(key).hexdigest()[:16]


@dataclass(frozen=True)
class Keyring:
    """Ciphers of the configured keys by key id, and the id of the first key."""

    primary_key_id: str
    ciphers: dict[str, AESGCM]


@lru_cache
def _get_keyring(keys: tuple[str, ...]) -> Keyring:
    """Build the keyring, cached by keys so it follows settings changes."""
    if not keys:
        raise ImproperlyConfigured("FIELD_ENCRYPTION_KEYS is not set.")
    ciphers = {}
    for encoded_key in keys:
        try:
            key = base64.urlsafe_b64decode(encoded_key)
        except (binascii.Error, ValueError) as e:
            raise ImproperlyConfigured(
                "FIELD_ENCRYPTION_KEYS contains an invalid key."
            ) from e
        if len(key) != KEY_SIZE:
            raise ImproperlyConfigured(
                f"FIELD_ENCRYPTION_KEYS keys must be {KEY_SIZE} bytes long."
            )
        # AES-256-GCM: AESGCM picks the AES variant from the key length (checked
        # above), so every cipher used by encrypt and decrypt is AES-256
        ciphers[get_key_id(key)] = AESGCM(key)
    return Keyring(primary_key_id=next(iter(ciphers)), ciphers=ciphers)


def get_keyring() -> Keyring:
    return _get_keyring(tuple(settings.FIELD_ENCRYPTION_KEYS))


def get_current_prefix() -> str:
    """Prefix of the values encrypted with the first key."""
    return f"{VERSION}:{get_keyring().primary_key_id}:"


def encrypt(value: str) -> str:
    """Encrypt a value with the first key."""
    keyring = get_keyring()
    header = f"{VERSION}:{keyring.primary_key_id}"
    nonce = os.urandom(NONCE_SIZE)
    ciphertext = keyring.ciphers[keyring.primary_key_id].encrypt(
        nonce, value.encode(), header.encode()
    )
    return f"{header}:{base64.urlsafe_b64encode(nonce + ciphertext).decode()}"


def decrypt(token: str) -> str:
    """Decrypt a value with the key it was encrypted with."""
    try:
        version, key_id, payload = token.split(":", 2)
    except ValueError as e:
        raise DecryptionError("Invalid encrypted value.") from e
    if version != VERSION:
        raise DecryptionError(f"Unknown encryption version: {version}.")
    cipher = get_keyring().ciphers.get(key_id)
    if cipher is None:
        raise DecryptionError(
            "Value cannot be decrypted: its key is missing from FIELD_ENCRYPTION_KEYS."
        )
    try:
        data = base64.urlsafe_b64decode(payload)
        nonce, ciphertext = data[:NONCE_SIZE], data[NONCE_SIZE:]
        header = f"{version}:{key_id}"
        return cipher.decrypt(nonce, ciphertext, header.encode()).decode()
    except (binascii.Error, ValueError, InvalidTag) as e:
        raise DecryptionError("Invalid encrypted value.") from e


class EncryptedTextField(models.TextField):
    """
    Text field encrypted at rest. The value is plain text in Python and encrypted
    in the database.

    Empty values ("" and None) are stored as is, not encrypted.
    Encryption is not deterministic: filtering or ordering on this field does not
    work (except on empty values).
    """

    def from_db_value(self, value, expression, connection):
        if not value:
            return value
        return decrypt(value)

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if not value:
            return value
        return encrypt(value)


def get_encrypted_fields() -> dict[type[models.Model], list[str]]:
    """Return the names of the encrypted fields of each model."""
    encrypted_fields = {}
    for model in apps.get_models():
        fields = [
            field.name
            for field in model._meta.concrete_fields
            if isinstance(field, EncryptedTextField)
        ]
        if fields:
            encrypted_fields[model] = fields
    return encrypted_fields


def get_rows_to_rotate(model: type[models.Model], fields: list[str]) -> models.QuerySet:
    """
    Rows of a model with a value encrypted with another key than the first one,
    or with an older format version.
    """
    prefix = get_current_prefix()
    # Compare the raw encrypted values: lookups on the fields would encrypt the
    # compared value
    raw_fields = {f"_raw_{field}": Cast(field, models.TextField()) for field in fields}
    to_rotate = models.Q()
    for raw_field in raw_fields:
        to_rotate |= ~models.Q(**{raw_field: ""}) & ~models.Q(
            **{f"{raw_field}__startswith": prefix}
        )
    return model._base_manager.annotate(**raw_fields).filter(to_rotate)


def rotate_encrypted_fields(
    model: type[models.Model], fields: list[str], batch_size: int = 500
) -> int:
    """
    Re-encrypt with the first key of FIELD_ENCRYPTION_KEYS the rows of a model
    that have a value encrypted with another key. Values are decrypted with their
    key when loaded, and encrypted with the first key when saved. bulk_update is
    used so no signals are sent.

    Return the number of rows updated.
    """
    instances = get_rows_to_rotate(model, fields).only("pk", *fields)
    batch = []
    count = 0
    for instance in instances.iterator(chunk_size=batch_size):
        batch.append(instance)
        if len(batch) >= batch_size:
            count += model._base_manager.bulk_update(batch, fields)
            batch = []
    if batch:
        count += model._base_manager.bulk_update(batch, fields)
    return count
