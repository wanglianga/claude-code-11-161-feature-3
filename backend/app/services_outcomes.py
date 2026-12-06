"""成果核验与分期拨付资格领域服务。

核心口径（虚构演练约定，固定执行路径：逐人回访）
- 受益人由隔离登记岗绑定稳定自然人号与服务范围；执行方只见项目代号 alias。
- 出席事实按 (受益人, 场次) 去重，重复导入不增加；本人否认令该事实撤销，执行方
  不得换代号恢复。
- 独立核验员对每条待核事实逐人回访：本人明确确认「本场」才计入；未回复记为待补
  （不是未到，也不是完成）；否认为本人否认，撤销该事实。
- 成果按自然人聚合：不同服务场次分别计数（两场两场），每人最低有效场次达标才计入
  不同受益人数；两个约定可引用同一事实，但各自独立去重，不叠加。
- 主管审核成果后仅按约定金额生成一个固定金额的拨付资格，不按未核比例擅自生成；
  同一资格不能被两张付款单复用。
- 事后两代号同人：合并自然人号后重算尚未付资格（撤销未付），已付部分另立影响案件，
  不静默改既有转账；原确认撤销保理由。
"""
from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .services import BizError, write_log

# 逐人回访：每次首次联络尝试占 2 分钟工作，无回应也占该次工作
ATTEMPT_MINUTES = 2


# ---------------------------------------------------------------- 基础查询
def _agreements(db: Session, project_id: int | None = None) -> list[models.OutcomeAgreement]:
    stmt = select(models.OutcomeAgreement).order_by(models.OutcomeAgreement.id)
    if project_id is not None:
        stmt = stmt.where(models.OutcomeAgreement.project_id == project_id)
    return list(db.scalars(stmt))


def _alias_map(db: Session, project_id: int) -> dict[str, models.ServiceBeneficiary]:
    rows = list(db.scalars(select(models.ServiceBeneficiary).where(
        models.ServiceBeneficiary.project_id == project_id)))
    return {r.participant_alias: r for r in rows}


def _session_by_code(db: Session, project_id: int, code: str) -> models.ServiceSession | None:
    return db.scalar(select(models.ServiceSession).where(
        models.ServiceSession.project_id == project_id,
        models.ServiceSession.code == code))


# ---------------------------------------------------------------- 导入出席
def import_attendance(db: Session, actor: models.User, body: dict) -> dict:
    """执行方按代号导入出席。重复导入同一场同一人只计一条；跨项目代号不合并。

    返回 duplications / unknown_aliases / cross_project_alias 明细，供界面核对。
    """
    project_id = body["project_id"]
    session = _session_by_code(db, project_id, body["session_code"])
    if session is None:
        raise BizError(f"服务场次 {body['session_code']} 不存在或不属于本项目")
    date = body.get("session_date")
    if date is not None:
        # 允许导入日期与场次日期不一致时给出提示，但不接受明显错误（用开始日比较）
        if hasattr(date, "isoformat"):
            if date != session.started_at.date():
                raise BizError(
                    f"导入日期 {date} 与服务场次的开始日期 {session.started_at.date()} 不一致，"
                    "请确认导入内容对应本场实际服务")
    aliases = _alias_map(db, project_id)
    # 所有别名（跨项目检查，用于展示「跨项目同代号」）
    all_rows = list(db.scalars(select(models.ServiceBeneficiary)))
    by_alias_any = {}
    for r in all_rows:
        by_alias_any.setdefault(r.participant_alias, []).append(r)

    created = 0
    duplicated_rows = 0
    unknown: list[str] = []
    cross_project: list[str] = []
    rows_out = []
    for row in body.get("rows", []):
        alias = str(row.get("participant_alias", "")).strip()
        if not alias:
            continue
        ben = aliases.get(alias)
        if ben is None:
            unknown.append(alias)
            # 跨项目出现同代号：不得合并到本项目，只提示
            if any(r.project_id != project_id for r in by_alias_any.get(alias, [])):
                cross_project.append(alias)
            continue
        existing = db.scalar(select(models.AttendanceFact).where(
            models.AttendanceFact.session_id == session.id,
            models.AttendanceFact.beneficiary_id == ben.id))
        if existing is not None:
            # 重复导入：只计一条。若原事实已撤销，绝不因重复导入而恢复
            duplicated_rows += 1
            rows_out.append({
                "participant_alias": alias, "fact_id": existing.id,
                "status": "revoked" if existing.revoked else "duplicate",
                "note": ("原确认已撤销，重复导入不得恢复人数"
                         if existing.revoked else "重复导入只计一条"),
            })
            continue
        fact = models.AttendanceFact(
            project_id=project_id,
            session_id=session.id,
            beneficiary_id=ben.id,
            imported_alias=alias,
            source_ref=str(row.get("source_ref", "")),
        )
        db.add(fact)
        db.flush()
        created += 1
        rows_out.append({"participant_alias": alias, "fact_id": fact.id,
                         "status": "new", "note": "登记待核"})

    write_log(db, actor.id, "attendance_import", {
        "project_id": project_id, "session_code": session.code,
        "created": created, "duplicated": duplicated_rows,
        "unknown_aliases": unknown, "cross_project_alias": cross_project,
    })
    db.flush()
    return {
        "session_id": session.id,
        "session_code": session.code,
        "created": created,
        "duplicated": duplicated_rows,
        "unknown_aliases": unknown,
        "cross_project_alias": cross_project,
        "rows": rows_out,
    }


