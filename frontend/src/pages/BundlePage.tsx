import React, { useEffect, useMemo, useState } from 'react'
import { get, post } from '../api'
import { Badge, Empty, runAction, usePoll } from '../ui'
import {
  BUNDLE_STATUS_META, CASE_STATUS_META, SERVICE_STATUS_META,
  CONSENT_ROLE_LABEL, CONSENT_DECISION_META, LEDGER_KIND_LABEL, BUNDLE_CMD_LABEL,
  CMD_STATUS_META, BUNDLE_STEP_LABEL, fmtDT, fmtFull,
} from '../labels'

const TONE = { green: 'green', amber: 'amber', red: 'red', blue: 'blue', teal: 'teal', gray: 'gray' } as const

function Money({ v }: { v: number | null }) {
  if (v === null) return <span className="badge red">待核</span>
  return <b>¥{v}</b>
}

export default function BundlePage({ me }: { me: any }) {
  const isStaff = me?.role !== 'customer'
  const [bundleId, setBundleId] = useState<number | null>(null)
  const [caseId, setCaseId] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)

  const { data: listData, reload: reloadList } = usePoll<{ items: any[] }>(() => get('/bundles'), [], 5000)
  const bundles = listData?.items || []

  useEffect(() => {
    if (bundleId === null && bundles.length) setBundleId(bundles[0].id)
  }, [bundles.length]) // eslint-disable-line

  const { data: detail, reload: reloadDetail } = usePoll<any>(
    () => (bundleId ? get(`/bundles/${bundleId}`) : Promise.resolve(null)), [bundleId], 2500)
  const { data: cdata, reload: reloadCase } = usePoll<any>(
    () => (caseId ? get(`/bundles/cases/${caseId}`) : Promise.resolve(null)), [caseId], 2000)
  const { data: custData } = usePoll<any>(() => get('/bundles/customers'), [], 30000)
  const customers = custData?.items || []

  useEffect(() => {
    if (detail?.active_case_id && caseId === null) setCaseId(detail.active_case_id)
  }, [detail?.active_case_id]) // eslint-disable-line

  const refresh = () => { reloadList(); reloadDetail(); reloadCase() }
  async function run(p: Promise<any>, msg?: string) {
    setBusy(true)
    try { await runAction(p, msg) } catch { /* toast */ } finally { setBusy(false); refresh() }
  }

  // 路径选择表单（所有 hooks 必须在任何 early return 之前声明）
  const [path, setPath] = useState<'split' | 'whole_transfer'>('split')
  const [svcB, setSvcB] = useState<number>(0)
  const [svcS, setSvcS] = useState<number>(0)
  const [newHolder, setNewHolder] = useState<number>(0)
  useEffect(() => {
    if (!svcB && customers.length) {
      const chenXiao = customers.find((c: any) => c.name === '陈晓') || customers[1]
      const chenJing = customers.find((c: any) => c.name === '陈静') || customers[2]
      setSvcB(chenXiao?.id || 0); setSvcS(chenJing?.id || 0)
      setNewHolder(customers.find((c: any) => c.name === '周敏')?.id || 0)
    }
  }, [customers.length]) // eslint-disable-line

  if (!detail) return <div className="panel"><Empty text="加载组合业务中…" /></div>

  const b = detail
  const fs = b.fee_summary || {}
  const cs = cdata
  const caseStatus = cs?.status

  async function createCase() {
    const body: any = { path }
    if (path === 'split') body.service_user_ids = { broadband: svcB, secondary: svcS }
    else body.new_holder_id = newHolder
    const c = await runAction(post(`/bundles/${b.id}/cases`, body), '已创建退出案，请收集受让确认')
    if (c?.id) setCaseId(c.id)
    refresh()
  }

  const dependents = (b.services || []).filter((s: any) => s.status !== 'transferred' && s.status !== 'cancelled')
  const oldHolder = b.original_holder

  return (
    <div>
      <div className="hero-note">
        <b>家庭组合业务退出</b>：M 主号 + B 宽带 + S 家人副号，组合每月 <b>40 元</b>（独立价 B=50、S=10）。
        规则：<b>主号注销后组合优惠终止</b>，但<b>未经使用者同意不得直接关闭 B 或 S</b>。
        两条路径都能让原持有人退出且家人 B/S 持续——
        <b>拆分</b>：家人分别承接 B/S，原主号真正注销、责任分开，家人费用变 60；
        <b>整体转让</b>：新持有人同意后整体承接，保留 40 组合与号码，但须接受全部后续义务并通过核验。
        必须先让 B/S 接管成功，旧账户才停止承担新义务；不能仅改账面持有人。
      </div>

      <div className="panel">
        <div className="panel-title">
          <h3>{b.name} · <span className="mono">{b.contract_no}</span></h3>
          <Badge meta={BUNDLE_STATUS_META} code={b.status} />
          <span className="tiny">原持有人：{oldHolder?.name}（#{oldHolder?.id}）· 组合月费 ¥{b.monthly_fee_bundle}</span>
        </div>
        <div className="grid cols-3">
          {['main', 'broadband', 'secondary'].map((kind) => {
            const s = b.services.find((x: any) => x.kind === kind)
            if (!s) return null
            return (
              <div key={s.id} className="stat">
                <div className="l">{s.label}</div>
                <div style={{ margin: '4px 0' }}><Badge meta={SERVICE_STATUS_META} code={s.status} /></div>
                <div className="tiny">独立价 ¥{s.standalone_fee}/月{kind !== 'main' ? ` · 组合内分摊 ¥${s.bundle_share_fee}` : ''}</div>
                {s.effective_user_id && <div className="tiny">生效使用人 #{s.effective_user_id} · {fmtDT(s.effective_at_sim)}</div>}
                {s.last_event && <div className="tiny" style={{ marginTop: 4 }}>{s.last_event}</div>}
              </div>
            )
          })}
        </div>
      </div>

      {/* 仍依赖旧人的服务 */}
      <div className="panel">
        <div className="panel-title"><h3>仍依赖原持有人的服务</h3>
          <span className="sub">这些服务在交接成功前仍挂在旧账户；不能仅改账面持有人</span></div>
        {dependents.length === 0 ? (
          <div className="alert green">全部服务已完成交接，原持有人可退出。</div>
        ) : (
          <div className="grid cols-3">
            {dependents.map((s: any) => (
              <div key={s.id} className="alert amber" style={{ margin: 0 }}>
                <b>{s.label}</b>
                <Badge meta={SERVICE_STATUS_META} code={s.status} />
                <div className="tiny">当前仍由 {oldHolder?.name} 承担；未经使用人同意不得关闭。</div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 费用总览 */}
      <div className="panel">
        <div className="panel-title"><h3>新旧费用</h3>
          <span className="sub">旧账按实际生效前后责任划分；新押金单列，不计入旧用户退款</span></div>
        <div className="grid cols-4">
          <div className="stat"><div className="l">旧组合月费</div><div className="v">¥{fs.old_monthly_fee}</div></div>
          <div className="stat"><div className="l">新持有人月费</div><div className="v">¥{fs.new_monthly_fee}</div>
            <div className="tiny">{fs.bundle_retained ? '保留组合 40' : '拆分后独立计费'}</div></div>
          <div className="stat"><div className="l">应退原持有人</div><div className="v"><Money v={fs.refund_due} /></div>
            <div className="tiny">预存 {fs.prepaid} + 押金 {fs.old_deposit} - 已确认欠费 {fs.confirmed_arrears}</div></div>
          <div className="stat"><div className="l">新押金（另缴）</div><div className="v">¥{fs.new_deposit_due}</div>
            <div className="tiny">{fs.new_deposit_collected ? '已收妥 ¥' + fs.new_deposit_amount : '未收取'}</div></div>
        </div>
        {fs.must_review && (
          <div className="alert red">
            存在金额未确认的旧费，保持<b>待核</b>，不能填 0 强行结清：
            {fs.unconfirmed_arrears?.map((u: any) => <span key={u.id}> #{u.id} {u.memo}</span>)}
          </div>
        )}
        {fs.refund_paid && <div className="alert green">已退还原持有人 ¥{fs.refund_amount}（{fmtDT(fs.refund_at_sim)}）；新押金 ¥{fs.new_deposit_amount} 不计入其中。</div>}
        <div className="tiny" style={{ marginTop: 8 }}>新持有人不会看到旧用户话单，也不会自动承担未同意的旧债（{fs.new_holder_old_debt === 0 ? '旧债承担 ¥0' : ''}）。</div>

        <div style={{ marginTop: 12 }}>
          <div className="tiny" style={{ marginBottom: 4 }}>已生效责任（按实际生效时刻划分）</div>
          <table className="tbl">
            <thead><tr><th>服务</th><th>状态</th><th>生效前责任方</th><th>生效后责任方</th><th>生效时刻</th><th>费用（前→后）</th></tr></thead>
            <tbody>
              {(fs.responsibilities || []).map((r: any) => (
                <tr key={r.service_id}>
                  <td className="tiny">{r.label}</td>
                  <td><Badge meta={SERVICE_STATUS_META} code={r.status} /></td>
                  <td className="tiny">{r.before_owner_name || '原持有人'}（#{r.before_owner_id}）</td>
                  <td className="tiny">{r.after_owner_id ? `新使用人 #${r.after_owner_id}` : '未生效·仍由原持有人'}</td>
                  <td className="num tiny">{r.effective_at_sim ? fmtFull(r.effective_at_sim) : '—'}</td>
                  <td className="tiny">¥{r.before_fee} → ¥{r.after_fee}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* 建案 */}
      {!cs && isStaff && (
        <div className="panel">
          <div className="panel-title"><h3>发起退出案</h3><span className="sub">先取得同意，再由后端做依赖检查与执行计划</span></div>
          <label className="field"><span>退出路径</span>
            <div className="grid cols-2">
              <button type="button" className="list-item" style={{ outline: path === 'split' ? '2px solid var(--brand)' : undefined }}
                onClick={() => setPath('split')}>
                <b>{BUNDLE_STEP_LABEL.split}</b>
                <div className="tiny">原主号真正注销、责任分开；B 与 S 分别交给不同家人。家人月费合计变 60。</div>
              </button>
              <button type="button" className="list-item" style={{ outline: path === 'whole_transfer' ? '2px solid var(--brand)' : undefined }}
                onClick={() => setPath('whole_transfer')}>
                <b>{BUNDLE_STEP_LABEL.whole_transfer}</b>
                <div className="tiny">保留 40 组合与号码；新持有人须接受所有后续义务并通过核验。<b>受让范围必须覆盖全部服务</b>，不能只挑便宜项。</div>
              </button>
            </div>
          </label>
          {path === 'split' ? (
            <div className="form-row">
              <label className="field"><span>B 宽带承接人</span>
                <select value={svcB} onChange={(e) => setSvcB(+e.target.value)}>
                  {customers.map((c: any) => <option key={c.id} value={c.id}>#{c.id} {c.name}</option>)}
                </select></label>
              <label className="field"><span>S 副号承接人</span>
                <select value={svcS} onChange={(e) => setSvcS(+e.target.value)}>
                  {customers.map((c: any) => <option key={c.id} value={c.id}>#{c.id} {c.name}</option>)}
                </select></label>
            </div>
          ) : (
            <label className="field"><span>整体受让新持有人</span>
              <select value={newHolder} onChange={(e) => setNewHolder(+e.target.value)}>
                {customers.map((c: any) => <option key={c.id} value={c.id}>#{c.id} {c.name}</option>)}
              </select></label>
          )}
          <button className="btn primary" disabled={busy} onClick={createCase}>创建退出案并收集确认</button>
        </div>
      )}

      {cs && (
        <CaseView cs={cs} detail={detail} me={me} customers={customers}
          run={run} busy={busy} caseStatus={caseStatus} reloadCase={reloadCase} />
      )}

      {/* 所有历史退出案 */}
      {b.cases?.length > 0 && (
        <div className="panel">
          <div className="panel-title"><h3>历史退出案</h3></div>
          <table className="tbl">
            <thead><tr><th>案号</th><th>路径</th><th>状态</th><th>创建</th><th></th></tr></thead>
            <tbody>
              {b.cases.map((c: any) => (
                <tr key={c.id} className="clickable" onClick={() => setCaseId(c.id)}>
                  <td className="mono tiny">{c.case_no}</td>
                  <td className="tiny">{BUNDLE_STEP_LABEL[c.path]?.split('：')[0] || c.path}</td>
                  <td><Badge meta={CASE_STATUS_META} code={c.status} /></td>
                  <td className="num tiny">{fmtDT(c.created_at_sim)}</td>
                  <td>{caseId === c.id ? <span className="badge blue">查看中</span> : <button className="btn sm">查看</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function CaseView({ cs, detail, me, customers, run, busy, caseStatus, reloadCase }: any) {
  const can = (...roles: string[]) => me?.role === 'admin' || roles.includes(me?.role)
  const isCustomer = me?.role === 'customer'
  const [newHolderIdNo, setNewHolderIdNo] = useState('')
  const dep = cs.dependency_report || {}
  const plan = cs.plan || {}
  const fs = cs.fee_summary || {}
  const unknownRefund = cs.commands?.find((c: any) => c.kind === 'refund_deposit' && c.status === 'unknown')
  const [feeReviewAmount, setFeeReviewAmount] = useState<Record<number, string>>({})

  const myConsents = (cs.consents || []).filter((c: any) =>
    !isCustomer || c.party_customer_id === me.customer_id)

  return (
    <div>
      <div className="panel">
        <div className="panel-title">
          <h3 className="mono">{cs.case_no}</h3>
          <Badge meta={CASE_STATUS_META} code={cs.status} />
          <span className="tiny">{BUNDLE_STEP_LABEL[cs.path]}</span>
          <div className="right">
            {unknownRefund && can('network') && (
              <button className="btn red" disabled={busy}
                onClick={() => run(post(`/bundles/cases/${cs.id}/query-refund`, { command_id: unknownRefund.id }), '已查询原退款请求')}>
                退款结果未知·查询原请求
              </button>
            )}
          </div>
        </div>

        <div className={`alert ${cs.status === 'completed' ? 'green' : cs.status === 'takeover_blocked' || cs.status === 'fee_review_required' || cs.status === 'refund_unknown' ? 'red' : 'blue'}`}>
          <b>下一步：</b>
          {(cs.next_steps || []).map((s: any, i: number) => (
            <div key={i} className="tiny" style={{ marginTop: 2 }}>
              [{s.role === 'clerk' ? '营业' : s.role === 'network' ? '网络' : s.role === 'customer' ? '客户' : '受理'}] {s.action}：{s.detail}
            </div>
          ))}
        </div>
      </div>

      {/* 受让确认 */}
      <div className="panel">
        <div className="panel-title"><h3>受让确认（须逐项取得同意）</h3>
          <span className="sub">撤销仅在网络生效前有效；已生效接管不可回滚</span></div>
        {myConsents.length === 0 && <Empty text="无与本人相关的确认" />}
        {myConsents.map((c: any) => {
          const eff = (c.covered_service_ids || []).some((sid: number) => {
            const svc = cs.services.find((s: any) => s.id === sid)
            return svc && svc.effective_at_sim && svc.status === 'transferred'
          })
          return (
            <div key={c.id} className="list-item" style={{ cursor: 'default' }}>
              <div className="row1">
                <b style={{ fontSize: 13 }}>{CONSENT_ROLE_LABEL[c.role] || c.role}</b>
                <Badge meta={CONSENT_DECISION_META} code={c.decision} />
                <span className="tiny" style={{ marginLeft: 'auto' }}>
                  {c.party?.name}（#{c.party_customer_id}）· 覆盖服务 {c.covered_service_ids?.join(',')}
                </span>
              </div>
              <div className="tiny">{c.note}</div>
              {(c.decision === 'pending' || c.decision === 'agreed') && (
                <div className="right-actions" style={{ marginTop: 6 }}>
                  {c.decision === 'pending' && (
                    <button className="btn sm primary" disabled={busy}
                      onClick={() => run(post(`/bundles/cases/${cs.id}/consents/sign`, { consent_id: c.id, agree: true }), '已签署同意')}>
                      签署受让同意
                    </button>
                  )}
                  {c.decision === 'pending' && can('clerk') && (
                    <button className="btn sm red" disabled={busy}
                      onClick={() => run(post(`/bundles/cases/${cs.id}/consents/sign`, { consent_id: c.id, agree: false }), '已记录拒绝')}>
                      记录拒绝
                    </button>
                  )}
                  <button className="btn sm" disabled={busy || eff}
                    title={eff ? '已生效接管不可撤回' : ''}
                    onClick={() => run(post(`/bundles/cases/${cs.id}/consents/withdraw`, { consent_id: c.id }), '已撤回确认')}>
                    撤回确认{eff ? '（已生效·不可撤回）' : ''}
                  </button>
                </div>
              )}
            </div>
          )
        })}
      </div>

      {/* 整体受让核验 */}
      {cs.path === 'whole_transfer' && (
        <div className="panel">
          <div className="panel-title"><h3>新持有人核验与受让范围</h3>
            <span className="sub">整体受让必须覆盖全部服务，不能只承接部分却保留 40 元组合价</span></div>
          <div className="alert blue">
            新持有人：{cs.new_holder?.name}（#{cs.new_holder_id}）·
            {cs.verified_new_holder ? <span className="badge green">已核验通过</span> : <span className="badge amber">未核验</span>}
            <div className="tiny">覆盖服务：{cs.consents.find((c: any) => c.role === 'new_holder')?.covered_service_ids?.join(',') || '—'}（应等于全部 M/B/S）</div>
          </div>
          {!cs.verified_new_holder && can('clerk', 'customer') && (
            <div className="right-actions">
              <input style={{ width: 260 }} placeholder="填入新持有人开户证件号"
                value={newHolderIdNo || cs.new_holder?.id_number || ''}
                onChange={(e) => setNewHolderIdNo(e.target.value)} />
              <button className="btn primary" disabled={busy}
                onClick={() => run(post(`/bundles/cases/${cs.id}/verify-new-holder`, { id_number: newHolderIdNo || cs.new_holder?.id_number }), '核验完成')}>
                提交新持有人核验
              </button>
              <span className="tiny">演练证件号 {cs.new_holder?.id_number}</span>
            </div>
          )}
        </div>
      )}

      {/* 依赖检查与执行 */}
      <div className="panel">
        <div className="panel-title"><h3>依赖检查与网络执行计划</h3>
          <span className="sub">主号最后：B/S 未接管前注销主号会把家人一起停掉</span></div>
        {dep.ok !== undefined && (
          <div className={`alert ${dep.ok ? 'green' : 'red'}`}>
            依赖检查：{dep.ok ? '通过' : '未通过'}
            {dep.blocking?.length > 0 && (
              <div className="tiny">阻断：{dep.blocking.map((x: any) => `${x.label}（${x.reason}）`).join('；')}</div>
            )}
            <div className="tiny">{dep.rule}</div>
          </div>
        )}
        {plan.steps?.length > 0 && (
          <>
            <div className="tiny" style={{ marginBottom: 6 }}>执行计划（共 {plan.total_min} 模拟分钟，主号最后）：</div>
            <table className="tbl">
              <thead><tr><th>步骤</th><th>动作</th><th>服务</th><th>指令类型</th><th>模拟窗口</th></tr></thead>
              <tbody>
                {plan.steps.map((s: any, i: number) => (
                  <tr key={i}>
                    <td>{i + 1}</td>
                    <td>{s.label}</td>
                    <td className="tiny">{s.service_kind}</td>
                    <td className="tiny">{BUNDLE_CMD_LABEL[s.command_kind] || s.command_kind}</td>
                    <td className="num tiny">T+{s.start_min}~T+{s.end_min}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
        {can('clerk') && !['completed', 'withdrawn'].includes(cs.status) && (
          <div className="right-actions" style={{ marginTop: 10 }}>
            <button className="btn" disabled={busy}
              onClick={() => run(post(`/bundles/cases/${cs.id}/dependency-check`), '依赖检查完成')}>
              运行依赖检查 / 生成计划
            </button>
            {can('network') && plan.steps?.length > 0 && (
              <button className="btn primary" disabled={busy}
                onClick={() => run(post(`/bundles/cases/${cs.id}/execute`, {}), '已按计划下发网络接管（推进模拟钟见回执）')}>
                执行网络接管计划
              </button>
            )}
            {cs.path === 'split' && can('network') && !['completed', 'withdrawn'].includes(cs.status) && (
              <>
                <button className="btn sm" disabled={busy}
                  onClick={() => run(post(`/bundles/cases/${cs.id}/execute`, { service_kind: 'broadband' }), '已下发宽带接管')}>单独接管 B</button>
                <button className="btn sm" disabled={busy}
                  onClick={() => run(post(`/bundles/cases/${cs.id}/execute`, { service_kind: 'secondary' }), '已下发副号接管')}>单独接管 S</button>
                <button className="btn sm" disabled={busy}
                  onClick={() => run(post(`/bundles/cases/${cs.id}/execute`, { service_kind: 'main' }), '已下发主号处理')}>处理主号（最后）</button>
              </>
            )}
          </div>
        )}
      </div>

      {/* 结算 */}
      <div className="panel">
        <div className="panel-title"><h3>受让后收费与旧账户结清</h3>
          <span className="sub">必须先成功收新押金 100，之后才退旧押金；退款完成 ≠ 网络已交接</span></div>
        <div className={`alert ${fs.must_review ? 'red' : 'amber'}`}>
          应退原持有人：<Money v={fs.refund_due} />
          {' '}· 新押金（另缴）：¥{fs.new_deposit_due}{fs.new_deposit_collected ? '（已收妥）' : '（未收）'}
          {fs.must_review && <div className="tiny">存在未确认旧费，必须保持待核，不能填 0 结清。</div>}
        </div>
        {fs.must_review && can('clerk') && (
          <div style={{ margin: '8px 0' }}>
            {(fs.unconfirmed_arrears || []).map((u: any) => (
              <div key={u.id} className="right-actions" style={{ marginBottom: 6 }}>
                <span className="tiny">待核费用 #{u.id}：{u.memo}</span>
                <input style={{ width: 120 }} type="number" placeholder="核实金额"
                  value={feeReviewAmount[u.id] || ''} onChange={(e) => setFeeReviewAmount({ ...feeReviewAmount, [u.id]: e.target.value })} />
                <button className="btn sm" disabled={busy || !feeReviewAmount[u.id]}
                  onClick={() => run(post(`/bundles/cases/${cs.id}/confirm-fee`, { entry_id: u.id, amount: +feeReviewAmount[u.id] }), '已核实旧费金额')}>
                  核实金额
                </button>
              </div>
            ))}
          </div>
        )}
        {can('clerk') && (
          <div className="right-actions">
            <button className="btn" disabled={busy || fs.must_review || fs.new_deposit_collected}
              onClick={() => run(post(`/bundles/cases/${cs.id}/collect-deposit`, {}), '已下发收取新押金')}>
              收取新押金 ¥{fs.new_deposit_due}
            </button>
            <button className="btn green" disabled={busy || fs.must_review || !fs.new_deposit_collected || fs.refund_paid || !cs.main_cancelled_at_sim && !fs.responsibilities?.every((r: any) => r.effective_at_sim)}
              title={!fs.new_deposit_collected ? '需先成功收取新押金' : ''}
              onClick={() => run(post(`/bundles/cases/${cs.id}/refund`, {}), '已下发退还原押金')}>
              退还旧押金/预存 ¥{fs.refund_due === null ? '待核' : fs.refund_due}
            </button>
          </div>
        )}

        {/* 台账 */}
        <div style={{ marginTop: 12 }}>
          <div className="tiny" style={{ marginBottom: 4 }}>费用台账（新旧按实际生效责任划分）</div>
          <table className="tbl">
            <thead><tr><th>类型</th><th>金额</th><th>状态</th><th>责任方</th><th>范围</th><th>备注</th></tr></thead>
            <tbody>
              {(cs.ledger || []).map((e: any) => (
                <tr key={e.id}>
                  <td className="tiny">{LEDGER_KIND_LABEL[e.kind] || e.kind}</td>
                  <td className="num">{e.amount === null ? <span className="badge gray">未确认</span> : `¥${e.amount}`}</td>
                  <td><span className="badge gray">{e.status}</span></td>
                  <td className="tiny">#{e.owner_customer_id || '—'}</td>
                  <td className="tiny">{e.scope}</td>
                  <td className="tiny">{e.memo}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* 话单可见性 */}
      <div className="panel">
        <div className="panel-title"><h3>话单（旧话单不转给新持有人）</h3>
          <span className="sub">仅本人可见；新持有人看不到旧用户话单，旧话单晚到也不会转交</span></div>
        {(cs.calls || []).length === 0 ? <Empty text="无可见话单" /> : (
          <table className="tbl">
            <thead><tr><th>主叫</th><th>被叫</th><th>开始</th><th>时长</th><th>可见</th><th>说明</th></tr></thead>
            <tbody>
              {(cs.calls || []).map((r: any) => (
                <tr key={r.id}>
                  <td className="mono tiny">{r.caller_no}</td>
                  <td className="mono tiny">{r.callee_no}</td>
                  <td className="num tiny">{fmtDT(r.started_at_sim)}</td>
                  <td className="num tiny">{r.duration_sec}s</td>
                  <td className="tiny">客户 #{r.visible_to_customer_id}</td>
                  <td className="tiny">{r.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* 指令 */}
      <div className="panel">
        <div className="panel-title"><h3>网络指令与回执</h3><span className="sub">预计 vs 实际；结果未知须查询原请求</span></div>
        {cs.commands?.length === 0 && <Empty text="尚未下发指令" />}
        {cs.commands?.length > 0 && (
          <table className="tbl">
            <thead><tr><th>指令号</th><th>类型</th><th>状态</th><th>服务</th><th>下发</th><th>预计完成</th><th>响应</th></tr></thead>
            <tbody>
              {cs.commands.map((c: any) => (
                <tr key={c.id}>
                  <td className="mono tiny">{c.command_no}</td>
                  <td className="tiny">{BUNDLE_CMD_LABEL[c.kind] || c.kind}{c.relates_to_id ? '（查询原请求）' : ''}</td>
                  <td><Badge meta={CMD_STATUS_META} code={c.status} /></td>
                  <td className="tiny">{c.bundle_service_id || '—'}</td>
                  <td className="num tiny">{fmtDT(c.sent_at_sim)}</td>
                  <td className="num tiny">{fmtDT(c.estimated_complete_at_sim)}</td>
                  <td className="tiny"><b>{c.response_code || ''}</b> {c.response_message || ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* 场景注入 */}
      {can('clerk') && (
        <ScenarioInjector cs={cs} run={run} busy={busy} />
      )}
    </div>
  )
}

function ScenarioInjector({ cs, run, busy }: any) {
  const [customFee, setCustomFee] = useState('')
  return (
    <div className="panel">
      <div className="panel-title"><h3>演练场景注入</h3>
        <span className="sub">家人只同意 B、接管中一项拒绝、签署后撤回、迟到取消、旧话单晚到、退款丢失/重复回执、未确认旧费</span></div>
      <div className="right-actions">
        <button className="btn sm red" disabled={busy}
          onClick={() => run(post(`/bundles/cases/${cs.id}/faults`, { flags: { takeover_reject_service_id: 3 } }), '已注入：接管 S 将被网络拒绝')}>
          注入：S 接管被拒
        </button>
        <button className="btn sm" disabled={busy}
          onClick={() => run(post(`/bundles/cases/${cs.id}/faults`, { flags: {} }), '已清除故障注入')}>
          清除故障
        </button>
        <button className="btn sm" disabled={busy}
          onClick={() => run(post(`/bundles/cases/${cs.id}/faults`, { flags: { refund_lose_response: true } }), '已注入：退款响应丢失')}>
          注入：退款响应丢失
        </button>
      </div>
      <div className="right-actions" style={{ marginTop: 8 }}>
        <button className="btn sm" disabled={busy}
          onClick={() => run(post(`/bundles/cases/${cs.id}/schedule`, { kind: 'late_cancellation', service_kind: 'broadband', delay_min: 2 }), '已编排 2 分钟后宽带迟到取消记录')}>
          编排：宽带迟到取消记录（2 分后）
        </button>
        <button className="btn sm" disabled={busy}
          onClick={() => run(post(`/bundles/cases/${cs.id}/schedule`, { kind: 'late_old_call_record', service_kind: 'main', delay_min: 1 }), '已编排 1 分钟后旧话单晚到')}>
          编排：旧话单晚到（1 分后）
        </button>
        <button className="btn sm" disabled={busy}
          onClick={() => run(post(`/bundles/cases/${cs.id}/schedule`, { kind: 'duplicate_refund_receipt', delay_min: 1 }), '已编排 1 分钟后重复退款回执')}>
          编排：重复退款回执（1 分后）
        </button>
      </div>
      <div className="right-actions" style={{ marginTop: 8 }}>
        <input style={{ width: 240 }} placeholder="未确认旧费备注" value={customFee} onChange={(e) => setCustomFee(e.target.value)} />
        <button className="btn sm amber" disabled={busy}
          onClick={() => run(post(`/bundles/cases/${cs.id}/add-unconfirmed-fee`, { amount: null, memo: customFee || '争议旧费（金额未确认）' }), '已新增未确认旧费（保持待核）').then(() => setCustomFee(''))}>
          新增：未确认旧费
        </button>
      </div>
      {cs.scheduled_actions?.length > 0 && (
        <div className="tiny" style={{ marginTop: 8 }}>
          已编排：{cs.scheduled_actions.map((s: any) => `${s.kind}(到期 ${fmtDT(s.due_at_sim)}${s.delivered ? (s.applied ? '·已应用' : '·已忽略:' + (s.ignore_reason || '')) : ''})`).join('；')}
        </div>
      )}
    </div>
  )
}
