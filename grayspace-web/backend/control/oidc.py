"""Keycloak (OIDC): its access tokens as bearer tokens, and signing in there (docs/deployments.md, Sign-in).

Two ways in, both through the realm at GRAYSPACE_OIDC_AUTHORITY:

- A browser signs in with the authorization code flow and PKCE (control/accounts.py, /api/v1/auth/oidc):
  the server exchanges the code, checks the tokens and gives the browser an ordinary gss_ session,
  so websockets, the proxy and the workers work as for a local account.
- An app, a script or Swagger UI sends a Keycloak access token as Authorization: Bearer (or ?token=).
  It must be signed by the realm, unexpired, and for GRAYSPACE_OIDC_AUDIENCE (control/auth.py).

Either way the user is an account with source oidc, made at first use and given the role their
Keycloak roles map to (GRAYSPACE_OIDC_ROLE_MAP) every time (control/users.py, upsert_oidc).

The realm's discovery document and signing keys are fetched once and kept: resolving a token runs on
every request, so after the first it costs a signature check, and an access token already checked is
remembered until it expires (at most a minute, so a disabled account is refused soon after).
"""
import asyncio
import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import ssl
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx
import jwt

from control.settings import settings

logger = logging.getLogger("control.oidc")

# Never none or HS*: a token signed with the public key as an HMAC secret must not pass
ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512")
LEEWAY = 30
CONFIG_TTL = 3600
KEYS_TTL = 600
# A token naming a key we don't have refetches the keys (Keycloak rotated them), at most this often
REFETCH_EVERY = 30
# An access token already checked, remembered at most this long
PRINCIPAL_TTL = 60
PRINCIPAL_CACHE_MAX = 1024
ROLE_RANK = {"user": 1, "builder": 2, "admin": 3}
JWT_SHAPE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*$")

# Tests replace these with httpx.MockTransport
transport: Optional[httpx.BaseTransport] = None
async_transport: Optional[httpx.AsyncBaseTransport] = None


class OidcError(Exception):
    """reason: one of the sign-in page's sso_error values."""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason, self.detail = reason, detail


def looks_like_jwt(token: str) -> bool:
    return bool(JWT_SHAPE.match(token or ""))


# ----- The realm's configuration and keys -----

_lock = threading.Lock()
_config: Optional[Tuple[float, Dict[str, Any]]] = None
_keys: Optional[Tuple[float, jwt.PyJWKSet]] = None
_last_refetch = 0.0


_ssl: Optional[Tuple[Optional[str], ssl.SSLContext]] = None


def _verify() -> ssl.SSLContext:
    """The system's trust store, not certifi's, and GRAYSPACE_OIDC_CA_BUNDLE: a CA file, or a directory
    whose every file is one. A directory's files are read rather than looked up by subject hash, since a
    development certificate's CN=localhost often shares its hash with another's."""
    global _ssl
    bundle = settings.oidc_ca_bundle
    if _ssl is None or _ssl[0] != bundle:
        context = ssl.create_default_context()
        if bundle:
            if os.path.isdir(bundle):
                files = sorted(os.path.join(bundle, f) for f in os.listdir(bundle) if f.endswith((".pem", ".crt")))
            elif os.path.isfile(bundle):
                files = [bundle]
            else:
                raise OidcError("unavailable", f"GRAYSPACE_OIDC_CA_BUNDLE is {bundle}, which doesn't exist")
            try:
                for path in files:
                    context.load_verify_locations(cafile=path)
            except (ssl.SSLError, OSError) as e:
                raise OidcError("unavailable", f"GRAYSPACE_OIDC_CA_BUNDLE {bundle}: {e}") from None
        _ssl = (bundle, context)
    return _ssl[1]


def _get(url: str) -> Dict[str, Any]:
    with httpx.Client(verify=_verify(), timeout=5, transport=transport) as client:
        r = client.get(url)
        r.raise_for_status()
        return r.json()