# ---------------------------------------------------------------- 核验工作量
def _attempts_for_fact(db: Session, fact_id: int) -> list[models.VerificationAttempt]:
    return list(db.scalars(select(models.VerificationAttempt).where(
        models.VerificationAttempt.fact_id == fact_id).order_by(
        models.VerificationAttempt.id)))


def _fact_status(db: Session, fact: models.AttendanceFact) -> str:
    """事实的有效核验状态：以最后一条尝试为准；无尝试则待核。"""
    if fact.revoked:
        return models.VERIFY_DENIED
    attempts = _attempts_for_fact(db, fact.id)
    if not attempts:
        return models.VERIFY_PENDING
    return attempts[-1].status


def _session_workload(db: Session, session: models.ServiceSession) -> dict:
    facts = list(db.scalars(select(models.AttendanceFact).where(
        models.AttendanceFact.session_id == session.id).order_by(
        models.AttendanceFact.id)))
    confirmed = awaiting = unreached = denied = 0
    minutes = 0
    attempts_total = 0
    frontier = []
    for fact in facts:
        attempts = _attempts_for_fact(db, fact.id)
        attempts_total += len(attempts)
        minutes += sum(a.minutes_spent for a in attempts)
        status = _fact_status(db, fact)
        if status == models.VERIFY_CONFIRMED:
            confirmed += 1
        elif status == models.VERIFY_AWAITING:
            awaiting += 1
        elif status == models.VERIFY_UNREACHED:
            unreached += 1
        elif status == models.VERIFY_DENIED:
            denied += 1
        frontier.append({
            "fact_id": fact.id,
            "participant_alias": fact.imported_alias,
            "session_code": session.code,
            "status": status,
            "minutes_spent": sum(a.minutes_spent for a in attempts),
        })
    return {
        "session_id": session.id,
        "session_code": session.code,
        "facts_total": len(facts),
        "confirmed": confirmed,
        "awaiting": awaiting,
        "unreached": unreached,
        "denied": denied,
        "minutes_spent": minutes,
        "attempts": attempts_total,
        "frontier": frontier,
    }


