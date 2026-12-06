"""请求/响应模型。金额一律整数分。"""
from __future__ import annotations

import datetime as dt
from pydantic import BaseModel, Field, field_validator


# ---------- 通用 ----------
class LoginIn(BaseModel):
    username: str


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: str


class ProjectOut(BaseModel):
    id: int
    name: str
    status: str


# ---------- 捐赠 ----------
class CommitmentIn(BaseModel):
    project_id: int
    amount_cents: int = Field(gt=0)
    currency: str = "CNY"
    purpose_codes: list[str]
    valid_from: dt.date
    valid_to: dt.date
    note: str = ""

    @field_validator("valid_to")
    @classmethod
    def _check_date(cls, v, info):
        start = info.data.get("valid_from")
        if start and v < start:
            raise ValueError("有效支出截止日不得早于起始日")
        return v


class CommitmentOut(BaseModel):
    id: int
    donor_id: int
    project_id: int
    amount_cents: int
    currency: str
    purpose_codes: list[str]
    valid_from: dt.date
    valid_to: dt.date
    note: str


class ArrivalIn(BaseModel):
    commitment_id: int
    external_ref: str
    notified_amount_cents: int = Field(gt=0)
    notified_currency: str = "CNY"
    arrived_at: dt.date


class ArrivalOut(BaseModel):
    id: int
    commitment_id: int
    donor_id: int
    external_ref: str
    notified_amount_cents: int
    notified_currency: str
    status: str
    reject_reason: str
    duplicated: bool
    arrived_at: dt.date


class FundOut(BaseModel):
    id: int
    donor_id: int
    project_id: int
    arrival_notice_id: int
    currency: str
    purpose_codes: list[str]
    valid_from: dt.date
    valid_to: dt.date
    original_amount_cents: int
    usable_cents: int
    frozen_cents: int
    reserved_cents: int
    paid_cents: int
    refunded_cents: int
    frozen_reason: str


class PurposeCorrectionIn(BaseModel):
    fund_id: int
    purpose_codes: list[str]
    valid_from: dt.date | None = None
    valid_to: dt.date | None = None


class FreezeFundIn(BaseModel):
    fund_id: int
    reason: str


# ---------- 支出 ----------
class ExpenseIn(BaseModel):
    project_id: int
    purpose_code: str
    reason: str
    service_date: dt.date
    payee: str
    amount_cents: int = Field(gt=0)
    currency: str = "CNY"
    # 可选：关联的服务登记号；填写时财务付款前必须核对该成果已裁定
    service_record_code: str = ""


class ReviewIn(BaseModel):
    expense_id: int
    approved: bool
    approved_amount_cents: int | None = Field(default=None, gt=0)
    review_note: str = ""
    public: bool = False


class ExpenseOut(BaseModel):
    id: int
    project_id: int
    applicant_id: int
    reviewer_id: int | None
    purpose_code: str
    reason: str
    service_date: dt.date
    payee: str
    amount_cents: int
    approved_amount_cents: int | None
    currency: str
    status: str
    review_note: str
    public: bool
    service_record_code: str = ""


class FundCandidate(BaseModel):
    fund_id: int
    usable_cents: int
    purpose_codes: list[str]
    valid_from: dt.date
    valid_to: dt.date
    eligible: bool
    ineligible_reason: str = ""


class AllocationPreviewOut(BaseModel):
    expense_id: int
    needed_cents: int
    eligible_total_cents: int
    fundable_cents: int
    shortfall_cents: int
    can_pay: bool
    single_fund_capable: bool = False
    single_fund_fund_id: int | None = None
    candidates: list[FundCandidate]
    planned_shares: list["ShareItem"]
    reason: str


class ShareItem(BaseModel):
    fund_id: int
    amount_cents: int


class PayIn(BaseModel):
    expense_id: int
    # 允许财务手工调整承接份额（默认按预览的 greedy 方案一次锁齐）
    shares: list[ShareItem] | None = None
    sim_outcome: str = "unknown"   # success / failed / unknown，模拟端预置结果
    payee: str | None = None
    # 关联服务登记的支出必须绑定主管生成的拨付资格编号
    eligibility_code: str | None = None


class PaymentOut(BaseModel):
    id: int
    payment_no: str
    expense_id: int
    amount_cents: int
    currency: str
    payee: str
    status: str
    fail_reason: str
    poll_count: int


class ShareOut(BaseModel):
    id: int
    expense_id: int
    payment_id: int
    fund_id: int
    amount_cents: int
    refunded_cents: int
    status: str


class PollIn(BaseModel):
    payment_no: str
    # 模拟银行端当前声明：success / failed / unknown；为空则读取银行端预置记录
    outcome: str | None = None


class SimBankIn(BaseModel):
    ref_no: str
    record_type: str = "payment"
    amount_cents: int = Field(gt=0)
    declared_outcome: str  # success / failed / unknown
    note: str = ""


class SimBankOut(BaseModel):
    id: int
    ref_no: str
    record_type: str
    amount_cents: int
    declared_outcome: str
    note: str


# ---------- 退回 ----------
class RefundIn(BaseModel):
    payment_no: str
    amount_cents: int = Field(gt=0)
    reason: str = ""