def config() -> Dict[str, Any]:
    """The realm's discovery document; fetches it when it's missing or old, so only off the event loop
    (warm, refresh, the sign-in routes' threads). OidcError (unavailable) when Keycloak can't be reached."""
    global _config
    with _lock:
        if _config and time.monotonic() - _config[0] < CONFIG_TTL:
            return _config[1]
    try:
        doc = _get(f"{settings.oidc_issuer}/.well-known/openid-configuration")
    except (httpx.HTTPError, ValueError) as e:
        with _lock:
            if _config:  # keep the last one rather than refuse everyone
                logger.warning("Keycloak's discovery document: %s; keeping the one from before", e)
                return _config[1]
        raise OidcError("unavailable", f"Can't reach Keycloak at {settings.oidc_issuer}: {e}") from None
    with _lock:
        _config = (time.monotonic(), doc)
    return doc


def refresh() -> jwt.PyJWKSet:
    """Fetch the realm's signing keys now (blocking). Failures count as attempts too, so a Keycloak that's
    down is asked at most every REFETCH_EVERY seconds. OidcError when there are none to use."""
    global _keys, _last_refetch
    with _lock:
        _last_refetch = time.monotonic()
    try:
        uri = config().get("jwks_uri") or f"{settings.oidc_issuer}/protocol/openid-connect/certs"
        data = _get(uri)
        # Keycloak lists its encryption keys too; only signing keys sign tokens
        data = {**data, "keys": [k for k in data.get("keys", []) if k.get("use", "sig") == "sig"]}
        keys = jwt.PyJWKSet.from_dict(data)
    except (httpx.HTTPError, ValueError, jwt.PyJWKSetError, OidcError) as e:
        detail = e.detail if isinstance(e, OidcError) else str(e)
        with _lock:
            if _keys:
                logger.warning("Keycloak's signing keys: %s; keeping the ones from before", detail)
                return _keys[1]
        raise OidcError("unavailable", f"Can't get Keycloak's signing keys: {detail}") from None
    with _lock:
        _keys = (time.monotonic(), keys)
    return keys


_refreshing = threading.Event()


def refresh_soon() -> None:
    """Fetch the keys in the background, unless that's under way or was tried in the last REFETCH_EVERY seconds."""
    with _lock:
        if _refreshing.is_set() or time.monotonic() - _last_refetch < REFETCH_EVERY:
            return
        _refreshing.set()

    def run():
        try:
            refresh()
        except OidcError as e:
            logger.warning("%s", e.detail)
        finally:
            _refreshing.clear()

    threading.Thread(target=run, name="oidc-keys", daemon=True).start()


def _signing_key(kid: Optional[str], fetch: bool) -> jwt.PyJWK:
    """The realm's key for kid. Without fetch (a bearer token, on the event loop) only the keys already
    fetched are used: a missing, unknown or old one starts a refresh in the background instead."""
    with _lock:
        cached = _keys
    if cached is None or time.monotonic() - cached[0] >= KEYS_TTL:
        if fetch:
            cached = (time.monotonic(), refresh())
        else:
            refresh_soon()
    for key in cached[1].keys if cached else []:
        if kid is None or key.key_id == kid:
            return key
    if fetch and time.monotonic() - _last_refetch >= REFETCH_EVERY:
        for key in refresh().keys:
            if kid is None or key.key_id == kid:
                return key
    elif not fetch:
        refresh_soon()
    raise jwt.InvalidTokenError(f"No signing key '{kid}'" if cached else "Keycloak's signing keys aren't fetched yet")


def warm() -> None:
    """At startup, so the first request doesn't wait for Keycloak. Not fatal: it may not be up yet."""
    try:
        refresh()
    except OidcError as e:
        logger.warning("%s; trying again at the first sign-in", e.detail)


def reset() -> None:
    """Forget the realm's configuration, keys and checked tokens (tests, and a changed authority)."""
    global _config, _keys, _last_refetch, _ssl
    with _lock:
        _config = _keys = _ssl = None
        _last_refetch = 0.0
    principals.clear()


