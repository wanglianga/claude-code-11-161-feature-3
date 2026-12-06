import React, { useEffect, useState } from 'react'
import {
  api, Expense, PURPOSES, PURPOSE_LABEL, STATUS_LABEL, yuan, useRefresh,
} from '../api'
import { Badge, Card, ErrorLine, Field, Table } from '../components/ui'

interface Timeline {
  expense_id: number; purpose_code: string; reason: string; service_date: string
  payee: string; amount_cents: number; approved_amount_cents: number | null
  status: string; paid_total_cents: number; reserved_total_cents: number
  outstanding_cents: number
  payments: { payment_no: string; amount_cents: number; status: string; fail_reason: string; poll_count: number }[]
  attribution: { payment_id: number; fund_id: number; amount_cents: number; refunded_cents: number; status: string }[]
}

export default function OwnerPage() {
  const { tick, refresh } = useRefresh()
  const [expenses, setExpenses] = useState<Expense[]>([])
  const [projects, setProjects] = useState<{ id: number; name: string; status: string }[]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [timeline, setTimeline] = useState<Timeline | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.get<Expense[]>('/api/expenses').then(setExpenses).catch((e) => setError(e.message))
    api.get<{ id: number; name: string; status: string }[]>('/api/projects').then(setProjects)
  }, [tick])

  useEffect(() => {
    if (selected == null) { setTimeline(null); return }
    api.get<Timeline>(`/api/expenses/${selected}/timeline`).then(setTimeline).catch((e) => setError(e.message))
  }, [selected, tick])

  return (
    <div className="page-grid">
      <SubmitForm projects={projects} onDone={refresh} />
      <ServiceWorkbench />
      <Card title="费用清单（批准金额 ≠ 已付款；按费用跟踪资金全生命周期）">
        <Table
          columns={[
            { key: 'id', label: '#' },
            { key: 'purpose_code', label: '用途', render: (r) => PURPOSE_LABEL[r.purpose_code] },
            { key: 'reason', label: '事由' },
            { key: 'service_date', label: '服务日期' },
            { key: 'payee', label: '收款主体' },
            { key: 'amount_cents', label: '申请', render: (r) => yuan(r.amount_cents) },
            { key: 'approved_amount_cents', label: '批准', render: (r) => yuan(r.approved_amount_cents) },
            {
              key: 'status', label: '状态',
              render: (r) => <Badge tone={toneOf(r.status)}>{STATUS_LABEL[r.status] ?? r.status}</Badge>,
            },
            {
              key: 'op', label: '时间线',
              render: (r) => <button className="btn small" onClick={() => setSelected(r.id)}>展开</button>,
            },
          ]}
          rows={expenses}
        />
        <ErrorLine message={error} />
      </Card>
      {timeline && <TimelineCard timeline={timeline} onClose={() => setSelected(null)} />}
    </div>
  )
}

function toneOf(status: string) {
  return status === 'paid' ? 'ok' : status === 'rejected' ? 'bad'
    : status === 'partially_paid' ? 'warn' : 'muted'
}

