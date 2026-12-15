"""Iteration F9: two-step sign-in and passkeys.

A fake authenticator makes real WebAuthn answers (P-256, "none" attestation) for the hub's
address, so the passkey checks are the library's own, end to end.
"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
from typing import Any

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from studioapps.auth import totp

from studiohub import cli
from studiohub.config import Settings
from tests.conftest import OWNER, CaptureMailer, accept_invite, sign_in

ORIGIN = "http://localhost:8090"  # the test hub's address
RP_ID = "localhost"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Device:
    """A passkey on a phone: one key pair, signing what the browser would."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = b"cred-" + hashlib.sha256(str(id(self)).encode()).digest()[:12]
        self.count = 0

    def _client_data(self, kind: str, challenge: str, origin: str) -> bytes:
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin}).encode()

    def create(self, options: dict[str, Any], origin: str = ORIGIN) -> dict[str, Any]:
        numbers = self.key.public_key().public_numbers()
        cose = cbor2.dumps(
            {1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")}
        )
        attested = b"\0" * 16 + struct.pack(">H", len(self.credential_id)) + self.credential_id + cose
        auth = (
            hashlib.sha256(options["rp"]["id"].encode()).digest()
            + bytes([0x45])
            + struct.pack(">I", 0)
            + attested
        )
        client = self._client_data("webauthn.create", options["challenge"], origin)
        return {
            "id": b64(self.credential_id), "rawId": b64(self.credential_id), "type": "public-key",
            "response": {
                "clientDataJSON": b64(client),
                "attestationObject": b64(cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})),
            },
            "clientExtensionResults": {},
        }  # fmt: skip

    def get(self, options: dict[str, Any], origin: str = ORIGIN) -> dict[str, Any]:
        self.count += 1
        auth = (
            hashlib.sha256(options["rpId"].encode()).digest() + bytes([0x05]) + struct.pack(">I", self.count)
        )
        client = self._client_data("webauthn.get", options["challenge"], origin)
        signature = self.key.sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": b64(self.credential_id), "rawId": b64(self.credential_id), "type": "public-key",
            "response": {"clientDataJSON": b64(client), "authenticatorData": b64(auth),
                         "signature": b64(signature), "userHandle": None},
            "clientExtensionResults": {},
        }  # fmt: skip


