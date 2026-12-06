"""端到端业务测试：通过 FastAPI TestClient 演练全部规定场景。

运行：cd backend && .venv/bin/python -m pytest -q
"""
from __future__ import annotations

import datetime as dt
import os
import tempfile

import pytest
from fastapi.testclient import TestClient

# 每个测试会话使用独立临时 SQLite
_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
os.environ["GRANT_DB_PATH"] = _tmp.name

from app.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import reset_database  # noqa: E402
from app.database import SessionLocal  # noqa: E402

client = TestClient(app)

# 种子身份 ID
DONOR_A, DONOR_B = 1, 2
OWNER, REVIEWER, FINANCE, BANK, ADMIN = 3, 4, 5, 6, 7
PROJECT = 1
SERVICE_DATE = "2026-06-01"


@pytest.fixture(autouse=True)
def reset():
    db = SessionLocal()
    reset_database(db)
    db.close()
    yield


def h(uid: int) -> dict:
    return {"X-User-Id": str(uid)}


# --------------------------------------------------------------- 辅助
def submit_and_approve(amount_cents: int, purpose: str = "meal",
                       approved: int | None = None, public: bool = True,
                       payee: str = "山乡食堂") -> int:
    r = client.post("/api/expenses", headers=h(OWNER), json={
        "project_id": PROJECT, "purpose_code": purpose,
        "reason": f"{purpose} 支出 {amount_cents}",
        "service_date": SERVICE_DATE, "payee": payee,
        "amount_cents": amount_cents})
    assert r.status_code == 200, r.text
    eid = r.json()["id"]
    r = client.post("/api/expenses/review", headers=h(REVIEWER), json={
        "expense_id": eid, "approved": True,
        "approved_amount_cents": approved or amount_cents,
        "public": public, "review_note": "审核通过"})
    assert r.status_code == 200, r.text
    return eid


def pay_and_resolve(eid: int, outcome: str, shares: list | None = None,
                    eligibility_code: str | None = None) -> dict:
    r = client.post("/api/finance/payments", headers=h(FINANCE), json={
        "expense_id": eid, "sim_outcome": outcome, "shares": shares,
        "eligibility_code": eligibility_code})
    assert r.status_code == 200, r.text
    payment = r.json()
    r = client.post("/api/finance/payments/poll", headers=h(FINANCE),
                    json={"payment_no": payment["payment_no"]})
    assert r.status_code == 200
    return r.json()


def fund_balances() -> dict[int, dict]:
    rows = client.get("/api/finance/funds", headers=h(FINANCE)).json()
    return {f["id"]: f for f in rows}


def assert_conservation():
    rep = client.get("/api/finance/conservation", headers=h(FINANCE)).json()
    assert rep["all_balanced"] is True, rep
    for f in rep["funds"]:
        assert f["balanced"] is True, f
    return rep


# --------------------------------------------------------------- 1. 基础种子与角色
def test_seed_and_role_enforcement():
    me = client.get("/api/me", headers=h(DONOR_A)).json()
    assert me["role"] == "donor"
    # 未登录
    assert client.get("/api/me").status_code == 401
    # 捐方不能审核
    eid = submit_and_approve(1000)  # 内部已用 REVIEWER；再尝试用捐方审核应 403
    r = client.post("/api/expenses/review", headers=h(DONOR_A),
                    json={"expense_id": eid, "approved": False})
    assert r.status_code == 403
    # 审核人与申请人分离
    r = client.post("/api/expenses/review", headers=h(OWNER),
                    json={"expense_id": eid, "approved": True})
    # 该单已审核 -> 409；另起一单验证自审 403
    r2 = client.post("/api/expenses", headers=h(OWNER), json={
        "project_id": PROJECT, "purpose_code": "meal", "reason": "自审测试",
        "service_date": SERVICE_DATE, "payee": "x", "amount_cents": 100})
    assert client.post("/api/expenses/review", headers=h(OWNER), json={
        "expense_id": r2.json()["id"], "approved": True}).status_code == 403


def test_seed_funds_each_8000_meal():
    funds = fund_balances()
    assert len(funds) == 2
    for f in funds.values():
        assert f["original_amount_cents"] == 8000
        assert f["usable_cents"] == 8000
        assert f["purpose_codes"] == ["meal"]
    assert_conservation()


# --------------------------------------------------------------- 2. 题目核心示例
def test_shared_fund_protocol_three_attributions():
    """A/B 各 80 元均允许餐食；100 元与 60 元两笔餐食：
    分担协议 A80+B20 付 100，再 B60 付 60；共 3 条归属关系。"""
    e100 = submit_and_approve(10000)
    preview = client.get(f"/api/finance/expenses/{e100}/allocation",
                         headers=h(FINANCE)).json()
    # 单基金无法独立承担 100 元
    assert preview["single_fund_capable"] is False
    assert preview["can_pay"] is True
    assert len(preview["planned_shares"]) == 2
    assert sum(s["amount_cents"] for s in preview["planned_shares"]) == 10000

    p1 = pay_and_resolve(e100, "success")
    assert p1["status"] == "success"
    shares1 = client.get(f"/api/finance/payments/{p1['id']}/shares",
                         headers=h(FINANCE)).json()
    assert len(shares1) == 2  # A80 + B20
    by_fund = {s["fund_id"]: s["amount_cents"] for s in shares1}
    assert by_fund == {1: 8000, 2: 2000}

    e60 = submit_and_approve(6000)
    p2 = pay_and_resolve(e60, "success")
    shares2 = client.get(f"/api/finance/payments/{p2['id']}/shares",
                         headers=h(FINANCE)).json()
    assert len(shares2) == 1  # B 剩余 60 全额
    assert shares2[0]["fund_id"] == 2 and shares2[0]["amount_cents"] == 6000

    balances = fund_balances()
    assert balances[1]["usable_cents"] == 0 and balances[1]["paid_cents"] == 8000
    assert balances[2]["usable_cents"] == 0 and balances[2]["paid_cents"] == 8000
    # 两笔费用合计 3 条归属关系
    tl1 = client.get(f"/api/expenses/{e100}/timeline", headers=h(OWNER)).json()
    tl2 = client.get(f"/api/expenses/{e60}/timeline", headers=h(OWNER)).json()
    assert len(tl1["attribution"]) + len(tl2["attribution"]) == 3
    assert tl1["paid_total_cents"] == 10000 and tl2["paid_total_cents"] == 6000
    assert_conservation()


