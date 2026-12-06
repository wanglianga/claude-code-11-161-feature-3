"""成果约定、服务登记、独立核验、成果裁定与拨付资格路由。

角色分工（红线）
- 主管（supervisor）：录入获批成果约定、裁定成果、生成资格；可见聚合成果。
- 登记岗（registrar）：维护受益人自然人号与服务范围绑定；执行方只见代号。
- 执行方（project_owner）：录入服务场次、按代号导入出席；只提交待核，不看自然人号。
- 独立核验员（verifier）：逐人回访，确认/否认/未回复；记录核验工作量。
- 财务（finance）：核对资格与基金用途/余额、实际付款后标记已拨出。
- 捐方（donor）：只见获准聚合成果（人数/场次/目标），不含电话与身份映射。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import current_user, require_roles
from ..models import (
    OutcomeAgreement, OutcomeRuling, Project, ServiceBeneficiary, ServiceSession,
    User,
)
# 说明：compute/裁定均为聚合服务；_session_workload 仅在内部使用
from ..schemas import (
    AgreementComputationOut, AttendanceImportIn, AttemptIn, BeneficiaryIn,
    BeneficiaryOut, EligibilityOut, OutcomeAgreementIn, OutcomeAgreementOut,
    PersonCorrectionIn, PersonCorrectionOut, RulingIn, RulingOut, SessionIn,
    SessionOut, SessionVerifyOut, VerificationWorkloadOut,
)
from ..services import BizError, write_log
from ..services_outcomes import (
    compute_agreement, eligibilities_for_project, import_attendance,
    make_ruling, merge_person, record_attempt, workload_overview,
)

router = APIRouter(prefix="/api/outcomes", tags=["outcomes"])


# ---------------------------------------------------------------- 约定
@router.post("/agreements", response_model=OutcomeAgreementOut)
def create_agreement(body: OutcomeAgreementIn, db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    """主管为基础项目直接录入获批成果约定（不依赖合作机构或配捐）。"""
    require_roles(user, ("supervisor", "admin"))
    if db.scalar(select(OutcomeAgreement).where(OutcomeAgreement.code == body.code)) is not None:
        raise HTTPException(409, f"成果约定编号 {body.code} 已存在")
    if db.get(Project, body.project_id) is None:
        raise HTTPException(404, "项目不存在")
    agreement = OutcomeAgreement(**body.model_dump())
    db.add(agreement)
    write_log(db, user.id, "outcome_agreement_create", body.model_dump(mode="json"))
    db.commit()
    db.refresh(agreement)
    return agreement


@router.get("/agreements", response_model=list[OutcomeAgreementOut])
def list_agreements(project_id: int | None = None, db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    require_roles(user, ("supervisor", "admin", "finance", "project_owner",
                         "verifier", "registrar", "reviewer"))
    stmt = select(OutcomeAgreement).order_by(OutcomeAgreement.id)
    if project_id is not None:
        stmt = stmt.where(OutcomeAgreement.project_id == project_id)
    return list(db.scalars(stmt))


# ---------------------------------------------------------------- 受益人（隔离登记岗）
@router.post("/beneficiaries", response_model=BeneficiaryOut)
def create_beneficiary(body: BeneficiaryIn, db: Session = Depends(get_db),
                       user: User = Depends(current_user)):
    """隔离登记岗绑定稳定自然人号与服务范围；不回传给执行方自然人号。"""
    require_roles(user, ("registrar", "admin"))
    if not body.stable_person_no.strip() or not body.participant_alias.strip():
        raise HTTPException(422, "自然人号与执行方代号均不能为空")
    dup = db.scalar(select(ServiceBeneficiary).where(
        ServiceBeneficiary.project_id == body.project_id,
        ServiceBeneficiary.participant_alias == body.participant_alias))
    if dup is not None:
        raise HTTPException(409, f"本项目代号 {body.participant_alias} 已绑定")
    ben = ServiceBeneficiary(**body.model_dump())
    db.add(ben)
    write_log(db, user.id, "beneficiary_bind", {
        "project_id": body.project_id, "participant_alias": body.participant_alias,
        "note": "自然人号由隔离登记岗维护，执行方不可见",
    })
    db.commit()
    db.refresh(ben)
    return ben


@router.get("/beneficiaries/by-alias")
def beneficiaries_for_executor(project_id: int, db: Session = Depends(get_db),
                               user: User = Depends(current_user)):
    """执行方视图：仅返回项目代号与服务范围，不含自然人号/联系方式。"""
    require_roles(user, ("project_owner", "verifier", "supervisor", "admin", "reviewer"))
    rows = list(db.scalars(select(ServiceBeneficiary).where(
        ServiceBeneficiary.project_id == project_id).order_by(
        ServiceBeneficiary.id)))
    return [{"id": r.id, "participant_alias": r.participant_alias,
             "service_scope": r.service_scope} for r in rows]


# ---------------------------------------------------------------- 服务场次
@router.post("/sessions", response_model=SessionOut)
def create_session(body: SessionIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """执行方登记实际服务：有开始/结束、应核内容；计划不能替代完成证据。"""
    require_roles(user, ("project_owner", "admin"))
    if db.scalar(select(ServiceSession).where(ServiceSession.code == body.code)) is not None:
        raise HTTPException(409, f"服务场次编号 {body.code} 已存在")
    session = ServiceSession(**{**body.model_dump(), "status": "ended"})
    db.add(session)
    write_log(db, user.id, "service_session_create", {
        "code": body.code, "project_id": body.project_id,
        "duration_minutes": body.duration_minutes,
        "note": "实际服务登记，含开始与结束及应核内容",
    })
    db.commit()
    db.refresh(session)
    return session


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(project_id: int | None = None, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    require_roles(user, ("project_owner", "verifier", "supervisor", "admin", "finance", "reviewer"))
    stmt = select(ServiceSession).order_by(ServiceSession.id)
    if project_id is not None:
        stmt = stmt.where(ServiceSession.project_id == project_id)
    return list(db.scalars(stmt))


# ---------------------------------------------------------------- 出席导入
@router.post("/attendance/import")
def attendance_import(body: AttendanceImportIn, db: Session = Depends(get_db),
                      user: User = Depends(current_user)):
    """执行方按代号导入出席（待核）。重复导入只计一条；跨项目同代号不合并。"""
    require_roles(user, ("project_owner", "admin"))
    try:
        result = import_attendance(db, user, body.model_dump())
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    return result


# ---------------------------------------------------------------- 独立核验
@router.get("/verification/workload", response_model=VerificationWorkloadOut)
def workload(project_id: int | None = None, db: Session = Depends(get_db),
             user: User = Depends(current_user)):
    """界面按实际确认明细算不同人数与核验工作量（逐人逐场首次联络尝试）。"""
    require_roles(user, ("verifier", "supervisor", "admin", "finance", "project_owner"))
    return workload_overview(db, project_id)["totals"]


@router.get("/verification/sessions", response_model=list[SessionVerifyOut])
def verification_sessions(project_id: int | None = None,
                          db: Session = Depends(get_db),
                          user: User = Depends(current_user)):
    require_roles(user, ("verifier", "supervisor", "admin"))
    wl = workload_overview(db, project_id)
    return wl["sessions"]


@router.post("/verification/attempts")
def create_attempt(body: AttemptIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    """独立核验员逐人回访。确认才计入；未回复=待补（不是未到）；否认=撤销原登记。"""
    require_roles(user, ("verifier", "admin"))
    try:
        attempt = record_attempt(db, user, body.fact_id, body.status, body.note)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    return {
        "attempt_id": attempt.id, "fact_id": attempt.fact_id,
        "status": attempt.status, "minutes_spent": attempt.minutes_spent,
    }


# ---------------------------------------------------------------- 成果计算 / 裁定
@router.get("/agreements/{agreement_id}/computation",
            response_model=AgreementComputationOut)
def agreement_computation(agreement_id: int, db: Session = Depends(get_db),
                          user: User = Depends(current_user)):
    """逐人场次解释：按自然人去重，两场分别计，未达最低场次不进入人数。"""
    require_roles(user, ("supervisor", "admin", "finance", "verifier", "reviewer"))
    agreement = db.get(OutcomeAgreement, agreement_id)
    if agreement is None:
        raise HTTPException(404, "成果约定不存在")
    return compute_agreement(db, agreement)


@router.post("/agreements/{agreement_id}/rulings", response_model=RulingOut)
def create_ruling(agreement_id: int, body: RulingIn,
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    """主管审核成果后仅生成指定金额的可申请资助资格（未达目标不生成，不按比例凑）。"""
    require_roles(user, ("supervisor", "admin"))
    agreement = db.get(OutcomeAgreement, agreement_id)
    if agreement is None:
        raise HTTPException(404, "成果约定不存在")
    try:
        ruling, eligs = make_ruling(db, user, agreement, body.note)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    return {
        "id": ruling.id, "agreement_id": ruling.agreement_id,
        "status": ruling.status, "computed_distinct": ruling.computed_distinct,
        "target_distinct": ruling.target_distinct,
        "eligibility_amount_cents": ruling.eligibility_amount_cents,
        "note": ruling.note, "eligibilities": eligs,
    }


@router.get("/rulings", response_model=list[RulingOut])
def list_rulings(project_id: int | None = None, db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    require_roles(user, ("supervisor", "admin", "finance", "reviewer", "project_owner"))
    stmt = select(OutcomeRuling).order_by(OutcomeRuling.id)
    if project_id is not None:
        stmt = stmt.join(OutcomeAgreement).where(
            OutcomeAgreement.project_id == project_id)
    rulings = list(db.scalars(stmt))
    out = []
    for r in rulings:
        from ..models import GrantEligibility
        from ..services_outcomes import _elig_dict
        eligs = list(db.scalars(select(GrantEligibility).where(
            GrantEligibility.ruling_id == r.id)))
        out.append({
            "id": r.id, "agreement_id": r.agreement_id, "status": r.status,
            "computed_distinct": r.computed_distinct,
            "target_distinct": r.target_distinct,
            "eligibility_amount_cents": r.eligibility_amount_cents,
            "note": r.note, "eligibilities": [_elig_dict(e) for e in eligs],
        })
    return out


# ---------------------------------------------------------------- 资格
@router.get("/eligibilities", response_model=list[EligibilityOut])
def list_eligibilities(project_id: int | None = None, db: Session = Depends(get_db),
                       user: User = Depends(current_user)):
    require_roles(user, ("finance", "supervisor", "admin", "reviewer", "project_owner"))
    if project_id is None:
        from ..models import GrantEligibility
        from ..services_outcomes import _elig_dict
        return [_elig_dict(e) for e in db.scalars(select(GrantEligibility))]
    return eligibilities_for_project(db, project_id)


# ---------------------------------------------------------------- 事后同人纠错
@router.post("/person-corrections", response_model=PersonCorrectionOut)
def person_correction(body: PersonCorrectionIn, db: Session = Depends(get_db),
                      user: User = Depends(current_user)):
    """事后证实两代号同人：重算未付资格并提交已付影响案件；不改既有转账。"""
    require_roles(user, ("supervisor", "admin"))
    try:
        result = merge_person(db, user, body.project_id, body.duplicate_beneficiary_id,
                              body.canonical_beneficiary_id, body.reason)
    except BizError as e:
        raise HTTPException(409, e.message)
    db.commit()
    return result


# ---------------------------------------------------------------- 捐方聚合视图
@router.get("/donor-aggregate")
def donor_aggregate(project_id: int = 1, db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    """获准聚合成果：只给人数/目标/场次聚合；不含电话、自然人号、身份映射明细。"""
    require_roles(user, ("donor", "admin"))
    agreements = list(db.scalars(select(OutcomeAgreement).where(
        OutcomeAgreement.project_id == project_id)))
    items = []
    for agreement in agreements:
        computed = compute_agreement(db, agreement)
        items.append({
            "agreement_id": agreement.id,
            "title": agreement.title,
            "service_scope": agreement.service_scope,
            "target_distinct_beneficiaries": agreement.target_distinct_beneficiaries,
            "min_sessions_per_person": agreement.min_sessions_per_person,
            "distinct_confirmed_qualified": computed["distinct_confirmed_qualified"],
            "confirmed_one_only": computed["confirmed_one_only"],
            "pending_evidence": computed["pending_evidence"],
            "target_met": computed["target_met"],
            # 只给聚合数字：不含受益人代号、自然人号、电话、名单
            "amount_cents": agreement.amount_cents,
        })
    rulings = list(db.scalars(select(OutcomeRuling).join(OutcomeAgreement).where(
        OutcomeAgreement.project_id == project_id)))
    return {
        "agreements": items,
        "rulings": [{"agreement_id": r.agreement_id, "status": r.status,
                     "computed_distinct": r.computed_distinct} for r in rulings],
        "privacy": "捐方仅见获准聚合成果，不提供电话、身份证/自然人号及身份映射",
    }
