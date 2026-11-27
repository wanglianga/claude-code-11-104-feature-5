"""组合业务 ORM -> API dict。含话单可见性过滤（新持有人看不到旧用户话单）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    BundleConsent,
    BundleExitCase,
    BundleLedgerEntry,
    BundleService,
    CallRecord,
    Customer,
    HomeBundle,
    NetworkCommand,
    ScheduledBundleAction,
)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(sep=" ") if dt else None


def _customer(db: Session, cid: int | None) -> dict | None:
    if cid is None:
        return None
    c = db.get(Customer, cid)
    if c is None:
        return None
    return {"id": c.id, "name": c.name, "id_number": c.id_number, "verified": c.verified}


def service_dict(s: BundleService) -> dict:
    return {
        "id": s.id, "bundle_id": s.bundle_id, "kind": s.kind, "label": s.label,
        "msisdn": s.msisdn, "account_no": s.account_no,
        "standalone_fee": s.standalone_fee, "bundle_share_fee": s.bundle_share_fee,
        "current_user_id": s.current_user_id, "effective_user_id": s.effective_user_id,
        "status": s.status,
        "effective_at_sim": iso(s.effective_at_sim),
        "case_id": s.case_id, "takeover_command_id": s.takeover_command_id,
        "last_event": s.last_event,
        "still_on_old_holder": s.status not in ("transferred", "cancelled"),
    }


def consent_dict(c: BundleConsent, db: Session) -> dict:
    return {
        "id": c.id, "case_id": c.case_id, "role": c.role, "service_id": c.service_id,
        "party_customer_id": c.party_customer_id,
        "party": _customer(db, c.party_customer_id),
        "decision": c.decision,
        "signed_at_sim": iso(c.signed_at_sim), "decided_at_sim": iso(c.decided_at_sim),
        "withdrawn_at_sim": iso(c.withdrawn_at_sim),
        "covered_service_ids": c.covered_service_ids or [],
        "note": c.note,
    }


def ledger_dict(e: BundleLedgerEntry) -> dict:
    return {
        "id": e.id, "bundle_id": e.bundle_id, "case_id": e.case_id, "kind": e.kind,
        "amount": e.amount, "status": e.status, "owner_customer_id": e.owner_customer_id,
        "service_id": e.service_id, "scope": e.scope,
        "effective_from_sim": iso(e.effective_from_sim),
        "effective_to_sim": iso(e.effective_to_sim),
        "memo": e.memo, "created_at_sim": iso(e.created_at_sim),
        "settled_at_sim": iso(e.settled_at_sim),
    }


def call_dict(r: CallRecord) -> dict:
    return {
        "id": r.id, "service_id": r.service_id, "msisdn": r.msisdn,
        "caller_no": r.caller_no, "callee_no": r.callee_no,
        "started_at_sim": iso(r.started_at_sim), "duration_sec": r.duration_sec,
        "amount": r.amount, "subscriber_customer_id": r.subscriber_customer_id,
        "visible_to_customer_id": r.visible_to_customer_id,
        "is_late": r.is_late, "note": r.note,
    }


def command_dict(c: NetworkCommand) -> dict:
    return {
        "id": c.id, "command_no": c.command_no, "kind": c.kind, "status": c.status,
        "bundle_case_id": c.bundle_case_id, "bundle_service_id": c.bundle_service_id,
        "relates_to_id": c.relates_to_id, "fault_mode": c.fault_mode,
        "request_payload": c.request_payload or {},
        "response_code": c.response_code, "response_message": c.response_message,
        "queued_at_sim": iso(c.queued_at_sim), "sent_at_sim": iso(c.sent_at_sim),
        "estimated_complete_at_sim": iso(c.estimated_complete_at_sim),
        "due_at_sim": iso(c.due_at_sim), "unknown_at_sim": iso(c.unknown_at_sim),
        "completed_at_sim": iso(c.completed_at_sim),
        "adapter_executed_at_sim": iso(c.adapter_executed_at_sim),
    }


def _visible_calls(db: Session, bundle_id: int, viewer_customer_id: int | None) -> list[CallRecord]:
    rows = db.execute(
        select(CallRecord).where(CallRecord.bundle_id == bundle_id)
        .order_by(CallRecord.id)
    ).scalars().all()
    if viewer_customer_id is None:
        return rows  # staff 可见全部（用于核对）
    return [r for r in rows if r.visible_to_customer_id == viewer_customer_id]


def case_dict(case: BundleExitCase, db: Session, viewer_customer_id: int | None = None) -> dict:
    from .services.bundle_domain import build_next_steps, required_consents, ledger_for, _consent_for_service

    bundle = db.get(HomeBundle, case.bundle_id)
    services = db.execute(
        select(BundleService).where(BundleService.bundle_id == case.bundle_id)
        .order_by(BundleService.id)
    ).scalars().all()
    consents = required_consents(db, case)
    commands = db.execute(
        select(NetworkCommand).where(NetworkCommand.bundle_case_id == case.id)
        .order_by(NetworkCommand.id)
    ).scalars().all()
    ledger = ledger_for(db, case.bundle_id)
    scheduled = db.execute(
        select(ScheduledBundleAction).where(ScheduledBundleAction.case_id == case.id)
        .order_by(ScheduledBundleAction.id)
    ).scalars().all()

    steps = build_next_steps(case, services, consents, ledger)

    return {
        "id": case.id, "case_no": case.case_no, "bundle_id": case.bundle_id,
        "path": case.path, "status": case.status,
        "original_holder_id": case.original_holder_id,
        "original_holder": _customer(db, case.original_holder_id),
        "new_holder_id": case.new_holder_id,
        "new_holder": _customer(db, case.new_holder_id),
        "deposit_payer_id": case.deposit_payer_id,
        "deposit_payer": _customer(db, case.deposit_payer_id),
        "verified_new_holder": case.verified_new_holder,
        "dependency_report": case.dependency_report or {},
        "plan": case.plan or {},
        "fee_summary": case.fee_summary or {},
        "review_reason": case.review_reason,
        "flags": case.flags or {},
        "consents": [consent_dict(c, db) for c in consents],
        "services": [service_dict(s) for s in services],
        "commands": [command_dict(c) for c in commands],
        "ledger": [ledger_dict(e) for e in ledger],
        "next_steps": steps,
        "scheduled_actions": [
            {"id": s.id, "kind": s.kind, "due_at_sim": iso(s.due_at_sim),
             "delivered": s.delivered, "applied": s.applied,
             "ignore_reason": s.ignore_reason, "payload": s.payload or {}}
            for s in scheduled
        ],
        "created_at_sim": iso(case.created_at_sim),
        "main_cancelled_at_sim": iso(case.main_cancelled_at_sim),
        "completed_at_sim": iso(case.completed_at_sim),
        "withdrawn_at_sim": iso(case.withdrawn_at_sim),
        "calls": [call_dict(r) for r in _visible_calls(db, case.bundle_id, viewer_customer_id)],
        "bundle": bundle_brief(bundle, db),
    }


def bundle_brief(b: HomeBundle | None, db: Session) -> dict | None:
    if b is None:
        return None
    return {
        "id": b.id, "bundle_no": b.bundle_no, "contract_no": b.contract_no, "name": b.name,
        "original_holder_id": b.original_holder_id,
        "original_holder": _customer(db, b.original_holder_id),
        "new_holder_id": b.new_holder_id,
        "monthly_fee_bundle": b.monthly_fee_bundle, "status": b.status,
        "contract_snapshot": b.contract_snapshot or {},
        "created_at_sim": iso(b.created_at_sim),
    }


def bundle_detail(b: HomeBundle, db: Session, viewer_customer_id: int | None = None) -> dict:
    from .services.bundle_domain import build_fee_summary, ledger_for

    services = db.execute(
        select(BundleService).where(BundleService.bundle_id == b.id).order_by(BundleService.id)
    ).scalars().all()
    cases = db.execute(
        select(BundleExitCase).where(BundleExitCase.bundle_id == b.id)
        .order_by(BundleExitCase.id.desc())
    ).scalars().all()
    ledger = ledger_for(db, b.id)
    active_case = next((c for c in cases if c.status not in ("completed", "withdrawn")), None)

    base = bundle_brief(b, db)
    base.update({
        "services": [service_dict(s) for s in services],
        "ledger": [ledger_dict(e) for e in ledger],
        "fee_summary": build_fee_summary(active_case, b, services, ledger) if active_case
        else build_fee_summary(_DummyCase(b.id, None), b, services, ledger),
        "cases": [
            {"id": c.id, "case_no": c.case_no, "path": c.path, "status": c.status,
             "created_at_sim": iso(c.created_at_sim)}
            for c in cases
        ],
        "active_case_id": active_case.id if active_case else None,
        "calls": [call_dict(r) for r in _visible_calls(db, b.id, viewer_customer_id)],
        "dependents": [service_dict(s) for s in services if s.status not in ("transferred", "cancelled")],
    })
    return base


class _DummyCase:
    """无在办案时构建费用摘要用的占位（避免 None 访问）。"""

    def __init__(self, bundle_id: int, _id):
        self.id = _id
        self.bundle_id = bundle_id
        self.path = "split"
