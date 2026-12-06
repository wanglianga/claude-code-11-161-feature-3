import React, { useEffect, useState } from 'react'
import {
  AgreementComputation, api, Eligibility, OutcomeAgreement, OutcomeAgreementRuling,
  STATUS_LABEL, useRefresh, yuan,
} from '../api'
import { Badge, Card, ErrorLine, Field, Table } from '../components/ui'

/** 主管：录入获批成果约定、核成果裁定、生成固定金额资格、事后同人纠错。 */
export default function SupervisorPage() {
  const { tick, refresh } = useRefresh()
  const [agreements, setAgreements] = useState<OutcomeAgreement[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [comp, setComp] = useState<AgreementComputation | null>(null)
  const [eligibilities, setEligibilities] = useState<Eligibility[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [note, setNote] = useState('')

  const load = () => {
    api.get<OutcomeAgreement[]>('/api/outcomes/agreements?project_id=1').then((rows) => {
      setAgreements(rows)
      if (selected == null && rows.length) setSelected(rows[0].id)
    })
    api.get<Eligibility[]>('/api/outcomes/eligibilities?project_id=1').then(setEligibilities)
  }
  useEffect(load, [tick])

  useEffect(() => {
    if (selected == null) { setComp(null); return }
    api.get<AgreementComputation>(`/api/outcomes/agreements/${selected}/computation`)
      .then(setComp).catch((e) => setErr(e.message))
  }, [selected, tick])

  async function rule() {
    if (selected == null) return
    setErr(null); setMsg(null)
    try {
      const r = await api.post<OutcomeAgreementRuling>(
        `/api/outcomes/agreements/${selected}/rulings`,
        { agreement_id: selected, note })
      setMsg(r.status === 'approved'
        ? `成果裁定通过，已生成固定金额资格（${yuan(r.eligibility_amount_cents)}）`
        : `成果未达目标（当前 ${r.computed_distinct} 名），不生成任何资格金额（不按比例凑）`)
      refresh(); load()
    } catch (e: any) { setErr(e.message) }
  }

  async function merge(duplicateId: number, canonicalId: number) {
    setErr(null); setMsg(null)
    const reason = window.prompt('事后同人纠错理由（必填）') ?? ''
    if (!reason) { setErr('必须填写纠错理由'); return }
    try {
      const r = await api.post<any>('/api/outcomes/person-corrections', {
        project_id: 1, duplicate_beneficiary_id: duplicateId,
        canonical_beneficiary_id: canonicalId, reason,
      })
      setMsg(`已合并同人，重算不同人数 ${r.recalculated_distinct}；`
        + `撤销未付资格 ${r.revoked_eligibility_ids.length} 个；`
        + `已付影响案件 ${r.impact_case_ref || '无'}（既有转账不改失败）`)
      refresh(); load()
    } catch (e: any) { setErr(e.message) }
  }

  const ag = agreements.find((a) => a.id === selected)

  return (
    <div className="page-grid">
      <Card title="获批成果约定（基础项目直接录入，不依赖合作机构/配捐）">
        <Table
          columns={[
            { key: 'code', label: '约定编号' },
            { key: 'title', label: '标题' },
            { key: 'service_scope', label: '服务范围' },
            { key: 'min_sessions_per_person', label: '每人最低场次' },
            { key: 'target_distinct_beneficiaries', label: '不同受益人目标' },
            { key: 'amount_cents', label: '可申请金额', render: (r) => yuan(r.amount_cents) },
            {
              key: 'op', label: '核成果',
              render: (r) => <button className="btn small" onClick={() => setSelected(r.id)}>查看裁定</button>,
            },
          ]}
          rows={agreements}
        />
        <NewAgreementForm onDone={refresh} />
      </Card>

      {comp && ag && (
        <Card title={`成果裁定：${ag.code} · ${ag.title}`}
          extra={<Badge tone={comp.target_met ? 'ok' : 'warn'}>
            {comp.distinct_confirmed_qualified}/{comp.target_distinct_beneficiaries} 名达标
          </Badge>}>
          <div className="banner warn">{comp.note}</div>
          <div className="stat-row">
            <Stat label="达标不同人数" value={String(comp.distinct_confirmed_qualified)} tone={comp.target_met ? 'ok' : 'warn'} />
            <Stat label="仅确认一场" value={String(comp.confirmed_one_only)} />
            <Stat label="证据待补" value={String(comp.pending_evidence)} tone="warn" />
            <Stat label="每人最低场次" value={String(comp.min_sessions_per_person)} />
            <Stat label="目标人数" value={String(comp.target_distinct_beneficiaries)} />
          </div>
          <h4 className="mt16">逐人场次解释（按自然人去重，两场分别计；未达最低场次不计入）</h4>
          <Table
            columns={[
              { key: 'participant_alias', label: '代号（执行方视角）' },
              { key: 'sessions_confirmed', label: '已确认场次' },
              { key: 'sessions_required', label: '最低场次' },
              {
                key: 'counts_toward_target', label: '是否计人数',
                render: (r) => r.counts_toward_target
                  ? <Badge tone="ok">计入</Badge> : <Badge tone="warn">不足</Badge>,
              },
              {
                key: 'detail', label: '明细',
                render: (r) => r.detail.map((d: any) => `${d.session_code}`).join(' / '),
              },
            ]}
            rows={comp.traces}
          />
          <div className="action-box">
            <input className="grow" placeholder="裁定意见" value={note}
              onChange={(e) => setNote(e.target.value)} />
            <button className="btn primary" onClick={rule} disabled={!comp.target_met}>
              审核成果并生成资格（仅达目标时生成固定金额）
            </button>
            <button className="btn warn" onClick={() => merge(5, 4)}>
              示例：事后两代号同人纠错
            </button>
          </div>
          {msg && <div className="ok-line">{msg}</div>}
          <ErrorLine message={err} />
        </Card>
      )}

      <Card title="可申请拨付资格（固定金额；同一资格不能被两张付款单复用）">
        <Table
          columns={[
            { key: 'code', label: '资格编号' },
            { key: 'agreement_id', label: '约定#' },
            { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
            {
              key: 'status', label: '状态',
              render: (r) => <Badge tone={r.status === 'generated' ? 'warn'
                : r.status === 'used' ? 'warn' : r.status === 'eligibility_paid' ? 'ok' : 'bad'}>
                {STATUS_LABEL[r.status] ?? r.status}</Badge>,
            },
            { key: 'used_by_payment_id', label: '占用付款#' },
            { key: 'impact_case_ref', label: '影响案件号' },
          ]}
          rows={eligibilities}
        />
        <p className="sub muted-text">
          资格只由主管审核成果后生成；未达目标/证据待补不生成，不按未核比例拆成新金额。
        </p>
      </Card>
    </div>
  )
}

function NewAgreementForm({ onDone }: { onDone: () => void }) {
  const [form, setForm] = useState({
    project_id: 1, code: `AGR-2026-TRAIN-${String(Date.now()).slice(-4)}`,
    title: '公益培训：五名不同学员各完成两场', service_scope: '公益培训·基础班',
    purpose_code: 'training', min_sessions_per_person: 2,
    target_distinct_beneficiaries: 5, amount_yuan: '300',
  })
  const [err, setErr] = useState<string | null>(null)
  async function submit() {
    setErr(null)
    try {
      await api.post('/api/outcomes/agreements', {
        ...form,
        amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
      })
      onDone()
    } catch (e: any) { setErr(e.message) }
  }
  return (
    <div className="mt16">
      <h4>录入新的获批成果约定</h4>
      <div className="form-grid">
        <Field label="约定编号"><input value={form.code}
          onChange={(e) => setForm({ ...form, code: e.target.value })} /></Field>
        <Field label="标题"><input value={form.title}
          onChange={(e) => setForm({ ...form, title: e.target.value })} /></Field>
        <Field label="服务范围"><input value={form.service_scope}
          onChange={(e) => setForm({ ...form, service_scope: e.target.value })} /></Field>
        <Field label="每人最低有效场次"><input type="number"
          value={form.min_sessions_per_person}
          onChange={(e) => setForm({ ...form, min_sessions_per_person: +e.target.value })} /></Field>
        <Field label="不同受益人目标"><input type="number"
          value={form.target_distinct_beneficiaries}
          onChange={(e) => setForm({ ...form, target_distinct_beneficiaries: +e.target.value })} /></Field>
        <Field label="可申请金额（元）"><input value={form.amount_yuan}
          onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} /></Field>
      </div>
      <button className="btn" onClick={submit}>录入约定</button>
      <ErrorLine message={err} />
    </div>
  )
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: 'ok' | 'warn' }) {
  return (
    <div className="stat-box">
      <div className="stat-title">{label}</div>
      <div className={`stat-num ${tone === 'ok' ? 'ok-text' : tone === 'warn' ? 'warn-text' : ''}`}>{value}</div>
    </div>
  )
}
