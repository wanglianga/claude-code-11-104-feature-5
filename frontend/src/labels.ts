// 状态/类型 -> 中文文案与语义色
export const STATUS_META: Record<string, { label: string; tone: string }> = {
  submitted: { label: '已提交', tone: 'gray' },
  identity_failed: { label: '身份核验失败', tone: 'red' },
  pending_assignment: { label: '待分配新卡', tone: 'amber' },
  card_assigned: { label: '已分配卡', tone: 'blue' },
  preparing: { label: '配置准备中', tone: 'blue' },
  prepare_failed: { label: '准备失败/不兼容', tone: 'red' },
  prepared: { label: '新配置就绪(未激活)', tone: 'teal' },
  loss_reporting: { label: '挂失处理中', tone: 'amber' },
  loss_reported: { label: '已挂失', tone: 'amber' },
  stopping_old: { label: '停旧处理中', tone: 'blue' },
  stop_old_unknown: { label: '停旧结果未知', tone: 'red' },
  old_stopped: { label: '旧卡已停用', tone: 'amber' },
  enabling_new: { label: '启新处理中', tone: 'blue' },
  enable_rejected: { label: '启用被拒·待刷新配置', tone: 'red' },
  active_pending_confirm: { label: '新卡已激活·待客户确认', tone: 'teal' },
  confirmed: { label: '客户已确认可用', tone: 'teal' },
  settled: { label: '已结清办结', tone: 'green' },
  cancelled: { label: '已取消', tone: 'gray' },
  exchange_requested: { label: '受控退换中', tone: 'amber' },
  exchanged: { label: '已受控退换', tone: 'gray' },
}

export const CMD_STATUS_META: Record<string, { label: string; tone: string }> = {
  queued: { label: '排队中', tone: 'gray' },
  sent: { label: '已发·待回执', tone: 'blue' },
  succeeded: { label: '成功', tone: 'green' },
  rejected: { label: '拒绝', tone: 'red' },
  unknown: { label: '结果未知', tone: 'red' },
}

export const KIND_LABEL: Record<string, string> = {
  report_loss: '挂失',
  prepare_profile: '准备配置(2分钟)',
  stop_credential: '停旧凭据(1分钟)',
  enable_credential: '启用新凭据(1分钟)',
  query_command: '查询原指令',
  refresh_profile: '刷新配置',
}

export const REASON_LABEL: Record<string, string> = {
  normal_upgrade: '正常升级换卡（旧卡在手）',
  terminal_change: '更换终端/不兼容',
  damaged: '卡片损坏',
  lost: '客户报失（必须先挂失）',
}

export const STRATEGY_LABEL: Record<string, string> = {
  prepare_first: '先备新后停旧（中断 T+3~T+4）',
  stop_first: '先停旧后备新（中断 T+1~T+4）',
}

export const CARD_STATUS_META: Record<string, { label: string; tone: string }> = {
  in_stock: { label: '在库', tone: 'green' },
  reserved: { label: '已预留', tone: 'blue' },
  in_use: { label: '在用', tone: 'teal' },
  retired: { label: '旧卡已退役', tone: 'gray' },
  released: { label: '已释放', tone: 'gray' },
  quarantine: { label: '隔离/退换', tone: 'red' },
}

export const CRED_STATUS_META: Record<string, { label: string; tone: string }> = {
  active: { label: '当前有效', tone: 'green' },
  preparing: { label: '制作中', tone: 'blue' },
  prepared: { label: '未激活就绪', tone: 'teal' },
  prepare_rejected: { label: '制作被拒', tone: 'red' },
  stopped: { label: '已停用', tone: 'gray' },
  loss_blocked: { label: '挂失停用', tone: 'red' },
  returned: { label: '退换退回', tone: 'gray' },
}

export const TASK_ASSIGNEE_LABEL: Record<string, string> = {
  clerk: '营业员',
  network: '网络办理员',
  customer: '客户',
}

export function fmtDT(s?: string | null): string {
  if (!s) return '—'
  return s.replace('T', ' ').slice(5, 16)
}
export function fmtFull(s?: string | null): string {
  if (!s) return '—'
  return s.replace('T', ' ').slice(0, 16)
}

// ---------------------------------------------------------------- 家庭组合业务
export const BUNDLE_STATUS_META: Record<string, { label: string; tone: string }> = {
  active: { label: '在服务', tone: 'green' },
  exiting: { label: '退出中', tone: 'amber' },
  closed: { label: '已关闭', tone: 'gray' },
}

export const CASE_STATUS_META: Record<string, { label: string; tone: string }> = {
  consent_pending: { label: '待受让确认', tone: 'amber' },
  plan_ready: { label: '计划就绪', tone: 'blue' },
  executing: { label: '网络执行中', tone: 'blue' },
  takeover_blocked: { label: '接管受阻', tone: 'red' },
  services_ready: { label: '服务已交接·待处理主号', tone: 'teal' },
  main_cancelled: { label: '主号已注销', tone: 'teal' },
  settlement_pending: { label: '待结算', tone: 'amber' },
  fee_review_required: { label: '旧费待核', tone: 'red' },
  refund_unknown: { label: '退款结果未知', tone: 'red' },
  completed: { label: '已办结', tone: 'green' },
  withdrawn: { label: '已撤回', tone: 'gray' },
}

export const SERVICE_STATUS_META: Record<string, { label: string; tone: string }> = {
  active: { label: '仍由原持有人承担', tone: 'amber' },
  takeover_pending: { label: '待接管', tone: 'gray' },
  takeover_in_progress: { label: '接管处理中', tone: 'blue' },
  takeover_failed: { label: '接管被拒', tone: 'red' },
  transferred: { label: '已生效·责任已转移', tone: 'green' },
  cancelled: { label: '已注销', tone: 'gray' },
}

export const CONSENT_ROLE_LABEL: Record<string, string> = {
  original_holder: '原持有人退出同意',
  service_user: '服务使用人受让',
  new_holder: '整体受让新持有人',
}

export const CONSENT_DECISION_META: Record<string, { label: string; tone: string }> = {
  pending: { label: '待签署', tone: 'amber' },
  agreed: { label: '已签署同意', tone: 'green' },
  declined: { label: '已拒绝', tone: 'red' },
  withdrawn: { label: '已撤回', tone: 'gray' },
}

export const BUNDLE_STEP_LABEL: Record<string, string> = {
  split: '拆分：家人分别承接 B / S（月费 60）',
  whole_transfer: '整体转让：新持有人承接组合（保留 40 与号码）',
}

export const LEDGER_KIND_LABEL: Record<string, string> = {
  prepaid: '预存',
  deposit: '可退押金',
  arrears: '欠费',
  new_deposit: '新押金（新持有人另缴）',
  refund: '退还原持有人',
  service_resp_before: '生效前责任（原持有人）',
  service_resp_after: '生效后责任（新使用人）',
}

export const BUNDLE_CMD_LABEL: Record<string, string> = {
  takeover_service: '接管服务(2分钟)',
  cancel_main_number: '注销原主号(1分钟)',
  collect_deposit: '收取新押金(1分钟)',
  refund_deposit: '退还原押金(1分钟)',
}
