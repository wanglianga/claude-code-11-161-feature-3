import React, { useEffect, useState } from 'react'
import { api, ServiceSession, VerificationWorkload, VerifySession, STATUS_LABEL, useRefresh } from '../api'
import { Badge, Card, ErrorLine, Table } from '../components/ui'

const STATUS_TONE: Record<string, 'ok' | 'warn' | 'bad' | 'muted'> = {
  confirmed: 'ok', unreached: 'warn', awaiting: 'warn', denied: 'bad', pending: 'muted',
}

/** 独立核验员：逐人回访。确认才计入；未回复=待补（不是未到）；否认=撤销原登记。 */
export default function VerifierPage() {
  const { tick, refresh } = useRefresh()
  const [sessions, setSessions] = useState<ServiceSession[]>([])
  const [workload, setWorkload] = useState<VerificationWorkload | null>(null)
  const [detail, setDetail] = useState<VerifySession[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [busyFact, setBusyFact] = useState<number | null>(null)
  const [note, setNote] = useState<Record<number, string>>({})

  const load = () => {
    api.get<ServiceSession[]>('/api/outcomes/sessions?project_id=1').then(setSessions)
    api.get<VerificationWorkload>('/api/outcomes/verification/workload?project_id=1')
      .then(setWorkload)
    api.get<VerifySession[]>('/api/outcomes/verification/sessions?project_id=1')
      .then(setDetail).catch((e) => setErr(e.message))
  }
  useEffect(load, [tick])

  async function act(factId: number, status: string) {
    setErr(null); setMsg(null); setBusyFact(factId)
    try {
      await api.post('/api/outcomes/verification/attempts', {
        fact_id: factId, status, note: note[factId] ?? '',
      })
      setMsg(`回访已记录：${STATUS_LABEL[status] ?? status}（本次联络计 2 分钟工作量）`)
      refresh(); load()
    } catch (e: any) { setErr(e.message) }
    finally { setBusyFact(null) }
  }

  return (
    <div className="page-grid">
      <Card title="核验工作量（逐人逐场首次联络尝试，每次 2 分钟；无回应也计该次工作）">
        {workload && (
          <div className="stat-row">
            <Stat label="待核事实" value={String(workload.total_facts)} />
            <Stat label="回访次数" value={String(workload.attempts)} />
            <Stat label="已用时长(分)" value={String(workload.minutes_spent)} tone="warn" />
            <Stat label="已确认" value={String(workload.confirmed)} tone="ok" />
            <Stat label="未回复(待补)" value={String(workload.unreached)} tone="warn" />
            <Stat label="本人否认" value={String(workload.denied)} />
          </div>
        )}
        <Table
          columns={[
            { key: 'code', label: '场次编号' },
            { key: 'title', label: '场次' },
            { key: 'started_at', label: '开始' },
            { key: 'ended_at', label: '结束' },
            { key: 'duration_minutes', label: '时长(分)' },
            { key: 'verify_checklist', label: '应核内容' },
          ]}
          rows={sessions}
        />
      </Card>

      {detail.map((s) => (
        <Card key={s.session_id} title={`${s.session_code} 逐人回访（确认 ${s.confirmed} / 待补 ${s.unreached + s.awaiting} / 否认 ${s.denied}；已用 ${s.minutes_spent} 分钟）`}>
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>代号</th><th>状态</th><th>已用(分)</th><th>回访备注</th><th>操作</th></tr>
              </thead>
              <tbody>
                {s.frontier.map((f) => (
                  <tr key={f.fact_id}>
                    <td>{f.participant_alias}</td>
                    <td><Badge tone={STATUS_TONE[f.status] ?? 'muted'}>{STATUS_LABEL[f.status] ?? f.status}</Badge></td>
                    <td>{f.minutes_spent}</td>
                    <td>
                      <input className="grow" placeholder="否认必须填理由"
                        value={note[f.fact_id] ?? ''}
                        onChange={(e) => setNote({ ...note, [f.fact_id]: e.target.value })} />
                    </td>
                    <td>
                      <div className="btn-row">
                        <button className="btn small ok" disabled={busyFact === f.fact_id}
                          onClick={() => act(f.fact_id, 'confirmed')}>本人确认本场</button>
                        <button className="btn small warn" disabled={busyFact === f.fact_id}
                          onClick={() => act(f.fact_id, 'unreached')}>未回复（待补）</button>
                        <button className="btn small danger" disabled={busyFact === f.fact_id}
                          onClick={() => act(f.fact_id, 'denied')}>本人否认</button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      ))}
      {msg && <div className="ok-line">{msg}</div>}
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