def record_attempt(db: Session, actor: models.User, fact_id: int,
                   status: str, note: str) -> models.VerificationAttempt:
    """逐人回访记录。每次联络尝试固定占用 2 分钟；无回应也占该次工作。"""
    if status not in (models.VERIFY_CONFIRMED, models.VERIFY_DENIED,
                      models.VERIFY_UNREACHED):
        raise BizError("回访结果只能是 confirmed / denied / unreached")
    fact = db.get(models.AttendanceFact, fact_id)
    if fact is None:
        raise BizError(f"待核事实 {fact_id} 不存在")
    if fact.revoked:
        raise BizError("该出席事实已撤销（本人否认），不得通过再回访恢复人数；"
                       "原确认撤销保留理由，执行人员不能更换代号恢复")
    if status == models.VERIFY_DENIED and not note.strip():
        raise BizError("本人否认时必须填写理由，撤销原始登记并保留理由")
    attempt = models.VerificationAttempt(
        fact_id=fact.id,
        session_id=fact.session_id,
        beneficiary_id=fact.beneficiary_id,
        verifier_id=actor.id,
        status=status,
        minutes_spent=ATTEMPT_MINUTES,
        note=note.strip(),
        resolved_at=dt.datetime.now() if status != models.VERIFY_AWAITING else None,
    )
    db.add(attempt)
    if status == models.VERIFY_DENIED:
        fact.revoked = True
        fact.revoked_reason = note.strip()
    write_log(db, actor.id, "verification_attempt", {
        "fact_id": fact.id, "status": status,
        "minutes_spent": ATTEMPT_MINUTES, "note": note.strip(),
    })
    db.flush()
    return attempt


# ---------------------------------------------------------------- 成果计算
def _confirmed_facts_for_scope(
    db: Session, project_id: int, service_scope: str
) -> list[tuple[models.AttendanceFact, models.ServiceSession, models.ServiceBeneficiary]]:
    """返回范围内已独立确认的非撤销出席事实（按自然人号去重场次在 compute 中做）。"""
    sessions = list(db.scalars(select(models.ServiceSession).where(
        models.ServiceSession.project_id == project_id,
        models.ServiceSession.service_scope == service_scope)))
    out = []
    for session in sessions:
        facts = list(db.scalars(select(models.AttendanceFact).where(
            models.AttendanceFact.session_id == session.id,
            models.AttendanceFact.revoked.is_(False)))
        )
        for fact in facts:
            if _fact_status(db, fact) == models.VERIFY_CONFIRMED:
                ben = db.get(models.ServiceBeneficiary, fact.beneficiary_id)
                out.append((fact, session, ben))
    return out


