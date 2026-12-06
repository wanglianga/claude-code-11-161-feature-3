"""ORM 模型。

金额约定：全部以整数分（cent）存储，应用层禁止浮点金额。
基金守恒（每只基金任意时刻）：
    original_amount = usable + frozen + reserved + paid
其中 refunded_cents 是累计流量（已退回复原的金额），不参与上式余额恒等。
"""
from __future__ import annotations

import datetime as dt
import json
from sqlalchemy import (
    Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from .database import Base

# 角色
ROLE_DONOR = "donor"            # 捐赠人
ROLE_OWNER = "project_owner"    # 项目负责人（申请人 / 执行方）
ROLE_REVIEWER = "reviewer"      # 支出审核人
ROLE_FINANCE = "finance"        # 财务操作人
ROLE_BANK = "bank_operator"     # 虚构银行操作端
ROLE_ADMIN = "admin"
ROLE_REGISTRAR = "registrar"    # 受益人隔离登记岗（持有自然人号与服务范围绑定）
ROLE_VERIFIER = "verifier"      # 独立核验员（逐人回访核验）
ROLE_SUPERVISOR = "supervisor"  # 主管（成果裁定与拨付资格生成）

# 用途代码（虚构项目约定）
PURPOSES = {
    "meal": "餐食",
    "transport": "交通",
    "medicine": "药品",
    "tuition": "学费",
    "training": "培训",
}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(32))


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    # active / terminating / terminated
    status: Mapped[str] = mapped_column(String(32), default="active")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())


