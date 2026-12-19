"""Security fixes: roles from token claims only, maker-checker, honest payment states, locked rules.

The API tests run against an in-memory stand-in for Firestore, so they need no Firebase project.
"""
import hashlib
import hmac
import importlib
import json
import pathlib
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import claims as engine
from app.services import payments as pay

ROOT = pathlib.Path(__file__).resolve().parents[2]


# ── in-memory Firestore stand-in ──────────────────────────────────────────────

class _Doc:
    def __init__(self, data):
        self._d = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._d) if self._d is not None else None


class _Ref:
    def __init__(self, store, key):
        self.store, self.key = store, key

    def get(self):
        return _Doc(self.store.get(self.key))


class _Col:
    def __init__(self, store):
        self.store = store

    def document(self, key):
        return _Ref(self.store, key)

    def add(self, data):
        self.store[str(len(self.store))] = data


class FakeDB:
    def __init__(self):
        self.cols: dict = {}

    def collection(self, name):
        return _Col(self.cols.setdefault(name, {}))


class FakeFS:
    def __init__(self):
        self.claims, self.payments, self.db = {}, {}, FakeDB()
        self.bank = {"bank_name": "Test Bank", "masked_account_number": "****1234",
                     "account_holder_name": "A Farmer", "verification_status": "verified"}

    def get_claim(self, cid):
        return {**self.claims[cid], "id": cid} if cid in self.claims else None

    def update_claim(self, cid, data):
        self.claims[cid].update(data)
        return self.get_claim(cid)

    def get_policy_by_id(self, pid):
        return {"id": pid, "farmer_profile_id": "prof1"}

    def list_claims_by_policy(self, pid):
        return []

    def get_bank_account_by_profile(self, pid):
        return self.bank

    def create_payment_once(self, cid, data):
        if cid in self.payments:
            return {**self.payments[cid], "id": cid}, False
        self.payments[cid] = dict(data)
        return {**data, "id": cid}, True

    def get_payment(self, cid):
        return {**self.payments[cid], "id": cid} if cid in self.payments else None

    def find_payment_by_order(self, order_id):
        for cid, p in self.payments.items():
            if p.get("razorpay_order_id") == order_id:
                return {**p, "id": cid}
        return None

    def update_payment(self, cid, data):
        self.payments[cid].update(data)
        return self.get_payment(cid)


class User:
    def __init__(self, uid, role="insurer"):
        self.uid = self.id = uid
        self.role = role
        self.email = f"{uid}@x"


@pytest.fixture
def api(monkeypatch):
    fake = FakeFS()
    mod = types.ModuleType("app.services.firestore_service")
    mod.firestore_service = fake
    monkeypatch.setitem(sys.modules, "app.services.firestore_service", mod)
    for name in ("app.api.claims", "app.api.premium", "app.services.disputes"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    claims_api = importlib.import_module("app.api.claims")
    premium_api = importlib.import_module("app.api.premium")
    from app.core import firebase_auth
    app = FastAPI()
    app.include_router(claims_api.router)
    app.include_router(premium_api.router)
    who = {"user": User("reviewer-a")}
    app.dependency_overrides[firebase_auth.get_current_user] = lambda: who["user"]
    client = TestClient(app)

    def as_user(uid, role="insurer"):
        who["user"] = User(uid, role)
        return client
    return types.SimpleNamespace(fs=fake, as_user=as_user)


def add_claim(fs, cid="c1", amount=10_000.0, status="AWAITING_APPROVAL", created_by="maker"):
    fs.claims[cid] = {"status": status, "recommended_amount": amount, "policy_id": "p1", "farm_id": "f1",
                      "farmer_profile_id": "prof1", "event_id": "e1", "history": [], "created_by": created_by}


def approve(api, uid, cid="c1"):
    return api.as_user(uid).post(f"/api/claims/{cid}/decision", json={"action": "approve", "reason": "checked evidence"})


# ── roles ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("claims,expected", [
    ({}, "farmer"),                       # no claim: farmer, whatever the users doc says
    ({"role": "insurer"}, "insurer"),
    ({"role": "superuser"}, "farmer"),    # unknown values never grant anything
])
def test_role_comes_from_the_token_claim_never_the_users_doc(monkeypatch, claims, expected):
    import asyncio
    from app.core import firebase_auth as fa
    db = FakeDB()
    db.collection("users").document("u1").store["u1"] = {"role": "admin", "full_name": "Self Promoted"}
    monkeypatch.setattr(fa, "db", db)
    monkeypatch.setattr(fa.firebase_auth, "verify_id_token", lambda t: {"uid": "u1", "email": "u@x", **claims})
    cred = types.SimpleNamespace(credentials="tok")
    user = asyncio.run(fa.get_current_user(cred))
    assert user.role == expected and user.full_name == "Self Promoted"


