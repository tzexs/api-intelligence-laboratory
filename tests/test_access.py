"""Accounts, roles, and the three ways in.

The workbench spent its life as a single-operator local tool, and the moment it
grows accounts it grows the two failure modes that go with them: a door that is
not really shut, and a password that ends up somewhere it can be read. Every
test here is about one of those.

The invariant worth stating once: **no password is stored anywhere.** An account
names a reference, the value lives in a shell or a vault, and the only moment a
password value exists in this process is inside ``authenticate``, on its way into
a constant-time comparison. Google sign-in and the emailed link both exist partly
because they never involve one at all.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from lab.access import google, mail
from lab.access.model import ADMIN, USER, User
from lab.access.registry import (
    AccessError,
    create_user,
    load_users,
    user_by_email,
    users_dir,
)
from lab.access.session import (
    AuthenticationFailed,
    authenticate,
    hash_password,
    verify_password,
)
from lab.workbench.app import create_app

PASSWORD = "correct horse battery staple"

API_YAML = {
    "id": "demo", "provider": "Demo", "name": "Demo API", "tier": "A",
    "base_url": "https://api.demo.invalid", "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "none", "required": False},
    "budget": {"max_requests": 5, "min_interval_seconds": 0.0},
}


@pytest.fixture
def corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


def declare(client: TestClient, name: str, role: str = ADMIN, **extra) -> dict:
    response = client.post("/api/users", json={
        "name": name, "role": role,
        "password_ref": f"env:P_{name.upper()}", **extra,
    })
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# An account is a reference, never a password
# ---------------------------------------------------------------------------


def test_an_account_has_nowhere_to_put_a_password():
    with pytest.raises(Exception) as exc:
        User(id="ada", name="Ada", password_ref="env:P", password="hunter2")
    assert "password" in str(exc.value)


def test_the_route_refuses_a_password_rather_than_ignoring_one(client: TestClient):
    response = client.post("/api/users", json={
        "name": "Ada", "password_ref": "env:P_ADA", "password": "hunter2",
    })
    assert response.status_code == 422
    assert "extra_forbidden" in response.text


def test_an_account_names_a_reference_this_build_can_route():
    with pytest.raises(Exception) as exc:
        User(id="ada", name="Ada", password_ref="azrue:whatever")
    assert "azrue" in str(exc.value)


def test_an_unknown_role_is_refused_at_the_model():
    with pytest.raises(Exception) as exc:
        User(id="ada", name="Ada", password_ref="env:P", role="superuser")
    assert "superuser" in str(exc.value)


def test_an_email_is_stored_lowercase_because_it_is_matched(root: Path):
    """Google returns lowercase. A capital letter here would never match."""
    user = create_user(root, User(
        id="x", name="Ada", password_ref="env:P_ADA", email=" Ada@Example.COM ",
    ))
    assert user.email == "ada@example.com"
    assert user_by_email(root, "ADA@example.com").id == user.id


def test_the_file_on_disk_holds_no_password(client: TestClient, corpus: Path):
    declare(client, "Ada")
    text = (users_dir(corpus) / "ada.yaml").read_text("utf-8")
    assert "env:P_ADA" in text
    assert "NOT a password" in text
    stored = yaml.safe_load(text.split("\n\n", 1)[1])
    assert "password" not in stored
    assert set(stored) == {
        "id", "name", "role", "password_ref", "email", "description", "notes",
        "created_at", "updated_at",
    }


# ---------------------------------------------------------------------------
# Comparing a password
# ---------------------------------------------------------------------------


def test_a_hashed_password_verifies_and_a_wrong_one_does_not():
    stored = hash_password(PASSWORD)
    assert stored.startswith("pbkdf2_sha256$")
    assert PASSWORD not in stored
    assert verify_password(stored, PASSWORD) is True
    assert verify_password(stored, PASSWORD + "!") is False


def test_a_plaintext_password_is_supported_because_a_shell_is():
    """An export in a shell is the setup most people will use.

    Refusing it would mean refusing the only configuration that exists on a
    laptop, and a hash held in the same shell is not meaningfully safer.
    """
    assert verify_password(PASSWORD, PASSWORD) is True
    assert verify_password(PASSWORD, "nope") is False


def test_a_malformed_hash_refuses_rather_than_falling_back():
    """Falling back to a whole-string compare would let the hash *be* the password."""
    broken = "pbkdf2_sha256$not-a-number$salt$hash"
    assert verify_password(broken, broken) is False
    assert verify_password(broken, PASSWORD) is False


def test_authenticate_says_which_of_two_things_went_wrong(root: Path):
    create_user(root, User(id="x", name="Ada", password_ref="env:P_ADA"))

    with pytest.raises(AuthenticationFailed) as absent:
        authenticate(root, "ada", PASSWORD, resolve=lambda ref: None)
    assert "no value at" in str(absent.value)

    with pytest.raises(AuthenticationFailed) as wrong:
        authenticate(root, "ada", "nope", resolve=lambda ref: PASSWORD)
    assert "does not match" in str(wrong.value)

    user = authenticate(root, "ada", PASSWORD, resolve=lambda ref: PASSWORD)
    assert user.id == "ada"


def test_a_provider_failure_is_never_read_as_a_wrong_password(root: Path):
    create_user(root, User(id="x", name="Ada", password_ref="env:P_ADA"))

    def explode(ref: str):
        raise TimeoutError("vault unreachable")

    with pytest.raises(AuthenticationFailed) as exc:
        authenticate(root, "ada", PASSWORD, resolve=explode)
    assert "could not be read" in str(exc.value)
    assert "does not match" not in str(exc.value)


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


def test_a_token_round_trips_and_carries_no_password():
    from lab.access import tokens

    token = tokens.issue("db:7", secret="s3cret", role=ADMIN, email="ada@example.com")
    claims = tokens.verify(token, secret="s3cret")
    assert claims["sub"] == "db:7" and claims["role"] == ADMIN
    assert PASSWORD not in token
    # Three segments, and the payload is only base64 — never mistake a JWT for
    # something private. Nothing in it is a secret; the signature is what makes
    # it trustworthy.
    assert len(token.split(".")) == 3


def test_an_unsigned_token_is_refused_before_anything_else(monkeypatch):
    """The `alg: none` family, which is the classic way in. One check, first."""
    import base64
    import json as json_mod

    from lab.access import tokens

    def segment(payload: dict) -> str:
        raw = json_mod.dumps(payload, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    forged = f"{segment({'alg': 'none'})}.{segment({'sub': 'db:1', 'exp': 9e9})}."
    with pytest.raises(tokens.TokenInvalid) as exc:
        tokens.verify(forged, secret="s3cret")
    assert "unsupported algorithm" in str(exc.value)


def test_a_tampered_token_fails_the_signature():
    from lab.access import tokens

    token = tokens.issue("db:1", secret="s3cret", role="user")
    header, payload, signature = token.split(".")
    other = tokens.issue("db:2", secret="s3cret", role=ADMIN).split(".")[1]
    with pytest.raises(tokens.TokenInvalid) as exc:
        tokens.verify(f"{header}.{other}.{signature}", secret="s3cret")
    assert "signature does not match" in str(exc.value)


def test_a_token_signed_with_another_secret_is_not_ours():
    from lab.access import tokens

    token = tokens.issue("db:1", secret="theirs", role=ADMIN)
    with pytest.raises(tokens.TokenInvalid):
        tokens.verify(token, secret="ours")


def test_a_token_expires_and_a_signed_out_one_stops_working():
    from lab.access import tokens

    token = tokens.issue("db:1", secret="s3cret", ttl_seconds=10, now=1_000)
    assert tokens.verify(token, secret="s3cret", now=1_005)["sub"] == "db:1"
    with pytest.raises(tokens.TokenInvalid) as expired:
        tokens.verify(token, secret="s3cret", now=1_011)
    assert "expired" in str(expired.value)

    jti = tokens.verify(token, secret="s3cret", now=1_001)["jti"]
    with pytest.raises(tokens.TokenInvalid) as revoked:
        tokens.verify(token, secret="s3cret", now=1_001, is_revoked={jti}.__contains__)
    assert "signed out" in str(revoked.value)


def test_the_signing_secret_survives_a_restart(corpus: Path):
    """Otherwise every deploy signs everybody out, and somebody hard-codes one."""
    from lab.access import tokens

    first = tokens.secret_for(corpus)
    assert first == tokens.secret_for(corpus)
    token = tokens.issue("db:1", secret=first)
    # A second process, same database.
    assert tokens.verify(token, secret=tokens.secret_for(corpus))["sub"] == "db:1"


def test_signing_out_stops_the_token_that_was_signed_out(client: TestClient):
    body = client.post("/api/auth/signup", json={
        "email": "ada@example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    client.get(f"/api/auth/confirm?token={body['confirm_url'].split('token=')[1]}")
    client.post("/api/auth/login", json={
        "user": "ada@example.com", "password": "a-long-enough-password",
    })
    stolen = client.cookies.get("lab_session")
    assert client.get("/api/projects").status_code == 200

    client.post("/api/auth/logout")
    # A copy of the cookie is worth nothing after signing out, which is the
    # thing a stateless token does not get for free.
    client.cookies.set("lab_session", stolen)
    assert client.get("/api/projects").status_code == 401


def test_signing_out_is_seen_by_the_other_process(corpus: Path):
    """The defect lab/platform/cache.py was written for — and was not wired to.

    Two applications over one workspace stand in for two processes behind a
    load balancer. They share the cache, which is what Redis gives a deployment
    and the in-memory fallback gives this test, and nothing else. A sign-out in
    one has to be a refusal in the other, or the denylist is decoration — which
    is what it was while the cache had `revoke` and `is_revoked` and the
    application kept writing to a set on `app.state`.
    """
    one = TestClient(create_app(corpus))
    other = TestClient(create_app(corpus))
    other.app.state.cache = one.app.state.cache

    body = one.post("/api/auth/signup", json={
        "email": "ada@example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    one.get(f"/api/auth/confirm?token={body['confirm_url'].split('token=')[1]}")
    one.post("/api/auth/login", json={
        "user": "ada@example.com", "password": "a-long-enough-password",
    })
    token = one.cookies.get("lab_session")

    other.cookies.set("lab_session", token)
    assert other.get("/api/projects").status_code == 200

    one.post("/api/auth/logout")
    assert other.get("/api/projects").status_code == 401


def test_the_first_account_closes_the_door_behind_itself(client: TestClient):
    """Which is why the second one has to be created by somebody signed in."""
    declare(client, "Ada")
    assert client.post("/api/users", json={
        "name": "Bob", "role": USER, "password_ref": "env:P_BOB",
    }).status_code == 401


def test_deleting_an_account_signs_out_the_browser_holding_it(
    corpus: Path, monkeypatch
):
    """A deleted account with a live cookie would be an account that still works."""
    monkeypatch.setenv("P_ADA", PASSWORD)
    monkeypatch.setenv("P_BOB", PASSWORD)
    app = create_app(corpus)
    admin, bob = TestClient(app), TestClient(app)

    declare(admin, "Ada", ADMIN)
    admin.post("/api/auth/login", json={"user": "ada", "password": PASSWORD})
    declare(admin, "Bob", USER)

    bob.post("/api/auth/login", json={"user": "bob", "password": PASSWORD})
    assert bob.get("/api/projects").status_code == 200

    admin.delete("/api/users/bob")
    assert bob.get("/api/projects").status_code == 401


# ---------------------------------------------------------------------------
# The door
# ---------------------------------------------------------------------------


def test_authentication_is_off_until_an_account_exists(client: TestClient):
    me = client.get("/api/auth/me").json()
    assert me["required"] is False
    # And the local operator has every privilege, including the admin one.
    assert me["is_admin"] is True
    assert client.get("/api/projects").status_code == 200


def test_declaring_one_account_closes_the_door(client: TestClient, monkeypatch):
    monkeypatch.setenv("P_ADA", PASSWORD)
    declare(client, "Ada")
    assert client.get("/api/projects").status_code == 401
    assert client.post("/api/auth/login",
                       json={"user": "ada", "password": "nope"}).status_code == 401
    assert client.post("/api/auth/login",
                       json={"user": "ada", "password": PASSWORD}).status_code == 200
    assert client.get("/api/projects").status_code == 200
    client.post("/api/auth/logout")
    assert client.get("/api/projects").status_code == 401


def test_the_sign_in_routes_stay_reachable_without_a_session(client: TestClient):
    """A door behind the requirement to be through it is a locked room."""
    declare(client, "Ada")
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/forgot", json={"user": "nobody"}).status_code == 404
    assert client.get("/api/health").status_code == 200


def test_only_the_application_owner_may_credential_an_api_into_the_store(
    client: TestClient, corpus: Path, monkeypatch
):
    """A workspace admin submits; the platform's owner decides.

    The Store is offered to every organisation on the installation, so a
    customer's admin credentialing into it would be one customer speaking for
    the platform. `bench db platform-admin` is how the owner is named.
    """
    from typer.testing import CliRunner

    from lab.bench.cli import app as cli

    # Something to call, because the Store offers what is ready.
    (corpus / "corpus" / "demo" / "endpoints" / "get__things.yaml").write_text(yaml.safe_dump({
        "id": "get__things",
        "operation": {"method": "GET", "path": "/things", "server": API_YAML["base_url"]},
        "parameters": [], "responses": [], "declared": {}, "runtime": {},
    }), encoding="utf-8")

    monkeypatch.setenv("P_ADA", PASSWORD)
    monkeypatch.setenv("P_BOB", PASSWORD)
    declare(client, "Ada", ADMIN)
    client.post("/api/auth/login", json={"user": "ada", "password": PASSWORD})
    declare(client, "Bob", USER)
    client.post("/api/auth/logout")

    client.post("/api/auth/login", json={"user": "bob", "password": PASSWORD})
    assert client.post("/api/library/demo/submit").json()["state"] == "submitted"
    refused = client.post("/api/library/demo/approve")
    assert refused.status_code == 403
    assert "application owner" in refused.json()["detail"]
    # Nor may a user quietly become an admin.
    assert client.post("/api/users", json={
        "name": "Eve", "role": ADMIN, "password_ref": "env:P_EVE",
    }).status_code == 403
    client.post("/api/auth/logout")

    # A workspace admin is not the owner either, and the queue is not theirs.
    client.post("/api/auth/login", json={"user": "ada", "password": PASSWORD})
    assert client.post("/api/library/demo/approve").status_code == 403
    assert client.get("/api/library/review").status_code == 403
    assert "curate_store" not in client.get("/api/auth/me").json()["platform_capabilities"]
    client.post("/api/auth/logout")

    # The owner: a database account with the platform role.
    client.post("/api/auth/signup", json={
        "email": "owner@example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    })
    from lab.access import accounts

    accounts.create_account(corpus, "owner@example.com", "a-long-enough-password", role="owner")
    named = CliRunner().invoke(cli, ["db", "platform-admin", "owner@example.com", "--root", str(corpus)])
    assert named.exit_code == 0, named.output
    client.post("/api/auth/login", json={
        "user": "owner@example.com", "password": "a-long-enough-password",
    })
    assert "curate_store" in client.get("/api/auth/me").json()["platform_capabilities"]
    assert client.get("/api/library/review").status_code == 200
    assert client.post("/api/library/demo/approve").json()["state"] == "published"


def test_deleting_the_last_account_says_the_door_is_open_again(
    client: TestClient, monkeypatch
):
    monkeypatch.setenv("P_ADA", PASSWORD)
    declare(client, "Ada")
    client.post("/api/auth/login", json={"user": "ada", "password": PASSWORD})
    result = client.delete("/api/users/ada").json()
    assert result["enabled"] is False
    assert "single-operator" in result["detail"]
    assert load_users(client.app.state.workbench.root).users == ()


# ---------------------------------------------------------------------------
# Google
# ---------------------------------------------------------------------------


def test_google_is_offered_only_when_it_is_configured(client: TestClient, monkeypatch):
    monkeypatch.delenv("LAB_GOOGLE_CLIENT_ID", raising=False)
    assert client.get("/api/auth/me").json()["google"] is False
    monkeypatch.setenv("LAB_GOOGLE_CLIENT_ID", "test-client")
    assert client.get("/api/auth/me").json()["google"] is True


def test_the_authorization_url_carries_no_secret(monkeypatch):
    monkeypatch.setenv("LAB_GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("LAB_GOOGLE_CLIENT_SECRET", "super-secret")
    url = google.authorization_url("state-123", "http://127.0.0.1:8765/cb")
    assert url.startswith(google.AUTHORIZE_URL)
    assert "super-secret" not in url
    assert "state-123" in url
    # Only identity. Nothing that could act on somebody's behalf.
    assert "scope=openid+email+profile" in url


def test_a_state_is_single_use_and_expires():
    clock = google.StateStore(ttl_seconds=0)
    token = clock.issue("http://127.0.0.1/cb")
    assert clock.take(token) is None  # already expired

    store = google.StateStore()
    token = store.issue("http://127.0.0.1/cb")
    assert store.take(token) == "http://127.0.0.1/cb"
    assert store.take(token) is None
    assert store.take("never-issued") is None


def test_a_replayed_or_unknown_callback_lands_on_the_page_with_a_reason(
    client: TestClient, monkeypatch
):
    monkeypatch.setenv("LAB_GOOGLE_CLIENT_ID", "test-client")
    response = client.get(
        "/api/auth/google/callback?code=abc&state=nope", follow_redirects=False
    )
    assert response.status_code == 303
    assert "/#/signin?error=" in response.headers["location"]
    assert "expired" in response.headers["location"]


def test_exchanging_a_code_without_a_client_secret_refuses(monkeypatch):
    monkeypatch.setenv("LAB_GOOGLE_CLIENT_ID", "test-client")
    with pytest.raises(google.GoogleUnavailable) as exc:
        google.exchange("code", "http://127.0.0.1/cb", resolve=lambda ref: None)
    assert "Nobody was signed in" in str(exc.value)


def test_a_google_address_with_no_account_is_refused(root: Path):
    """Google proves who is knocking; the account list decides who may come in."""
    create_user(root, User(id="x", name="Ada", password_ref="env:P", email="a@b.com"))
    with pytest.raises(AccessError) as exc:
        user_by_email(root, "stranger@example.com")
    assert "never creates one" in str(exc.value)


# ---------------------------------------------------------------------------
# The emailed sign-in link
# ---------------------------------------------------------------------------


def test_a_link_works_once(client: TestClient, monkeypatch):
    monkeypatch.setenv("LAB_SMTP_HOST", "smtp.invalid")
    monkeypatch.setenv("LAB_MAIL_FROM", "lab@example.com")
    declare(client, "Ada", ADMIN, email="ada@example.com")

    # The route reaches SMTP through the module, so patching the module is what
    # the route sees. Nothing about the flow is stubbed except the sending.
    sent: dict[str, str] = {}
    monkeypatch.setattr(
        mail, "send_sign_in_link",
        lambda user, link, **kw: sent.update(link=link) or user.email,
    )

    response = client.post("/api/auth/forgot", json={
        "user": "ada@example.com", "origin": "http://127.0.0.1:8765",
    })
    assert response.status_code == 200
    assert response.json()["sent_to"] == "ada@example.com"
    # The answer says plainly that nothing was reset.
    assert "no password to reset" in response.json()["detail"]

    token = sent["link"].split("token=")[1]
    first = client.get(f"/api/auth/link?token={token}", follow_redirects=False)
    assert first.status_code == 303 and first.headers["location"] == "/#/home"
    assert client.get("/api/projects").status_code == 200

    second = client.get(f"/api/auth/link?token={token}", follow_redirects=False)
    assert "error=" in second.headers["location"]


def test_a_link_expires():
    store = mail.LinkStore(ttl_seconds=0)
    token = store.issue("ada")
    time.sleep(0.01)
    assert store.take(token) is None


def test_no_email_configured_says_so_rather_than_pretending(
    client: TestClient, monkeypatch
):
    """"A link is on its way" when none is, is the worst answer to being locked out."""
    for variable in ("LAB_SMTP_HOST", "LAB_MAIL_FROM"):
        monkeypatch.delenv(variable, raising=False)
    declare(client, "Ada", ADMIN, email="ada@example.com")
    response = client.post("/api/auth/forgot", json={"user": "ada@example.com"})
    assert response.status_code == 400
    assert "email is not configured" in response.json()["detail"]


# ---------------------------------------------------------------------------
# Signing up: the platform login, against the database
# ---------------------------------------------------------------------------


pytest.importorskip("sqlalchemy")


def test_signing_up_creates_an_account_that_cannot_sign_in_yet(
    client: TestClient, monkeypatch
):
    """An address nobody has proved is a claim, not an identity."""
    monkeypatch.delenv("LAB_SMTP_HOST", raising=False)
    created = client.post("/api/auth/signup", json={
        "email": "Ada@Example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password", "origin": "http://127.0.0.1:8765",
    })
    assert created.status_code == 200
    body = created.json()
    assert body["email"] == "ada@example.com"
    # No SMTP on this machine, so the link comes back rather than being pretended
    # about: "check your email" when nothing was sent is the worst answer.
    assert body["sent"] is False and "/api/auth/confirm?token=" in body["confirm_url"]

    refused = client.post("/api/auth/login", json={
        "user": "ada@example.com", "password": "a-long-enough-password",
    })
    assert refused.status_code == 401
    assert "not been confirmed" in refused.json()["detail"]

    token = body["confirm_url"].split("token=")[1]
    confirmed = client.get(f"/api/auth/confirm?token={token}", follow_redirects=False)
    assert confirmed.status_code == 303
    assert "confirmed=ada%40example.com" in confirmed.headers["location"]

    assert client.post("/api/auth/login", json={
        "user": "ada@example.com", "password": "a-long-enough-password",
    }).status_code == 200
    me = client.get("/api/auth/me").json()
    assert me["user"]["email"] == "ada@example.com"
    # The first account on an install is an admin: somebody has to be able to
    # credential an API into the Store.
    assert me["user"]["role"] == ADMIN


def test_a_signed_up_account_stays_signed_in_across_requests(client: TestClient):
    """The regression that made sign-up look broken.

    The gate resolved declared accounts only, so a session belonging to an
    account somebody signed up for looked unknown to it — and the resolver it
    used *drops* a session it cannot resolve, so the second request after
    signing in logged the person back out. Every route now goes through one
    resolver, and this asserts it for a route behind the gate.
    """
    body = client.post("/api/auth/signup", json={
        "email": "ada@example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    client.get(f"/api/auth/confirm?token={body['confirm_url'].split('token=')[1]}")
    assert client.post("/api/auth/login", json={
        "user": "ada@example.com", "password": "a-long-enough-password",
    }).status_code == 200

    # Three in a row: the first would pass even with the defect.
    for _ in range(3):
        assert client.get("/api/projects").status_code == 200
    assert client.get("/api/auth/me").json()["user"]["email"] == "ada@example.com"


def test_a_confirmation_link_works_once(client: TestClient):
    body = client.post("/api/auth/signup", json={
        "email": "ada@example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    token = body["confirm_url"].split("token=")[1]
    client.get(f"/api/auth/confirm?token={token}", follow_redirects=False)
    again = client.get(f"/api/auth/confirm?token={token}", follow_redirects=False)
    assert "error=" in again.headers["location"]


@pytest.mark.parametrize(("payload", "reason"), [
    ({"email": "not-an-address", "password": "a-long-enough-password",
      "confirmation": "a-long-enough-password"}, "not an email address"),
    ({"email": "ada@example.com", "password": "a-long-enough-password",
      "confirmation": "something-else"}, "do not match"),
    ({"email": "ada@example.com", "password": "short", "confirmation": "short"},
     "at least 10 characters"),
])
def test_sign_up_refusals_say_which_one(client: TestClient, payload, reason):
    response = client.post("/api/auth/signup", json=payload)
    assert response.status_code == 400
    assert reason in response.json()["detail"]


def test_one_address_is_one_account(client: TestClient):
    payload = {
        "email": "ada@example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }
    assert client.post("/api/auth/signup", json=payload).status_code == 200
    second = client.post("/api/auth/signup", json=payload)
    assert second.status_code == 400
    assert "already has an account" in second.json()["detail"]


def test_the_password_is_stored_as_a_verifier_and_never_as_itself(
    client: TestClient, corpus: Path
):
    """The one place anything derived from a credential is kept, and it is a hash."""
    from sqlalchemy import select

    from lab.access.accounts import engine
    from lab.db.engine import session_scope
    from lab.db.models import AppUser

    client.post("/api/auth/signup", json={
        "email": "ada@example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    })
    with session_scope(engine(corpus)) as session:
        row = session.execute(select(AppUser)).scalar_one()
    assert row.password_hash.startswith("pbkdf2_sha256$")
    assert "a-long-enough-password" not in row.password_hash
    assert row.password_ref is None
    assert row.auth_provider == "local"


def test_a_provider_signs_somebody_up_the_first_time_and_in_afterwards(corpus: Path):
    """Google and Outlook do both jobs: the provider has done the confirming."""
    from lab.access import accounts

    first = accounts.sign_in_with_provider(
        corpus, "Ada@Example.com", provider="google", name="Ada"
    )
    assert first.confirmed is True and first.provider == "google"
    assert first.role == ADMIN  # the first account on the install

    again = accounts.sign_in_with_provider(corpus, "ada@example.com", provider="google")
    assert again.id == first.id
    # A returning account keeps the role it has; signing in never promotes.
    second = accounts.sign_in_with_provider(corpus, "bob@example.com", provider="microsoft")
    assert second.role == USER and second.provider == "microsoft"


def test_a_provider_account_has_no_password_to_try(corpus: Path):
    from lab.access import accounts

    accounts.sign_in_with_provider(corpus, "ada@example.com", provider="google")
    with pytest.raises(accounts.SignInRefused) as exc:
        accounts.sign_in(corpus, "ada@example.com", "anything-at-all")
    assert "signs in with Google" in str(exc.value)


def test_linking_lets_one_account_be_opened_several_ways(corpus: Path):
    """The point of linking: signed up with a password, arrives with Outlook.

    There is no manual step. `link_identity` is called *by* the sign-in path;
    it is exercised directly here to pin the rule it enforces.
    """
    from lab.access import accounts

    account, token = accounts.sign_up(
        corpus, "ada@personal.com", "a-long-enough-password",
        "a-long-enough-password",
    )
    accounts.confirm(corpus, token)

    accounts.link_identity(
        corpus, account.key, provider="microsoft", email="Ada@Work.com"
    )
    assert [i["provider"] for i in accounts.identities(corpus, account.key)] \
        == ["microsoft"]

    # The work address now opens the account whose own address is the personal
    # one — which is the whole reason this exists.
    same = accounts.sign_in_with_provider(
        corpus, "ada@work.com", provider="microsoft"
    )
    assert same.id == account.id
    assert same.email == "ada@personal.com"

    # And the password still works.
    assert accounts.sign_in(
        corpus, "ada@personal.com", "a-long-enough-password"
    ).id == account.id


def test_a_provider_attaches_itself_with_nothing_to_confirm(corpus: Path):
    """Automatic, and that is the product decision: there is nothing to decide.

    Somebody who signs up with their work address and then arrives through that
    same work account is one person. A "link your Google account" step would be
    asking them to perform the join by hand.
    """
    from lab.access import accounts

    account, token = accounts.sign_up(
        corpus, "ada@example.com", "a-long-enough-password",
        "a-long-enough-password",
    )
    accounts.confirm(corpus, token)
    assert accounts.identities(corpus, account.key) == []

    # One sign-in through the provider, no extra step anywhere.
    same = accounts.sign_in_with_provider(
        corpus, "ada@example.com", provider="google"
    )
    assert same.id == account.id
    assert [i["provider"] for i in accounts.identities(corpus, account.key)] == ["google"]

    # And the password still works afterwards: attaching adds a door, it does
    # not replace one.
    assert accounts.sign_in(
        corpus, "ada@example.com", "a-long-enough-password"
    ).id == account.id


def test_one_google_address_opens_exactly_one_account(corpus: Path):
    """Otherwise "sign in with Google" is a question with two answers."""
    from lab.access import accounts

    first, token = accounts.sign_up(
        corpus, "one@example.com", "a-long-enough-password", "a-long-enough-password"
    )
    accounts.confirm(corpus, token)
    second, token2 = accounts.sign_up(
        corpus, "two@example.com", "a-long-enough-password", "a-long-enough-password"
    )
    accounts.confirm(corpus, token2)

    accounts.link_identity(corpus, first.key, provider="google", email="shared@gmail.com")
    with pytest.raises(accounts.SignUpRefused) as exc:
        accounts.link_identity(
            corpus, second.key, provider="google", email="shared@gmail.com"
        )
    assert "already linked to another account" in str(exc.value)


def test_unlinking_the_only_way_in_is_refused(corpus: Path):
    """An account nobody can sign into is not a state to let somebody create."""
    from lab.access import accounts

    account = accounts.sign_in_with_provider(
        corpus, "ada@example.com", provider="google"
    )
    with pytest.raises(accounts.SignUpRefused) as exc:
        accounts.unlink_identity(corpus, account.key, "google")
    assert "only way into this account" in str(exc.value)

    # With a second door, it is allowed.
    accounts.link_identity(
        corpus, account.key, provider="microsoft", email="ada@work.com"
    )
    assert accounts.unlink_identity(corpus, account.key, "google") == {
        "unlinked": "google"
    }


def test_the_account_screen_reports_both_providers_either_way(client: TestClient):
    body = client.get("/api/account").json()
    assert [p["id"] for p in body["providers"]] == ["google", "microsoft"]
    # Configured or not, both are described — a hidden button reads as a missing
    # feature rather than as an unconfigured one.
    assert all("configured" in p for p in body["providers"])


def test_outlook_is_offered_only_when_it_is_configured(client: TestClient, monkeypatch):
    monkeypatch.delenv("LAB_MICROSOFT_CLIENT_ID", raising=False)
    assert client.get("/api/auth/me").json()["microsoft"] is False
    monkeypatch.setenv("LAB_MICROSOFT_CLIENT_ID", "test-client")
    assert client.get("/api/auth/me").json()["microsoft"] is True


def test_the_two_providers_share_one_flow_and_one_state_store(monkeypatch):
    """One implementation, so they cannot drift into behaving differently."""
    from lab.access import google, microsoft
    from lab.access.oauth import StateStore

    monkeypatch.setenv("LAB_GOOGLE_CLIENT_ID", "g")
    monkeypatch.setenv("LAB_MICROSOFT_CLIENT_ID", "m")

    store = StateStore()
    state = store.issue("http://127.0.0.1/cb", "microsoft")
    assert store.take_full(state) == ("http://127.0.0.1/cb", "microsoft")
    # Single use, whichever provider it was issued for.
    assert store.take_full(state) is None

    for module in (google, microsoft):
        url = module.authorization_url("state", "http://127.0.0.1/cb")
        assert url.startswith(module.AUTHORIZE_URL)
        assert "scope=openid+email+profile" in url
        assert "state=state" in url


def test_a_callback_cannot_be_replayed_against_the_other_provider(
    client: TestClient, monkeypatch
):
    monkeypatch.setenv("LAB_GOOGLE_CLIENT_ID", "g")
    monkeypatch.setenv("LAB_MICROSOFT_CLIENT_ID", "m")
    started = client.get("/api/auth/google/start", follow_redirects=False)
    state = started.headers["location"].split("state=")[1].split("&")[0]

    crossed = client.get(
        f"/api/auth/microsoft/callback?code=abc&state={state}", follow_redirects=False
    )
    assert "error=" in crossed.headers["location"]
    assert "expired" in crossed.headers["location"]


def test_the_message_carries_the_link_and_no_password(monkeypatch):
    monkeypatch.setenv("LAB_SMTP_HOST", "smtp.invalid")
    monkeypatch.setenv("LAB_MAIL_FROM", "lab@example.com")
    user = User(id="ada", name="Ada", password_ref="env:P_ADA", email="ada@example.com")
    captured: dict[str, object] = {}
    mail.send_sign_in_link(
        user, "http://127.0.0.1:8765/api/auth/link?token=abc",
        sender=lambda config, message: captured.update(
            message=message.get_content(), to=message["To"]
        ),
    )
    assert captured["to"] == "ada@example.com"
    assert "token=abc" in captured["message"]
    assert PASSWORD not in captured["message"]
    # It says where the password actually lives, which is the useful part.
    assert "env:P_ADA" in captured["message"]


# ---------------------------------------------------------------------------
# Changing your own role cannot lock you out
# ---------------------------------------------------------------------------


def _signed_up(client: TestClient, email: str = "ada@example.com") -> None:
    """A database account, confirmed and signed in. What Google sign-in produces."""
    body = client.post("/api/auth/signup", json={
        "email": email, "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    client.get(f"/api/auth/confirm?token={body['confirm_url'].split('token=')[1]}")
    client.post("/api/auth/login", json={"user": email, "password": "a-long-enough-password"})
    assert client.get("/api/auth/me").json()["user"]["email"] == email


def test_a_role_outside_the_vocabulary_is_refused_and_the_account_survives(client: TestClient):
    """The lockout, as a test.

    The route wrote whatever string it was sent onto the account. `user` is
    what the operator role used to be called, so an older interface still
    sends it; the account model refused to load the row, the store swallowed
    the refusal, and the person was signed out of their own account with no
    message -- reproduced on a real account before this test existed.
    """
    _signed_up(client)
    before = client.get("/api/auth/me").json()["user"]["role"]  # the first account is admin

    refused = client.post("/api/auth/role", json={"role": "pirate"})
    assert refused.status_code == 400
    assert "unknown role 'pirate'" in refused.json()["detail"]
    assert "operator" in refused.json()["detail"]
    assert client.get("/api/auth/me").json()["user"]["role"] == before, "nothing was written"

    # The old name is still accepted, and means what it always meant.
    aliased = client.post("/api/auth/role", json={"role": "user"})
    assert aliased.status_code == 200 and aliased.json()["role"] == "operator"
    assert client.get("/api/auth/me").json()["user"]["role"] == "operator"


def test_a_row_that_still_says_user_loads_as_operator(client: TestClient, corpus: Path):
    """The repair, for a row written before the rule existed: the account loads."""
    from sqlalchemy import text

    from lab.access import accounts
    from lab.db.engine import engine_for, session_scope

    _signed_up(client)
    with session_scope(engine_for(corpus)) as session:
        session.execute(text("update app_user set role = 'user' where email = 'ada@example.com'"))

    loaded = accounts.load(corpus, "db:1")
    assert loaded is not None and loaded.role == "operator"
    assert client.get("/api/auth/me").json()["user"]["role"] == "operator"


def test_making_an_owner_with_no_google_configured_says_nobody_can_sign_in(
    tmp_path, monkeypatch
):
    """The lockout this command can cause, said at the moment it is caused.

    `bench db owner` writes an account with no password, and the local operator
    door closes the instant any account exists. On a deployment where Google is
    not configured that is the only account and no way to use it — recoverable
    with `bench db account`, but only if somebody knows to.
    """
    from typer.testing import CliRunner

    from lab.bench.cli import app

    monkeypatch.delenv("LAB_GOOGLE_CLIENT_ID", raising=False)
    assert CliRunner().invoke(
        app, ["db", "upgrade", "--root", str(tmp_path)]).exit_code == 0

    said = CliRunner().invoke(
        app, ["db", "owner", "ada@example.com", "--root", str(tmp_path)])
    assert said.exit_code == 0, said.output
    assert "Nobody can sign in" in said.output
    assert "bench db account ada@example.com" in said.output

    monkeypatch.setenv("LAB_GOOGLE_CLIENT_ID", "a-client-id")
    quiet = CliRunner().invoke(
        app, ["db", "owner", "bob@example.com", "--root", str(tmp_path)])
    assert quiet.exit_code == 0, quiet.output
    assert "Nobody can sign in" not in quiet.output
