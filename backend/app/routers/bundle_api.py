"""家庭组合业务退出/受让/结清 API。

路由前缀 /api/bundles，全部操作由后端状态机守卫；页面展示的“下一步”来自服务端计算。
"""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..enums import BundleServiceKind, ConsentRole
from ..models import (
    BundleConsent,
    BundleExitCase,
    BundleLedgerEntry,
    BundleService,
    Customer,
    HomeBundle,
    NetworkCommand,
    ScheduledBundleAction,
    User,
)
from ..schemas import (
    AddUnconfirmedFeeIn,
    BundleCaseIn,
    BundleFaultIn,
    ConfirmFeeIn,
    ConsentSignIn,
    ConsentWithdrawIn,
    DepositIn,
    ExecutePlanIn,
    NewHolderVerifyIn,
    QueryRefundIn,
    ScheduleBundleIn,
)
from ..serializers_bundle import bundle_detail, case_dict
from ..services import bundle_workflow as bw
from ..services.auth import current_user, require_roles
from ..services.clock import now_sim
from ..services.errors import BadRequestError, ConflictError, NotFoundError

router = APIRouter(prefix="/api/bundles")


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


def _viewer(user: User) -> int | None:
    return user.customer_id if user.role == "customer" else None


# ---------------------------------------------------------------- 查询

@router.get("")
def list_bundles(db: Session = Depends(get_db), user: User = Depends(current_user)):
    bundles = db.execute(select(HomeBundle).order_by(HomeBundle.id)).scalars().all()
    items = []
    for b in bundles:
        items.append({
            "id": b.id, "bundle_no": b.bundle_no, "name": b.name, "status": b.status,
            "original_holder_id": b.original_holder_id,
            "new_holder_id": b.new_holder_id,
            "monthly_fee_bundle": b.monthly_fee_bundle,
        })
    return {"items": items}


@router.get("/customers")
def list_customers(db: Session = Depends(get_db),
                   user: User = Depends(require_roles("clerk", "admin", "network", "customer"))):
    rows = db.execute(select(Customer).order_by(Customer.id)).scalars().all()
    return {"items": [{"id": c.id, "name": c.name, "id_number": c.id_number,
                       "verified": c.verified, "contact_phone": c.contact_phone} for c in rows]}


@router.get("/{bundle_id}")
def get_bundle(bundle_id: int, db: Session = Depends(get_db),
               user: User = Depends(current_user)):
    return bundle_detail(_bundle(db, bundle_id), db, _viewer(user))


@router.get("/cases/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db),
             user: User = Depends(current_user)):
    case = _case(db, case_id)
    return case_dict(case, db, _viewer(user))


# ---------------------------------------------------------------- 建案/同意

@router.post("/{bundle_id}/cases")
def create_case(bundle_id: int, body: BundleCaseIn, db: Session = Depends(get_db),
                user: User = Depends(require_roles("clerk", "admin", "customer"))):
    case = bw.create_case(db, bundle_id, body.path, user,
                          new_holder_id=body.new_holder_id,
                          service_user_ids=body.service_user_ids)
    db.commit()
    return case_dict(db.get(BundleExitCase, case.id), db, _viewer(user))


@router.post("/cases/{case_id}/consents/sign")
def sign_consent(case_id: int, body: ConsentSignIn, db: Session = Depends(get_db),
                 user: User = Depends(current_user)):
    consent = bw.sign_consent(db, case_id, body.consent_id, user, body.agree, body.note)
    db.commit()
    return case_dict(db.get(BundleExitCase, case_id), db, _viewer(user))


@router.post("/cases/{case_id}/consents/withdraw")
def withdraw_consent(case_id: int, body: ConsentWithdrawIn, db: Session = Depends(get_db),
                     user: User = Depends(current_user)):
    consent = bw.withdraw_consent(db, case_id, body.consent_id, user, body.note)
    db.commit()
    return case_dict(db.get(BundleExitCase, case_id), db, _viewer(user))


@router.post("/cases/{case_id}/verify-new-holder")
def verify_new_holder(case_id: int, body: NewHolderVerifyIn, db: Session = Depends(get_db),
                      user: User = Depends(require_roles("clerk", "admin", "customer"))):
    result = bw.verify_new_holder(db, case_id, body.id_number)
    db.commit()
    return {"verified": result["verified"], "name": result["name"],
            "case": case_dict(db.get(BundleExitCase, case_id), db, _viewer(user))}


# ---------------------------------------------------------------- 依赖检查/计划/执行

@router.post("/cases/{case_id}/dependency-check")
def dependency_check(case_id: int, db: Session = Depends(get_db),
                     user: User = Depends(require_roles("clerk", "admin"))):
    report = bw.check_dependencies(db, case_id)
    db.commit()
    return {"dependency_report": report,
            "case": case_dict(db.get(BundleExitCase, case_id), db, _viewer(user))}


@router.post("/cases/{case_id}/execute")
def execute(case_id: int, body: ExecutePlanIn = ExecutePlanIn(), db: Session = Depends(get_db),
            user: User = Depends(require_roles("network", "clerk", "admin"))):
    if body.service_kind:
        cmd = bw.execute_one(db, case_id, body.service_kind, user)
        db.commit()
        return {"command": _cmd_dict(cmd), "case": case_dict(db.get(BundleExitCase, case_id), db, None)}
    cmds = bw.execute_plan(db, case_id, user)
    db.commit()
    return {"commands": [_cmd_dict(c) for c in cmds],
            "case": case_dict(db.get(BundleExitCase, case_id), db, None)}