def test_single_fund_protocol_pays_60_only():
    """同一基线下若限定单基金全额承担：60 可付，100 待筹（无任一基金可独立全额）。"""
    e100 = submit_and_approve(10000)
    e60 = submit_and_approve(6000)
    # 付款前预览：60 可由单只基金独立全额；100 没有任何单只基金可独立承担
    pv60 = client.get(f"/api/finance/expenses/{e60}/allocation",
                      headers=h(FINANCE)).json()
    pv100 = client.get(f"/api/finance/expenses/{e100}/allocation",
                       headers=h(FINANCE)).json()
    assert pv60["single_fund_capable"] is True
    assert pv100["single_fund_capable"] is False
    # 60 由 B 独立全额（1 条归属）
    p60 = pay_and_resolve(e60, "success", shares=[{"fund_id": 2, "amount_cents": 6000}])
    assert p60["status"] == "success"
    # 100 无法单基金承担：手工只给 A 的 8000 应被拒（份额合计不等于待付）
    r = client.post("/api/finance/payments", headers=h(FINANCE), json={
        "expense_id": e100, "sim_outcome": "success",
        "shares": [{"fund_id": 1, "amount_cents": 8000}]})
    assert r.status_code == 409 and "一次锁齐" in r.json()["detail"]
    # 单基金视角的待筹原因：没有基金能独立凑齐 100
    assert pv100["single_fund_capable"] is False
    assert_conservation()


def test_ineligible_fund_cannot_join_even_if_total_enough():
    """A 仅餐食 80、B 仅交通 80 时，100 元餐食不能被合计 160 掩盖。"""
    # 把基金 2 的用途更正为仅交通（付款前允许）
    r = client.post("/api/donor/funds/correct-purpose", headers=h(DONOR_B), json={
        "fund_id": 2, "purpose_codes": ["transport"]})
    assert r.status_code == 200
    e100 = submit_and_approve(10000, purpose="meal")
    preview = client.get(f"/api/finance/expenses/{e100}/allocation",
                         headers=h(FINANCE)).json()
    cand = {c["fund_id"]: c for c in preview["candidates"]}
    assert cand[1]["eligible"] is True
    assert cand[2]["eligible"] is False and "用途" in cand[2]["ineligible_reason"]
    assert preview["eligible_total_cents"] == 8000
    assert preview["shortfall_cents"] == 2000 and preview["can_pay"] is False
    # 强行把不合格基金塞进份额 -> 拒绝
    r = client.post("/api/finance/payments", headers=h(FINANCE), json={
        "expense_id": e100, "sim_outcome": "success",
        "shares": [{"fund_id": 1, "amount_cents": 8000},
                   {"fund_id": 2, "amount_cents": 2000}]})
    assert r.status_code == 409 and "不合格" in r.json()["detail"]
    assert_conservation()


# --------------------------------------------------------------- 3. 两人争最后 80 元
def test_contention_for_last_80():
    e1 = submit_and_approve(8000)
    e2 = submit_and_approve(8000)
    pay_and_resolve(e1, "success")  # greedy: A 80 全用
    balances = fund_balances()
    assert balances[1]["usable_cents"] == 0
    preview2 = client.get(f"/api/finance/expenses/{e2}/allocation",
                          headers=h(FINANCE)).json()
    # B 的 80 还在，可付第二笔；若再无可用则待筹
    assert preview2["can_pay"] is True
    pay_and_resolve(e2, "success")
    e3 = submit_and_approve(100)
    preview3 = client.get(f"/api/finance/expenses/{e3}/allocation",
                          headers=h(FINANCE)).json()
    assert preview3["can_pay"] is False and preview3["shortfall_cents"] == 100
    assert_conservation()


# --------------------------------------------------------------- 4. 捐赠/到账/基金分离
def test_commitment_arrival_fund_separation_and_mismatch():
    # 新承诺 50 元，仅交通
    r = client.post("/api/donor/commitments", headers=h(DONOR_A), json={
        "project_id": PROJECT, "amount_cents": 5000, "currency": "CNY",
        "purpose_codes": ["transport"],
        "valid_from": "2026-01-01", "valid_to": "2026-12-31"})
    cid = r.json()["id"]
    # 承诺阶段不形成基金/余额
    before = len(client.get("/api/finance/funds", headers=h(FINANCE)).json())
    assert before == 2
    # 金额不符的到账 -> 核实拒绝，不入余额
    r = client.post("/api/donor/arrivals", headers=h(DONOR_A), json={
        "commitment_id": cid, "external_ref": "ARR-BAD-1",
        "notified_amount_cents": 4900, "notified_currency": "CNY",
        "arrived_at": "2026-02-01"})
    nid = r.json()["id"]
    r = client.post(f"/api/finance/arrivals/{nid}/verify", headers=h(FINANCE))
    assert r.status_code == 422 and "金额不符" in r.json()["detail"]
    assert len(client.get("/api/finance/funds", headers=h(FINANCE)).json()) == 2
    # 币种不符
    r = client.post("/api/donor/arrivals", headers=h(DONOR_A), json={
        "commitment_id": cid, "external_ref": "ARR-BAD-2",
        "notified_amount_cents": 5000, "notified_currency": "USD",
        "arrived_at": "2026-02-01"})
    nid2 = r.json()["id"]
    r = client.post(f"/api/finance/arrivals/{nid2}/verify", headers=h(FINANCE))
    assert r.status_code == 422 and "币种不符" in r.json()["detail"]
    # 正确到账才形成基金
    r = client.post("/api/donor/arrivals", headers=h(DONOR_A), json={
        "commitment_id": cid, "external_ref": "ARR-OK-1",
        "notified_amount_cents": 5000, "notified_currency": "CNY",
        "arrived_at": "2026-02-01"})
    nid3 = r.json()["id"]
    r = client.post(f"/api/finance/arrivals/{nid3}/verify", headers=h(FINANCE))
    assert r.status_code == 200 and r.json()["fund_id"] == 3
    funds = client.get("/api/finance/funds", headers=h(FINANCE)).json()
    assert len(funds) == 3 and funds[-1]["usable_cents"] == 5000
    assert_conservation()


