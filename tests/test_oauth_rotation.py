"""Google-account backend passwords survive a secret rotation (OAUTH_PEPPER_PREVIOUS).

The helpers live in app.py (a Streamlit script), so their source block is executed
here with a fake st.secrets and a fake backend."""
import hashlib
import hmac
import os
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Secrets(dict):
    def get(self, k, d=None):
        return super().get(k, d)


class _Backend:
    def __init__(self):
        self.accounts, self.log = {}, []

    def authenticate(self, u, p):
        ok = self.accounts.get(u) == p
        self.log.append(("login", ok))
        return ok, "", ({"u": u} if ok else None)

    def register(self, u, p):
        if u in self.accounts:
            return False, "exists", None
        self.accounts[u] = p
        self.log.append(("register",))
        return True, "", {"u": u}

    def change_password(self, sess, p):
        self.accounts[sess["u"]] = p
        self.log.append(("rotate",))
        return True


def _load(secrets):
    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        src = f.read().replace("\0", "")
    start = src.index("def _secret_value")
    end = src.index("# ------------------------------------------------------- RESTORE ON REFRESH")
    backend = _Backend()
    g = {"st": types.SimpleNamespace(secrets=secrets), "api_client": backend,
         "hashlib": hashlib, "hmac": hmac}
    exec(src[start:end], g)
    return g, backend


def test_rotation_keeps_google_users_connected():
    email = "student@gmail.com"
    old = _Secrets({"auth": {"cookie_secret": "OLD-secret"}})
    g_old, backend = _load(old)
    backend.accounts[email] = g_old["_oauth_password"](email)        # account made earlier

    new = _Secrets({"OAUTH_PEPPER_PREVIOUS": "OLD-secret",
                    "auth": {"cookie_secret": "NEW-secret"}})
    g_new, _ = _load(new)
    g_new["api_client"] = backend
    ok, sess = g_new["_google_backend_login"](email)
    assert ok and sess["u"] == email
    assert backend.accounts[email] == g_new["_oauth_password"](email)  # moved to NEW
    assert ("rotate",) in backend.log and ("register",) not in backend.log


def test_without_previous_pepper_a_rotation_would_lock_the_user_out():
    email = "student@gmail.com"
    g_old, backend = _load(_Secrets({"auth": {"cookie_secret": "OLD-secret"}}))
    backend.accounts[email] = g_old["_oauth_password"](email)
    g_new, _ = _load(_Secrets({"auth": {"cookie_secret": "NEW-secret"}}))
    g_new["api_client"] = backend
    ok, _ = g_new["_google_backend_login"](email)
    assert not ok                                   # why OAUTH_PEPPER_PREVIOUS exists


def test_legacy_accounts_still_migrate():
    email = "old@gmail.com"
    g, backend = _load(_Secrets({"auth": {"cookie_secret": "S"}}))
    backend.accounts[email] = g["_legacy_oauth_password"](email)
    ok, _ = g["_google_backend_login"](email)
    assert ok and backend.accounts[email] == g["_oauth_password"](email)