def compute_agreement(db: Session, agreement: models.OutcomeAgreement) -> dict:
    """按自然人去重场次，逐人判断是否达到最低有效场次，得出不同受益人数。

    证据待补（未回复）不计入认可成果，也不断言未到；只列待证清单。
    两个约定引用同一事实时各自独立计算，不把重叠部分相加。
    """
    triples = _confirmed_facts_for_scope(
        db, agreement.project_id, agreement.service_scope)
    # 按自然人聚合（跨代号同人可能来自事后合并的 stable_person_no）
    by_person: dict[str, dict] = {}
    for fact, session, ben in triples:
        rec = by_person.setdefault(ben.stable_person_no, {
            "stable_person_no": ben.stable_person_no,
            "aliases": set(),
            "sessions": set(),
            "detail": [],
        })
        rec["aliases"].add(ben.participant_alias)
        rec["sessions"].add(session.code)
        rec["detail"].append({
            "fact_id": fact.id,
            "session_code": session.code,
            "session_title": session.title,
            "participant_alias": ben.participant_alias,
        })

    traces = []
    qualified = 0
    one_only = 0
    required = agreement.min_sessions_per_person
    for rec in by_person.values():
        confirmed_sessions = len(rec["sessions"])
        counts = confirmed_sessions >= required
        if counts:
            qualified += 1
        elif confirmed_sessions == 1:
            one_only += 1
        traces.append({
            "participant_alias": "/".join(sorted(rec["aliases"])),
            "stable_person_no": rec["stable_person_no"],
            "sessions_confirmed": confirmed_sessions,
            "sessions_required": required,
            "counts_toward_target": counts,
            "detail": rec["detail"],
        })

    # 待证清单：范围内还在等待/未回复的事实
    pending_rows = []
    sessions = list(db.scalars(select(models.ServiceSession).where(
        models.ServiceSession.project_id == agreement.project_id,
        models.ServiceSession.service_scope == agreement.service_scope)))
    for session in sessions:
        facts = list(db.scalars(select(models.AttendanceFact).where(
            models.AttendanceFact.session_id == session.id,
            models.AttendanceFact.revoked.is_(False))))
        for fact in facts:
            status = _fact_status(db, fact)
            if status in (models.VERIFY_AWAITING, models.VERIFY_UNREACHED,
                          models.VERIFY_PENDING):
                ben = db.get(models.ServiceBeneficiary, fact.beneficiary_id)
                pending_rows.append({
                    "fact_id": fact.id, "session_code": session.code,
                    "participant_alias": ben.participant_alias, "status": status,
                })

    target_met = qualified >= agreement.target_distinct_beneficiaries
    if target_met:
        note = (f"已独立确认 {qualified} 名不同受益人各不少于 {required} 场，达到目标；"
                "证据待补部分不重复计入。")
    elif pending_rows:
        note = (f"当前仅 {qualified} 名达到 {required} 场，尚有 {len(pending_rows)} 条证据待补，"
                "不得把待补写成未到，也不得按未核比例改口径；补齐独立确认后再评估。")
    else:
        note = f"当前仅 {qualified} 名达到 {required} 场，未达目标 {agreement.target_distinct_beneficiaries}。"
    return {
        "agreement_id": agreement.id,
        "target_distinct_beneficiaries": agreement.target_distinct_beneficiaries,
        "min_sessions_per_person": required,
        "distinct_confirmed_qualified": qualified,
        "pending_evidence": len(pending_rows),
        "confirmed_one_only": one_only,
        "traces": traces,
        "pending_rows": pending_rows,
        "target_met": target_met,
        "note": note,
        # 兼容性：pending 明细性质不同（未回复 vs 待核），列清单供界面展示
    }


def workload_overview(db: Session, project_id: int | None = None) -> dict:
    stmt = select(models.ServiceSession).order_by(models.ServiceSession.id)
    if project_id is not None:
        stmt = stmt.where(models.ServiceSession.project_id == project_id)
    sessions = list(db.scalars(stmt))
    rows = [_session_workload(db, s) for s in sessions]
    totals = {
        "total_facts": sum(r["facts_total"] for r in rows),
        "attempts": sum(r["attempts"] for r in rows),
        "minutes_spent": sum(r["minutes_spent"] for r in rows),
        "awaiting": sum(r["awaiting"] for r in rows),
        "confirmed": sum(r["confirmed"] for r in rows),
        "unreached": sum(r["unreached"] for r in rows),
        "denied": sum(r["denied"] for r in rows),
    }
    return {"sessions": rows, "totals": totals}


# ---------------------------------------------------------------- 裁定
def _next_eligibility_code() -> str:
    return f"ELIG-{dt.datetime.now():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"


