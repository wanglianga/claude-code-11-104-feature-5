"""组合退出工作流：建案、受让确认、依赖检查、计划生成、网络执行、押金、退款。

所有动作都基于“已取得的同意”和事实状态守卫；页面无法跳步。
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
    BundleExitCase,
    BundleLedgerEntry,
    BundleService,
    Customer,
    HomeBundle,
    NetworkCommand,
    PhoneNumber,
    User,
)
from .bundle_domain import (
    DEFAULT_CONTRACT,
    build_dependency,
    build_next_steps,
    consent_block_reason,
    has_unconfirmed_old_fee,
    new_deposit_collected,
    recompute_case,
    refund_paid,
    required_consents,
    validate_path_scope,
    _consent_for_service,
)
from .clock import gen_no, now_sim
from .commands import send_command
from .errors import BadRequestError, ConflictError, NotFoundError, UnprocessableError
from .tasks import cancel_tasks, complete_tasks, open_task


def _bundle(db: Session, bundle_id: int) -> HomeBundle:
    b = db.get(HomeBundle, bundle_id)
    if b is None:
        raise NotFoundError("BUNDLE_NOT_FOUND", f"组合 {bundle_id} 不存在")
    return b


def _case(db: Session, case_id: int) -> BundleExitCase:
    c = db.get(BundleExitCase, case_id)
    if c is None:
        raise NotFoundError("CASE_NOT_FOUND", f"退出案 {case_id} 不存在")
    return c


def _services(db: Session, bundle_id: int) -> list[BundleService]:
    return db.execute(
        select(BundleService).where(BundleService.bundle_id == bundle_id)
        .order_by(BundleService.id)
    ).scalars().all()


def service_by_kind(db: Session, bundle_id: int, kind: str) -> BundleService | None:
    return next((s for s in _services(db, bundle_id) if s.kind == kind), None)


def _main_service(db: Session, bundle_id: int) -> BundleService | None:
    return service_by_kind(db, bundle_id, BundleServiceKind.MAIN.value)


def _ensure_open(case: BundleExitCase):
    if case.status in (BundleExitStatus.COMPLETED.value, BundleExitStatus.WITHDRAWN.value):
        raise ConflictError("CASE_CLOSED", f"退出案已 {case.status}，不能再执行该动作")


def create_case(db: Session, bundle_id: int, path: str, user: User,
                new_holder_id: int | None = None,
                service_user_ids: dict[str, int] | None = None) -> BundleExitCase:
    bundle = _bundle(db, bundle_id)
    if bundle.status == "closed":
        raise ConflictError("BUNDLE_CLOSED", "该组合已关闭")
    if path not in (BundleExitPath.SPLIT.value, BundleExitPath.WHOLE_TRANSFER.value):
        raise BadRequestError("BAD_PATH", f"未知退出路径 {path}")

    # 同一组合同时只允许一个未完成退出案
    existing = db.execute(
        select(BundleExitCase).where(
            BundleExitCase.bundle_id == bundle_id,
            BundleExitCase.status.notin_([BundleExitStatus.COMPLETED.value,
                                          BundleExitStatus.WITHDRAWN.value]),
        )
    ).scalars().first()
    if existing is not None:
        raise ConflictError("CASE_IN_PROGRESS",
                            f"该组合已有在办退出案 {existing.case_no}（{existing.status}）",
                            {"case_id": existing.id})

    services = _services(db, bundle_id)
    case_no = gen_no(db, "BX")
    now = now_sim(db)
    case = BundleExitCase(
        case_no=case_no, bundle_id=bundle_id, path=path,
        original_holder_id=bundle.original_holder_id,
        new_holder_id=new_holder_id if path == BundleExitPath.WHOLE_TRANSFER.value else None,
        status=BundleExitStatus.CONSENT_PENDING.value,
        created_at_sim=now, flags={},
    )
    case.dependency_report = {}
    case.plan = {}
    db.add(case)
    db.flush()

    for s in services:
        s.case_id = case.id

    # 原始持有人同意（本系统演示：建案时视为原持有人已提出退出，先置 pending 待其签署）
    db.add(BundleConsent(
        case_id=case.id, role=ConsentRole.ORIGINAL_HOLDER.value,
        party_customer_id=bundle.original_holder_id,
        decision=ConsentDecision.PENDING.value,
        covered_service_ids=[s.id for s in services],
        note="原持有人申请退出并为家人保留服务",
    ))

    if path == BundleExitPath.WHOLE_TRANSFER.value:
        if not new_holder_id:
            raise UnprocessableError("NEW_HOLDER_REQUIRED", "整体转让必须指定新持有人")
        _require_customer(db, new_holder_id)
        all_ids = [s.id for s in services]
        db.add(BundleConsent(
            case_id=case.id, role=ConsentRole.NEW_HOLDER.value,
            party_customer_id=new_holder_id,
            decision=ConsentDecision.PENDING.value,
            covered_service_ids=all_ids,
            note="新持有人：接受组合全部后续义务（月费 40、押金 100、后续账单）",
        ))
        case.deposit_payer_id = new_holder_id
    else:
        # 拆分：每个非主号服务由指定使用人单独承接
        svc_users = service_user_ids or {}
        for s in services:
            if s.kind == BundleServiceKind.MAIN.value:
                continue
            uid = svc_users.get(s.kind)
            if not uid:
                raise UnprocessableError(
                    "SERVICE_USER_REQUIRED",
                    f"拆分承接 {s.label} 必须指定该服务的使用人",
                    {"service_kind": s.kind},
                )
            _require_customer(db, uid)
            db.add(BundleConsent(
                case_id=case.id, role=ConsentRole.SERVICE_USER.value,
                service_id=s.id, party_customer_id=uid,
                decision=ConsentDecision.PENDING.value,
                covered_service_ids=[s.id],
                note=f"使用人同意承接 {s.label}（独立月费 {s.standalone_fee}）",
            ))
            # 押金由宽带承接人缴纳（演示合同：拆分时宽带使用人为新押金缴纳人）
            if s.kind == BundleServiceKind.BROADBAND.value:
                case.deposit_payer_id = uid
        if case.deposit_payer_id is None:
            # 兜底：取第一个服务使用人
            first = db.execute(select(BundleConsent).where(
                BundleConsent.case_id == case.id,
                BundleConsent.role == ConsentRole.SERVICE_USER.value).order_by(BundleConsent.id)
            ).scalars().first()
            case.deposit_payer_id = first.party_customer_id if first else None

    open_task(db, assignee="clerk", type_="bundle_collect_consent",
              title=f"组合退出 {case_no}：收集受让确认",
              detail=f"{path} 路径，需逐项签署并完成依赖检查后才能执行网络接管。",
              action_hint="consent")
    recompute_case(db, case, bundle)
    db.flush()
    return case


def _require_customer(db: Session, customer_id: int) -> Customer:
    c = db.get(Customer, customer_id)
    if c is None:
        raise NotFoundError("CUSTOMER_NOT_FOUND", f"客户 {customer_id} 不存在")
    return c


def sign_consent(db: Session, case_id: int, consent_id: int, user: User,
                 agree: bool, note: str | None = None) -> BundleConsent:
    case = _case(db, case_id)
    if case.status in (BundleExitStatus.COMPLETED.value,):
        raise ConflictError("CASE_CLOSED", "退出案已完成，不能再改签署")
    consent = db.get(BundleConsent, consent_id)
    if consent is None or consent.case_id != case.id:
        raise NotFoundError("CONSENT_NOT_FOUND", "受让确认不存在")
    # 客户角色只能签与自己相关的确认（admin 代签用于演示）
    if user.role == "customer" and user.customer_id != consent.party_customer_id:
        raise ConflictError("NOT_YOUR_CONSENT", "只能签署与本人相关的受让确认")
    now = now_sim(db)
    if agree:
        consent.decision = ConsentDecision.AGREED.value
        consent.signed_at_sim = now
        consent.decided_at_sim = now
        consent.withdrawn_at_sim = None
    else:
        consent.decision = ConsentDecision.DECLINED.value
        consent.decided_at_sim = now
    if note:
        consent.note = note
    bundle = db.get(HomeBundle, case.bundle_id)
    recompute_case(db, case, bundle)
    db.flush()
    return consent


def withdraw_consent(db: Session, case_id: int, consent_id: int, user: User,
                     note: str | None = None) -> BundleConsent:
    """签署后撤回：仅在尚未网络生效前可撤回；已生效接管不可回滚。"""
    case = _case(db, case_id)
    consent = db.get(BundleConsent, consent_id)
    if consent is None or consent.case_id != case.id:
        raise NotFoundError("CONSENT_NOT_FOUND", "受让确认不存在")
    if user.role == "customer" and user.customer_id != consent.party_customer_id:
        raise ConflictError("NOT_YOUR_CONSENT", "只能撤回与本人相关的受让确认")
    services = _services(db, case.bundle_id)
    covered = consent.covered_service_ids or []
    # 若其覆盖的任一服务已网络生效，则不能撤回（已生效责任不可回滚）
    effective = [s for s in services if s.id in covered and s.effective_at_sim is not None
                 and s.status == BundleServiceStatus.TRANSFERRED.value]
    if effective:
        raise ConflictError(
            "ALREADY_EFFECTIVE",
            "该确认覆盖的服务已网络生效，责任已转移，不能撤回；已生效接管不可回滚。"
            "如需变更请走新的办理流程。",
            {"effective_service_ids": [s.id for s in effective]},
        )
    now = now_sim(db)
    consent.decision = ConsentDecision.WITHDRAWN.value
    consent.withdrawn_at_sim = now
    consent.decided_at_sim = now
    if note:
        consent.note = note
    case.withdrawn_at_sim = now
    # 撤回导致计划作废：清空未执行计划
    case.plan = {}
    cancel_tasks(db, order_id=None, types=[])  # noop to satisfy signature consistency
    open_task(db, assignee="clerk", type_="bundle_consent_withdrawn",
              title=f"组合退出 {case.case_no}：受让确认被撤回",
              detail="原执行计划作废，未生效服务不再推进；已生效服务保持生效不变。",
              action_hint="restart")
    bundle = db.get(HomeBundle, case.bundle_id)
    recompute_case(db, case, bundle)
    db.flush()
    return consent


def check_dependencies(db: Session, case_id: int) -> dict:
    case = _case(db, case_id)
    _ensure_open(case)
    bundle = db.get(HomeBundle, case.bundle_id)
    services = _services(db, case.bundle_id)
    consents = required_consents(db, case)
    report = build_dependency(db, case, bundle, services, consents)

    # 整体受让需新持有人已核验；所有覆盖服务同意均已到位
    if case.path == BundleExitPath.WHOLE_TRANSFER.value:
        if not case.verified_new_holder:
            report["ok"] = False
            report["blocking"].append({"service_id": None, "label": "新持有人核验",
                                       "reason": "整体受让新持有人尚未通过核验"})
        nh = next((c for c in consents if c.role == ConsentRole.NEW_HOLDER.value), None)
        if nh and nh.decision != ConsentDecision.AGREED.value:
            report["ok"] = False
    if not report["ok"]:
        recompute_case(db, case, bundle)
        return report

    # 生成执行计划：拆分先逐个接管 B/S（主号最后），整体转让一次受让全部
    steps = []
    now = now_sim(db)
    plan_services = [s for s in services if s.kind != BundleServiceKind.MAIN.value]
    offset = 0
    for s in plan_services:
        if s.status in (BundleServiceStatus.TRANSFERRED.value, BundleServiceStatus.CANCELLED.value):
            continue
        steps.append({
            "key": f"takeover:{s.kind}", "service_id": s.id, "service_kind": s.kind,
            "label": f"接管 {s.label}", "command_kind": "takeover_service",
            "start_min": offset, "end_min": offset + 2, "duration_min": 2,
            "estimated_start_sim": (now).isoformat(sep=" "),
        })
        offset += 2
    # 主号最后
    from .bundle_domain import main_action_for
    main = _main_service(db, case.bundle_id)
    if main and main.status != BundleServiceStatus.CANCELLED.value:
        action, cmd_kind = main_action_for(case)
        steps.append({
            "key": "main", "service_id": main.id, "service_kind": "main",
            "label": action, "command_kind": cmd_kind,
            "start_min": offset, "end_min": offset + 1, "duration_min": 1,
        })
        offset += 1

    case.plan = {
        "generated_at_sim": now.isoformat(sep=" "),
        "path": case.path,
        "total_min": offset,
        "steps": steps,
        "main_last": True,
        "note": "主号最后处理：B/S 未接管前注销主号会停掉家人服务。",
    }
    complete_tasks(db, order_id=None, types=[])  # keep signature; nothing here
    open_task(db, assignee="network", type_="bundle_execute_plan",
              title=f"组合退出 {case.case_no}：执行网络接管计划",
              detail="按计划先接管 B/S，主号最后；整体受让一次覆盖全部服务。",
              action_hint="execute")
    bundle = db.get(HomeBundle, case.bundle_id)
    recompute_case(db, case, bundle)
    db.flush()
    return report


def verify_new_holder(db: Session, case_id: int, id_number: str) -> dict:
    case = _case(db, case_id)
    if case.path != BundleExitPath.WHOLE_TRANSFER.value or not case.new_holder_id:
        raise ConflictError("NOT_WHOLE_TRANSFER", "只有整体转让需要新持有人核验")
    person = _require_customer(db, case.new_holder_id)
    ok = id_number.strip().upper() == person.id_number.upper()
    case.verified_new_holder = ok
    if ok:
        open_task(db, assignee="clerk", type_="bundle_new_holder_verified",
                  title="新持有人核验通过",
                  detail="可继续依赖检查与执行计划；新持有人须接受全部后续义务。")
    bundle = db.get(HomeBundle, case.bundle_id)
    recompute_case(db, case, bundle)
    db.flush()
    return {"verified": ok, "name": person.name}


# ---------------------------------------------------------------- 网络执行

def _find_command(db: Session, case_id: int, kind: str, service_id: int | None = None,
                  active_only: bool = True) -> NetworkCommand | None:
    stmt = select(NetworkCommand).where(NetworkCommand.bundle_case_id == case_id,
                                        NetworkCommand.kind == kind)
    if service_id is not None:
        stmt = stmt.where(NetworkCommand.bundle_service_id == service_id)
    if active_only:
        stmt = stmt.where(NetworkCommand.status.in_(["sent", "unknown"]))
    return db.execute(stmt.order_by(NetworkCommand.id.desc())).scalars().first()


def execute_plan(db: Session, case_id: int, user: User) -> list[NetworkCommand]:
    """按已生成计划下发网络接管指令；主号最后，整体受让一次覆盖全部。"""
    case = _case(db, case_id)
    _ensure_open(case)
    if not case.plan or not case.plan.get("steps"):
        raise ConflictError("NO_PLAN", "尚未通过依赖检查生成执行计划，不能执行")
    bundle = db.get(HomeBundle, case.bundle_id)
    services = _services(db, case.bundle_id)
    consents = required_consents(db, case)
    validate_path_scope(case, services, consents)

    commands: list[NetworkCommand] = []
    plan_steps = case.plan.get("steps", [])
    others = [s for s in services if s.kind != BundleServiceKind.MAIN.value]
    # 只下发“当前可执行波次”：先接管 B/S；主号最后，只有 B/S 全部生效后才下发主号指令
    for step in plan_steps:
        svc = next((s for s in services if s.id == step["service_id"]), None)
        if svc is None or svc.status in (BundleServiceStatus.TRANSFERRED.value,
                                         BundleServiceStatus.CANCELLED.value):
            continue
        if svc.status == BundleServiceStatus.TAKEOVER_IN_PROGRESS.value:
            continue  # 已在途，不重复下发
        if step["command_kind"] == "cancel_main_number" or step.get("service_kind") == "main":
            if not all(s.status in (BundleServiceStatus.TRANSFERRED.value,
                                    BundleServiceStatus.CANCELLED.value) for s in others):
                # 主号最后：本轮不处理主号，等到 B/S 生效后再执行本接口
                break
        # 同意守卫
        reason = consent_block_reason(consents, svc.id)
        if reason:
            raise UnprocessableError(
                "CONSENT_REQUIRED",
                f"{svc.label} 不能接管：{reason}。未经使用者同意不得直接关闭该服务。",
                {"service_id": svc.id},
            )
        fault = "normal"
        if (case.flags or {}).get("takeover_reject_service_id") == svc.id:
            fault = "reject_takeover"
        cmd = send_command(
            db, order=None, kind=step["command_kind"],
            bundle_case_id=case.id, bundle_service_id=svc.id,
            payload={"service_id": svc.id, "kind": svc.kind, "label": svc.label,
                     "target_user_id": _target_user(db, case, svc, consents)},
            fault_mode=fault,
        )
        svc.status = BundleServiceStatus.TAKEOVER_IN_PROGRESS.value
        svc.takeover_command_id = cmd.id
        svc.last_event = "网络接管指令已下发"
        commands.append(cmd)

    if not commands:
        # 没有可执行步骤：可能所有前置已完成请再执行一次，或全部已生效
        if all(s.status in (BundleServiceStatus.TRANSFERRED.value,
                            BundleServiceStatus.CANCELLED.value) for s in services):
            pass
        else:
            raise ConflictError("NOTHING_TO_EXECUTE",
                                "当前没有可执行步骤；请确认同意与前置服务是否都已就绪")

    open_task(db, assignee="network", type_="bundle_wait_receipt",
              title="等待网络接管回执（可推进模拟钟）",
              detail="回执结果未知时须查询原请求；已生效服务不回滚。",
              action_hint="tick")
    bundle_obj = db.get(HomeBundle, case.bundle_id)
    recompute_case(db, case, bundle_obj)
    db.flush()
    return commands


def execute_one(db: Session, case_id: int, service_kind: str, user: User) -> NetworkCommand:
    """手动逐个执行某个服务接管（用于拒绝后重试/精细演示）。"""
    case = _case(db, case_id)
    _ensure_open(case)
    services = _services(db, case.bundle_id)
    consents = required_consents(db, case)
    svc = next((s for s in services if s.kind == service_kind), None)
    if svc is None:
        raise NotFoundError("SERVICE_NOT_FOUND", f"组合内无 {service_kind} 服务")
    if svc.status in (BundleServiceStatus.TRANSFERRED.value, BundleServiceStatus.CANCELLED.value):
        raise ConflictError("SERVICE_DONE", f"{svc.label} 已交接，无需重复接管")
    if service_kind == BundleServiceKind.MAIN.value:
        others = [s for s in services if s.kind != BundleServiceKind.MAIN.value]
        if not all(s.status in (BundleServiceStatus.TRANSFERRED.value,
                                BundleServiceStatus.CANCELLED.value) for s in others):
            raise UnprocessableError("MAIN_LAST_REQUIRED",
                                     "主号必须最后处理：先把 B、S 交给已同意的使用人。")
    reason = consent_block_reason(consents, svc.id)
    if reason:
        raise UnprocessableError("CONSENT_REQUIRED", f"{svc.label} 不能接管：{reason}",
                                 {"service_id": svc.id})
    if svc.status == BundleServiceStatus.TAKEOVER_IN_PROGRESS.value:
        raise ConflictError("SERVICE_IN_FLIGHT", f"{svc.label} 接管指令仍在处理")
    kind = "cancel_main_number" if service_kind == BundleServiceKind.MAIN.value else "takeover_service"
    if service_kind == BundleServiceKind.MAIN.value:
        from .bundle_domain import main_action_for
        _label, kind = main_action_for(case)
    fault = "normal"
    if (case.flags or {}).get("takeover_reject_service_id") == svc.id:
        fault = "reject_takeover"
    cmd = send_command(db, order=None, kind=kind, bundle_case_id=case.id,
                       bundle_service_id=svc.id,
                       payload={"service_id": svc.id, "kind": svc.kind,
                                "target_user_id": _target_user(db, case, svc, consents)},
                       fault_mode=fault)
    svc.status = BundleServiceStatus.TAKEOVER_IN_PROGRESS.value
    svc.takeover_command_id = cmd.id
    recompute_case(db, case, db.get(HomeBundle, case.bundle_id))
    db.flush()
    return cmd


def _target_user(db: Session, case: BundleExitCase, svc: BundleService,
                 consents: list[BundleConsent]) -> int | None:
    for c in consents:
        if c.role == ConsentRole.ORIGINAL_HOLDER.value:
            continue
        if svc.id in (c.covered_service_ids or []) and c.decision == ConsentDecision.AGREED.value:
            return c.party_customer_id
    return None


# ---------------------------------------------------------------- 押金/退款

def collect_new_deposit(db: Session, case_id: int, channel: str = "虚构支付") -> NetworkCommand:
    case = _case(db, case_id)
    _ensure_open(case)
    bundle = db.get(HomeBundle, case.bundle_id)
    services = _services(db, case.bundle_id)
    ledger = db.query(BundleLedgerEntry).filter_by(bundle_id=case.bundle_id).all()
    # 必须网络交接完成（主号已处理：拆分注销 / 整体受让）才进入结算
    if case.main_handled_at_sim is None and case.main_cancelled_at_sim is None:
        raise ConflictError("NETWORK_NOT_DONE", "网络交接（含主号处理）完成前不进入结算")
    if has_unconfirmed_old_fee(ledger):
        raise ConflictError("FEE_REVIEW_REQUIRED", "存在金额未确认的旧费，须先核实，不能推进结算")
    if new_deposit_collected(case, ledger):
        raise ConflictError("NEW_DEPOSIT_ALREADY_COLLECTED", "新押金已收取，不能重复收取")
    if case.path == BundleExitPath.WHOLE_TRANSFER.value and not case.verified_new_holder:
        raise UnprocessableError("NEW_HOLDER_UNVERIFIED", "新持有人尚未核验通过，不能收押金")
    if not case.deposit_payer_id:
        raise UnprocessableError("NO_DEPOSIT_PAYER", "未确定新押金缴纳人")
    amount = DEFAULT_CONTRACT["deposit_amount"]
    cmd = send_command(db, order=None, kind="collect_deposit", bundle_case_id=case.id,
                       payload={"amount": amount, "payer_customer_id": case.deposit_payer_id,
                                "channel": channel})
    recompute_case(db, case, bundle)
    db.flush()
    return cmd


def refund_old(db: Session, case_id: int, channel: str = "虚构支付") -> NetworkCommand:
    """退还原持有人：预存+押金-已确认欠费。必须先成功收取新押金。"""
    case = _case(db, case_id)
    _ensure_open(case)
    bundle = db.get(HomeBundle, case.bundle_id)
    ledger = db.query(BundleLedgerEntry).filter_by(bundle_id=case.bundle_id).all()
    if has_unconfirmed_old_fee(ledger):
        raise ConflictError("FEE_REVIEW_REQUIRED",
                            "存在金额未确认的旧费，保持待核，不能按 0 强行结清后退款")
    if refund_paid(case, ledger):
        raise ConflictError("REFUND_ALREADY_PAID", "旧押金/预存已退款，不能重复退款")
    # 退款响应丢失/结果未知时，只能查询原请求，不能重新发起退款（防止重复退款）
    inflight = db.execute(
        select(NetworkCommand).where(
            NetworkCommand.bundle_case_id == case.id,
            NetworkCommand.kind == "refund_deposit",
            NetworkCommand.status.in_(["sent", "unknown"]),
        )
    ).scalars().first()
    if inflight is not None:
        raise ConflictError(
            "REFUND_IN_FLIGHT",
            "已有一笔退款请求在途/结果未知，必须先查询原退款请求，不能重新发起（防止重复退款）。",
            {"command_no": inflight.command_no, "status": inflight.status},
        )
    if not new_deposit_collected(case, ledger):
        raise ConflictError("NEW_DEPOSIT_REQUIRED", "必须先成功收取新押金，成功收新后才退旧押金")
    # 网络交接必须完成
    if case.status in (BundleExitStatus.TAKEOVER_BLOCKED.value,
                       BundleExitStatus.EXECUTING.value,
                       BundleExitStatus.PLAN_READY.value,
                       BundleExitStatus.CONSENT_PENDING.value,
                       BundleExitStatus.SERVICES_READY.value):
        raise ConflictError("NETWORK_NOT_DONE", "网络服务尚未全部交接，不能把退款当作交接完成")
    prepaid = sum(e.amount or 0 for e in ledger if e.kind == "prepaid")
    deposit = sum(e.amount or 0 for e in ledger if e.kind == "deposit")
    arrears = sum(e.amount or 0 for e in ledger
                  if e.kind == "arrears" and e.status != "unconfirmed")
    amount = prepaid + deposit - arrears
    fault = "normal"
    if (case.flags or {}).get("refund_lose_response"):
        fault = "lose_response"
    cmd = send_command(db, order=None, kind="refund_deposit", bundle_case_id=case.id,
                       payload={"amount": amount, "payee_customer_id": case.original_holder_id,
                                "channel": channel, "breakdown": {
                                    "prepaid": prepaid, "deposit": deposit,
                                    "confirmed_arrears": arrears}},
                       fault_mode=fault)
    recompute_case(db, case, bundle)
    db.flush()
    return cmd


def confirm_old_fee(db: Session, case_id: int, entry_id: int, amount: int,
                    user: User) -> BundleLedgerEntry:
    """把金额未确认的旧费核实为具体金额（不填 0）。"""
    case = _case(db, case_id)
    entry = db.get(BundleLedgerEntry, entry_id)
    if entry is None or entry.bundle_id != case.bundle_id:
        raise NotFoundError("LEDGER_NOT_FOUND", "费用条目不存在")
    if entry.kind != "arrears" or entry.status != "unconfirmed":
        raise ConflictError("NOT_UNCONFIRMED", "该条目不是未确认旧费")
    if amount is None or amount < 0:
        raise BadRequestError("BAD_AMOUNT", "必须给出核实后的具体金额（不能留空/负数）")
    entry.amount = amount
    entry.status = "confirmed"
    entry.memo = (entry.memo or "") + f"｜经核实为 {amount} 元"
    bundle = db.get(HomeBundle, case.bundle_id)
    recompute_case(db, case, bundle)
    db.flush()
    return entry


def query_refund(db: Session, case_id: int, command_id: int, user: User) -> NetworkCommand:
    """退款请求结果未知时，查询原请求（不是重复发起退款）。"""
    case = _case(db, case_id)
    original = db.get(NetworkCommand, command_id)
    if original is None or original.bundle_case_id != case.id or original.kind != "refund_deposit":
        raise NotFoundError("COMMAND_NOT_FOUND", "原退款请求不存在")
    if original.status != "unknown":
        raise ConflictError("QUERY_ONLY_UNKNOWN", f"只有结果未知的退款请求需要查询；当前 {original.status}")
    q = send_command(db, order=None, kind="query_command", bundle_case_id=case.id,
                     relates_to_id=original.id,
                     payload={"query_command_no": original.command_no})
    db.flush()
    return q