def test_duplicate_arrival_counts_once():
    """同一捐方重复到账通知（相同外部流水号）只计一笔。"""
    cid = client.get("/api/donor/commitments", headers=h(DONOR_A)).json()[0]["id"]
    payload = {"commitment_id": cid, "external_ref": "ARR-DUP-1",
               "notified_amount_cents": 8000, "notified_currency": "CNY",
               "arrived_at": "2026-03-01"}
    first = client.post("/api/donor/arrivals", headers=h(DONOR_A), json=payload).json()
    second = client.post("/api/donor/arrivals", headers=h(DONOR_A), json=payload).json()
    assert first["id"] == second["id"] and second["duplicated"] is True
    client.post(f"/api/finance/arrivals/{first['id']}/verify", headers=h(FINANCE))
    # 只有种子 2 只 + 本只 1 只 = 3，没有第 4 只
    assert len(client.get("/api/finance/funds", headers=h(FINANCE)).json()) == 3
    assert_conservation()


# --------------------------------------------------------------- 5. 用途更正发生在付款前
def test_purpose_correction_timing():
    # 付款前可更正
    r = client.post("/api/donor/funds/correct-purpose", headers=h(DONOR_A), json={
        "fund_id": 1, "purpose_codes": ["meal", "transport"]})
    assert r.status_code == 200
    e = submit_and_approve(1000, purpose="transport")
    preview = client.get(f"/api/finance/expenses/{e}/allocation",
                         headers=h(FINANCE)).json()
    assert preview["candidates"][0]["eligible"] is True
    pay_and_resolve(e, "success")
    # 付款后再更正 -> 拒绝，历史不可删改
    r = client.post("/api/donor/funds/correct-purpose", headers=h(DONOR_A), json={
        "fund_id": 1, "purpose_codes": ["meal"]})
    assert r.status_code == 409 and "付款之前" in r.json()["detail"]
    assert_conservation()


def test_service_date_outside_valid_window_rejected():
    r = client.post("/api/expenses", headers=h(OWNER), json={
        "project_id": PROJECT, "purpose_code": "meal", "reason": "超期服务",
        "service_date": "2027-01-01", "payee": "x", "amount_cents": 1000})
    eid = r.json()["id"]
    client.post("/api/expenses/review", headers=h(REVIEWER),
                json={"expense_id": eid, "approved": True})
    preview = client.get(f"/api/finance/expenses/{eid}/allocation",
                         headers=h(FINANCE)).json()
    assert all(c["eligible"] is False for c in preview["candidates"])
    assert "有效支出日期" in preview["candidates"][0]["ineligible_reason"]
    assert preview["can_pay"] is False


# --------------------------------------------------------------- 6. 付款状态机
def test_unknown_keeps_shares_and_blocks_duplicate_payment():
    e = submit_and_approve(8000)
    r = client.post("/api/finance/payments", headers=h(FINANCE),
                    json={"expense_id": e, "sim_outcome": "unknown"})
    payment = r.json()
    assert payment["status"] == "processing"
    pno = payment["payment_no"]
    # 首次查询：暂未知，继续占款
    polled = client.post("/api/finance/payments/poll", headers=h(FINANCE),
                         json={"payment_no": pno}).json()
    assert polled["status"] == "unknown"
    balances = fund_balances()
    assert balances[1]["reserved_cents"] == 8000 and balances[1]["usable_cents"] == 0
    # 重发新付款被禁止，防止吃余额
    r = client.post("/api/finance/payments", headers=h(FINANCE),
                    json={"expense_id": e, "sim_outcome": "success"})
    assert r.status_code == 409 and "不得重发" in r.json()["detail"]
    # 银行端将该付款号改为成功（回执丢失后凭原号再查）
    r = client.post("/api/bank/records", headers=h(BANK), json={
        "ref_no": pno, "amount_cents": 8000, "declared_outcome": "success",
        "note": "回执补登记成功"})
    assert r.status_code == 200
    polled2 = client.post("/api/finance/payments/poll", headers=h(FINANCE),
                          json={"payment_no": pno}).json()
    assert polled2["status"] == "success" and polled2["poll_count"] >= 2
    # 终态后再查幂等，不重复记账
    polled3 = client.post("/api/finance/payments/poll", headers=h(FINANCE),
                          json={"payment_no": pno}).json()
    assert polled3["status"] == "success"
    balances = fund_balances()
    assert balances[1]["paid_cents"] == 8000 and balances[1]["reserved_cents"] == 0
    assert_conservation()


def test_failed_payment_releases_shares():
    e = submit_and_approve(8000)
    p = pay_and_resolve(e, "failed")
    assert p["status"] == "failed"
    balances = fund_balances()
    assert balances[1]["usable_cents"] == 8000 and balances[1]["reserved_cents"] == 0
    # 失败后可重新发起
    p2 = pay_and_resolve(e, "success")
    assert p2["status"] == "success"
    assert_conservation()