def make_ruling(db: Session, actor: models.User, agreement: models.OutcomeAgreement,
                note: str) -> models.OutcomeRuling:
    """主管审核成果后仅生成指定金额的可申请资助资格。

    不做「按比例凑新金额」：未达目标时按约定生成部分资格也只按约定固定金额规则，
    本平台约定：未达不同人数目标则不生成资格（不可擅自分期）；
    达到目标则生成与约定金额一致的固定资格。
    """
    computed = compute_agreement(db, agreement)
    existing = db.scalar(select(models.OutcomeRuling).where(
        models.OutcomeRuling.agreement_id == agreement.id,
        models.OutcomeRuling.status == models.OUTCOME_APPROVED))
    if existing is not None:
        raise BizError("该约定已有已认可成果裁定，不得重复生成资格；请走纠错/影响案件流程")
    # 若已生成过资格（未撤销），同样不得重复生成第二笔金额
    prior_elig = db.scalar(select(models.GrantEligibility).where(
        models.GrantEligibility.agreement_id == agreement.id,
        models.GrantEligibility.status.notin_(
            [models.ELIG_REVOKED])))
    if prior_elig is not None:
        raise BizError(f"该约定已有可申请资格 {prior_elig.code}，不得重复生成；"
                       "未达目标的部分不可按比例拆成第二笔金额")

    distinct = computed["distinct_confirmed_qualified"]
    if computed["target_met"]:
        status = models.OUTCOME_APPROVED
        amount = agreement.amount_cents
    else:
        status = models.OUTCOME_PARTIAL
        amount = 0
    ruling = models.OutcomeRuling(
        agreement_id=agreement.id,
        supervisor_id=actor.id,
        computed_distinct=distinct,
        target_distinct=agreement.target_distinct_beneficiaries,
        status=status,
        eligibility_amount_cents=amount,
        note=note,
    )
    db.add(ruling)
    db.flush()

    eligibilities = []
    if amount > 0:
        elig = models.GrantEligibility(
            code=_next_eligibility_code(),
            agreement_id=agreement.id,
            ruling_id=ruling.id,
            amount_cents=amount,
            currency=agreement.currency,
            status=models.ELIG_GENERATED,
        )
        db.add(elig)
        db.flush()
        eligibilities.append(_elig_dict(elig))

    write_log(db, actor.id, "outcome_ruling", {
        "agreement_id": agreement.id, "status": status,
        "distinct": distinct, "amount": amount,
        "note": note,
    })
    db.flush()
    return ruling, eligibilities


def _elig_dict(elig: models.GrantEligibility) -> dict:
    return {
        "id": elig.id, "code": elig.code, "agreement_id": elig.agreement_id,
        "ruling_id": elig.ruling_id, "amount_cents": elig.amount_cents,
        "currency": elig.currency, "status": elig.status,
        "used_by_payment_id": elig.used_by_payment_id,
        "impact_case_ref": elig.impact_case_ref,
    }


def eligibilities_for_project(db: Session, project_id: int) -> list[dict]:
    agreement_ids = [a.id for a in _agreements(db, project_id)]
    if not agreement_ids:
        return []
    rows = list(db.scalars(select(models.GrantEligibility).where(
        models.GrantEligibility.agreement_id.in_(agreement_ids)
    ).order_by(models.GrantEligibility.id)))
    return [_elig_dict(e) for e in rows]


# ---------------------------------------------------------------- 资格占用与付款关联
def validate_eligibility_usable(db: Session, code: str,
                               expense: models.Expense) -> models.GrantEligibility:
    """付款前尽早校验资格可用（在分配资金之前），避免先耗用基金才发现资格不可用。"""
    elig = db.scalar(select(models.GrantEligibility).where(
        models.GrantEligibility.code == code))
    if elig is None:
        raise BizError(f"拨付资格 {code} 不存在")
    if elig.status in (models.ELIG_REVOKED, models.ELIG_IMPACT):
        raise BizError(f"资格 {code} 已撤销/受影响（{elig.status}），不得再付款")
    if elig.status == models.ELIG_USED and elig.used_by_payment_id is not None:
        raise BizError(f"资格 {code} 已被付款单 #{elig.used_by_payment_id} 占用，"
                       "同一资格不能被两张付款单重复使用")
    if elig.status == models.ELIG_PAID:
        raise BizError(f"资格 {code} 对应的付款已拨出，不得再次使用")
    agreement = db.get(models.OutcomeAgreement, elig.agreement_id)
    if agreement is None:
        raise BizError("资格关联的成果约定不存在")
    if agreement.project_id != expense.project_id:
        raise BizError("资格所属项目与支出项目不一致")
    if elig.amount_cents != (expense.approved_amount_cents or expense.amount_cents):
        # 本平台约定：资格金额与支出批准金额必须恰好一致；未核部分不可按比例拆付
        raise BizError(
            f"资格金额 {elig.amount_cents} 分与支出批准金额 "
            f"{expense.approved_amount_cents or expense.amount_cents} 分不一致；"
            "本平台不允许按未核比例擅自分拆资格金额")
    # 付款前证据撤销：资格生成后若成果再次被撤销导致不达标，旧资格不得继续付款；
    # 须主管重算并撤销旧资格，不能改口径或换代号补足。
    computed = compute_agreement(db, agreement)
    if not computed["target_met"]:
        raise BizError(
            f"成果已不再达标（当前独立确认 {computed['distinct_confirmed_qualified']} 名，"
            f"目标 {agreement.target_distinct_beneficiaries} 名）：付款前证据撤销后，"
            "旧资格不得继续使用；请主管重算并撤销该资格")
    return elig


