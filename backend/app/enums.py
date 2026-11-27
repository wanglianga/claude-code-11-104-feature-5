"""集中定义枚举与状态集合（字符串落库，便于阅读与核对）。"""
from enum import StrEnum


class Role(StrEnum):
    CUSTOMER = "customer"
    CLERK = "clerk"          # 营业员
    NETWORK = "network"      # 网络办理员
    ADMIN = "admin"


class Reason(StrEnum):
    NORMAL_UPGRADE = "normal_upgrade"      # 正常换卡/升级，旧卡仍在手中
    TERMINAL_CHANGE = "terminal_change"  # 更换终端，需要兼容配置
    DAMAGED = "damaged"                   # 卡片损坏（旧卡可能不在手/不可用）
    LOST = "lost"                         # 报失：必须先挂失


class Strategy(StrEnum):
    PREPARE_FIRST = "prepare_first"  # 先备新配置再停旧：中断 T+3~T+4
    STOP_FIRST = "stop_first"        # 先停旧再备新：中断 T+1~T+4


class OrderStatus(StrEnum):
    SUBMITTED = "submitted"                       # 客户已提交，待营业受理/核验
    IDENTITY_FAILED = "identity_failed"
    PENDING_ASSIGNMENT = "pending_assignment"     # 身份通过，待分配卡
    CARD_ASSIGNED = "card_assigned"
    PREPARING = "preparing"                       # 配置制作中（2 分钟）
    PREPARE_FAILED = "prepare_failed"             # 新配置被拒/不兼容
    PREPARED = "prepared"                         # 未激活新配置就绪
    LOSS_REPORTING = "loss_reporting"
    LOSS_REPORTED = "loss_reported"               # 已挂失
    STOPPING_OLD = "stopping_old"
    STOP_OLD_UNKNOWN = "stop_old_unknown"         # 停旧指令结果未知
    OLD_STOPPED = "old_stopped"
    ENABLING_NEW = "enabling_new"
    ENABLE_REJECTED = "enable_rejected"           # 例如配置套餐版本过期
    ACTIVE_PENDING_CONFIRM = "active_pending_confirm"
    CONFIRMED = "confirmed"                       # 客户确认新卡实际可用
    SETTLED = "settled"                           # 已结清，流程完成
    CANCELLED = "cancelled"
    EXCHANGE_REQUESTED = "exchange_requested"     # 已启新后的受控退换中
    EXCHANGED = "exchanged"                       # 受控退换办结


# 仍在占用号码、不允许第二人同时办理的状态
OPEN_ORDER_STATUSES = {
    OrderStatus.SUBMITTED,
    OrderStatus.PENDING_ASSIGNMENT,
    OrderStatus.CARD_ASSIGNED,
    OrderStatus.PREPARING,
    OrderStatus.PREPARE_FAILED,
    OrderStatus.PREPARED,
    OrderStatus.LOSS_REPORTING,
    OrderStatus.LOSS_REPORTED,
    OrderStatus.STOPPING_OLD,
    OrderStatus.STOP_OLD_UNKNOWN,
    OrderStatus.OLD_STOPPED,
    OrderStatus.ENABLING_NEW,
    OrderStatus.ENABLE_REJECTED,
    OrderStatus.ACTIVE_PENDING_CONFIRM,
    OrderStatus.CONFIRMED,
    OrderStatus.EXCHANGE_REQUESTED,
}


class CardStatus(StrEnum):
    IN_STOCK = "in_stock"        # 虚构卡库可分配
    RESERVED = "reserved"        # 已分配/预留
    IN_USE = "in_use"            # 对应凭据已激活
    RETIRED = "retired"          # 换卡后旧卡已随旧凭据停用/作废
    RELEASED = "released"        # 异常后释放回库（仍可再分配）
    QUARANTINE = "quarantine"    # 问题卡隔离


class CredentialStatus(StrEnum):
    ACTIVE = "active"                    # 当前有效激活凭据（全局唯一约束）
    PREPARING = "preparing"
    PREPARED = "prepared"                # 制卡完成 = 未激活配置就绪
    PREPARE_REJECTED = "prepare_rejected"
    STOPPED = "stopped"                  # 旧凭据已停用
    LOSS_BLOCKED = "loss_blocked"        # 挂失停用
    RETURNED = "returned"                # 受控退换后停用/退回


class CommandKind(StrEnum):
    REPORT_LOSS = "report_loss"
    PREPARE_PROFILE = "prepare_profile"
    STOP_CREDENTIAL = "stop_credential"
    ENABLE_CREDENTIAL = "enable_credential"
    QUERY_COMMAND = "query_command"
    REFRESH_PROFILE = "refresh_profile"
    # --- 家庭组合业务退出/受让 ---
    TAKEOVER_SERVICE = "takeover_service"          # 单项服务责任转移（2 分钟）
    CANCEL_MAIN_NUMBER = "cancel_main_number"      # 注销原主号（1 分钟）
    COLLECT_DEPOSIT = "collect_deposit"            # 向新持有人收取新押金（1 分钟）
    REFUND_DEPOSIT = "refund_deposit"              # 退还原持有人押金/预存（1 分钟）