def test_finance_cannot_pay_before_approval():
    r = client.post("/api/expenses", headers=h(OWNER), json={
        "project_id": PROJECT, "purpose_code": "meal", "reason": "未审先付",
        "service_date": SERVICE_DATE, "payee": "x", "amount_cents": 1000})
    eid = r.json()["id"]
    r = client.post("/api/finance/payments", headers=h(FINANCE),
                    json={"expense_id": eid, "sim_outcome": "success"})
    assert r.status_code == 409 and "批准" in r.json()["detail"]


# --------------------------------------------------------------- 7. 真实退回归属
def test_refund_restores_by_original_attribution():
    e100 = submit_and_approve(10000)
    p1 = pay_and_resolve(e100, "success")  # A80 + B20
    e60 = submit_and_approve(6000)
    pay_and_resolve(e60, "success")       # B60，B 已付 80
    # 退 30 元：按原付款 1 的份额归属（A80/B20），不能随手加到别的基金
    r = client.post("/api/finance/refunds", headers=h(FINANCE), json={
        "payment_no": p1["payment_no"], "amount_cents": 3000,
        "reason": "部分服务取消"})
    assert r.status_code == 200, r.text
    balances = fund_balances()
    # greedy 逐份：先从 A 份额退 30
    assert balances[1]["refunded_cents"] == 3000
    assert balances[1]["paid_cents"] == 5000 and balances[1]["usable_cents"] == 3000
    assert balances[2]["refunded_cents"] == 0
    # 超过该付款可退余额 -> 拒绝
    r = client.post("/api/finance/refunds", headers=h(FINANCE), json={
        "payment_no": p1["payment_no"], "amount_cents": 7100, "reason": "x"})
    assert r.status_code == 409 and "不能加到其他基金" in r.json()["detail"]
    # 把付款 1 剩余可退 70 全部退完（A 剩 50 + B 的 20）
    r = client.post("/api/finance/refunds", headers=h(FINANCE), json={
        "payment_no": p1["payment_no"], "amount_cents": 7000, "reason": "x"})
    assert r.status_code == 200
    balances = fund_balances()
    assert balances[1]["refunded_cents"] == 8000
    assert balances[2]["refunded_cents"] == 2000
    # 份额级累计不超过原份额
    r = client.post("/api/finance/refunds", headers=h(FINANCE), json={
        "payment_no": p1["payment_no"], "amount_cents": 1, "reason": "x"})
    assert r.status_code == 409
    assert_conservation()


def test_refund_into_frozen_fund_keeps_frozen():
    e = submit_and_approve(8000)
    p = pay_and_resolve(e, "success")
    # 此时 A 可用为 0；先构造 A 有可用再冻结：退回 30 -> 可用 30
    client.post("/api/finance/refunds", headers=h(FINANCE),
                json={"payment_no": p["payment_no"], "amount_cents": 3000})
    r = client.post("/api/donor/funds/freeze", headers=h(DONOR_A),
                    json={"fund_id": 1, "reason": "捐方改意，未用余额转人工"})
    assert r.status_code == 200
    # 再退 20：基金已冻结，退回款并入冻结而非可用
    client.post("/api/finance/refunds", headers=h(FINANCE),
                json={"payment_no": p["payment_no"], "amount_cents": 2000})
    balances = fund_balances()
    assert balances[1]["frozen_cents"] == 5000
    assert balances[1]["usable_cents"] == 0
    assert_conservation()


# --------------------------------------------------------------- 8. 捐方视图红线
def test_donor_visibility_boundary():
    e = submit_and_approve(1000, public=True, payee="保密受助食堂")
    pay_and_resolve(e, "success")
    # 另一笔不公开
    e_private = submit_and_approve(1000, public=False, payee="保密受助交通")
    pay_and_resolve(e_private, "success")
    view_a = client.get("/api/donor/view", headers=h(DONOR_A)).json()
    assert all("payee" not in x for x in view_a["public_expenses"])
    public_ids = [x["expense_id"] for x in view_a["public_expenses"]]
    assert e in public_ids and e_private not in public_ids
    # B 看不到 A 的到账
    view_b = client.get("/api/donor/view", headers=h(DONOR_B)).json()
    refs_a = client.get("/api/donor/arrivals", headers=h(DONOR_A)).json()
    refs_b = {x["external_ref"] for x in view_b["arrivals"]}
    assert all(x["external_ref"] not in refs_b for x in refs_a)
    # B 不能操作 A 的基金
    r = client.post("/api/donor/funds/freeze", headers=h(DONOR_B),
                    json={"fund_id": 1, "reason": "x"})
    assert r.status_code == 403


# --------------------------------------------------------------- 9. 项目终止守卫
def test_termination_blocked_by_unknown_payment_and_pending_notice():
    e = submit_and_approve(8000)
    r = client.post("/api/finance/payments", headers=h(FINANCE),
                    json={"expense_id": e, "sim_outcome": "unknown"})
    pno = r.json()["payment_no"]
    client.post("/api/finance/payments/poll", headers=h(FINANCE),
                json={"payment_no": pno})
    r = client.post(f"/api/finance/projects/{PROJECT}/terminate", headers=h(FINANCE))
    body = r.json()
    assert body["finalized"] is False and body["status"] == "terminating"
    assert any("未知" in b or "unknown" in b or "占用" in b for b in body["blockers"])
    # 待办期间不得新发起付款
    r2 = client.post("/api/finance/payments", headers=h(FINANCE),
                     json={"expense_id": submit_and_approve(100), "sim_outcome": "success"})
    assert r2.status_code == 409 and "项目状态" in r2.json()["detail"]
    # 银行查清成功后再结项
    client.post("/api/bank/records", headers=h(BANK), json={
        "ref_no": pno, "amount_cents": 8000, "declared_outcome": "success"})
    client.post("/api/finance/payments/poll", headers=h(FINANCE),
                json={"payment_no": pno})
    r = client.post(f"/api/finance/projects/{PROJECT}/terminate", headers=h(FINANCE))
    assert r.json()["finalized"] is True and r.json()["status"] == "terminated"