class RefundOut(BaseModel):
    id: int
    payment_id: int
    expense_id: int
    amount_cents: int
    reason: str
    created_at: dt.datetime


# ---------- 守恒核对 ----------
class FundConservation(BaseModel):
    fund_id: int
    original_amount_cents: int
    usable_cents: int
    frozen_cents: int
    reserved_cents: int
    paid_cents: int
    refunded_cents: int
    balanced: bool
    detail: str


class ConservationReport(BaseModel):
    all_balanced: bool
    funds: list[FundConservation]
    totals: dict[str, int]
    blockers: list[str]


AllocationPreviewOut.model_rebuild()


# ==========================================================
# 成果约定、服务登记、独立核验、成果裁定与拨付资格
# ==========================================================
class OutcomeAgreementIn(BaseModel):
    project_id: int
    code: str
    title: str
    service_scope: str
    purpose_code: str = "training"
    min_sessions_per_person: int = Field(default=2, ge=1)
    target_distinct_beneficiaries: int = Field(gt=0)
    amount_cents: int = Field(gt=0)
    currency: str = "CNY"


class OutcomeAgreementOut(BaseModel):
    id: int
    project_id: int
    code: str
    title: str
    service_scope: str
    purpose_code: str
    min_sessions_per_person: int
    target_distinct_beneficiaries: int
    amount_cents: int
    currency: str
    status: str


class BeneficiaryIn(BaseModel):
    project_id: int
    stable_person_no: str
    participant_alias: str
    service_scope: str


class BeneficiaryOut(BaseModel):
    id: int
    project_id: int
    participant_alias: str
    service_scope: str
    has_stable_person_no: bool = True


class SessionIn(BaseModel):
    project_id: int
    code: str
    title: str
    service_scope: str
    started_at: dt.datetime
    ended_at: dt.datetime
    duration_minutes: int = Field(default=60, gt=0)
    verify_checklist: str = ""

    @field_validator("ended_at")
    @classmethod
    def _check_end(cls, v, info):
        start = info.data.get("started_at")
        if start and v <= start:
            raise ValueError("实际服务必须有开始与结束，结束时间须晚于开始")
        return v


class SessionOut(BaseModel):
    id: int
    project_id: int
    code: str
    title: str
    service_scope: str
    started_at: dt.datetime
    ended_at: dt.datetime
    duration_minutes: int
    verify_checklist: str
    status: str


class AttendanceImportIn(BaseModel):
    """执行方按代号导入出席。重复导入同一场同一人只计一条；跨项目代号不合并。"""
    project_id: int
    session_code: str
    session_date: dt.date
    rows: list[dict] = Field(default_factory=list)  # [{participant_alias, source_ref}]


class VerificationFrontier(BaseModel):
    fact_id: int
    participant_alias: str
    session_code: str
    status: str
    minutes_spent: int


class VerificationWorkloadOut(BaseModel):
    """核验工作量：按逐人逐场事实计首次联络尝试（每 2 分钟）。"""
    total_facts: int
    attempts: int
    minutes_spent: int
    awaiting: int
    confirmed: int
    unreached: int
    denied: int


class AttemptIn(BaseModel):
    fact_id: int
    # confirmed / denied / unreached（denied 需 note 说明理由）
    status: str
    note: str = ""


class SessionVerifyOut(BaseModel):
    session_id: int
    session_code: str
    facts_total: int
    confirmed: int
    awaiting: int
    unreached: int
    denied: int
    minutes_spent: int
    frontier: list[VerificationFrontier]


class PersonSessionTrace(BaseModel):
    participant_alias: str
    stable_person_no: str
    sessions_confirmed: int
    sessions_required: int
    counts_toward_target: bool
    detail: list[dict]


class AgreementComputationOut(BaseModel):
    agreement_id: int
    target_distinct_beneficiaries: int
    min_sessions_per_person: int
    distinct_confirmed_qualified: int
    pending_evidence: int
    confirmed_one_only: int
    traces: list[PersonSessionTrace]
    target_met: bool
    note: str


class RulingIn(BaseModel):
    agreement_id: int
    note: str = ""


class RulingOut(BaseModel):
    id: int
    agreement_id: int
    status: str
    computed_distinct: int
    target_distinct: int
    eligibility_amount_cents: int
    note: str
    eligibilities: list[dict] = Field(default_factory=list)


class EligibilityOut(BaseModel):
    id: int
    code: str
    agreement_id: int
    ruling_id: int
    amount_cents: int
    currency: str
    status: str
    used_by_payment_id: int | None
    impact_case_ref: str


class EligibilityPayIn(BaseModel):
    code: str
    expense_id: int
    sim_outcome: str = "unknown"
    shares: list[ShareItem] | None = None


class PersonCorrectionIn(BaseModel):
    project_id: int
    duplicate_beneficiary_id: int
    canonical_beneficiary_id: int
    reason: str


class PersonCorrectionOut(BaseModel):
    id: int
    merged_person_no: str
    recalculated_agreement_id: int | None
    recalculated_distinct: int | None
    impact_case_ref: str
    revoked_eligibility_ids: list[int] = Field(default_factory=list)
    affected_paid_eligibility_ids: list[int] = Field(default_factory=list)