def endpoint(name: str) -> str:
    """authorization, token or end_session: the override setting, else discovery's."""
    override = {"authorization": settings.oidc_authorization_url, "token": settings.oidc_token_url,
                "end_session": settings.oidc_end_session_url}[name]
    if override:
        return override
    url = config().get(f"{name}_endpoint")
    if not url:
        raise OidcError("unavailable", f"Keycloak's discovery document has no {name}_endpoint")
    return url


# ----- Checking tokens -----

def verify(token: str, *, audience: Optional[str] = None, nonce: Optional[str] = None, id_token: bool = False,
           fetch: bool = False) -> Dict[str, Any]:
    """The token's claims, once its signature, issuer, expiry and (when given) audience and nonce check out.
    jwt.InvalidTokenError otherwise, whatever is wrong with it; OidcError when fetch and Keycloak can't be
    reached for its keys. fetch: may wait for Keycloak (only off the event loop)."""
    try:
        header = jwt.get_unverified_header(token)
        algorithm = header.get("alg")
        if algorithm not in ALGORITHMS:
            raise jwt.InvalidAlgorithmError(f"Tokens signed with {algorithm} aren't accepted")
        key = _signing_key(header.get("kid"), fetch)
        # The key's own algorithm, never another the header names: ES256 against an RSA key isn't a 500
        if key.algorithm_name != algorithm:
            raise jwt.InvalidAlgorithmError(f"The key '{key.key_id}' doesn't sign with {algorithm}")
        claims = jwt.decode(token, key.key, algorithms=[algorithm], issuer=settings.oidc_issuer, audience=audience, leeway=LEEWAY,
                            options={"require": ["exp", "iat", "iss"], "verify_aud": audience is not None})
    except jwt.InvalidTokenError:
        raise
    except (jwt.PyJWTError, TypeError, ValueError) as e:
        raise jwt.InvalidTokenError(f"Unusable token: {e}") from None
    kind = str(claims.get("typ", "")).lower()
    if id_token:
        if kind and kind != "id":
            raise jwt.InvalidTokenError("Not an ID token")
        if nonce is not None and not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
            raise jwt.InvalidTokenError("The ID token's nonce doesn't match")
        if claims.get("azp") and claims["azp"] != settings.oidc_client_id:
            raise jwt.InvalidTokenError("The ID token is for another client")
    elif kind and kind != "bearer":
        raise jwt.InvalidTokenError("Not an access token")  # an ID token, or a refresh token
    return claims


def _at(claims: Dict[str, Any], path: str) -> Any:
    value: Any = claims
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def username_of(claims: Dict[str, Any]) -> str:
    return str(claims.get(settings.oidc_username_claim) or "").strip().lower()


def roles_of(claims: Dict[str, Any]) -> List[str]:
    value = _at(claims, settings.oidc_roles_claim)
    if isinstance(value, str):
        return [value]
    return [str(r) for r in value] if isinstance(value, list) else []


def role_of(claims: Dict[str, Any]) -> str:
    """The highest role the user's Keycloak roles map to, else the default role."""
    mapping = settings.oidc_role_mapping
    mapped = [mapping[r.strip().lower()] for r in roles_of(claims) if r.strip().lower() in mapping]
    mapped = [r for r in mapped if r in ROLE_RANK]
    return max(mapped, key=ROLE_RANK.__getitem__) if mapped else settings.oidc_default_role


def profile_of(claims: Dict[str, Any]) -> Tuple[str, str]:
    """(name, email)."""
    name = claims.get("name") or " ".join(p for p in (claims.get("given_name"), claims.get("family_name")) if p)
    return str(name or ""), str(claims.get("email") or "")


# ----- Access tokens already checked -----