def test_termination_blocked_by_unverified_notice():
    cid = client.post("/api/donor/commitments", headers=h(DONOR_A), json={
        "project_id": PROJECT, "amount_cents": 1000, "currency": "CNY",
        "purpose_codes": ["meal"], "valid_from": "2026-01-01",
        "valid_to": "2026-12-31"}).json()["id"]
    client.post("/api/donor/arrivals", headers=h(DONOR_A), json={
        "commitment_id": cid, "external_ref": "ARR-PEND-1",
        "notified_amount_cents": 1000, "notified_currency": "CNY",
        "arrived_at": "2026-02-01"})
    r = client.post(f"/api/finance/projects/{PROJECT}/terminate", headers=h(FINANCE))
    assert r.json()["finalized"] is False
    assert any("核实" in b for b in r.json()["blockers"])


# --------------------------------------------------------------- 10. 综合守恒
def test_totals_conservation_under_mixed_flow():
    e100 = submit_and_approve(10000)
    p1 = pay_and_resolve(e100, "unknown")
    assert p1["status"] == "unknown"
    rep = client.get("/api/finance/conservation", headers=h(FINANCE)).json()
    t = rep["totals"]
    assert (t["usable_cents"] + t["frozen_cents"] + t["reserved_cents"]
            + t["paid_cents"]) == t["original_amount_cents"] == 16000
    assert t["reserved_cents"] == 10000
    # 失败释放
    client.post("/api/bank/records", headers=h(BANK), json={
        "ref_no": p1["payment_no"], "amount_cents": 10000,
        "declared_outcome": "failed"})
    client.post("/api/finance/payments/poll", headers=h(FINANCE),
                json={"payment_no": p1["payment_no"]})
    rep = client.get("/api/finance/conservation", headers=h(FINANCE)).json()
    assert rep["totals"]["usable_cents"] == 16000
    assert rep["all_balanced"] is True


# =============================================================
# 成果核验与分期拨付资格（培训项目场景）
# =============================================================
from app.services_outcomes import ATTEMPT_MINUTES  # noqa: E402

REGISTRAR, VERIFIER, SUPERVISOR = 8, 9, 10
AGREEMENT = 1


def _verify_sessions() -> dict:
    rows = client.get("/api/outcomes/verification/sessions",
                      headers=h(VERIFIER)).json()
    return {s["session_code"]: s for s in rows}


def _confirm(session_code: str, aliases: list[str] | None = None,
             status: str = "confirmed") -> None:
    """对场次内的事实逐人回访。aliases 为空则对全部事实都用该 status。"""
    sess = _verify_sessions()[session_code]
    for f in sess["frontier"]:
        if aliases is not None and f["participant_alias"] not in aliases:
            continue
        r = client.post("/api/outcomes/verification/attempts",
                        headers=h(VERIFIER), json={
                            "fact_id": f["fact_id"], "status": status,
                            "note": "本人否认登记出席" if status == "denied" else "本人回访确认"})
        assert r.status_code == 409 if f["status"] == "denied" else 200, r.text


def _computation() -> dict:
    return client.get(f"/api/outcomes/agreements/{AGREEMENT}/computation",
                      headers=h(SUPERVISOR)).json()


def _fund_training_grant(amount: int = 30000, ref: str = "ARR-TRAIN-1") -> None:
    cid = client.post("/api/donor/commitments", headers=h(DONOR_A), json={
        "project_id": PROJECT, "amount_cents": amount, "currency": "CNY",
        "purpose_codes": ["training"], "valid_from": "2026-01-01",
        "valid_to": "2026-12-31"}).json()["id"]
    nid = client.post("/api/donor/arrivals", headers=h(DONOR_A), json={
        "commitment_id": cid, "external_ref": ref,
        "notified_amount_cents": amount, "notified_currency": "CNY",
        "arrived_at": "2026-02-01"}).json()["id"]
    assert client.post(f"/api/finance/arrivals/{nid}/verify",
                       headers=h(FINANCE)).status_code == 200


def _training_expense(reason: str = "培训成果拨款", amount: int = 30000) -> int:
    r = client.post("/api/expenses", headers=h(OWNER), json={
        "project_id": PROJECT, "purpose_code": "training", "reason": reason,
        "service_date": "2026-06-01", "payee": "培训机构",
        "amount_cents": amount, "service_record_code": "AGR-2026-TRAIN-01"})
    assert r.status_code == 200, r.text
    eid = r.json()["id"]
    client.post("/api/expenses/review", headers=h(REVIEWER), json={
        "expense_id": eid, "approved": True, "approved_amount_cents": amount,
        "public": True})
    return eid


def test_seed_agreement_and_beneficiary_isolation():
    """基础项目直接录入获批成果约定；执行方只见代号，看不到自然人号。"""
    ag = client.get(f"/api/outcomes/agreements?project_id={PROJECT}",
                    headers=h(SUPERVISOR)).json()
    assert len(ag) == 2  # 两个约定共用同一真实服务事实，独立计数
    assert ag[0]["target_distinct_beneficiaries"] == 5
    assert ag[0]["min_sessions_per_person"] == 2
    assert ag[0]["amount_cents"] == 30000
    # 执行方视图无自然人号
    rows = client.get(f"/api/outcomes/beneficiaries/by-alias?project_id={PROJECT}",
                      headers=h(OWNER)).json()
    assert len(rows) == 5
    assert all("stable_person_no" not in r for r in rows)
    # 执行方不能绑定自然人号（仅隔离登记岗可）
    r = client.post("/api/outcomes/beneficiaries", headers=h(OWNER), json={
        "project_id": PROJECT, "stable_person_no": "X", "participant_alias": "PXX",
        "service_scope": "公益培训·基础班"})
    assert r.status_code == 403


