"""组合业务指令回执落地：只在拿到确定结果后推进责任与结算。

已生效的接管 (service.status=transferred) 是事实，任何迟到取消记录都不回滚。
退款与网络交接是两条轨道：退款成功不改写任何服务责任。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..enums import BundleServiceStatus
from ..models import (
    BundleExitCase,
    BundleLedgerEntry,
    BundleService,
    HomeBundle,
    NetworkCommand,
)
from .clock import gen_no, now_sim
from .tasks import open_task


def _case(db: Session, cmd: NetworkCommand) -> BundleExitCase | None:
    return db.get(BundleExitCase, cmd.bundle_case_id) if cmd.bundle_case_id else None


def _service(db: Session, cmd: NetworkCommand) -> BundleService | None:
    return db.get(BundleService, cmd.bundle_service_id) if cmd.bundle_service_id else None


def apply_bundle_outcome(db: Session, cmd: NetworkCommand, outcome: dict, ok: bool, ts) -> bool:
    kind = cmd.kind
    if kind == "takeover_service":
        _on_takeover(db, cmd, outcome, ok, ts)
    elif kind == "cancel_main_number":
        _on_cancel_main(db, cmd, outcome, ok, ts)
    elif kind == "collect_deposit":
        _on_collect_deposit(db, cmd, outcome, ok, ts)
    elif kind == "refund_deposit":
        _on_refund(db, cmd, outcome, ok, ts)
    db.flush()
    from .bundle_domain import recompute_case
    case = _case(db, cmd)
    if case is not None:
        recompute_case(db, case)
    db.flush()
    return True


def _takeover_party(db: Session, case: BundleExitCase, service: BundleService) -> int | None:
    from .bundle_domain import required_consents
    consents = required_consents(db, case)
    # 只认“使用人/新持有人”的同意，原持有人自己的退出同意不构成受让方
    for c in consents:
        if c.role == "original_holder":
            continue
        if service.id in (c.covered_service_ids or []) and c.decision == "agreed":
            return c.party_customer_id
    return None


def _on_takeover(db: Session, cmd: NetworkCommand, outcome: dict, ok: bool, ts) -> None:
    case = _case(db, cmd)
    service = _service(db, cmd)
    if case is None or service is None:
        return
    if service.status == BundleServiceStatus.TRANSFERRED.value:
        # 已生效：任何后续（含迟到取消）不得回滚
        return
    if not ok:
        service.status = BundleServiceStatus.TAKEOVER_FAILED.value
        service.last_event = f"接管被拒 {outcome.get('code')}: {outcome.get('message', '')}"
        open_task(db, assignee="clerk", type_="bundle_takeover_retry",
                  title=f"{service.label} 接管被网络拒绝，需处理",
                  detail="已生效的其它服务不回滚；请核对使用人同意与网络条件后重试。",
                  action_hint="retry_takeover")
        return

    new_owner = _takeover_party(db, case, service)
    if new_owner is None:
        service.status = BundleServiceStatus.TAKEOVER_FAILED.value
        service.last_event = "接管回执成功但缺少已同意使用人，拒绝落地（不得擅自转移责任）"
        return

    # 责任真正转移：以网络执行时刻为生效点
    service.current_user_id = new_owner
    service.effective_user_id = new_owner
    service.status = BundleServiceStatus.TRANSFERRED.value
    service.effective_at_sim = ts
    service.last_event = f"网络接管成功，{ts:%Y-%m-%d %H:%M} 起责任转移"
    if service.kind == "main":
        case.main_handled_at_sim = ts
        service.last_event += "（整体受让：保留号码并转给新持有人）"
    _write_responsibility_split(db, case, service, new_owner, ts)


def _write_responsibility_split(db: Session, case: BundleExitCase,
                                service: BundleService, new_owner: int, ts) -> None:
    now = now_sim(db)
    db.add(BundleLedgerEntry(
        bundle_id=case.bundle_id, case_id=case.id, kind="service_resp_before",
        amount=None, status="closed", owner_customer_id=case.original_holder_id,
        service_id=service.id, scope="old", effective_to_sim=ts, memo="生效前由原持有人承担",
        created_at_sim=now,
    ))
    db.add(BundleLedgerEntry(
        bundle_id=case.bundle_id, case_id=case.id, kind="service_resp_after",
        amount=None, status="active", owner_customer_id=new_owner,
        service_id=service.id, scope="new", effective_from_sim=ts, memo="生效后由新使用人承担",
        created_at_sim=now,
    ))


def _on_cancel_main(db: Session, cmd: NetworkCommand, outcome: dict, ok: bool, ts) -> None:
    case = _case(db, cmd)
    service = _service(db, cmd)
    if case is None or service is None:
        return
    if not ok:
        service.last_event = f"主号注销被拒 {outcome.get('code')}: {outcome.get('message', '')}"
        open_task(db, assignee="network", type_="bundle_cancel_retry",
                  title="原主号注销被拒，需处理后重试",
                  detail="B/S 已生效交接不受影响；主号仍未注销，不能提前停止旧账户义务。")
        return
    service.status = BundleServiceStatus.CANCELLED.value
    service.current_user_id = case.original_holder_id  # 注销后不再有新义务人，仅为历史
    service.effective_at_sim = ts
    service.last_event = f"原主号已注销（{ts:%Y-%m-%d %H:%M}），组合优惠终止"
    case.main_cancelled_at_sim = ts
    case.main_handled_at_sim = ts
    db.add(BundleLedgerEntry(
        bundle_id=case.bundle_id, case_id=case.id, kind="service_resp_before",
        amount=None, status="closed", owner_customer_id=case.original_holder_id,
        service_id=service.id, scope="old", effective_to_sim=ts,
        memo="主号注销前义务", created_at_sim=now_sim(db),
    ))


def _on_collect_deposit(db: Session, cmd: NetworkCommand, outcome: dict, ok: bool, ts) -> None:
    case = _case(db, cmd)
    if case is None:
        return
    if not ok:
        open_task(db, assignee="clerk", type_="bundle_collect_deposit",
                  title="新押金收取失败，需重试",
                  detail="未成功收妥新押金前不得退还原押金。",
                  action_hint="collect_deposit")
        return
    payer = case.deposit_payer_id or case.new_holder_id
    amount = int((cmd.request_payload or {}).get("amount", 100))
    # 幂等：同一 case 只记一条 new_deposit
    existing = next((e for e in db.query(BundleLedgerEntry).filter_by(
        case_id=case.id, kind="new_deposit").all() if e.status == "collected"), None)
    if existing is None:
        db.add(BundleLedgerEntry(
            bundle_id=case.bundle_id, case_id=case.id, kind="new_deposit",
            amount=amount, status="collected", owner_customer_id=payer, scope="new",
            related_command_id=cmd.id, memo=f"新持有人押金 {amount} 元（单独收取，不计入旧退款）",
            created_at_sim=now_sim(db), settled_at_sim=ts,
        ))


def _on_refund(db: Session, cmd: NetworkCommand, outcome: dict, ok: bool, ts) -> None:
    case = _case(db, cmd)
    if case is None:
        return
    if not ok:
        open_task(db, assignee="clerk", type_="bundle_refund_retry",
                  title="退款请求被拒，需核对后重试",
                  detail=f"{outcome.get('code')}: {outcome.get('message', '')}")
        return
    amount = int((cmd.request_payload or {}).get("amount", 0))
    existing = next((e for e in db.query(BundleLedgerEntry).filter_by(
        case_id=case.id, kind="refund").all() if e.status == "refunded"), None)
    if existing is None:
        db.add(BundleLedgerEntry(
            bundle_id=case.bundle_id, case_id=case.id, kind="refund",
            amount=amount, status="refunded", owner_customer_id=case.original_holder_id,
            scope="old", related_command_id=cmd.id,
            memo=f"退还原持有人 {amount} 元（预存+押金-已确认欠费）",
            created_at_sim=now_sim(db), settled_at_sim=ts,
        ))
    # 退款 != 网络交接：这里不改写任何服务责任与状态