class _Principals:
    """Access tokens already checked: (username, subject) by the token's hash, until it expires or a minute passes."""

    def __init__(self):
        self._lock = threading.Lock()
        self._entries: Dict[str, Tuple[str, str, float]] = {}

    def get(self, token: str) -> Optional[Tuple[str, str]]:
        key = hashlib.sha256(token.encode()).hexdigest()
        with self._lock:
            entry = self._entries.get(key)
            if entry and entry[2] > time.time():
                return entry[0], entry[1]
            self._entries.pop(key, None)
        return None

    def put(self, token: str, username: str, subject: str, expires: float) -> None:
        key = hashlib.sha256(token.encode()).hexdigest()
        with self._lock:
            if len(self._entries) >= PRINCIPAL_CACHE_MAX:
                t = time.time()
                self._entries = {k: v for k, v in self._entries.items() if v[2] > t}
                if len(self._entries) >= PRINCIPAL_CACHE_MAX:
                    self._entries.clear()
            self._entries[key] = (username, subject, min(expires, time.time() + PRINCIPAL_TTL))

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


principals = _Principals()


# ----- The authorization code flow -----

def pkce() -> Tuple[str, str]:
    """(verifier, S256 challenge)."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_url(state: str, nonce: str, challenge: str, redirect_uri: str) -> str:
    query = {"client_id": settings.oidc_client_id, "response_type": "code", "scope": settings.oidc_scopes, "redirect_uri": redirect_uri,
             "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"}
    return f"{endpoint('authorization')}?{urlencode(query)}"


async def exchange(code: str, verifier: str, redirect_uri: str) -> Dict[str, Any]:
    """Keycloak's token response for the code: access_token, id_token. OidcError (exchange) when it refuses."""
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri, "code_verifier": verifier,
            "client_id": settings.oidc_client_id}
    if settings.oidc_client_secret:
        form["client_secret"] = settings.oidc_client_secret
    url = await asyncio.to_thread(endpoint, "token")
    try:
        async with httpx.AsyncClient(verify=_verify(), timeout=10, transport=async_transport) as client:
            r = await client.post(url, data=form)
    except httpx.HTTPError as e:
        raise OidcError("unavailable", f"Can't reach Keycloak's token endpoint: {e}") from None
    if r.status_code != 200:
        raise OidcError("exchange", f"Keycloak refused the code: {r.status_code} {r.text[:200]}")
    try:
        body = r.json()
    except ValueError:
        raise OidcError("exchange", f"Keycloak's token response isn't JSON: {r.text[:200]}") from None
    if not isinstance(body, dict):
        raise OidcError("exchange", "Keycloak's token response isn't an object")
    if not body.get("access_token") or not body.get("id_token"):
        raise OidcError("exchange", "Keycloak's token response has no access_token or id_token")
    return body


def end_session_url(id_token: Optional[str], post_logout_redirect: str) -> Optional[str]:
    """Where to send the browser so Keycloak signs them out too; None when Keycloak has no such endpoint."""
    try:
        url = endpoint("end_session")
    except OidcError as e:
        logger.warning("Signing out of GraySpace only, not Keycloak: %s", e.detail)
        return None
    query = {"client_id": settings.oidc_client_id, "post_logout_redirect_uri": post_logout_redirect}
    if id_token:
        query["id_token_hint"] = id_token
    return f"{url}?{urlencode(query)}"


# ----- Signed cookies (the flow's state, and the session handed to the browser) -----

def _key() -> bytes:
    # GRAYSPACE_API_TOKEN is always set where anyone can sign in (control/auth.py); it never leaves the server
    return hmac.new((settings.api_token or "").encode(), b"grayspace-oidc", hashlib.sha256).digest()


def sign(payload: Dict[str, Any], ttl: int) -> str:
    return jwt.encode({**payload, "exp": int(time.time()) + ttl}, _key(), algorithm="HS256")


def unsign(value: Optional[str]) -> Optional[Dict[str, Any]]:
    """The payload when the signature is ours and it hasn't expired; None otherwise."""
    if not value:
        return None
    try:
        return jwt.decode(value, _key(), algorithms=["HS256"], options={"require": ["exp"]})
    except jwt.InvalidTokenError:
        return None


def code_hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()
