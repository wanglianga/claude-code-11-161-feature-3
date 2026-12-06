import React, { useEffect, useState } from 'react'
import { api, useRefresh } from '../api'
import { Card, ErrorLine, Field, Table } from '../components/ui'

/** 隔离登记岗：绑定稳定自然人号与服务范围；执行方视图只有项目代号。 */
export default function RegistrarPage() {
  const { tick, refresh } = useRefresh()
  const [rows, setRows] = useState<any[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [form, setForm] = useState({
    project_id: 1, stable_person_no: `NP-2026-${String(Date.now()).slice(-3)}`,
    participant_alias: '', service_scope: '公益培训·基础班',
  })

  const load = () => {
    void api.get<any[]>('/api/outcomes/beneficiaries/by-alias?project_id=1')
      .then(setRows).catch((e) => setErr(e.message))
  }
  useEffect(load, [tick])

  async function bind() {
    setErr(null); setMsg(null)
    if (!form.participant_alias || !form.stable_person_no) {
      setErr('自然人号与执行方代号均不能为空'); return
    }
    try {
      await api.post('/api/outcomes/beneficiaries', { ...form })
      setMsg('已绑定：自然人号由登记岗保存，执行方与捐方不可见')
      setForm({ ...form, participant_alias: '' })
      refresh(); load()
    } catch (e: any) { setErr(e.message) }
  }

  return (
    <div className="page-grid">
      <Card title="隔离登记岗：绑定稳定自然人号与服务范围（执行方仅见代号）">
        <div className="form-grid">
          <Field label="自然人号（隔离，不下发执行方）">
            <input value={form.stable_person_no}
              onChange={(e) => setForm({ ...form, stable_person_no: e.target.value })} />
          </Field>
          <Field label="执行方代号">
            <input placeholder="如 P06" value={form.participant_alias}
              onChange={(e) => setForm({ ...form, participant_alias: e.target.value })} />
          </Field>
          <Field label="服务范围">
            <input value={form.service_scope}
              onChange={(e) => setForm({ ...form, service_scope: e.target.value })} />
          </Field>
        </div>
        <button className="btn primary" onClick={bind}>绑定受益人</button>
        {msg && <div className="ok-line">{msg}</div>}
        <ErrorLine message={err} />
      </Card>
      <Card title="已绑定代号（本页不展示自然人号，仅登记岗本地可见）">
        <Table
          columns={[
            { key: 'id', label: '#' },
            { key: 'participant_alias', label: '执行方代号' },
            { key: 'service_scope', label: '服务范围' },
          ]}
          rows={rows}
        />
        <p className="sub muted-text">
          执行方导入出席只用代号；自然人与代号的映射由登记岗离线保管，不进捐方视图。
        </p>
      </Card>
    </div>
  )
}