def test_set_role_keeps_other_claims_and_rejects_unknown_roles():
    from app.services import roles
    store = {"u1": types.SimpleNamespace(email="u@x", custom_claims={"tenant": "t1"})}
    fake_auth = types.SimpleNamespace(get_user=lambda uid: store[uid],
                                      set_custom_user_claims=lambda uid, c: setattr(store[uid], "custom_claims", c))
    entry = roles.set_role("u1", "insurer", by_uid="admin1", auth=fake_auth)
    assert store["u1"].custom_claims == {"tenant": "t1", "role": "insurer"}
    assert entry["from"] == "farmer" and entry["to"] == "insurer" and entry["by"] == "admin1"
    with pytest.raises(ValueError):
        roles.set_role("u1", "root", auth=fake_auth)


def test_sign_up_offers_farmer_only_and_never_writes_a_role():
    reg = (ROOT / "frontend/src/features/auth/RegisterPage.tsx").read_text()
    auth = (ROOT / "frontend/src/api/auth.ts").read_text()
    assert '"insurer"' not in reg and '"admin"' not in reg
    assert "role:" not in auth.split("async function syncUserProfile")[1].split("export const authApi")[0].split("setDoc(")[1]


# ── firestore.rules ───────────────────────────────────────────────────────────

def test_firestore_rules_have_no_open_access_and_guard_roles():
    rules = (ROOT / "firestore.rules").read_text()
    assert "if true" not in rules
    assert "!changed().hasAny(['role'])" in rules                 # nobody writes their own role
    assert "request.auth.token.get('role'" in rules               # staff checks use the token claim
    for col in ("claims", "payments", "agent_runs", "premium_payments"):
        assert f"match /{col}" not in rules                        # default-deny covers them
    assert "match /{document=**}" in rules and "allow read, write: if false" in rules


# ── maker-checker ─────────────────────────────────────────────────────────────

def test_maker_cannot_approve_their_own_claim(api):
    add_claim(api.fs, created_by="maker")
    r = approve(api, "maker")
    assert r.status_code == 403 and api.fs.claims["c1"]["status"] == "AWAITING_APPROVAL"
    assert approve(api, "reviewer-a").json()["status"] == "APPROVED"


def test_queued_agent_claim_cannot_be_approved_by_the_person_who_queued_it(api):
    add_claim(api.fs, created_by="someone")
    api.fs.claims["c1"]["queued_by"] = "queuer"
    assert approve(api, "queuer").status_code == 403


def test_large_claim_needs_two_different_approvers(api):
    from app.core.config import settings
    add_claim(api.fs, amount=settings.agent_large_claim + 1)
    first = approve(api, "reviewer-a").json()
    assert first["status"] == "AWAITING_APPROVAL" and len(first["approvals"]) == 1
    assert approve(api, "reviewer-a").status_code == 403          # same person twice
    assert approve(api, "reviewer-b").json()["status"] == "APPROVED"


def test_hold_resets_approvals(api):
    from app.core.config import settings
    add_claim(api.fs, amount=settings.agent_large_claim + 1)
    approve(api, "reviewer-a")
    api.as_user("reviewer-b").post("/api/claims/c1/decision", json={"action": "hold", "reason": "needs a look"})
    assert api.fs.claims["c1"]["approvals"] == []


def test_sole_approver_cannot_also_pay(api):
    add_claim(api.fs)
    approve(api, "reviewer-a")
    r = api.as_user("reviewer-a").post("/api/claims/c1/pay")
    assert r.status_code == 403 and api.fs.claims["c1"]["status"] == "APPROVED" and not api.fs.payments