def _cmd_dict(c: NetworkCommand) -> dict:
    from ..serializers_bundle import command_dict
    return command_dict(c)


# ---------------------------------------------------------------- 押金/退款/费用

@router.post("/cases/{case_id}/collect-deposit")
def collect_deposit(case_id: int, body: DepositIn = DepositIn(), db: Session = Depends(get_db),
                    user: User = Depends(require_roles("clerk", "admin"))):
    cmd = bw.collect_new_deposit(db, case_id, body.channel)
    db.commit()
    return {"command": _cmd_dict(cmd), "case": case_dict(db.get(BundleExitCase, case_id), db, None)}


@router.post("/cases/{case_id}/refund")
def refund(case_id: int, body: DepositIn = DepositIn(), db: Session = Depends(get_db),
           user: User = Depends(require_roles("clerk", "admin"))):
    cmd = bw.refund_old(db, case_id, body.channel)
    db.commit()
    return {"command": _cmd_dict(cmd), "case": case_dict(db.get(BundleExitCase, case_id), db, None)}


@router.post("/cases/{case_id}/confirm-fee")
def confirm_fee(case_id: int, body: ConfirmFeeIn, db: Session = Depends(get_db),
                user: User = Depends(require_roles("clerk", "admin"))):
    entry = bw.confirm_old_fee(db, case_id, body.entry_id, body.amount, user)
    db.commit()
    return {"ledger_entry": {"id": entry.id, "amount": entry.amount, "status": entry.status},
            "case": case_dict(db.get(BundleExitCase, case_id), db, None)}


@router.post("/cases/{case_id}/query-refund")
def query_refund(case_id: int, body: QueryRefundIn, db: Session = Depends(get_db),
                 user: User = Depends(require_roles("network", "admin"))):
    cmd = bw.query_refund(db, case_id, body.command_id, user)
    db.commit()
    return {"command": _cmd_dict(cmd), "case": case_dict(db.get(BundleExitCase, case_id), db, None)}


@router.post("/cases/{case_id}/add-unconfirmed-fee")
def add_unconfirmed_fee(case_id: int, body: AddUnconfirmedFeeIn, db: Session = Depends(get_db),
                        user: User = Depends(require_roles("clerk", "admin"))):
    """演练：新增一笔金额未确认的旧费，必须保持待核，不能填 0 结清。"""
    case = _case(db, case_id)
    from ..services.clock import now_sim
    entry = BundleLedgerEntry(
        bundle_id=case.bundle_id, case_id=None, kind="arrears",
        amount=body.amount, status="unconfirmed", owner_customer_id=case.original_holder_id,
        scope="old", memo=body.memo, created_at_sim=now_sim(db),
    )
    db.add(entry)
    db.flush()
    from ..services.bundle_domain import recompute_case
    recompute_case(db, case, db.get(HomeBundle, case.bundle_id))
    db.commit()
    return {"entry_id": entry.id, "case": case_dict(db.get(BundleExitCase, case_id), db, None)}


# ---------------------------------------------------------------- 故障/场景编排

@router.post("/cases/{case_id}/faults")
def set_faults(case_id: int, body: BundleFaultIn, db: Session = Depends(get_db),
               user: User = Depends(require_roles("clerk", "network", "admin"))):
    case = _case(db, case_id)
    case.flags = body.flags
    db.commit()
    return {"id": case.id, "flags": case.flags}


@router.post("/cases/{case_id}/schedule")
def schedule(case_id: int, body: ScheduleBundleIn, db: Session = Depends(get_db),
             user: User = Depends(require_roles("clerk", "network", "admin"))):
    """编排迟到取消记录 / 旧话单晚到 / 重复退款回执。"""
    case = _case(db, case_id)
    bundle = db.get(HomeBundle, case.bundle_id)
    kind = body.kind
    payload: dict = {}
    service = None
    if body.service_kind:
        service = next((s for s in db.execute(
            select(BundleService).where(BundleService.bundle_id == case.bundle_id)
        ).scalars().all() if s.kind == body.service_kind), None)
        if service is None:
            raise NotFoundError("SERVICE_NOT_FOUND", f"无服务 {body.service_kind}")
    if kind == "late_cancellation":
        if service is None:
            raise BadRequestError("SERVICE_REQUIRED", "迟到取消记录必须指定服务")
        payload = {"service_id": service.id, "kind": service.kind}
    elif kind == "late_old_call_record":
        payload = {
            "service_id": service.id if service else None,
            "msisdn": service.msisdn if service else None,
            "caller_no": "旧话单-晚到",
            "callee_no": "13800001001",
            "duration_sec": 240,
            "amount": 0,
            "subscriber_customer_id": case.original_holder_id,
        }
    elif kind == "duplicate_refund_receipt":
        payload = {}
    else:
        raise BadRequestError("BAD_KIND", f"未知编排类型 {kind}")

    sb = ScheduledBundleAction(
        bundle_id=case.bundle_id, case_id=case.id,
        due_at_sim=now_sim(db) + timedelta(minutes=max(0, body.delay_min)),
        kind=kind, payload=payload,
    )
    db.add(sb)
    db.commit()
    return {"scheduled_id": sb.id, "kind": kind, "due_at_sim": sb.due_at_sim.isoformat(sep=" "),
            "payload": payload}
