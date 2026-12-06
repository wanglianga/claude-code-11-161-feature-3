// API 封装：演练平台用 X-User-Id 切换身份，金额均为整数分
import React from 'react'

export type Role =
  | 'donor' | 'project_owner' | 'reviewer' | 'finance' | 'bank_operator' | 'admin'
  | 'registrar' | 'verifier' | 'supervisor'

export interface User { id: number; username: string; display_name: string; role: Role }
export interface Fund {
  id: number; donor_id: number; project_id: number; arrival_notice_id: number
  currency: string; purpose_codes: string[]; valid_from: string; valid_to: string
  original_amount_cents: number; usable_cents: number; frozen_cents: number
  reserved_cents: number; paid_cents: number; refunded_cents: number; frozen_reason: string
}
export interface Expense {
  id: number; project_id: number; applicant_id: number; reviewer_id: number | null
  purpose_code: string; reason: string; service_date: string; payee: string
  amount_cents: number; approved_amount_cents: number | null; currency: string
  status: string; review_note: string; public: boolean; service_record_code: string
}
export interface Payment {
  id: number; payment_no: string; expense_id: number; amount_cents: number
  currency: string; payee: string; status: string; fail_reason: string; poll_count: number
}
export interface Share {
  id: number; expense_id: number; payment_id: number; fund_id: number
  amount_cents: number; refunded_cents: number; status: string
}
export interface Arrival {
  id: number; commitment_id: number; donor_id: number; external_ref: string
  notified_amount_cents: number; notified_currency: string; status: string
  reject_reason: string; duplicated: boolean; arrived_at: string
}
export interface Commitment {
  id: number; donor_id: number; project_id: number; amount_cents: number
  currency: string; purpose_codes: string[]; valid_from: string; valid_to: string; note: string
}
export interface Candidate {
  fund_id: number; usable_cents: number; purpose_codes: string[]
  valid_from: string; valid_to: string; eligible: boolean; ineligible_reason: string
}
export interface AllocationPreview {
  expense_id: number; needed_cents: number; eligible_total_cents: number
  fundable_cents: number; shortfall_cents: number; can_pay: boolean
  single_fund_capable: boolean; single_fund_fund_id: number | null
  candidates: Candidate[]; planned_shares: { fund_id: number; amount_cents: number }[]
  reason: string
}
export interface ConservationReport {
  all_balanced: boolean
  funds: {
    fund_id: number; original_amount_cents: number; usable_cents: number
    frozen_cents: number; reserved_cents: number; paid_cents: number
    refunded_cents: number; balanced: boolean; detail: string
  }[]
  totals: Record<string, number>
  blockers: string[]
}

const TOKEN_KEY = 'grant.user_id'
export const getUserId = () => localStorage.getItem(TOKEN_KEY)
export const setUserId = (id: string | null) =>
  id ? localStorage.setItem(TOKEN_KEY, id) : localStorage.removeItem(TOKEN_KEY)

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const uid = getUserId()
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string> | undefined),
  }
  if (uid) headers['X-User-Id'] = uid
  const res = await fetch(path, { ...options, headers })
  const text = await res.text()
  const data = text ? JSON.parse(text) : null
  if (!res.ok) {
    throw new Error(data?.detail ?? `请求失败 ${res.status}`)
  }
  return data as T
}

export const api = {
  get: <T,>(p: string) => request<T>(p),
  post: <T,>(p: string, body?: unknown) =>
    request<T>(p, { method: 'POST', body: body ? JSON.stringify(body) : undefined }),
}

export const PURPOSE_LABEL: Record<string, string> = {
  meal: '餐食', transport: '交通', medicine: '药品', tuition: '学费',
}
export const PURPOSES = ['meal', 'transport', 'medicine', 'tuition', 'training']

export const yuan = (cents: number | null | undefined): string =>
  cents == null ? '—' : `¥${(cents / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2 })}`

export const STATUS_LABEL: Record<string, string> = {
  submitted: '待审核', approved: '已批准待付', partially_paid: '部分已付',
  paid: '已付清', rejected: '已驳回', closed: '已关闭',
  processing: '处理中', unknown: '暂未知', success: '成功', failed: '失败',
  reserved: '已占用', released: '已释放',
  pending: '待核实', verified: '已核实',
  active: '进行中', terminating: '结项待办', terminated: '已终止',
  pending_review: '待主管裁定', approved_outcome: '成果已认可', partially_met: '未达目标',
  generated: '资格已生成', used: '资格已占用', eligibility_paid: '资格已拨出',
  revoked: '资格已撤销', paid_impact: '已付影响案件',
  confirmed: '本人已确认', awaiting: '等待回复', unreached: '未回复（待补）',
  denied: '本人否认（撤销）',
}

export function useRefresh() {
  const [tick, setTick] = React.useState(0)
  return { tick, refresh: () => setTick((t) => t + 1) }
}


// ---------- 成果核验与分期拨付资格 ----------
export interface OutcomeAgreement {
  id: number; project_id: number; code: string; title: string; service_scope: string
  purpose_code: string; min_sessions_per_person: number
  target_distinct_beneficiaries: number; amount_cents: number; currency: string; status: string
}
export interface ServiceSession {
  id: number; project_id: number; code: string; title: string; service_scope: string
  started_at: string; ended_at: string; duration_minutes: number
  verify_checklist: string; status: string
}
export interface AgreementComputation {
  agreement_id: number; target_distinct_beneficiaries: number
  min_sessions_per_person: number; distinct_confirmed_qualified: number
  pending_evidence: number; confirmed_one_only: number; target_met: boolean; note: string
  traces: {
    participant_alias: string; stable_person_no: string
    sessions_confirmed: number; sessions_required: number; counts_toward_target: boolean
    detail: { fact_id: number; session_code: string; session_title: string; participant_alias: string }[]
  }[]
}
export interface VerificationWorkload {
  total_facts: number; attempts: number; minutes_spent: number
  awaiting: number; confirmed: number; unreached: number; denied: number
}
export interface VerifySession {
  session_id: number; session_code: string; facts_total: number; confirmed: number
  awaiting: number; unreached: number; denied: number; minutes_spent: number
  frontier: { fact_id: number; participant_alias: string; session_code: string; status: string; minutes_spent: number }[]
}
export interface OutcomeAgreementRuling {
  id: number; agreement_id: number; status: string; computed_distinct: number
  target_distinct: number; eligibility_amount_cents: number; note: string
  eligibilities: Eligibility[]
}
export interface Eligibility {
  id: number; code: string; agreement_id: number; ruling_id: number
  amount_cents: number; currency: string; status: string
  used_by_payment_id: number | null; impact_case_ref: string
}