function SubmitForm({ projects, onDone }: { projects: { id: number; name: string }[]; onDone: () => void }) {
  const [form, setForm] = useState({
    project_id: 1, purpose_code: 'meal', reason: '', service_date: '2026-06-01',
    payee: '', amount_yuan: '100', service_record_code: '',
  })
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  async function submit() {
    setErr(null); setMsg(null)
    if (!form.reason || !form.payee) { setErr('请填写费用事由与收款主体'); return }
    try {
      await api.post('/api/expenses', {
        ...form,
        amount_cents: Math.round(parseFloat(form.amount_yuan) * 100),
      })
      setMsg('支出已提交，等待与申请人分离的审核人审批')
      onDone()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <Card title="项目方提交费用（事由 / 用途 / 服务日期 / 收款主体）">
      <div className="form-grid">
        <Field label="项目">
          <select value={form.project_id} onChange={(e) => setForm({ ...form, project_id: +e.target.value })}>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </Field>
        <Field label="用途">
          <select value={form.purpose_code} onChange={(e) => setForm({ ...form, purpose_code: e.target.value })}>
            {PURPOSES.map((p) => <option key={p} value={p}>{PURPOSE_LABEL[p]}</option>)}
          </select>
        </Field>
        <Field label="费用事由"><input value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></Field>
        <Field label="收款主体"><input value={form.payee} onChange={(e) => setForm({ ...form, payee: e.target.value })} /></Field>
        <Field label="服务日期"><input type="date" value={form.service_date}
          onChange={(e) => setForm({ ...form, service_date: e.target.value })} /></Field>
        <Field label="申请金额（元）"><input value={form.amount_yuan}
          onChange={(e) => setForm({ ...form, amount_yuan: e.target.value })} /></Field>
        <Field label="关联服务登记（可选，填约定编号如 AGR-2026-TRAIN-01）">
          <input value={form.service_record_code}
            onChange={(e) => setForm({ ...form, service_record_code: e.target.value })} />
        </Field>
      </div>
      <button className="btn primary" onClick={submit}>提交支出申请</button>
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />
    </Card>
  )
}

function TimelineCard({ timeline, onClose }: { timeline: Timeline; onClose: () => void }) {
  return (
    <Card title={`费用 #${timeline.expense_id} 全生命周期（金额从基金与支出实时计算）`}
      extra={<button className="btn ghost small" onClick={onClose}>收起</button>}>
      <div className="kv">
        <span>用途：{PURPOSE_LABEL[timeline.purpose_code]}</span>
        <span>事由：{timeline.reason}</span>
        <span>服务日期：{timeline.service_date}</span>
        <span>收款主体：{timeline.payee}</span>
        <span>申请：{yuan(timeline.amount_cents)}</span>
        <span>批准：{yuan(timeline.approved_amount_cents)}</span>
        <span className="ok-text">已付净额：{yuan(timeline.paid_total_cents)}</span>
        <span className="warn-text">处理中占用：{yuan(timeline.reserved_total_cents)}</span>
        <span>待付：{yuan(timeline.outstanding_cents)}</span>
        <Badge tone={toneOf(timeline.status)}>{STATUS_LABEL[timeline.status] ?? timeline.status}</Badge>
      </div>
      <h4 className="mt16">付款单</h4>
      <Table
        columns={[
          { key: 'payment_no', label: '付款号（未知时凭此号查询，禁止重发）' },
          { key: 'amount_cents', label: '金额', render: (r) => yuan(r.amount_cents) },
          { key: 'status', label: '状态', render: (r) => <Badge tone={r.status === 'success' ? 'ok' : r.status === 'failed' ? 'bad' : 'warn'}>{STATUS_LABEL[r.status] ?? r.status}</Badge> },
          { key: 'poll_count', label: '查询次数' },
          { key: 'fail_reason', label: '失败原因' },
        ]}
        rows={timeline.payments}
      />
      <h4 className="mt16">基金承接归属（逐份额，可多条；退回按原归属逐份还原）</h4>
      <Table
        columns={[
          { key: 'payment_id', label: '付款单#' },
          { key: 'fund_id', label: '承接基金#' },
          { key: 'amount_cents', label: '份额金额', render: (r) => yuan(r.amount_cents) },
          { key: 'refunded_cents', label: '已退回', render: (r) => yuan(r.refunded_cents) },
          { key: 'status', label: '份额状态', render: (r) => STATUS_LABEL[r.status] ?? r.status },
        ]}
        rows={timeline.attribution}
      />
    </Card>
  )
}


/** 执行方工作台：登记实际服务场次、按代号导入出席（待核）。只看到代号。 */
function ServiceWorkbench() {
  const { tick, refresh } = useRefresh()
  const [sessions, setSessions] = useState<{ id: number; code: string; title: string; service_scope: string }[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [importResult, setImportResult] = useState<any | null>(null)
  const [session, setSession] = useState({
    code: 'SESSION-03', title: '第三场：实践模块', service_scope: '公益培训·基础班',
    started_at: '2026-03-20T09:00', ended_at: '2026-03-20T10:00', duration_minutes: 60,
    verify_checklist: '核对本人到场、现场签到代号、结束时点名确认',
  })
  const [imp, setImp] = useState({ session_code: 'SESSION-01', session_date: '2026-03-06', aliases: 'P01,P02,P03,P04,P05' })

  const load = () => { void api.get<any[]>('/api/outcomes/sessions?project_id=1').then(setSessions) }
  useEffect(load, [tick])

  async function createSession() {
    setErr(null); setMsg(null)
    try {
      await api.post('/api/outcomes/sessions', {
        project_id: 1, ...session,
        started_at: `${session.started_at}:00`, ended_at: `${session.ended_at}:00`,
      })
      setMsg('实际服务已登记（含开始/结束与应核内容）；计划不替代完成证据')
      refresh(); load()
    } catch (e: any) { setErr(e.message) }
  }

  async function doImport() {
    setErr(null); setMsg(null); setImportResult(null)
    try {
      const aliases = imp.aliases.split(/[,，\s]+/).filter(Boolean)
      const r = await api.post<any>('/api/outcomes/attendance/import', {
        project_id: 1, session_code: imp.session_code, session_date: imp.session_date,
        rows: aliases.map((a) => ({ participant_alias: a, source_ref: `导入-${imp.session_code}-${a}` })),
      })
      setImportResult(r)
      setMsg(`导入完成：新增 ${r.created}，重复 ${r.duplicated}，未知代号 ${r.unknown_aliases.length}`)
      refresh()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <Card title="执行方：服务登记与出席导入（只用代号，待独立核验）">
      <h4>实际服务场次登记</h4>
      <div className="form-grid">
        <Field label="场次编号"><input value={session.code}
          onChange={(e) => setSession({ ...session, code: e.target.value })} /></Field>
        <Field label="标题"><input value={session.title}
          onChange={(e) => setSession({ ...session, title: e.target.value })} /></Field>
        <Field label="服务范围"><input value={session.service_scope}
          onChange={(e) => setSession({ ...session, service_scope: e.target.value })} /></Field>
        <Field label="开始"><input type="datetime-local" value={session.started_at}
          onChange={(e) => setSession({ ...session, started_at: e.target.value })} /></Field>
        <Field label="结束"><input type="datetime-local" value={session.ended_at}
          onChange={(e) => setSession({ ...session, ended_at: e.target.value })} /></Field>
        <Field label="时长(分)"><input type="number" value={session.duration_minutes}
          onChange={(e) => setSession({ ...session, duration_minutes: +e.target.value })} /></Field>
        <Field label="应核内容"><input value={session.verify_checklist}
          onChange={(e) => setSession({ ...session, verify_checklist: e.target.value })} /></Field>
      </div>
      <button className="btn primary" onClick={createSession}>登记实际服务</button>

      <h4 className="mt16">按代号导入出席（待核；重复导入只计一条）</h4>
      <div className="form-grid">
        <Field label="场次">
          <select value={imp.session_code} onChange={(e) => setImp({ ...imp, session_code: e.target.value })}>
            {sessions.map((s) => <option key={s.id} value={s.code}>{s.code} {s.title}</option>)}
          </select>
        </Field>
        <Field label="导入日期（须与服务开始日一致）"><input type="date" value={imp.session_date}
          onChange={(e) => setImp({ ...imp, session_date: e.target.value })} /></Field>
        <Field label="参加代号（逗号分隔）"><input value={imp.aliases}
          onChange={(e) => setImp({ ...imp, aliases: e.target.value })} /></Field>
      </div>
      <button className="btn" onClick={doImport}>导入出席登记</button>
      {importResult && (
        <div className="warn-line">
          新增 {importResult.created} / 重复 {importResult.duplicated} /
          未知代号 {importResult.unknown_aliases.join(',') || '无'}
          {importResult.cross_project_alias.length > 0 && ` / 跨项目同代号 ${importResult.cross_project_alias.join(',')}`}
          {importResult.rows.filter((r: any) => r.status === 'revoked').length > 0
            && ' / 存在已撤销事实，重复导入不恢复人数'}
        </div>
      )}
      {msg && <div className="ok-line">{msg}</div>}
      <ErrorLine message={err} />

      <h4 className="mt16">服务场次一览</h4>
      <Table
        columns={[
          { key: 'code', label: '编号' },
          { key: 'title', label: '场次' },
          { key: 'started_at', label: '开始' },
          { key: 'ended_at', label: '结束' },
          { key: 'duration_minutes', label: '时长(分)' },
          { key: 'verify_checklist', label: '应核内容' },
        ]}
        rows={sessions}
      />
      <p className="sub muted-text">执行方只看到代号；自然人号与身份映射由隔离登记岗保管，不进本页。</p>
    </Card>
  )
}
