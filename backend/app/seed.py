"""种子数据与重置：保证本地演练可反复从同一基线开始。"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .database import Base, engine
from .models import (
    ArrivalNotice, AttendanceFact, Commitment, Fund, OutcomeAgreement,
    Project, ServiceBeneficiary, ServiceSession, User,
)

SEED_DATE = dt.date(2026, 1, 1)
SEED_END = dt.date(2026, 12, 31)


def reset_database(db: Session) -> dict:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    # ---- 用户（四个业务操作端 + 银行模拟端 + 管理员）----
    users = [
        User(username="donor_a", display_name="捐赠人方敏", role=models.ROLE_DONOR),
        User(username="donor_b", display_name="捐赠人陈澜", role=models.ROLE_DONOR),
        User(username="owner_li", display_name="项目负责人李主任", role=models.ROLE_OWNER),
        User(username="reviewer_zhao", display_name="审核人赵会计", role=models.ROLE_REVIEWER),
        User(username="finance_sun", display_name="财务孙出纳", role=models.ROLE_FINANCE),
        User(username="bank_op", display_name="虚构银行操作端", role=models.ROLE_BANK),
        User(username="admin", display_name="平台管理员", role=models.ROLE_ADMIN),
        # 成果核验流程新增身份（位于 admin 之后，保持既有种子 ID 稳定）
        User(username="registrar_zhou", display_name="隔离登记岗周老师", role=models.ROLE_REGISTRAR),
        User(username="verifier_lin", display_name="独立核验员林专员", role=models.ROLE_VERIFIER),
        User(username="supervisor_he", display_name="项目主管何主任", role=models.ROLE_SUPERVISOR),
    ]
    db.add_all(users)
    db.flush()
    donor_a, donor_b = users[0], users[1]

    project = Project(id=1, name="山区儿童午餐与通学公益项目（虚构演练）")
    db.add(project)
    db.flush()

    # ---- 承诺 + 到账 + 基金 ----
    def add_fund(donor: User, amount: int, purposes: list[str], ref: str,
                 valid_from=SEED_DATE, valid_to=SEED_END) -> Fund:
        commitment = Commitment(
            donor_id=donor.id, project_id=project.id,
            amount_cents=amount, currency="CNY",
            valid_from=valid_from, valid_to=valid_to,
            note=f"{donor.display_name}定向捐赠承诺",
        )
        commitment.purpose_codes = purposes
        db.add(commitment)
        db.flush()
        notice = ArrivalNotice(
            commitment_id=commitment.id, donor_id=donor.id,
            external_ref=ref, notified_amount_cents=amount,
            notified_currency="CNY", status="verified",
            arrived_at=dt.date(2026, 1, 10),
            verified_at=dt.datetime(2026, 1, 10, 10, 0, 0),
        )
        db.add(notice)
        db.flush()
        fund = Fund(
            donor_id=donor.id, commitment_id=commitment.id,
            arrival_notice_id=notice.id, project_id=project.id,
            currency="CNY", valid_from=valid_from, valid_to=valid_to,
            original_amount_cents=amount, usable_cents=amount,
        )
        fund.purpose_codes = purposes
        db.add(fund)
        db.flush()
        return fund

    # 题目示例基线：A、B 各 80 元且都允许餐食（单位：分）
    fund_a = add_fund(donor_a, 8000, ["meal"], "ARR-A-001")
    fund_b = add_fund(donor_b, 8000, ["meal"], "ARR-B-001")

    # ---- 成果约定（基础项目直接录入，不依赖合作机构/配捐）----
    # 约定：5 名不同学员各完成 2 场（每场 60 分钟），可申请 300 元资助（30000 分）
    agreement = OutcomeAgreement(
        project_id=project.id, code="AGR-2026-TRAIN-01",
        title="公益培训：五名不同学员各完成两场",
        service_scope="公益培训·基础班",
        purpose_code="training",
        min_sessions_per_person=2,
        target_distinct_beneficiaries=5,
        amount_cents=30000, currency="CNY",
    )
    db.add(agreement)
    # 第二个约定引用同一真实服务事实（同服务范围），但独立按自然人去重计数，
    # 不与第一个目标的重叠部分相加：演示「不同约定可共用事实，但不能叠加伪作更多不同人」
    agreement2 = OutcomeAgreement(
        project_id=project.id, code="AGR-2026-TRAIN-02",
        title="公益培训：六名不同学员至少各参加一场",
        service_scope="公益培训·基础班",
        purpose_code="training",
        min_sessions_per_person=1,
        target_distinct_beneficiaries=6,
        amount_cents=10000, currency="CNY",
    )
    db.add(agreement2)

    # 受益人：隔离登记岗绑定自然人号；执行方只见代号 P01..P05
    beneficiaries = []
    for i in range(1, 6):
        ben = ServiceBeneficiary(
            project_id=project.id,
            stable_person_no=f"NP-2026-{i:03d}",
            participant_alias=f"P{i:02d}",
            service_scope="公益培训·基础班",
        )
        db.add(ben)
        beneficiaries.append(ben)
    db.flush()

    # 两场实际服务（60 分钟，有开始/结束、应核内容）
    s1 = ServiceSession(
        project_id=project.id, code="SESSION-01", title="第一场：基础模块",
        service_scope="公益培训·基础班",
        started_at=dt.datetime(2026, 3, 6, 9, 0, 0),
        ended_at=dt.datetime(2026, 3, 6, 10, 0, 0),
        duration_minutes=60,
        verify_checklist="核对本人到场、现场签到代号、结束时点名确认",
    )
    s2 = ServiceSession(
        project_id=project.id, code="SESSION-02", title="第二场：进阶模块",
        service_scope="公益培训·基础班",
        started_at=dt.datetime(2026, 3, 13, 9, 0, 0),
        ended_at=dt.datetime(2026, 3, 13, 10, 0, 0),
        duration_minutes=60,
        verify_checklist="核对本人到场、现场签到代号、结束时点名确认",
    )
    db.add_all([s1, s2])
    db.flush()

    # 出席事实（待核，尚未独立确认）。样例：五人各参加两场（十人次）
    for session in (s1, s2):
        for ben in beneficiaries:
            db.add(AttendanceFact(
                project_id=project.id, session_id=session.id,
                beneficiary_id=ben.id, imported_alias=ben.participant_alias,
                source_ref=f"导入-{session.code}-{ben.participant_alias}",
            ))

    # 第二组示例备用：A 仅餐食、B 仅交通（重置后可在演练界面自行构造）
    db.commit()
    return {
        "project_id": project.id,
        "users": [{"id": u.id, "username": u.username,
                   "display_name": u.display_name, "role": u.role} for u in users],
        "funds": [{"id": fund_a.id, "donor": donor_a.display_name},
                  {"id": fund_b.id, "donor": donor_b.display_name}],
        "outcome_agreement": agreement.code,
        "outcome_agreements": [agreement.code, agreement2.code],
        "beneficiaries": [{"alias": b.participant_alias} for b in beneficiaries],
        "sessions": [s1.code, s2.code],
    }


def ensure_seeded(db: Session) -> None:
    if db.scalar(select(User).limit(1)) is None:
        reset_database(db)
