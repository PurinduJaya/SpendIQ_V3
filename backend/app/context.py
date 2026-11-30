"""Decides, for every request, which ONE organisation it belongs to (or none), from the signed token or the integration key. Never from anything the caller can edit."""
from .entitlements import allowed, feature_for_path
from .security import read_claims
from .tenancy import org_from_api_key

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def resolve(settings, registry, tenants, method, path, headers):
    """Returns (org slug, tenant, support session?, error). error is (status, message) or None. `headers` must use lower-case names."""
    org, support = None, False
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        c = read_claims(settings.secret_key, auth[7:])
        org = c.get("o") if c else None
        if c and c.get("s"):  # platform support session: only while the platform owner still exists, and never to change anything
            if not registry.platform_admin_get(c["e"]):
                org = None
            elif method not in SAFE_METHODS:
                return None, None, False, (403, "Platform support sessions are read-only")
            else:
                support = True
    elif path.startswith("/api/integration/load/"):
        org = org_from_api_key(headers.get("x-api-key", ""))
    elif settings.auth_mode == "dev":
        org = tenants.default_slug()
    if not org or org == "_platform":
        return None, None, False, None
    t = tenants.get(org)
    if not t:
        return None, None, False, (403, "Organisation not found or suspended")
    feat = feature_for_path(path)
    if feat and not allowed(t.org["plan"], feat):
        return org, t, support, (402, f"Your plan does not include this feature ({feat})")
    return org, t, support, None