def test_duplicate_import_counts_once():
    """重复导入出席：同一场同一人只计一条，不因重复而增加人数。"""
    r = client.post("/api/outcomes/attendance/import", headers=h(OWNER), json={
        "project_id": PROJECT, "session_code": "SESSION-01",
        "session_date": "2026-03-06",
        "rows": [{"participant_alias": f"P{i:02d}"} for i in range(1, 6)]})
    body = r.json()
    assert body["created"] == 0 and body["duplicated"] == 5
    wl = client.get("/api/outcomes/verification/workload",
                    headers=h(VERIFIER)).json()
    assert wl["total_facts"] == 10  # 两场 × 五人，各一条


def test_cross_project_alias_not_merged():
    """跨项目同代号不合并：别项目 P99 不能并入本项目，只提示。"""
    from app.database import SessionLocal as SL
    from app.models import Project
    db = SL()
    db.add(Project(id=2, name="另一培训项目（虚构）"))
    db.commit()
    db.close()
    client.post("/api/outcomes/beneficiaries", headers=h(REGISTRAR), json={
        "project_id": 2, "stable_person_no": "NP-X99",
        "participant_alias": "P99", "service_scope": "另一培训项目"})
    r = client.post("/api/outcomes/attendance/import", headers=h(OWNER), json={
        "project_id": PROJECT, "session_code": "SESSION-01",
        "session_date": "2026-03-06", "rows": [{"participant_alias": "P99"}]})
    body = r.json()
    assert body["unknown_aliases"] == ["P99"]
    assert body["cross_project_alias"] == ["P99"]
    assert body["created"] == 0


def test_only_first_session_gives_no_qualified_person():
    """只交第一场：每人确认 1 场，未达最低 2 场，不进入不同受益人数。"""
    _confirm("SESSION-01")
    comp = _computation()
    assert comp["distinct_confirmed_qualified"] == 0
    assert comp["confirmed_one_only"] == 5
    assert comp["target_met"] is False


def test_visitor_reply_scenario_workload_and_partial():
    """回访口径：十人次各 2 分钟，共 20 分钟；第二场两人未回复 -> 仅 3 人够两份，
    其余列证据待补（不得说未到）。补齐两份确认后可认可五人。"""
    _confirm("SESSION-01")
    # 第二场：P04/P05 未回复（占该次工作），P01-P03 确认
    sess2 = _verify_sessions()["SESSION-02"]
    for f in sess2["frontier"]:
        status = "confirmed" if f["participant_alias"] in ("P01", "P02", "P03") else "unreached"
        client.post("/api/outcomes/verification/attempts", headers=h(VERIFIER),
                    json={"fact_id": f["fact_id"], "status": status, "note": ""})
    comp = _computation()
    assert comp["distinct_confirmed_qualified"] == 3
    assert comp["pending_evidence"] == 2
    assert comp["confirmed_one_only"] == 2
    wl = client.get("/api/outcomes/verification/workload",
                    headers=h(VERIFIER)).json()
    assert wl["attempts"] == 10 and wl["minutes_spent"] == 20
    assert wl["unreached"] == 2
    # 主管此刻裁定：未达目标，不生成任何资格金额（不按比例凑）
    r = client.post(f"/api/outcomes/agreements/{AGREEMENT}/rulings",
                    headers=h(SUPERVISOR), json={"agreement_id": AGREEMENT, "note": ""})
    body = r.json()
    assert body["status"] == "partially_met"
    assert body["eligibility_amount_cents"] == 0 and body["eligibilities"] == []
    assert client.get(f"/api/outcomes/eligibilities?project_id={PROJECT}",
                      headers=h(FINANCE)).json() == []
    # 补齐两份回复 -> 五人可认可
    client.post("/api/outcomes/verification/attempts", headers=h(VERIFIER),
                json={"fact_id": [f for f in sess2["frontier"]
                                  if f["participant_alias"] == "P04"][0]["fact_id"],
                      "status": "confirmed", "note": ""})
    client.post("/api/outcomes/verification/attempts", headers=h(VERIFIER),
                json={"fact_id": [f for f in sess2["frontier"]
                                  if f["participant_alias"] == "P05"][0]["fact_id"],
                      "status": "confirmed", "note": ""})
    comp = _computation()
    assert comp["distinct_confirmed_qualified"] == 5 and comp["target_met"] is True
    assert comp["pending_evidence"] == 0


def test_denial_revokes_and_alias_swap_cannot_restore():
    """本人否认被登记出席 -> 撤销该事实保留理由；再回访/重复导入/换代号都不能恢复。"""
    sess = _verify_sessions()["SESSION-01"]
    f01 = [f for f in sess["frontier"] if f["participant_alias"] == "P01"][0]
    # 否认必须留理由
    r = client.post("/api/outcomes/verification/attempts", headers=h(VERIFIER), json={
        "fact_id": f01["fact_id"], "status": "denied", "note": ""})
    assert r.status_code == 409 and "理由" in r.json()["detail"]
    r = client.post("/api/outcomes/verification/attempts", headers=h(VERIFIER), json={
        "fact_id": f01["fact_id"], "status": "denied", "note": "本人明确否认到场"})
    assert r.status_code == 200, r.text
    # 撤销后不得再回访恢复
    r = client.post("/api/outcomes/verification/attempts", headers=h(VERIFIER), json={
        "fact_id": f01["fact_id"], "status": "confirmed", "note": ""})
    assert r.status_code == 409 and "撤销" in r.json()["detail"]
    # 重复导入同一场：只标记重复/已撤销，不恢复
    body = client.post("/api/outcomes/attendance/import", headers=h(OWNER), json={
        "project_id": PROJECT, "session_code": "SESSION-01",
        "session_date": "2026-03-06",
        "rows": [{"participant_alias": "P01"}]}).json()
    row = body["rows"][0]
    assert row["status"] == "revoked"
    # 把其余四人两场都确认，P01 只确认第二场：仍不是 5 人
    _confirm("SESSION-02", aliases=["P01", "P02", "P03", "P04", "P05"])
    _confirm("SESSION-01", aliases=["P02", "P03", "P04", "P05"])
    comp = _computation()
    assert comp["distinct_confirmed_qualified"] == 4
    assert comp["confirmed_one_only"] == 1
    assert comp["target_met"] is False