BUNDLE_COMMAND_KINDS = {
    CommandKind.TAKEOVER_SERVICE,
    CommandKind.CANCEL_MAIN_NUMBER,
    CommandKind.COLLECT_DEPOSIT,
    CommandKind.REFUND_DEPOSIT,
}


class BundleServiceKind(StrEnum):
    MAIN = "main"                # M 主号
    BROADBAND = "broadband"      # B 宽带
    SECONDARY = "secondary"      # S 家人副号


class BundleServiceStatus(StrEnum):
    ACTIVE = "active"                 # 仍由原持有人承担
    TAKEOVER_PENDING = "takeover_pending"
    TAKEOVER_IN_PROGRESS = "takeover_in_progress"
    TAKEOVER_FAILED = "takeover_failed"   # 接管被网络拒绝，仍由旧人承担
    TRANSFERRED = "transferred"           # 已生效由新使用人承担
    CANCELLED = "cancelled"               # 主号注销等


class BundleExitPath(StrEnum):
    SPLIT = "split"                       # 拆分：家人分别承接 B / S，月费 60
    WHOLE_TRANSFER = "whole_transfer"     # 整体转让：新持有人承接全部，保留组合月费 40


class BundleExitStatus(StrEnum):
    CONSENT_PENDING = "consent_pending"           # 收集同意/核验中
    PLAN_READY = "plan_ready"                     # 依赖检查通过，执行计划已生成
    EXECUTING = "executing"                        # 网络接管执行中
    TAKEOVER_BLOCKED = "takeover_blocked"          # 某服务接管被拒/同意撤回
    SERVICES_READY = "services_ready"              # 全部非主号服务已生效，可注销主号
    MAIN_CANCELLED = "main_cancelled"              # 原主号已注销，旧人退出
    SETTLEMENT_PENDING = "settlement_pending"      # 待收新押金/核实旧费/退款
    FEE_REVIEW_REQUIRED = "fee_review_required"    # 存在金额未确认旧费，保持待核
    REFUND_UNKNOWN = "refund_unknown"              # 退款请求结果未知，须查询原请求
    COMPLETED = "completed"                         # 网络交接 + 新旧结算全部完成
    WITHDRAWN = "withdrawn"                         # 生效前同意撤回，计划作废


class ConsentRole(StrEnum):
    ORIGINAL_HOLDER = "original_holder"    # 原持有人同意退出
    SERVICE_USER = "service_user"          # 拆分路径下逐个服务使用人
    NEW_HOLDER = "new_holder"              # 整体受让新持有人


class ConsentDecision(StrEnum):
    PENDING = "pending"
    AGREED = "agreed"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"


class FeeStatus(StrEnum):
    RECORDED = "recorded"        # 普通记账
    UNCONFIRMED = "unconfirmed"  # 金额未确认，必须待核
    CONFIRMED = "confirmed"
    PAID = "paid"
    REFUNDED = "refunded"
    COLLECTED = "collected"


class BundleRecordType(StrEnum):
    LATE_CANCELLATION = "late_cancellation"        # 已生效后迟到的取消记录
    DUPLICATE_REFUND_RECEIPT = "duplicate_refund_receipt"
    LATE_OLD_CALL_RECORD = "late_old_call_record"  # 旧话单晚到
    REFUND_RESPONSE_LOST = "refund_response_lost"


class CommandStatus(StrEnum):
    QUEUED = "queued"          # 已创建，尚未下发
    SENT = "sent"              # 已发，等待回执
    SUCCEEDED = "succeeded"    # 成功
    REJECTED = "rejected"      # 被网络/适配器拒绝
    UNKNOWN = "unknown"        # 超时且未拿到回执，结果未知


class FaultMode(StrEnum):
    NORMAL = "normal"
    LOSE_RESPONSE = "lose_response"        # 执行成功但回执丢失 -> 未知
    REJECT_INCOMPATIBLE = "reject_incompatible"
    DELAY_RECEIPT = "delay_receipt"        # 回执晚到（按 delay_min 模拟）


class TaskStatus(StrEnum):
    OPEN = "open"
    DONE = "done"
    CANCELLED = "cancelled"


class TaskAssignee(StrEnum):
    CLERK = "clerk"
    NETWORK = "network"
    CUSTOMER = "customer"


class SettlementStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"


class ExchangeStatus(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    COMPLETED = "completed"
    REJECTED = "rejected"
