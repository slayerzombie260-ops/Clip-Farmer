"""Update a GitHub Actions secret from within a workflow run.

Requires a repo-scope PAT exposed as the GH_PAT env var, and PyNaCl for the
sealed-box encryption GitHub's secrets API demands:

  ghsecret.set("TT_REFRESH_TOKEN", "new-value")
"""
import base64
import json
import os
import urllib.error
import urllib.request


def _ssl_ctx():
    """certifi's CA bundle when available (Windows dev boxes / stale system
    stores otherwise fail certificate verification against api.github.com)."""
    try:
        import ssl
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return None


def _api(path, method="GET", body=None, token=None):
    req = urllib.request.Request(
        f"https://api.github.com{path}",
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "clip-farmer",
        },
        data=json.dumps(body).encode() if body is not None else None,
    )
    try:
        with urllib.request.urlopen(req, timeout=30, context=_ssl_ctx()) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        raise RuntimeError(f"GitHub API {method} {path} -> HTTP {e.code}: {detail}") from e
    return json.loads(data) if data else {}


def set_secret(name, value):
    """Encrypt `value` with the repo's public key and PUT it as secret `name`.

    Returns True if the secret was updated, False if prerequisites are missing
    (no PAT / not running in Actions). Raises on API errors."""
    token = os.environ.get("GH_PAT")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("  note: GH_PAT/GITHUB_REPOSITORY missing — cannot update secret")
        return False
    from nacl import encoding, public  # pynacl

    pk = _api(f"/repos/{repo}/actions/secrets/public-key", token=token)  # repo-wide key, not per-secret
    key = public.PublicKey(pk["public_key"].encode(), encoding.Base64Encoder())
    sealed = public.SealedBox(key).encrypt(value.encode())
    _api(f"/repos/{repo}/actions/secrets/{name}", method="PUT",
         body={"encrypted_value": base64.b64encode(sealed).decode(),
               "key_id": pk["key_id"]},
         token=token)
    print(f"  updated GitHub secret {name} (rotated token persisted)")
    return True


def get_secret_updated_at(name, token=None, repo=None):
    """updated_at timestamp of a repo secret, or None when unreadable."""
    token = token or os.environ.get("GH_PAT")
    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return None
    try:
        data = _api(f"/repos/{repo}/actions/secrets/{name}", token=token)
        return data.get("updated_at")
    except Exception:
        return None


def preflight(name="TT_REFRESH_TOKEN", token=None, repo=None):
    """Return (ok, reason): can this run persist a rotated secret at all?

    Checks GH_PAT + PyNaCl + the secrets API before any one-time refresh token
    is spent."""
    token = token or os.environ.get("GH_PAT")
    repo = repo or os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return False, "GH_PAT / GITHUB_REPOSITORY not set"
    try:
        from nacl import encoding, public  # noqa: F401  (pynacl)
    except Exception as e:
        return False, f"pynacl not importable: {e}"
    try:
        pk = _api(f"/repos/{repo}/actions/secrets/public-key", token=token)  # repo-wide key
    except Exception as e:
        return False, str(e)
    if not pk.get("key"):
        return False, "public-key response missing key"
    return True, "GH_PAT accepted by the secrets API"