def test_ruling_generates_fixed_eligibility_and_payment_lifecycle():
    """主管裁定后仅生成指定金额资格；财务需绑资格付款，同一资格不能被两单复用；
    未付部分不可按比例生成新金额。"""
    _confirm("SESSION-01")
    _confirm("SESSION-02")
    assert _computation()["target_met"] is True
    _fund_training_grant()
    r = client.post(f"/api/outcomes/agreements/{AGREEMENT}/rulings",
                    headers=h(SUPERVISOR), json={"agreement_id": AGREEMENT, "note": ""})
    body = r.json()
    assert body["status"] == "approved"
    assert body["eligibility_amount_cents"] == 30000
    elig = body["eligibilities"][0]
    assert elig["amount_cents"] == 30000
    # 重复裁定被拒
    r2 = client.post(f"/api/outcomes/agreements/{AGREEMENT}/rulings",
                     headers=h(SUPERVISOR), json={"agreement_id": AGREEMENT})
    assert r2.status_code == 409
    # 未绑资格的付款被拒（关联服务登记）
    eid = _training_expense()
    r = client.post("/api/finance/payments", headers=h(FINANCE), json={
        "expense_id": eid, "sim_outcome": "unknown"})
    assert r.status_code == 409 and "拨付资格" in r.json()["detail"]
    # 绑资格付款（暂未知 -> 已占用）
    r = client.post("/api/finance/payments", headers=h(FINANCE), json={
        "expense_id": eid, "sim_outcome": "unknown",
        "eligibility_code": elig["code"]})
    assert r.status_code == 200, r.text
    pno = r.json()["payment_no"]
    client.post("/api/finance/payments/poll", headers=h(FINANCE),
                json={"payment_no": pno})
    el = client.get(f"/api/outcomes/eligibilities?project_id={PROJECT}",
                    headers=h(FINANCE)).json()
    assert el[0]["status"] == "used" and el[0]["used_by_payment_id"] is not None
    # 同一资格用于第二笔付款 -> 被拒，且基金未被多扣
    eid2 = _training_expense("第二笔拨款")
    r = client.post("/api/finance/payments", headers=h(FINANCE), json={
        "expense_id": eid2, "sim_outcome": "success", "eligibility_code": elig["code"]})
    assert r.status_code == 409 and "重复使用" in r.json()["detail"]
    funds = fund_balances()
    training_funds = [f for f in funds.values() if "training" in f["purpose_codes"]]
    assert training_funds[0]["reserved_cents"] == 30000
    # 查得成功 -> 资格标记已拨出
    client.post("/api/finance/payments/poll", headers=h(FINANCE),
                json={"payment_no": pno, "outcome": "success"})
    el = client.get(f"/api/outcomes/eligibilities?project_id={PROJECT}",
                    headers=h(FINANCE)).json()
    assert el[0]["status"] == "eligibility_paid"
    assert_conservation()


def test_failed_payment_releases_eligibility_same_amount():
    """付款明确失败 -> 资格释放回可用，仍是同一固定金额，不生成新金额。"""
    _confirm("SESSION-01")
    _confirm("SESSION-02")
    _fund_training_grant()
    elig = client.post(f"/api/outcomes/agreements/{AGREEMENT}/rulings",
                       headers=h(SUPERVISOR), json={"agreement_id": AGREEMENT}
                       ).json()["eligibilities"][0]
    eid = _training_expense()
    p = pay_and_resolve(eid, "failed", eligibility_code=elig["code"])
    assert p["status"] == "failed"
    el = client.get(f"/api/outcomes/eligibilities?project_id={PROJECT}",
                    headers=h(FINANCE)).json()
    assert len(el) == 1 and el[0]["status"] == "generated"
    assert el[0]["amount_cents"] == 30000
    # 释放后可用同一资格成功付款
    p2 = pay_and_resolve(eid, "success", eligibility_code=elig["code"])
    el = client.get(f"/api/outcomes/eligibilities?project_id={PROJECT}",
                    headers=h(FINANCE)).json()
    assert el[0]["status"] == "eligibility_paid"
    assert_conservation()


