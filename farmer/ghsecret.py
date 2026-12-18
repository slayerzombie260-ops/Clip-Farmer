"""Update a GitHub Actions secret from within a workflow run.

Requires a repo-scope PAT exposed as the GH_PAT env var, and PyNaCl for the
sealed-box encryption GitHub's secrets API demands:

  ghsecret.set("TT_REFRESH_TOKEN", "new-value")
"""
import base64
import json
import os
import urllib.request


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
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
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

    pk = _api(f"/repos/{repo}/actions/secrets/{name}/public-key", token=token)
    key = public.PublicKey(pk["public_key"].encode(), encoding.Base64Encoder())
    sealed = public.SealedBox(key).encrypt(value.encode())
    _api(f"/repos/{repo}/actions/secrets/{name}", method="PUT",
         body={"encrypted_value": base64.b64encode(sealed).decode(),
               "key_id": pk["key_id"]},
         token=token)
    print(f"  updated GitHub secret {name} (rotated token persisted)")
    return True