class Commitment(Base):
    """捐赠承诺：捐方声明项目、允许用途、有效支出日期与币种金额。承诺本身不形成余额。"""
    __tablename__ = "commitments"
    id: Mapped[int] = mapped_column(primary_key=True)
    donor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    purpose_codes_json: Mapped[str] = mapped_column(Text, default="[]")
    valid_from: Mapped[dt.date] = mapped_column(Date)
    valid_to: Mapped[dt.date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    donor = relationship("User")
    project = relationship("Project")

    @property
    def purpose_codes(self) -> list[str]:
        return json.loads(self.purpose_codes_json)

    @purpose_codes.setter
    def purpose_codes(self, values: list[str]) -> None:
        self.purpose_codes_json = json.dumps(values, ensure_ascii=False)


class ArrivalNotice(Base):
    """实际到账通知。金额币种核实通过后才形成基金余额；外部流水号唯一，重复通知只计一笔。"""
    __tablename__ = "arrival_notices"
    id: Mapped[int] = mapped_column(primary_key=True)
    commitment_id: Mapped[int] = mapped_column(ForeignKey("commitments.id"))
    donor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    external_ref: Mapped[str] = mapped_column(String(64), unique=True)
    notified_amount_cents: Mapped[int] = mapped_column(Integer)
    notified_currency: Mapped[str] = mapped_column(String(8))
    # pending / verified / rejected
    status: Mapped[str] = mapped_column(String(16), default="pending")
    reject_reason: Mapped[str] = mapped_column(Text, default="")
    duplicated: Mapped[bool] = mapped_column(Boolean, default=False)
    arrived_at: Mapped[dt.date] = mapped_column(Date)
    verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    commitment = relationship("Commitment")


class Fund(Base):
    """经核实到账形成的限定用途基金。一只基金对应一笔已核实到账及其捐方条件。"""
    __tablename__ = "funds"
    id: Mapped[int] = mapped_column(primary_key=True)
    donor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    commitment_id: Mapped[int] = mapped_column(ForeignKey("commitments.id"))
    arrival_notice_id: Mapped[int] = mapped_column(ForeignKey("arrival_notices.id"), unique=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    purpose_codes_json: Mapped[str] = mapped_column(Text, default="[]")
    valid_from: Mapped[dt.date] = mapped_column(Date)
    valid_to: Mapped[dt.date] = mapped_column(Date)

    original_amount_cents: Mapped[int] = mapped_column(Integer)
    usable_cents: Mapped[int] = mapped_column(Integer, default=0)      # 核可用
    frozen_cents: Mapped[int] = mapped_column(Integer, default=0)      # 捐方改意冻结（未用余额转人工协商）
    reserved_cents: Mapped[int] = mapped_column(Integer, default=0)    # 已占：处理中/未知付款
    paid_cents: Mapped[int] = mapped_column(Integer, default=0)        # 已付：成功付款净额（退回已复原）
    refunded_cents: Mapped[int] = mapped_column(Integer, default=0)    # 已退：累计退回流量

    frozen_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    donor = relationship("User")
    project = relationship("Project")

    @property
    def purpose_codes(self) -> list[str]:
        return json.loads(self.purpose_codes_json)

    @purpose_codes.setter
    def purpose_codes(self, values: list[str]) -> None:
        self.purpose_codes_json = json.dumps(values, ensure_ascii=False)


class Expense(Base):
    """项目负责人提交的费用支出申请。"""
    __tablename__ = "expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    applicant_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    purpose_code: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    service_date: Mapped[dt.date] = mapped_column(Date)
    payee: Mapped[str] = mapped_column(String(128))   # 收款主体
    amount_cents: Mapped[int] = mapped_column(Integer)
    approved_amount_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    # submitted / approved / rejected / paid / partially_paid / closed
    status: Mapped[str] = mapped_column(String(32), default="submitted")
    review_note: Mapped[str] = mapped_column(Text, default="")
    public: Mapped[bool] = mapped_column(Boolean, default=False)  # 获准公开用途（捐方可见）
    # 服务登记关联（可选）：若填写服务登记号，财务付款前必须核对已裁定成果
    service_record_code: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    project = relationship("Project")
    applicant = relationship("User", foreign_keys=[applicant_id])
    reviewer = relationship("User", foreign_keys=[reviewer_id])


class Payment(Base):
    """财务付款单。未知期间继续占用原份额，只能凭原付款号查询，不得重发。"""
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_no: Mapped[str] = mapped_column(String(64), unique=True)
    expense_id: Mapped[int] = mapped_column(ForeignKey("expenses.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8))
    payee: Mapped[str] = mapped_column(String(128))
    # processing / unknown / success / failed
    status: Mapped[str] = mapped_column(String(16), default="processing")
    fail_reason: Mapped[str] = mapped_column(Text, default="")
    poll_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
    resolved_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    expense = relationship("Expense")


class FundShare(Base):
    """承接协议行：一笔付款由若干基金份额合付，每份额独立满足全部用途条件。

    状态：reserved（已锁份额）/ paid（已付）/ released（付款失败已释放）/
          退回通过 refunded_cents 累计表达，paid 份额部分或全部退回后复原为可用。
    """
    __tablename__ = "fund_shares"
    id: Mapped[int] = mapped_column(primary_key=True)
    expense_id: Mapped[int] = mapped_column(ForeignKey("expenses.id"))
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"))
    fund_id: Mapped[int] = mapped_column(ForeignKey("funds.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    refunded_cents: Mapped[int] = mapped_column(Integer, default=0)
    # reserved / paid / released
    status: Mapped[str] = mapped_column(String(16), default="reserved")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    fund = relationship("Fund")
    payment = relationship("Payment")


class Refund(Base):
    """真实退回：按原付款归属逐份申请恢复，每份累计退回不超过原份额。"""
    __tablename__ = "refunds"
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"))
    expense_id: Mapped[int] = mapped_column(ForeignKey("expenses.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text, default="")
    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    payment = relationship("Payment")


class SimBankRecord(Base):
    """虚构银行端记录：对每个付款号预置 success / failed / unknown 的演练结果。"""
    __tablename__ = "sim_bank_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    record_type: Mapped[str] = mapped_column(String(16), default="payment")  # payment / refund
    amount_cents: Mapped[int] = mapped_column(Integer)
    # 操作员声明的结果：success / failed / unknown
    declared_outcome: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now(),
                                                    onupdate=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(64))
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    @property
    def detail(self) -> dict:
        return json.loads(self.detail_json)

    @detail.setter
    def detail(self, value: dict) -> None:
        self.detail_json = json.dumps(value, ensure_ascii=False)


# ==========================================================
# 成果核验与分期拨付资格（基础项目、服务事实、独立核验）
# ==========================================================
# 设计要点：
# 1. 受益人自然人号（stable_person_no）由隔离登记岗维护，执行方只拿到项目代号
#    （participant_alias），不对执行方/捐方暴露自然人号。
# 2. 出席事实按 (beneficiary, session) 去重；同一自然人重复导入只计一条。本人否认
#    被登记的事实撤销后，旧代号不可恢复计数。
# 3. 核验方式本平台选定「逐人回访」：执行方报待核记录，独立核验员逐人回访取得本人
#    明确确认才计入；未回复 = 待补（不是未到，也不是完成）。首次联络尝试均计入核验
#    工作量，无回应也占该次工作。
# 4. 成果按自然人去重后对「每人参与的不同服务场次」计数，两场算两次，未达最低场次
#    不进入成果人数；重复导入同一场、跨项目代号不能凑成两个不同人。

# 出席核验状态（逐人逐场）
VERIFY_PENDING = "pending"        # 刚导入/待核（登记侧事实）
VERIFY_AWAITING = "awaiting"      # 已首次联络，等待本人回复
VERIFY_CONFIRMED = "confirmed"    # 本人明确确认本场（计入有效场次）
VERIFY_DENIED = "denied"          # 本人否认（撤销该事实，不计入，不可由执行方改代号恢复）
VERIFY_UNREACHED = "unreached"    # 已联络但未回复（待补，不是未到）

# 成果裁定
OUTCOME_PENDING_REVIEW = "pending_review"   # 待主管裁定
OUTCOME_APPROVED = "approved"
OUTCOME_PARTIAL = "partially_met"           # 未达不同人数目标但可部分认可
OUTCOME_REJECTED = "rejected"

# 拨付资格
ELIG_GENERATED = "generated"   # 仅生成资格（未付款）
ELIG_USED = "used"             # 已被一张付款单占用
ELIG_PAID = "eligibility_paid"  # 资格对应的实际付款已成功拨出（含已付净额）
ELIG_REVOKED = "revoked"       # 事后纠错撤销（尚未付部分）
ELIG_IMPACT = "paid_impact"    # 已付部分受影响，提交影响案件，不改既有转账


class OutcomeAgreement(Base):
    """获批成果约定：服务范围、每人最低有效场次、不同受益人数目标、拟付金额。

    本条为「基础项目」直接录入，不依赖合作机构或配捐；不同约定可以引用同一真实
    服务事实，但每个约定独立按自然人去重计数，不能把两个目标重叠部分相加。
    """
    __tablename__ = "outcome_agreements"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    code: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(160))
    service_scope: Mapped[str] = mapped_column(String(160))   # 服务范围描述
    purpose_code: Mapped[str] = mapped_column(String(32), default="training")
    min_sessions_per_person: Mapped[int] = mapped_column(Integer, default=2)
    target_distinct_beneficiaries: Mapped[int] = mapped_column(Integer)
    amount_cents: Mapped[int] = mapped_column(Integer)        # 本约定可申请拨款金额
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    status: Mapped[str] = mapped_column(String(16), default="approved")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    project = relationship("Project")


class ServiceBeneficiary(Base):
    """受益人：隔离登记岗绑定稳定自然人号与服务范围。执行方只见项目代号别名。"""
    __tablename__ = "service_beneficiaries"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    stable_person_no: Mapped[str] = mapped_column(String(64), index=True)  # 自然人号（隔离）
    participant_alias: Mapped[str] = mapped_column(String(64))            # 执行方代号
    service_scope: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (UniqueConstraint("project_id", "participant_alias",
                                       name="uq_alias_per_project"),)


class ServiceSession(Base):
    """实际服务场次：有开始/结束、参加代号与应核内容；计划不能替代完成证据。"""
    __tablename__ = "service_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    code: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(160))
    service_scope: Mapped[str] = mapped_column(String(160))
    started_at: Mapped[dt.datetime] = mapped_column(DateTime)
    ended_at: Mapped[dt.datetime] = mapped_column(DateTime)
    duration_minutes: Mapped[int] = mapped_column(Integer, default=60)
    verify_checklist: Mapped[str] = mapped_column(Text, default="")  # 应核内容
    status: Mapped[str] = mapped_column(String(16), default="ended") # planned/ended
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    project = relationship("Project")


class AttendanceFact(Base):
    """出席事实（按受益人+场次去重）。导入幂等：同一 (beneficiary, session) 只一条。"""
    __tablename__ = "attendance_facts"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    session_id: Mapped[int] = mapped_column(ForeignKey("service_sessions.id"))
    beneficiary_id: Mapped[int] = mapped_column(ForeignKey("service_beneficiaries.id"))
    imported_alias: Mapped[str] = mapped_column(String(64))
    source_ref: Mapped[str] = mapped_column(String(128), default="")  # 导入来源标识
    # 事实本身撤销（本人否认/纠错后不再计入；执行方不可换代号恢复）
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    revoked_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (UniqueConstraint("session_id", "beneficiary_id",
                                       name="uq_fact_per_session"),)

    session = relationship("ServiceSession")
    beneficiary = relationship("ServiceBeneficiary")


class VerificationAttempt(Base):
    """独立核验（逐人回访）工作记录。每次首次联络尝试都占核验工作量（2 分钟）。"""
    __tablename__ = "verification_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    fact_id: Mapped[int] = mapped_column(ForeignKey("attendance_facts.id"))
    session_id: Mapped[int] = mapped_column(ForeignKey("service_sessions.id"))
    beneficiary_id: Mapped[int] = mapped_column(ForeignKey("service_beneficiaries.id"))
    verifier_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # confirmed / denied / unreached
    status: Mapped[str] = mapped_column(String(16), default=VERIFY_AWAITING)
    minutes_spent: Mapped[int] = mapped_column(Integer, default=2)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
    resolved_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    fact = relationship("AttendanceFact")


class OutcomeRuling(Base):
    """主管成果裁定：只生成指定金额的可申请资助资格，不改既有转账。"""
    __tablename__ = "outcome_rulings"
    id: Mapped[int] = mapped_column(primary_key=True)
    agreement_id: Mapped[int] = mapped_column(ForeignKey("outcome_agreements.id"))
    supervisor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    computed_distinct: Mapped[int] = mapped_column(Integer)
    target_distinct: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default=OUTCOME_PENDING_REVIEW)
    eligibility_amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    agreement = relationship("OutcomeAgreement")


class GrantEligibility(Base):
    """指定金额的可申请资助资格（主管审核成果后才生成）。

    - 资格金额固定，不被两张付款单重复使用（used_by_payment 唯一占用）。
    - 部分核验/部分达成不自动按比例生成新金额；未核部分不可擅自分期。
    """
    __tablename__ = "grant_eligibilities"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    agreement_id: Mapped[int] = mapped_column(ForeignKey("outcome_agreements.id"))
    ruling_id: Mapped[int] = mapped_column(ForeignKey("outcome_rulings.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    status: Mapped[str] = mapped_column(String(16), default=ELIG_GENERATED)
    used_by_payment_id: Mapped[int | None] = mapped_column(
        ForeignKey("payments.id"), nullable=True)
    impact_case_ref: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    agreement = relationship("OutcomeAgreement")


class PersonCorrection(Base):
    """事后发现两代号同人：合并自然人号后重算尚未付资格，已付影响另立案件。

    原确认撤销须保留理由；执行人员不能换代号恢复已撤销的确认。
    """
    __tablename__ = "person_corrections"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    duplicate_beneficiary_id: Mapped[int] = mapped_column(
        ForeignKey("service_beneficiaries.id"))
    canonical_beneficiary_id: Mapped[int] = mapped_column(
        ForeignKey("service_beneficiaries.id"))
    merged_person_no: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text, default="")
    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    recalculated_agreement_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recalculated_distinct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    impact_case_ref: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