def test_post_hoc_same_person_merge_recalculates_unpaid_and_impacts_paid():
    """事后证实两代号同人：重算尚未付资格（撤销），已付另立影响案件，不改既有转账。"""
    _confirm("SESSION-01")
    _confirm("SESSION-02")
    _fund_training_grant()
    elig = client.post(f"/api/outcomes/agreements/{AGREEMENT}/rulings",
                       headers=h(SUPERVISOR), json={"agreement_id": AGREEMENT}
                       ).json()["eligibilities"][0]
    eid = _training_expense()
    p = pay_and_resolve(eid, "success", eligibility_code=elig["code"])
    assert p["status"] == "success"
    el_before = client.get(f"/api/outcomes/eligibilities?project_id={PROJECT}",
                           headers=h(FINANCE)).json()
    assert el_before[0]["status"] == "eligibility_paid"
    # P04 与 P05 被证实同人 -> 归并后只有 4 名不同人
    r = client.post("/api/outcomes/person-corrections", headers=h(SUPERVISOR), json={
        "project_id": PROJECT, "duplicate_beneficiary_id": 5,
        "canonical_beneficiary_id": 4, "reason": "事后核查证实两代号同人"})
    body = r.json()
    assert body["recalculated_distinct"] == 4
    # 已付：不改转账，进入影响案件
    el = client.get(f"/api/outcomes/eligibilities?project_id={PROJECT}",
                    headers=h(FINANCE)).json()
    assert el[0]["status"] == "paid_impact" and el[0]["impact_case_ref"]
    assert body["affected_paid_eligibility_ids"] == [el[0]["id"]]
    # 既有付款记录仍是 success，不被静默改失败
    payments = client.get("/api/finance/payments", headers=h(FINANCE)).json()
    assert [p_ for p_ in payments if p_["payment_no"] == p["payment_no"]][0]["status"] == "success"

    # 另一条路径：尚未付时归并 -> 资格撤销
    db_reset_done = client.post("/api/admin/reset", headers=h(ADMIN))
    assert db_reset_done.status_code == 200
    _confirm("SESSION-01")
    _confirm("SESSION-02")
    _fund_training_grant()
    elig2 = client.post(f"/api/outcomes/agreements/{AGREEMENT}/rulings",
                        headers=h(SUPERVISOR), json={"agreement_id": AGREEMENT}
                        ).json()["eligibilities"][0]
    r = client.post("/api/outcomes/person-corrections", headers=h(SUPERVISOR), json={
        "project_id": PROJECT, "duplicate_beneficiary_id": 5,
        "canonical_beneficiary_id": 4, "reason": "合并"})
    body = r.json()
    assert body["recalculated_distinct"] == 4
    assert body["revoked_eligibility_ids"] == [elig2["id"]]
    el = client.get(f"/api/outcomes/eligibilities?project_id={PROJECT}",
                    headers=h(FINANCE)).json()
    assert el[0]["status"] == "revoked"


def test_evidence_revoked_before_payment_blocks_eligibility():
    """付款前证据撤销：主管生成资格后若证据被撤销导致未达目标，不得凭旧资格付款。"""
    _confirm("SESSION-01")
    _confirm("SESSION-02")
    _fund_training_grant()
    elig = client.post(f"/api/outcomes/agreements/{AGREEMENT}/rulings",
                       headers=h(SUPERVISOR), json={"agreement_id": AGREEMENT}
                       ).json()["eligibilities"][0]
    eid = _training_expense()
    # 付款前撤销一条关键确认（P01 第二场本人否认），人数降到 4
    sess2 = _verify_sessions()["SESSION-02"]
    f = [x for x in sess2["frontier"] if x["participant_alias"] == "P01"][0]
    # 先重开一个事实（已确认事实不能否认？按设计撤销原始登记需要新的事实）
    r = client.post("/api/outcomes/verification/attempts", headers=h(VERIFIER), json={
        "fact_id": f["fact_id"], "status": "denied", "note": "本人事后否认"})
    # 已确认的事实允许被本人否认撤销（事实纠错必做）
    assert r.status_code == 200, r.text
    comp = _computation()
    assert comp["distinct_confirmed_qualified"] == 4
    # 付款：资格对应成果已不再达标，需主管重算撤销后才能使用
    r = client.post("/api/finance/payments", headers=h(FINANCE), json={
        "expense_id": eid, "sim_outcome": "success", "eligibility_code": elig["code"]})
    assert r.status_code == 409 and "不再达标" in r.json()["detail"]
    # 基金未被占用（未发生付款）
    funds = fund_balances()
    tf = [f for f in funds.values() if "training" in f["purpose_codes"]][0]
    assert tf["reserved_cents"] == 0 and tf["usable_cents"] == 30000
    # 主管走事后同人/纠错重算 -> 未付资格被撤销
    r = client.post("/api/outcomes/person-corrections", headers=h(SUPERVISOR), json={
        "project_id": PROJECT, "duplicate_beneficiary_id": 5,
        "canonical_beneficiary_id": 4, "reason": "证据撤销后重算"})
    body = r.json()
    assert body["revoked_eligibility_ids"] == [elig["id"]]
    el = client.get(f"/api/outcomes/eligibilities?project_id={PROJECT}",
                    headers=h(FINANCE)).json()
    assert el[0]["status"] == "revoked"


def test_donor_sees_only_aggregate_outcome():
    """捐方只见获准聚合成果：人数/目标/场次，不含代号、自然人号、电话。"""
    _confirm("SESSION-01")
    _confirm("SESSION-02")
    view = client.get(f"/api/outcomes/donor-aggregate?project_id={PROJECT}",
                      headers=h(DONOR_A)).json()
    assert view["agreements"][0]["distinct_confirmed_qualified"] == 5
    assert view["agreements"][0]["target_distinct_beneficiaries"] == 5
    blob = str(view)
    assert "stable_person_no" not in blob and "NP-2026" not in blob
    assert "participant_alias" not in blob and "P01" not in blob
    assert "phone" not in blob.lower()


def test_two_agreements_share_facts_but_not_summed():
    """两个约定引用同一真实服务事实，各自按自然人去重计数；重叠部分不相加。"""
    _confirm("SESSION-01")
    _confirm("SESSION-02")
    c1 = client.get(f"/api/outcomes/agreements/{AGREEMENT}/computation",
                    headers=h(SUPERVISOR)).json()
    c2 = client.get("/api/outcomes/agreements/2/computation",
                    headers=h(SUPERVISOR)).json()
    # 约定 1：每人两场，5 人达标
    assert c1["distinct_confirmed_qualified"] == 5
    # 约定 2：每人至少一场，同一批 5 人达标（不是 10 人）
    assert c2["distinct_confirmed_qualified"] == 5
    # 两约定不能把重叠相加成 10
    assert c1["distinct_confirmed_qualified"] + 0 != 10
