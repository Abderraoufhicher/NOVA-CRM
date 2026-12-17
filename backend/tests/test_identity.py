import base64, json, os, time
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives import hashes, serialization
from tests.conftest import register, auth
from app import identity as idp
from app.security import b64url

ISSUER = "https://identity.example.test"
CFG = {"issuer": ISSUER, "client_id": "nova-crm", "audience": "nova-crm",
       "client_secret": "", "jwks_url": f"{ISSUER}/.well-known/jwks.json",
       "redirect_uris": [], "enabled": True}

_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_pub = _key.public_key().public_numbers()

def _b64int(n):
    return b64url(n.to_bytes((n.bit_length() + 7) // 8, "big"))

JWKS = {"keys": [{"kty": "RSA", "kid": "test-key", "n": _b64int(_pub.n),
                  "e": _b64int(_pub.e)}]}

def make_token(**overrides):
    claims = {"iss": ISSUER, "aud": "nova-crm", "sub": "user-1",
              "email": "sso@example.com", "email_verified": True,
              "name": "SSO User", "nonce": "nonce-1",
              "exp": int(time.time()) + 3600, "iat": int(time.time())}
    claims.update(overrides)
    header = {"alg": "RS256", "typ": "JWT", "kid": "test-key"}
    signing = f"{b64url(json.dumps(header).encode())}.{b64url(json.dumps(claims).encode())}"
    sig = _key.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing}.{b64url(sig)}"

def test_valid_rs256_token():
    claims = idp.validate_rs256(make_token(), CFG, expected_nonce="nonce-1", jwks=JWKS)
    assert claims["sub"] == "user-1"

@pytest.mark.parametrize("overrides,nonce", [
    ({"iss": "https://evil.example"}, "nonce-1"),
    ({"aud": "nova-erp"}, "nonce-1"),
    ({"exp": int(time.time()) - 10}, "nonce-1"),
    ({}, "wrong-nonce"),
    ({"sub": ""}, "nonce-1"),
])
def test_negative_tokens_rejected(overrides, nonce):
    with pytest.raises(idp.IdentityInvalid):
        idp.validate_rs256(make_token(**overrides), CFG, expected_nonce=nonce, jwks=JWKS)

def test_tampered_signature_rejected():
    token = make_token()
    head, payload, sig = token.split(".")
    bad_payload = b64url(json.dumps({"iss": ISSUER, "aud": "nova-crm", "sub": "admin",
                                     "exp": int(time.time()) + 3600}).encode())
    with pytest.raises(idp.IdentityInvalid):
        idp.validate_rs256(f"{head}.{bad_payload}.{sig}", CFG, jwks=JWKS)
    with pytest.raises(idp.IdentityInvalid):
        idp.validate_rs256("not-a-token", CFG, jwks=JWKS)

def test_sso_disabled_until_configured(client, monkeypatch):
    monkeypatch.delenv("IDENTITY_ISSUER", raising=False)
    cfg = client.get("/api/auth/sso/config")
    assert cfg.status_code == 200 and cfg.json()["enabled"] is False
    assert cfg.json()["client_id"] == "nova-crm"
    url = client.get("/api/auth/sso/login-url")
    assert url.status_code == 200 and url.json()["login_url"] is None
    cb = client.post("/api/auth/sso/callback",
                     json={"code": "x", "code_verifier": "y", "redirect_uri": "z"})
    assert cb.status_code == 503

def test_sso_callback_pending_no_auto_grant(client, monkeypatch):
    monkeypatch.setenv("IDENTITY_ISSUER", ISSUER)
    monkeypatch.setenv("IDENTITY_CLIENT_ID", "nova-crm")
    monkeypatch.setenv("IDENTITY_AUDIENCE", "nova-crm")
    monkeypatch.setattr(idp, "fetch_jwks", lambda cfg=None: JWKS)
    # fresh subject/email so no verified-email linking to an existing user
    token = make_token(sub=f"pending-{int(time.time()*1000)}",
                       email=f"pending-{int(time.time()*1000)}@example.com")
    r = client.post("/api/auth/sso/callback",
                    json={"id_token": token, "nonce": "nonce-1"})
    assert r.status_code == 200, r.text
    assert r.json()["pending"] is True
    assert r.json()["user"]["company_id"] is None
    assert r.json()["user"]["role"] == "pending"
    # pending user gets no tenant access
    denied = client.get("/api/resources/leads", headers=auth(r.json()["token"]))
    assert denied.status_code == 403
    # negative token via API
    bad = client.post("/api/auth/sso/callback",
                      json={"id_token": make_token(aud="nova-erp"), "nonce": "nonce-1"})
    assert bad.status_code == 401

def test_sso_identity_down_503(client, monkeypatch):
    monkeypatch.setenv("IDENTITY_ISSUER", "https://127.0.0.1:9")
    idp._cache.update(discovery=None, issuer=None, at=0)
    r = client.post("/api/auth/sso/callback",
                    json={"code": "x", "code_verifier": "y",
                          "redirect_uri": "https://crm.example/callback"})
    assert r.status_code == 503
    r = client.get("/api/auth/sso/login-url")
    assert r.status_code == 503
    idp._cache.update(discovery=None, issuer=None, at=0)