def login(client: TestClient, email: str, password: str) -> dict[str, Any]:
    client.cookies.clear()
    response = client.post("/_hub/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def now_code(secret: str) -> str:
    return totp.code_at(secret, totp.step_now())


def add_authenticator(client: TestClient, headers: dict[str, str]) -> tuple[str, list[str]]:
    offer = client.post("/_hub/me/two-step/authenticator", headers=headers).json()
    assert offer["qr_svg"].startswith("<svg") and offer["address"].startswith("otpauth://totp/StudioHub:")
    done = client.post(
        "/_hub/me/two-step/authenticator/confirm",
        json={"token": offer["token"], "code": now_code(offer["secret"])},
        headers=headers,
    )
    assert done.status_code == 200, done.text
    assert done.json()["authenticator"] is not None
    return offer["secret"], done.json()["recovery_codes"]


# ----------------------------------------------------------------------------- done when


def test_required_for_admins_makes_an_admin_set_it_up_at_next_sign_in(
    client: TestClient, owner: dict[str, str], mailer: CaptureMailer
) -> None:
    client.post("/_hub/users", json={"email": "bo@example.com", "role": "admin"}, headers=owner)
    client.post("/_hub/users", json={"email": "cy@example.com"}, headers=owner)
    accept_invite(client, mailer, "bo@example.com", "bo's new password")
    accept_invite(client, mailer, "cy@example.com", "cy's new password")
    headers = sign_in(client, OWNER["email"], OWNER["password"])
    add_authenticator(client, headers)  # the owner first, so they aren't locked out by their own rule
    changed = client.put("/_hub/account/two-step", json={"policy": "admins"}, headers=headers)
    assert changed.status_code == 200

    first = login(client, "bo@example.com", "bo's new password")
    assert "set_up_two_step" in first and "csrf_token" not in first  # no session yet
    token = first["set_up_two_step"]["token"]
    assert client.get("/_hub/me/two-step").status_code == 401
    offer = client.post("/_hub/login/set-up/authenticator", json={"token": token}).json()
    wrong = client.post("/_hub/login/set-up/authenticator/confirm", json={"token": token, "code": "000000"})
    assert wrong.status_code == 422
    done = client.post(
        "/_hub/login/set-up/authenticator/confirm", json={"token": token, "code": now_code(offer["secret"])}
    )
    assert done.status_code == 200, done.text
    assert done.json()["csrf_token"] and len(done.json()["recovery_codes"]) == 10
    assert client.get("/_hub/me/two-step").json()["required"] is True

    assert "csrf_token" in login(client, "cy@example.com", "cy's new password")  # not an admin: optional


def test_a_passkey_signs_in_on_its_own(client: TestClient, owner: dict[str, str]) -> None:
    device = Device()
    asked = client.post("/_hub/me/two-step/passkeys/options", headers=owner).json()
    assert asked["options"]["rp"]["id"] == RP_ID
    added = client.post(
        "/_hub/me/two-step/passkeys",
        json={"token": asked["token"], "answer": device.create(asked["options"]), "name": "Ada's phone"},
        headers=owner,
    )
    assert added.status_code == 200, added.text
    assert [p["name"] for p in added.json()["passkeys"]] == ["Ada's phone"]
    assert len(added.json()["recovery_codes"]) == 10

    client.cookies.clear()
    start = client.post("/_hub/login/passkey/options", json={}).json()
    signed = client.post(
        "/_hub/login/passkey", json={"token": start["token"], "answer": device.get(start["options"])}
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["user"]["email"] == OWNER["email"]
    assert client.get("/_hub/me/two-step").status_code == 200

    # The same answer again (a replay) is refused: its challenge is gone.
    replay = client.post(
        "/_hub/login/passkey", json={"token": start["token"], "answer": device.get(start["options"])}
    )
    assert replay.status_code == 401
    # A passkey for another site is refused.
    client.cookies.clear()
    other = client.post("/_hub/login/passkey/options", json={}).json()
    elsewhere = device.get(other["options"], origin="https://evil.example")
    assert (
        client.post("/_hub/login/passkey", json={"token": other["token"], "answer": elsewhere}).status_code
        == 401
    )


def test_a_passkey_as_the_second_step(client: TestClient, owner: dict[str, str]) -> None:
    device = Device()
    asked = client.post("/_hub/me/two-step/passkeys/options", headers=owner).json()
    client.post(
        "/_hub/me/two-step/passkeys",
        json={"token": asked["token"], "answer": device.create(asked["options"])},
        headers=owner,
    )
    first = login(client, OWNER["email"], OWNER["password"])
    assert first["two_step"]["methods"] == ["passkey", "recovery"]
    token = first["two_step"]["token"]
    options = client.post("/_hub/login/passkey/options", json={"token": token}).json()["options"]
    assert options["allowCredentials"][0]["id"] == b64(device.credential_id)
    done = client.post("/_hub/login/passkey", json={"token": token, "answer": device.get(options)})
    assert done.status_code == 200, done.text


def test_a_recovery_code_works_once_only(client: TestClient, owner: dict[str, str]) -> None:
    secret, codes = add_authenticator(client, owner)
    first = login(client, OWNER["email"], OWNER["password"])
    assert first["two_step"]["methods"] == ["authenticator", "recovery"]
    used = client.post(
        "/_hub/login/code", json={"token": first["two_step"]["token"], "code": codes[0].upper()}
    )
    assert used.status_code == 200, used.text
    assert used.json()["recovery_codes_left"] == 9

    again = login(client, OWNER["email"], OWNER["password"])
    refused = client.post("/_hub/login/code", json={"token": again["two_step"]["token"], "code": codes[0]})
    assert refused.status_code == 401
    following = totp.code_at(secret, totp.step_now() + 1)  # setting it up used this step's code
    ok = client.post("/_hub/login/code", json={"token": again["two_step"]["token"], "code": following})
    assert ok.status_code == 200
    third = login(client, OWNER["email"], OWNER["password"])
    reused = client.post("/_hub/login/code", json={"token": third["two_step"]["token"], "code": following})
    assert reused.status_code == 401  # the same authenticator code can't be used twice


def test_reset_2fa_lets_a_locked_out_owner_back_in(
    client: TestClient, owner: dict[str, str], settings: Settings, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    add_authenticator(client, owner)
    assert "two_step" in login(client, OWNER["email"], OWNER["password"])  # phone lost, codes lost
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls: settings))
    assert cli.main(["reset-2fa", OWNER["email"]]) == 0
    assert "Cleared 1" in capsys.readouterr().out
    assert "csrf_token" in login(client, OWNER["email"], OWNER["password"])
    history = client.get("/_hub/history", params={"kind": "security"}).json()["data"]
    assert any(e["action"] == "two_step.reset" for e in history)


# ----------------------------------------------------------------------------- the rest


def test_wrong_codes_end_the_attempt_after_five(client: TestClient, owner: dict[str, str]) -> None:
    secret, _ = add_authenticator(client, owner)
    token = login(client, OWNER["email"], OWNER["password"])["two_step"]["token"]
    for _ in range(5):
        assert client.post("/_hub/login/code", json={"token": token, "code": "123456"}).status_code == 401
    late = client.post("/_hub/login/code", json={"token": token, "code": now_code(secret)})
    assert late.status_code == 401 and "Too many" in late.text


def test_the_last_method_stays_while_it_is_required(client: TestClient, owner: dict[str, str]) -> None:
    add_authenticator(client, owner)
    status = client.get("/_hub/me/two-step").json()
    client.put("/_hub/account/two-step", json={"policy": "everyone"}, headers=owner)
    refused = client.delete(f"/_hub/me/two-step/factors/{status['authenticator']['id']}", headers=owner)
    assert refused.status_code == 422
    client.put("/_hub/account/two-step", json={"policy": "optional"}, headers=owner)
    gone = client.delete(f"/_hub/me/two-step/factors/{status['authenticator']['id']}", headers=owner)
    assert gone.status_code == 200 and gone.json()["authenticator"] is None
    assert gone.json()["recovery_codes_left"] == 0  # codes go with the last method
    assert "csrf_token" in login(client, OWNER["email"], OWNER["password"])


def test_new_recovery_codes_replace_the_old(client: TestClient, owner: dict[str, str]) -> None:
    _, old = add_authenticator(client, owner)
    fresh = client.post("/_hub/me/two-step/recovery-codes", headers=owner).json()["recovery_codes"]
    token = login(client, OWNER["email"], OWNER["password"])["two_step"]["token"]
    assert client.post("/_hub/login/code", json={"token": token, "code": old[0]}).status_code == 401
    assert client.post("/_hub/login/code", json={"token": token, "code": fresh[0]}).status_code == 200


def test_assisted_recovery_clears_two_step(
    client: TestClient, owner: dict[str, str], mailer: CaptureMailer
) -> None:
    client.post("/_hub/users", json={"email": "bo@example.com"}, headers=owner)
    bo = accept_invite(client, mailer, "bo@example.com", "bo's new password")
    add_authenticator(client, bo)
    client.cookies.clear()
    assert client.post("/_hub/recovery", json={"email": "bo@example.com"}).status_code == 204
    headers = sign_in(client, OWNER["email"], OWNER["password"])
    waiting = client.get("/_hub/recovery-requests").json()["data"]
    approved = client.post(f"/_hub/recovery-requests/{waiting[0]['id']}/approve", headers=headers)
    assert approved.status_code == 200
    assert "csrf_token" in login(client, "bo@example.com", "bo's new password")


def test_support_always_needs_it(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    from dataclasses import replace

    client.app.state.settings = replace(settings, support_email="support@getstudioapps.com")  # type: ignore[attr-defined]
    client.post("/_hub/users", json={"email": "support@getstudioapps.com", "role": "admin"}, headers=owner)
    import sqlite3

    from studiohub.accounts import hash_password

    conn = sqlite3.connect(settings.database_path)
    conn.execute(
        "UPDATE users SET password_hash = ?, status = 'active' WHERE email = ?",
        (hash_password("support's password"), "support@getstudioapps.com"),
    )
    conn.commit()
    conn.close()
    assert "set_up_two_step" in login(client, "support@getstudioapps.com", "support's password")


def test_security_changes_are_in_history(client: TestClient, owner: dict[str, str]) -> None:
    add_authenticator(client, owner)
    client.put("/_hub/account/two-step", json={"policy": "admins"}, headers=owner)
    client.post("/_hub/me/two-step/recovery-codes", headers=owner)
    actions = {e["action"] for e in client.get("/_hub/history", params={"kind": "security"}).json()["data"]}
    assert {"two_step.authenticator_added", "two_step.policy", "two_step.recovery_codes"} <= actions