def reserve_eligibility(db: Session, code: str, payment: models.Payment,
                        expense: models.Expense) -> models.GrantEligibility:
    """付款创建后把资格绑定到该付款单（先前已通过 validate_eligibility_usable）。"""
    elig = validate_eligibility_usable(db, code, expense)
    elig.status = models.ELIG_USED
    elig.used_by_payment_id = payment.id
    write_log(db, None,
              "eligibility_reserved",
              {"code": elig.code, "payment_id": payment.id,
               "expense_id": expense.id})
    db.flush()
    return elig


def mark_eligibility_paid(db: Session, payment: models.Payment) -> models.GrantEligibility | None:
    elig = db.scalar(select(models.GrantEligibility).where(
        models.GrantEligibility.used_by_payment_id == payment.id))
    if elig is None:
        return None
    if elig.status == models.ELIG_USED:
        elig.status = models.ELIG_PAID
        write_log(db, None, "eligibility_paid", {
            "code": elig.code, "payment_id": payment.id})
    return elig


def release_eligibility(db: Session, payment: models.Payment, reason: str) -> models.GrantEligibility | None:
    """付款明确失败：释放资格回到可用（仍是同一固定金额，不得生成新金额）。"""
    elig = db.scalar(select(models.GrantEligibility).where(
        models.GrantEligibility.used_by_payment_id == payment.id))
    if elig is None:
        return None
    if elig.status == models.ELIG_USED:
        elig.status = models.ELIG_GENERATED
        elig.used_by_payment_id = None
        write_log(db, None, "eligibility_released", {
            "code": elig.code, "payment_id": payment.id, "reason": reason})
    return elig


def eligibility_for_expense(db: Session, expense: models.Expense) -> dict:
    """付款前财务需要的资格核对：支出关联的服务登记若存在，其约定须已裁定。"""
    if not expense.service_record_code:
        return {"required": False, "ok": True, "reason": "未关联服务登记"}
    agreement = db.scalar(select(models.OutcomeAgreement).where(
        models.OutcomeAgreement.code == expense.service_record_code,
        models.OutcomeAgreement.project_id == expense.project_id))
    if agreement is None:
        return {"required": True, "ok": False,
                "reason": f"服务登记 {expense.service_record_code} 不存在或不属于本项目"}
    ruling = db.scalar(select(models.OutcomeRuling).where(
        models.OutcomeRuling.agreement_id == agreement.id,
        models.OutcomeRuling.status.in_(
            [models.OUTCOME_APPROVED, models.OUTCOME_PARTIAL])))
    return {
        "required": True,
        "ok": ruling is not None,
        "agreement_id": agreement.id,
        "ruling_status": ruling.status if ruling else None,
        "reason": (f"关联约定 {agreement.code} 已裁定" if ruling else
                   f"关联约定 {agreement.code} 尚未经主管裁定成果，不得拨付"),
    }