# ── honest payment states ─────────────────────────────────────────────────────

def test_sim_payment_is_labelled_simulated(api):
    add_claim(api.fs)
    approve(api, "reviewer-a")
    r = api.as_user("payer").post("/api/claims/c1/pay").json()
    assert r["claim"]["status"] == "PAID" and r["claim"]["payment_simulated"]
    assert r["payment"]["status"] == "SIMULATED" and r["payment"]["simulated"]
    assert "simulated" in r["claim"]["history"][-1]["reason"].lower()


def _razorpay(monkeypatch, order=True):
    from app.services import razorpay_client as rz
    from app.core.config import settings
    monkeypatch.setattr(rz, "configured", lambda: True)
    monkeypatch.setattr(rz, "create_claim_settlement_order",
                        lambda **kw: {"id": "order_T1", "status": "created"} if order else None)
    monkeypatch.setattr(settings, "payment_mode", "razorpay_test")
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "whsec")


def _webhook_body(order_id="order_T1", payment_id="pay_T1"):
    return json.dumps({"event": "payment.captured",
                       "payload": {"payment": {"entity": {"id": payment_id, "order_id": order_id}}}}).encode()


def test_razorpay_payment_waits_for_a_signed_webhook(api, monkeypatch):
    _razorpay(monkeypatch)
    add_claim(api.fs)
    approve(api, "reviewer-a")
    r = api.as_user("payer").post("/api/claims/c1/pay").json()
    assert r["claim"]["status"] == "PAYMENT_PENDING" and r["payment"]["status"] == "ORDER_CREATED"
    assert not r["payment"]["simulated"]

    body = _webhook_body()
    bad = api.as_user("anyone").post("/api/premium/webhook", content=body, headers={"X-Razorpay-Signature": "forged"})
    assert bad.status_code == 400 and api.fs.claims["c1"]["status"] == "PAYMENT_PENDING"

    sig = hmac.new(b"whsec", body, hashlib.sha256).hexdigest()
    ok = api.as_user("anyone").post("/api/premium/webhook", content=body, headers={"X-Razorpay-Signature": sig})
    assert ok.status_code == 200
    assert api.fs.claims["c1"]["status"] == "PAID" and api.fs.payments["c1"]["status"] == "CAPTURED"
    n = len(api.fs.claims["c1"]["history"])
    api.as_user("anyone").post("/api/premium/webhook", content=body, headers={"X-Razorpay-Signature": sig})
    assert len(api.fs.claims["c1"]["history"]) == n                 # a replayed webhook changes nothing


def test_failed_razorpay_order_never_falls_back_to_paid(api, monkeypatch):
    _razorpay(monkeypatch, order=False)
    add_claim(api.fs)
    approve(api, "reviewer-a")
    r = api.as_user("payer").post("/api/claims/c1/pay")
    assert r.status_code == 502 and api.fs.claims["c1"]["status"] == "APPROVED" and not api.fs.payments


def test_reconcile_treats_a_pending_order_as_pending_not_paid():
    c = {"id": "c", "status": "PAYMENT_PENDING", "recommended_amount": 100.0}
    p = {"claim_id": "c", "amount": 100.0, "status": "ORDER_CREATED"}
    rep = pay.reconcile([c], [p])
    assert rep["balanced"] and rep["total_paid"] == 0 and rep["pending_payments"] == 1
    assert not pay.reconcile([{**c, "status": "PAID"}], [p])["balanced"]   # PAID with only an order


def test_apply_approval_rules():
    claim = {"recommended_amount": 100.0, "created_by": "m"}
    with pytest.raises(ValueError):
        engine.apply_approval(claim, "m", 50.0, "t")
    status, approvals = engine.apply_approval(claim, "a", 50.0, "t")
    assert status == "AWAITING_APPROVAL" and approvals == [{"uid": "a", "at": "t"}]
    assert engine.apply_approval({**claim, "approvals": approvals}, "b", 50.0, "t")[0] == "APPROVED"
    assert engine.apply_approval(claim, "a", 500.0, "t")[0] == "APPROVED"
