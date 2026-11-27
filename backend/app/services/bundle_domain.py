"""家庭组合业务退出的领域规则（纯计算，不直接下发指令）。

核心不变量：
1. 主号(M)最后一个处理：在 B/S 未接管前注销主号会把家人一起停掉 -> 依赖检查阻断。
2. 未经使用者同意不得关闭 B 或 S：每个服务的接管都要求其覆盖同意为 agreed。
3. 整体受让必须覆盖全部服务并通过新持有人核验，不能按页面便宜就跳过受让范围。
4. 新旧费用按“实际生效时刻”划分：生效前由原持有人承担，生效后由新使用人承担。
5. 旧押金退款 = 预存 80 + 押金 100 - 已确认欠费 30 = 150；新押金 100 单独收取，不计入旧退款。
6. 存在金额未确认的旧费时必须待核，不得填 0 结清。
7. 网络交接与退款是两件事：退款完成不代表服务已全部交接。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..enums import (
    BundleExitPath,
    BundleExitStatus,
    BundleServiceKind,
    BundleServiceStatus,
    ConsentDecision,
    ConsentRole,
)
from ..models import (
    BundleConsent,
    BundleLedgerEntry,
    BundleService,
    HomeBundle,
    NetworkCommand,
)
from .clock import now_sim

# 合同固定金额（虚构合同快照，单位：元）
DEFAULT_CONTRACT = {
    "bundle_monthly_fee": 40,
    "standalone_broadband": 50,
    "standalone_secondary": 10,
    "deposit_amount": 100,       # 新持有人须另缴的新押金
    "prepaid_amount": 80,        # 原账户预存
    "old_deposit_amount": 100,   # 原账户可退押金
    "confirmed_arrears": 30,     # 已确认欠费
}


def handed_over(service: BundleService) -> bool:
    return service.status in (BundleServiceStatus.TRANSFERRED.value,
                              BundleServiceStatus.CANCELLED.value)


def main_action_for(case) -> tuple[str, str]:
    """返回主号步骤的 (动作标签, 指令种类)。

    拆分：主号真正注销 -> cancel_main_number。
    整体转让：主号随组合一并保留并转给新持有人 -> takeover_service。
    """
    if case.path == BundleExitPath.SPLIT.value:
        return "注销原主号", "cancel_main_number"
    return "接管主号（保留号码）", "takeover_service"


def is_effective(service: BundleService) -> bool:
    return service.effective_at_sim is not None and service.status == BundleServiceStatus.TRANSFERRED.value


def _consent_for_service(consents: list[BundleConsent], service_id: int) -> BundleConsent | None:
    for c in consents:
        if c.service_id == service_id:
            return c
    # 整体受让：新持有人同意覆盖全部服务
    for c in consents:
        if service_id in (c.covered_service_ids or []):
            return c
    return None


def required_consents(db: Session, case) -> list[BundleConsent]:
    return db.execute(
        select(BundleConsent).where(BundleConsent.case_id == case.id).order_by(BundleConsent.id)
    ).scalars().all()


def consent_block_reason(consents: list[BundleConsent], service_id: int) -> str | None:
    """返回阻断该服务接管的原因（无同意/已拒绝/已撤回）。"""
    c = _consent_for_service(consents, service_id)
    if c is None:
        return "缺少受让确认"
    if c.decision == ConsentDecision.PENDING.value:
        return "等待签署受让确认"
    if c.decision == ConsentDecision.DECLINED.value:
        return "使用人已拒绝受让"
    if c.decision == ConsentDecision.WITHDRAWN.value:
        return "受让确认已撤回"
    return None


def bundle_commands(db: Session, case_id: int) -> list[NetworkCommand]:
    return db.execute(
        select(NetworkCommand).where(NetworkCommand.bundle_case_id == case_id)
        .order_by(NetworkCommand.id)
    ).scalars().all()


def has_inflight(commands: list[NetworkCommand]) -> bool:
    return any(c.status in ("sent", "unknown") for c in commands if c.kind in (
        "takeover_service", "cancel_main_number", "collect_deposit", "refund_deposit"))


def ledger_for(db: Session, bundle_id: int) -> list[BundleLedgerEntry]:
    return db.execute(
        select(BundleLedgerEntry).where(BundleLedgerEntry.bundle_id == bundle_id)
        .order_by(BundleLedgerEntry.id)
    ).scalars().all()


def has_unconfirmed_old_fee(ledger: list[BundleLedgerEntry]) -> bool:
    return any(e.kind == "arrears" and e.status == "unconfirmed" for e in ledger)


def new_deposit_collected(case, ledger: list[BundleLedgerEntry]) -> bool:
    return any(e.case_id == case.id and e.kind == "new_deposit" and e.status == "collected"
               for e in ledger)


def refund_paid(case, ledger: list[BundleLedgerEntry]) -> BundleLedgerEntry | None:
    for e in ledger:
        if e.case_id == case.id and e.kind == "refund" and e.status == "refunded":
            return e
    return None


def classify(case, services: list[BundleService], consents: list[BundleConsent],
             commands: list[NetworkCommand], ledger: list[BundleLedgerEntry]) -> str:
    """由“事实”派生退出案状态（不由页面写入，防止页面跳步）。"""
    others = [s for s in services if s.kind != BundleServiceKind.MAIN.value]
    main = next((s for s in services if s.kind == BundleServiceKind.MAIN.value), None)
    others_done = all(handed_over(s) for s in others)
    main_done = handed_over(main) if main else True
    network_done = others_done and main_done
    blocked = any(s.status == BundleServiceStatus.TAKEOVER_FAILED.value for s in services) or any(
        (not handed_over(s)) and consent_block_reason(consents, s.id) in
        ("使用人已拒绝受让", "受让确认已撤回")
        for s in services
    )

    if case.withdrawn_at_sim is not None and not network_done and not any(
            s.effective_at_sim for s in services):
        return BundleExitStatus.WITHDRAWN.value

    if not network_done:
        if blocked:
            return BundleExitStatus.TAKEOVER_BLOCKED.value
        if has_inflight(commands):
            return BundleExitStatus.EXECUTING.value
        if others_done and not main_done:
            return BundleExitStatus.SERVICES_READY.value
        if case.plan:
            return BundleExitStatus.PLAN_READY.value
        # 计划未生成：仍在收集同意
        pend = any(c.decision == ConsentDecision.PENDING.value for c in consents)
        return BundleExitStatus.CONSENT_PENDING.value if pend or not case.plan else BundleExitStatus.PLAN_READY.value

    # ---- 网络已全部交接 ----
    if has_unconfirmed_old_fee(ledger):
        return BundleExitStatus.FEE_REVIEW_REQUIRED.value
    refund = refund_paid(case, ledger)
    if refund is not None:
        return BundleExitStatus.COMPLETED.value
    # 退款结果未知（查询前）单独标记
    refund_cmd_unknown = any(c.kind == "refund_deposit" and c.status == "unknown" for c in commands)
    if refund_cmd_unknown:
        return BundleExitStatus.REFUND_UNKNOWN.value
    return BundleExitStatus.SETTLEMENT_PENDING.value


def recompute_case(db: Session, case, bundle: HomeBundle | None = None) -> str:
    services = db.execute(
        select(BundleService).where(BundleService.bundle_id == case.bundle_id)
    ).scalars().all()
    consents = required_consents(db, case)
    commands = bundle_commands(db, case.id)
    ledger = ledger_for(db, case.bundle_id)
    status = classify(case, services, consents, commands, ledger)
    case.status = status
    case.fee_summary = build_fee_summary(case, bundle or db.get(HomeBundle, case.bundle_id),
                                         services, ledger)
    if status == BundleExitStatus.COMPLETED.value:
        if case.completed_at_sim is None:
            case.completed_at_sim = now_sim(db)
        b = bundle or db.get(HomeBundle, case.bundle_id)
        if b is not None:
            b.status = "closed"
    elif status in (BundleExitStatus.SETTLEMENT_PENDING.value,
                    BundleExitStatus.FEE_REVIEW_REQUIRED.value,
                    BundleExitStatus.REFUND_UNKNOWN.value):
        b = bundle or db.get(HomeBundle, case.bundle_id)
        if b is not None and b.status != "closed":
            b.status = "exiting"
    db.flush()
    return status


def build_fee_summary(case, bundle: HomeBundle, services: list[BundleService],
                      ledger: list[BundleLedgerEntry]) -> dict:
    contract = dict(DEFAULT_CONTRACT)
    if bundle is not None and bundle.contract_snapshot:
        contract.update(bundle.contract_snapshot or {})

    prepaid = sum(e.amount or 0 for e in ledger if e.kind == "prepaid")
    deposit = sum(e.amount or 0 for e in ledger if e.kind == "deposit")
    confirmed_arrears = sum(e.amount or 0 for e in ledger
                            if e.kind == "arrears" and e.status != "unconfirmed")
    unconfirmed = [e for e in ledger if e.kind == "arrears" and e.status == "unconfirmed"]
    refund_due = prepaid + deposit - confirmed_arrears

    nd = next((e for e in ledger if e.case_id == case.id and e.kind == "new_deposit"
               and e.status == "collected"), None)
    refund = refund_paid(case, ledger)

    old_holder = bundle.original_holder_id
    # 按实际生效时刻划分责任
    responsibilities = []
    for s in services:
        responsibilities.append({
            "service_id": s.id, "kind": s.kind, "label": s.label, "status": s.status,
            "before_owner_id": old_holder, "before_owner_name": bundle.contract_snapshot.get(
                "original_holder_name", "") if bundle.contract_snapshot else "",
            "after_owner_id": s.effective_user_id,
            "effective_at_sim": s.effective_at_sim.isoformat(sep=" ") if s.effective_at_sim else None,
            "before_fee": s.bundle_share_fee,
            "after_fee": (s.bundle_share_fee if case.path == BundleExitPath.WHOLE_TRANSFER.value
                          else s.standalone_fee),
        })

    if case.path == BundleExitPath.SPLIT.value:
        new_monthly = sum(s.standalone_fee for s in services
                          if s.kind != BundleServiceKind.MAIN.value)
        bundle_retained = False
    else:
        new_monthly = contract["bundle_monthly_fee"]
        bundle_retained = True

    return {
        "old_monthly_fee": contract["bundle_monthly_fee"],
        "new_monthly_fee": new_monthly,
        "bundle_retained": bundle_retained,
        "prepaid": prepaid,
        "old_deposit": deposit,
        "confirmed_arrears": confirmed_arrears,
        "unconfirmed_arrears": [
            {"id": e.id, "amount": e.amount, "memo": e.memo} for e in unconfirmed
        ],
        "must_review": bool(unconfirmed),
        "refund_due": None if unconfirmed else refund_due,
        "new_deposit_due": contract["deposit_amount"],
        "new_deposit_collected": nd is not None,
        "new_deposit_amount": nd.amount if nd else 0,
        "refund_paid": refund is not None,
        "refund_amount": refund.amount if refund else 0,
        "refund_at_sim": refund.settled_at_sim.isoformat(sep=" ") if refund and refund.settled_at_sim else None,
        "new_holder_old_debt": 0,  # 新持有人不会自动承担未同意的旧债
        "responsibilities": responsibilities,
        "note": ("预存 80 + 押金 100 - 已确认欠费 30 = 应退 150；"
                 "新持有人另缴押金 100 单独收取，不计入旧用户退款。"),
    }


def build_dependency(db: Session, case, bundle: HomeBundle, services: list[BundleService],
                     consents: list[BundleConsent]) -> dict:
    """依赖检查：哪些服务仍依赖旧人、注销主号前必须先处理什么。"""
    main = next((s for s in services if s.kind == BundleServiceKind.MAIN.value), None)
    others = [s for s in services if s.kind != BundleServiceKind.MAIN.value]
    dependents = []
    blocking = []
    for s in services:
        if handed_over(s):
            continue
        c = _consent_for_service(consents, s.id)
        dependents.append({
            "service_id": s.id, "kind": s.kind, "label": s.label,
            "still_on_old_holder": True,
            "consent": c.decision if c else "missing",
            "consent_party_id": c.party_customer_id if c else None,
        })
        if s.kind != BundleServiceKind.MAIN.value:
            reason = consent_block_reason(consents, s.id)
            if reason:
                blocking.append({"service_id": s.id, "label": s.label, "reason": reason})
        if s.status == BundleServiceStatus.TAKEOVER_FAILED.value:
            blocking.append({"service_id": s.id, "label": s.label, "reason": "接管被网络拒绝"})

    others_done = all(handed_over(s) for s in others)
    # 依赖检查的“ok” = 已取得的同意足以安全执行（并非要求现在已完成交接）。
    # 真正的“主号最后”约束在执行阶段另行强制。
    ok = not blocking and all(
        (handed_over(s) or consent_block_reason(consents, s.id) is None)
        for s in services
    )
    report = {
        "checked_at_sim": now_sim(db).isoformat(sep=" "),
        "path": case.path,
        "dependents": dependents,
        "blocking": blocking,
        "others_done": others_done,
        "ok": ok,
        "rule": "主号注销会终止组合优惠并可能停掉未承接的 B/S；必须先把 B、S 交给已同意的使用人，"
                "主号才最后处理。整体受让必须覆盖全部分项并完成新持有人核验。",
        "main_last": True,
        "main_service_id": main.id if main else None,
    }
    case.dependency_report = report
    db.flush()
    return report


def validate_path_scope(case, services: list[BundleService], consents: list[BundleConsent]) -> None:
    """守卫：不能按页面显示更便宜的价格跳过受让范围。"""
    from .errors import UnprocessableError
    all_ids = {s.id for s in services}
    if case.path == BundleExitPath.WHOLE_TRANSFER.value:
        nh = next((c for c in consents if c.role == ConsentRole.NEW_HOLDER.value), None)
        if nh is None:
            raise UnprocessableError("SCOPE_INCOMPLETE", "整体受让缺少新持有人确认")
        if set(nh.covered_service_ids or []) != all_ids:
            raise UnprocessableError(
                "SCOPE_INCOMPLETE",
                "整体受让必须覆盖全部服务（M/B/S），不能只承接部分服务却保留 40 元组合价。",
                {"missing": sorted(all_ids - set(nh.covered_service_ids or [])),
                 "extra": sorted(set(nh.covered_service_ids or []) - all_ids)},
            )
    else:
        # 拆分：每个非主号服务必须各自有使用人同意，且恰好覆盖其本身
        for s in services:
            if s.kind == BundleServiceKind.MAIN.value:
                continue
            c = _consent_for_service(consents, s.id)
            if c is None or set(c.covered_service_ids or []) != {s.id}:
                raise UnprocessableError(
                    "SPLIT_SCOPE_INCOMPLETE",
                    f"拆分承接 {s.label} 需要该使用人以单项范围签署，不能合并或跳过。",
                    {"service_id": s.id},
                )


def build_next_steps(case, services: list[BundleService], consents: list[BundleConsent],
                     ledger: list[BundleLedgerEntry]) -> list[dict]:
    """给出现阶段可继续办理的步骤（页面展示，指导操作）。"""
    steps: list[dict] = []
    status = case.status
    if status == BundleExitStatus.WITHDRAWN.value:
        return [{"role": "staff", "action": "重新发起", "detail": "同意已撤回，原计划作废；如需继续，请重新创建退出案并重新收集同意。"}]
    if status == BundleExitStatus.CONSENT_PENDING.value:
        for c in consents:
            if c.decision == ConsentDecision.PENDING.value:
                steps.append({"role": c.role, "action": "签署受让确认",
                              "detail": f"等待当事人（客户 #{c.party_customer_id}）签署；"
                                        f"覆盖服务 {c.covered_service_ids}"})
        steps.append({"role": "staff", "action": "完成依赖检查", "detail": "全部同意到位后执行依赖检查生成计划。"})
        return steps
    if status == BundleExitStatus.PLAN_READY.value:
        steps.append({"role": "network", "action": "执行网络接管",
                      "detail": "按计划先接管 B/S（拆分）或全部服务（整体），主号最后处理。"})
        return steps
    if status == BundleExitStatus.EXECUTING.value:
        steps.append({"role": "network", "action": "等待/查询网络回执",
                      "detail": "指令结果未知时必须查询原请求，不能按超时当失败另开。"})
        return steps
    if status == BundleExitStatus.TAKEOVER_BLOCKED.value:
        failed = [s for s in services if s.status == BundleServiceStatus.TAKEOVER_FAILED.value]
        for s in failed:
            steps.append({"role": "clerk", "action": f"处理 {s.label} 接管被拒",
                          "detail": "重新核对使用人同意与网络条件后重试；已生效的其它服务不回滚。"})
        for s in services:
            if not handed_over(s) and consent_block_reason(consents, s.id):
                steps.append({"role": "staff", "action": f"补齐 {s.label} 同意",
                              "detail": consent_block_reason(consents, s.id)})
        return steps
    if status == BundleExitStatus.SERVICES_READY.value:
        main = next((s for s in services if s.kind == BundleServiceKind.MAIN.value), None)
        action, _ = main_action_for(case)
        steps.append({"role": "network", "action": action,
                      "detail": "B/S 已生效交接，现在可以最后处理主号（拆分=注销；整体=随组合转给新持有人）。"})
        return steps
    if status == BundleExitStatus.FEE_REVIEW_REQUIRED.value:
        steps.append({"role": "clerk", "action": "核实未确认旧费",
                      "detail": "存在金额未确认的旧费，不能填 0 结清；需确认金额后再退款。"})
        return steps
    if status == BundleExitStatus.REFUND_UNKNOWN.value:
        steps.append({"role": "network", "action": "查询原退款请求",
                      "detail": "退款请求结果未知，须查询原请求确认，不能重复发起退款。"})
        return steps
    if status in (BundleExitStatus.SETTLEMENT_PENDING.value,):
        if not new_deposit_collected(case, ledger):
            steps.append({"role": "clerk", "action": "向新持有人收取新押金 100",
                          "detail": "必须先成功收取新押金，之后才能退旧押金。"})
            if not case.verified_new_holder and case.path == BundleExitPath.WHOLE_TRANSFER.value:
                steps.append({"role": "clerk", "action": "完成新持有人核验",
                              "detail": "整体受让新持有人须通过身份/信用核验。"})
            return steps
        steps.append({"role": "clerk", "action": "退还原押金/预存 150",
                      "detail": "新押金已收妥，网络已交接，按实际生效责任退旧 150（不含新押金）。"})
        return steps
    if status == BundleExitStatus.COMPLETED.value:
        steps.append({"role": "staff", "action": "归档", "detail": "网络交接与新结算均已完成，可归档。"})
    return steps