# ---------------------------------------------------------------- 事后同人纠错
def merge_person(db: Session, actor: models.User, project_id: int,
                 duplicate_id: int, canonical_id: int, reason: str) -> dict:
    """两个代号被证实同人：合并自然人号，重算尚未付资格，已付另立影响案件。"""
    if not reason.strip():
        raise BizError("同人纠错必须留存理由")
    dup = db.get(models.ServiceBeneficiary, duplicate_id)
    canon = db.get(models.ServiceBeneficiary, canonical_id)
    if dup is None or canon is None:
        raise BizError("受益人不存在")
    if dup.project_id != project_id or canon.project_id != project_id:
        raise BizError("只能在同项目内合并")
    if dup.id == canon.id:
        raise BizError("不能与自身合并")
    merged_no = canon.stable_person_no
    dup.stable_person_no = merged_no
    # 冲突事实：同一场次两人都有出席 -> 合并为一条（保留较早的一条，另一条撤销）
    dup_facts = list(db.scalars(select(models.AttendanceFact).where(
        models.AttendanceFact.beneficiary_id == dup.id)))
    for fact in dup_facts:
        clash = db.scalar(select(models.AttendanceFact).where(
            models.AttendanceFact.session_id == fact.session_id,
            models.AttendanceFact.beneficiary_id == canon.id))
        if clash is not None:
            # 两条事实指向同一自然人同一场 -> 只能算一条；撤销重复那条（保留理由）
            fact.revoked = True
            fact.revoked_reason = f"同人合并：与受益人#{canon.id}同场重复，保留较早事实"
        else:
            fact.beneficiary_id = canon.id
            fact.revoked_reason = fact.revoked_reason or ""

    correction = models.PersonCorrection(
        project_id=project_id,
        duplicate_beneficiary_id=dup.id,
        canonical_beneficiary_id=canon.id,
        merged_person_no=merged_no,
        reason=reason.strip(),
        operator_id=actor.id,
    )
    db.add(correction)
    db.flush()

    # 重算受影响约定
    revoked_ids: list[int] = []
    paid_impact_ids: list[int] = []
    paid_impact_eligs: list[models.GrantEligibility] = []
    recalculated_id = None
    recalculated_distinct = None
    for agreement in _agreements(db, project_id):
        computed = compute_agreement(db, agreement)
        # 仅当该约定引用本自然人的事实/或成果受影响时才重算（简化：全部重算并对比）
        recalculated_id = agreement.id
        recalculated_distinct = computed["distinct_confirmed_qualified"]
        ag_eligs = list(db.scalars(select(models.GrantEligibility).where(
            models.GrantEligibility.agreement_id == agreement.id)))
        for elig in ag_eligs:
            if elig.status in (models.ELIG_GENERATED, models.ELIG_USED):
                # 尚未付 -> 撤销；关联付款单占用则先释放绑定再撤销
                if elig.status == models.ELIG_USED and elig.used_by_payment_id:
                    # 未付的付款单直接撤销资格；付款单本身后续由财务作废处理
                    elig.used_by_payment_id = None
                elig.status = models.ELIG_REVOKED
                revoked_ids.append(elig.id)
            elif elig.status == models.ELIG_PAID:
                # 已付 -> 不改既有转账，提交影响案件（同一纠错单统一案号）
                elig.status = models.ELIG_IMPACT
                paid_impact_ids.append(elig.id)
                paid_impact_eligs.append(elig)

    if paid_impact_ids:
        case_ref = f"IMPACT-{uuid.uuid4().hex[:8].upper()}"
        correction.impact_case_ref = case_ref
        # 直接对刚标记为 paid_impact 的资格对象写案号（session 关闭 autoflush，
        # 不能依赖再次查询可见未 flush 的状态变更）
        for elig in paid_impact_eligs:
            elig.impact_case_ref = case_ref
    correction.recalculated_agreement_id = recalculated_id
    correction.recalculated_distinct = recalculated_distinct
    write_log(db, actor.id, "person_merge", {
        "duplicate": dup.id, "canonical": canon.id, "reason": reason,
        "revoked_eligibilities": revoked_ids,
        "paid_impact_eligibilities": paid_impact_ids,
        "impact_case_ref": correction.impact_case_ref,
    })
    db.flush()
    return {
        "id": correction.id,
        "merged_person_no": merged_no,
        "recalculated_agreement_id": recalculated_id,
        "recalculated_distinct": recalculated_distinct,
        "impact_case_ref": correction.impact_case_ref,
        "revoked_eligibility_ids": revoked_ids,
        "affected_paid_eligibility_ids": paid_impact_ids,
    }
