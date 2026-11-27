#!/usr/bin/env python3
"""家庭组合业务退出 —— 受让确认、依赖检查、网络执行、新旧结算端到端核对。

用法：
  1) 先启动后端（使用预装 PostgreSQL）：
       cd backend
       SIM_AUTO_START=0 ALLOW_RESET=1 .venv/bin/uvicorn app.main:app --port 8000
  2) 另开终端执行：
       backend/.venv/bin/python scripts/verify_bundle.py

脚本先调用 /api/test/reset 重建虚构数据，可重复执行。
覆盖：
  路径A 拆分（B/S 分别承接，月费 60）、路径B 整体转让（保留 40 与号码）
  只同意 B 未同意 S 阻断、接管被拒、签署后撤回、已生效后迟到取消不回滚
  旧话单晚到只对原持有人可见、退款响应丢失必须先查原请求、重复退款回执忽略
  未确认旧费保持待核不可填 0、新旧金额（应退 150、新押金 100 单列）正确
"""
from __future__ import annotations

import os
import sys
import time

import httpx

BASE = os.getenv("VERIFY_BASE_URL", "http://127.0.0.1:8000")

# 虚构家庭客户（种子）
HOLDER = "fam8"          # 陈建国 原持有人
MEMBER_B = "fam9"        # 陈晓 宽带承接/使用人
MEMBER_S = "fam10"       # 陈静 副号使用人
NEW_HOLDER = "fam11"     # 周敏 整体受让新持有人
IDCARD_HOLDER = "110101196803151219"
IDCARD_B = "110101199510203344"
IDCARD_S = "110101200003181226"
IDCARD_NEW = "110101198706244188"


class Report:
    def __init__(self):
        self.passed = 0
        self.failures: list[str] = []

    def check(self, name: str, cond: bool, detail: str = ""):
        if cond:
            self.passed += 1
            print(f"  \033[32mPASS\033[0m  {name}")
        else:
            self.failures.append(f"{name} :: {detail}")
            print(f"  \033[31mFAIL\033[0m  {name} -- {detail}")

    def section(self, title: str):
        print(f"\n\033[36m== {title} ==\033[0m")


rep = Report()
TOK: dict[str, str] = {}


def wait_health(timeout_s: float = 30):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            if httpx.get(f"{BASE}/api/health", timeout=3).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    print(f"后端不可达：{BASE}，请先启动 uvicorn")
    sys.exit(2)


def login(u: str, p: str = "test1234") -> str:
    if u == "admin":
        p = "admin123"
    r = httpx.post(f"{BASE}/api/auth/login", json={"username": u, "password": p}, timeout=10)
    assert r.status_code == 200, f"登录失败 {u}: {r.status_code} {r.text}"
    return r.json()["token"]


def call(method: str, path: str, who: str = "admin", json=None, ok: bool = True):
    headers = {"Authorization": f"Bearer {TOK[who]}"} if who in TOK else {}
    r = httpx.request(method, f"{BASE}/api{path}", json=json, headers=headers, timeout=30)
    if ok and r.status_code >= 400:
        raise AssertionError(f"{method} {path} -> {r.status_code} {r.text}")
    return r


def reset():
    r = httpx.post(f"{BASE}/api/test/reset", timeout=60)
    assert r.status_code == 200, r.text


def tick(n: int = 1):
    return call("POST", "/sim/tick", "admin", {"minutes": n}).json()


def case(cid: int, who: str = "admin") -> dict:
    return call("GET", f"/bundles/cases/{cid}", who).json()


def bundle() -> dict:
    return call("GET", "/bundles/1").json()


def sign_all(cid: int, case_obj: dict, exclude: list[str] | None = None):
    exclude = exclude or []
    for c in case_obj["consents"]:
        if c["party"]["name"] in exclude:
            continue
        call("POST", f"/bundles/cases/{cid}/consents/sign", "admin",
             {"consent_id": c["id"], "agree": True})


def new_split_case() -> dict:
    return call("POST", "/bundles/1/cases", "admin",
                {"path": "split", "service_user_ids": {"broadband": 9, "secondary": 10}}).json()


def new_whole_case() -> dict:
    return call("POST", "/bundles/1/cases", "admin",
                {"path": "whole_transfer", "new_holder_id": 11}).json()


def drive_split_to_settlement() -> int:
    """把拆分案推进到「主号已注销、网络交接完成、待结算」。"""
    c = new_split_case()
    cid = c["id"]
    sign_all(cid, c)
    call("POST", f"/bundles/cases/{cid}/dependency-check", "admin")
    call("POST", f"/bundles/cases/{cid}/execute", "admin")
    tick(3)
    call("POST", f"/bundles/cases/{cid}/execute", "admin")  # 主号最后
    tick(2)
    call("POST", f"/bundles/cases/{cid}/collect-deposit", "admin")
    tick(2)
    return cid


# ---------------------------------------------------------------- 主流程

def main():
    wait_health()
    print(f"目标后端 {BASE}；重置虚构数据 ...")
    reset()
    for key, u in [("admin", "admin"), (HOLDER, HOLDER), (MEMBER_B, MEMBER_B),
                   (MEMBER_S, MEMBER_S), (NEW_HOLDER, NEW_HOLDER)]:
        TOK[key] = login(u)
    call("POST", "/sim/auto", "admin", {"enabled": False})

    # ================================================================
    rep.section("种子：虚拟家庭组合 M+B+S，组合 40，独立价 B=50 S=10，旧账 80/100/30")
    b = bundle()
    svc_kinds = {s["kind"]: s for s in b["services"]}
    rep.check("组合含 M/B/S 三项服务",
              set(svc_kinds) == {"main", "broadband", "secondary"}, str(list(svc_kinds)))
    rep.check("组合月费 40，独立价 B=50、S=10",
              b["monthly_fee_bundle"] == 40
              and svc_kinds["broadband"]["standalone_fee"] == 50
              and svc_kinds["secondary"]["standalone_fee"] == 10,
              str((b["monthly_fee_bundle"], svc_kinds["broadband"]["standalone_fee"],
                   svc_kinds["secondary"]["standalone_fee"])))
    fs = b["fee_summary"]
    rep.check("旧账：预存 80 / 押金 100 / 已确认欠费 30，应退 150",
              fs["prepaid"] == 80 and fs["old_deposit"] == 100
              and fs["confirmed_arrears"] == 30 and fs["refund_due"] == 150,
              str(fs))
    rep.check("新押金 100 单列、不计入旧退款、不自动承担旧债",
              fs["new_deposit_due"] == 100 and fs["new_deposit_collected"] is False
              and fs["new_holder_old_debt"] == 0,
              str({k: fs[k] for k in ("new_deposit_due", "new_deposit_collected",
                                       "new_holder_old_debt")}))
    rep.check("三项服务初始均由原持有人承担",
              all(s["still_on_old_holder"] for s in b["services"]), "")

    # ================================================================
    rep.section("路径A-1：只同意 B 未同意 S —— 依赖检查阻断，主号不能先注销")
    c = new_split_case()
    cid = c["id"]
    rep.check("拆分为逐服务签署（含原持有人），无整体新持有人确认",
              {x["role"] for x in c["consents"]} == {"original_holder", "service_user"}
              and len([x for x in c["consents"] if x["role"] == "service_user"]) == 2,
              str([x["role"] for x in c["consents"]]))
    # 只签原持有人 + 宽带使用人，不签 S
    for x in c["consents"]:
        if x["party"]["name"] in ("陈建国", "陈晓"):
            call("POST", f"/bundles/cases/{cid}/consents/sign", "admin",
                 {"consent_id": x["id"], "agree": True})
    dep = call("POST", f"/bundles/cases/{cid}/dependency-check", "admin").json()
    rep.check("依赖报告标出仍依赖旧人的 S，且 ok=False",
              dep["dependency_report"]["ok"] is False
              and any(x["label"].startswith("S") for x in dep["dependency_report"]["dependents"]),
              str(dep["dependency_report"]["blocking"]))
    rep.check("阻断原因写明等待 S 签署",
              any("S" in x["label"] and "签署" in x["reason"]
                  for x in dep["dependency_report"]["blocking"]),
              str(dep["dependency_report"]["blocking"]))
    r = call("POST", f"/bundles/cases/{cid}/execute", "admin", {}, ok=False)
    rep.check("S 未同意时下发执行被拒（不能直接关闭 S）",
              r.status_code in (409, 422)
              and r.json()["error"]["code"] in ("NO_PLAN", "CONSENT_REQUIRED"),
              f"{r.status_code} {r.text[:200]}")
    # 补齐 S 同意后放行
    for x in c["consents"]:
        if x["party"]["name"] == "陈静":
            call("POST", f"/bundles/cases/{cid}/consents/sign", "admin",
                 {"consent_id": x["id"], "agree": True})
    dep2 = call("POST", f"/bundles/cases/{cid}/dependency-check", "admin").json()
    rep.check("补齐 S 同意后依赖检查通过并生成计划，主号最后",
              dep2["dependency_report"]["ok"] is True
              and dep2["case"]["plan"]["steps"][-1]["service_kind"] == "main",
              str(dep2["case"]["plan"]["steps"]))
    plan_kinds = [s["command_kind"] for s in dep2["case"]["plan"]["steps"]]
    rep.check("拆分计划：先 B、S 接管，最后注销主号(cancel_main_number)",
              plan_kinds[0] == "takeover_service" and plan_kinds[1] == "takeover_service"
              and plan_kinds[-1] == "cancel_main_number", str(plan_kinds))

    # ================================================================
    rep.section("路径A-2：拆分执行 —— 主号最后注销、责任分开、家人费用变 60")
    call("POST", f"/bundles/cases/{cid}/execute", "admin")
    tick(3)
    c1 = case(cid)
    bb = next(s for s in c1["services"] if s["kind"] == "broadband")
    ss = next(s for s in c1["services"] if s["kind"] == "secondary")
    mm = next(s for s in c1["services"] if s["kind"] == "main")
    rep.check("第一波只接管 B/S，主号仍 active（未提前注销）",
              bb["status"] == "transferred" and ss["status"] == "transferred"
              and mm["status"] == "active", str([(s["kind"], s["status"]) for s in c1["services"]])
              )
    rep.check("B 生效责任人为陈晓(9)，S 为陈静(10)（责任分开）",
              bb["effective_user_id"] == 9 and ss["effective_user_id"] == 10,
              f"{bb['effective_user_id']}/{ss['effective_user_id']}")
    rep.check("状态进入 services_ready 且下一步提示注销原主号",
              c1["status"] == "services_ready"
              and any("注销原主号" in s["action"] for s in c1["next_steps"]),
              c1["status"])
    call("POST", f"/bundles/cases/{cid}/execute", "admin")
    tick(2)
    c2 = case(cid)
    rep.check("第二波注销主号，状态 settlement_pending",
              c2["status"] == "settlement_pending"
              and next(s for s in c2["services"] if s["kind"] == "main")["status"] == "cancelled",
              c2["status"])
    rep.check("拆分后月费变 60（B50+S10），组合不保留",
              c2["fee_summary"]["new_monthly_fee"] == 60
              and c2["fee_summary"]["bundle_retained"] is False,
              str((c2["fee_summary"]["new_monthly_fee"], c2["fee_summary"]["bundle_retained"])))
    rep.check("按实际生效时刻登记责任：每项服务各有一条生效前/后责任记录",
              len([e for e in c2["ledger"] if e["kind"] == "service_resp_before"]) == 3
              and len([e for e in c2["ledger"] if e["kind"] == "service_resp_after"]) == 2,
              str([(e["kind"], e["service_id"]) for e in c2["ledger"]]))
    resp = c2["fee_summary"]["responsibilities"]
    rep.check("费用责任划分：生效前归原持有人，生效后归新使用人，宽带/副号费用体现 50/10",
              all(r["before_owner_id"] == 8 for r in resp)
              and next(r for r in resp if r["kind"] == "broadband")["after_fee"] == 50
              and next(r for r in resp if r["kind"] == "secondary")["after_fee"] == 10,
              str(resp))

    # 押金顺序：先收新押金，才退旧押金；退款金额=150，不含新押金
    r0 = call("POST", f"/bundles/cases/{cid}/refund", "admin", {}, ok=False)
    rep.check("未收新押金前退旧押金被拒 NEW_DEPOSIT_REQUIRED",
              r0.status_code == 409 and r0.json()["error"]["code"] == "NEW_DEPOSIT_REQUIRED",
              f"{r0.status_code} {r0.text[:120]}")
    call("POST", f"/bundles/cases/{cid}/collect-deposit", "admin")
    tick(2)
    c3 = case(cid)
    rep.check("成功收取新押金 100（单列为 new_deposit/collected）",
              c3["fee_summary"]["new_deposit_collected"] is True
              and c3["fee_summary"]["new_deposit_amount"] == 100
              and any(e["kind"] == "new_deposit" and e["status"] == "collected"
                      and e["amount"] == 100 for e in c3["ledger"]),
              str(c3["fee_summary"]))
    call("POST", f"/bundles/cases/{cid}/refund", "admin")
    tick(2)
    c4 = case(cid)
    rep.check("收新后退旧：退款 150（预存80+押金100-欠费30），不含新押金 100",
              c4["status"] == "completed" and c4["fee_summary"]["refund_paid"] is True
              and c4["fee_summary"]["refund_amount"] == 150,
              str((c4["status"], c4["fee_summary"]["refund_amount"])))
    rep.check("两种押金独立：新押金 collected=100 与旧退款 refunded=150 各一条",
              any(e["kind"] == "new_deposit" and e["amount"] == 100 for e in c4["ledger"])
              and any(e["kind"] == "refund" and e["amount"] == 150 for e in c4["ledger"]),
              str([(e["kind"], e["amount"], e["status"]) for e in c4["ledger"]]))

    # ================================================================
    rep.section("路径B：整体转让 —— 保留组合 40 与号码，新持有人须核验并接受全部义务")
    reset()
    c = new_whole_case()
    cid = c["id"]
    rep.check("整体受让确认覆盖全部 M/B/S，并含新持有人角色",
              len([x for x in c["consents"] if x["role"] == "new_holder"]) == 1
              and set(next(x for x in c["consents"] if x["role"] == "new_holder")
                      ["covered_service_ids"]) == {1, 2, 3},
              str([(x["role"], x["covered_service_ids"]) for x in c["consents"]]))
    sign_all(cid, c)
    # 未核验时依赖检查阻断
    dep = call("POST", f"/bundles/cases/{cid}/dependency-check", "admin").json()
    rep.check("新持有人未核验时依赖检查阻断",
              dep["dependency_report"]["ok"] is False
              and any("核验" in x["label"] for x in dep["dependency_report"]["blocking"]),
              str(dep["dependency_report"]["blocking"]))
    rv = call("POST", f"/bundles/cases/{cid}/verify-new-holder", "admin",
              {"id_number": "BAD"}).json()
    rep.check("错误证件号核验不通过", rv["verified"] is False, "")
    rv = call("POST", f"/bundles/cases/{cid}/verify-new-holder", "admin",
              {"id_number": IDCARD_NEW}).json()
    rep.check("正确证件号核验通过（新持有人接受全部后续义务）", rv["verified"] is True, "")
    dep = call("POST", f"/bundles/cases/{cid}/dependency-check", "admin").json()
    rep.check("核验后依赖检查通过，计划含 B/S 接管 + 主号保留接管",
              dep["dependency_report"]["ok"] is True
              and dep["case"]["plan"]["steps"][-1]["command_kind"] == "takeover_service",
              str(dep["case"]["plan"]["steps"]))
    call("POST", f"/bundles/cases/{cid}/execute", "admin")
    tick(3)
    call("POST", f"/bundles/cases/{cid}/execute", "admin")
    tick(2)
    c2 = case(cid)
    main = next(s for s in c2["services"] if s["kind"] == "main")
    rep.check("整体受让主号被保留并转给新持有人（不是注销）",
              main["status"] == "transferred" and main["effective_user_id"] == 11
              and c2["main_cancelled_at_sim"] is None,
              f"{main['status']}/{main['effective_user_id']}")
    rep.check("三项服务均转给新持有人周敏(11)",
              all(s["effective_user_id"] == 11 for s in c2["services"]),
              str([(s["kind"], s["effective_user_id"]) for s in c2["services"]]))
    rep.check("整体受让保留组合月费 40（不拆 60）",
              c2["fee_summary"]["new_monthly_fee"] == 40
              and c2["fee_summary"]["bundle_retained"] is True,
              str((c2["fee_summary"]["new_monthly_fee"], c2["fee_summary"]["bundle_retained"])))
    call("POST", f"/bundles/cases/{cid}/collect-deposit", "admin")
    tick(2)
    call("POST", f"/bundles/cases/{cid}/refund", "admin")
    tick(2)
    c3 = case(cid)
    rep.check("整体受让同样收新押金 100 后旧退款 150 并办结",
              c3["status"] == "completed" and c3["fee_summary"]["refund_amount"] == 150,
              str((c3["status"], c3["fee_summary"]["refund_amount"])))

    # ================================================================
    rep.section("跳过受让范围：整体受让只覆盖部分服务 -> 拒绝（不能贪 40 元便宜跳过）")
    reset()
    c = new_whole_case()
    cid = c["id"]
    nh = next(x for x in c["consents"] if x["role"] == "new_holder")
    # 通过 API 无法直接改写覆盖集（服务端只接受全量），这里直接用 SQL 造“只覆盖 M+B”的坏范围
    import psycopg
    dsn = os.getenv("VERIFY_PG_DSN", "host=127.0.0.1 port=5432 dbname=ccdev user=ccdev password=ccdev")
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("update ss_bundle_consents set covered_service_ids=%s where id=%s",
                        ('[1,2]', nh["id"]))
            conn.commit()
    sign_all(cid, c)
    call("POST", f"/bundles/cases/{cid}/verify-new-holder", "admin", {"id_number": IDCARD_NEW})
    call("POST", f"/bundles/cases/{cid}/dependency-check", "admin")
    r = call("POST", f"/bundles/cases/{cid}/execute", "admin", {}, ok=False)
    rep.check("覆盖范围不全时执行被拒 SCOPE_INCOMPLETE",
              r.status_code == 422 and r.json()["error"]["code"] == "SCOPE_INCOMPLETE",
              f"{r.status_code} {r.text[:160]}")

    # ================================================================
    rep.section("接管被拒：一项拒绝不拖垮已生效的另一项，也不能注销主号")
    reset()
    c = new_split_case()
    cid = c["id"]
    sign_all(cid, c)
    call("POST", f"/bundles/cases/{cid}/faults", "admin", {"flags": {"takeover_reject_service_id": 3}})
    call("POST", f"/bundles/cases/{cid}/dependency-check", "admin")
    call("POST", f"/bundles/cases/{cid}/execute", "admin")
    tick(3)
    c1 = case(cid)
    bb = next(s for s in c1["services"] if s["kind"] == "broadband")
    ss = next(s for s in c1["services"] if s["kind"] == "secondary")
    mm = next(s for s in c1["services"] if s["kind"] == "main")
    rep.check("宽带 B 成功、副号 S 被拒、主号仍 active",
              bb["status"] == "transferred" and ss["status"] == "takeover_failed"
              and mm["status"] == "active",
              str([(s["kind"], s["status"]) for s in c1["services"]]))
    rep.check("状态 takeover_blocked，下一步给出处理 S 被拒",
              c1["status"] == "takeover_blocked"
              and any("S" in s["action"] for s in c1["next_steps"]),
              c1["status"])
    # 即便直接尝试注销主号也必须被拒（B/S 未全部生效）
    r = call("POST", f"/bundles/cases/{cid}/execute", "admin", {"service_kind": "main"}, ok=False)
    rep.check("S 未生效时注销主号被拒 MAIN_LAST_REQUIRED",
              r.status_code in (422, 409)
              and r.json()["error"]["code"] in ("MAIN_LAST_REQUIRED", "CONSENT_REQUIRED", "SERVICE_IN_FLIGHT"),
              f"{r.status_code} {r.text[:160]}")
    # 清除故障重试 S，B 保持 transferred 不回滚
    call("POST", f"/bundles/cases/{cid}/faults", "admin", {"flags": {}})
    call("POST", f"/bundles/cases/{cid}/execute", "admin", {"service_kind": "secondary"})
    tick(2)
    c2 = case(cid)
    rep.check("重试 S 成功后 B 仍为 transferred（已生效不回滚）",
              next(s for s in c2["services"] if s["kind"] == "broadband")["status"] == "transferred"
              and next(s for s in c2["services"] if s["kind"] == "secondary")["status"] == "transferred",
              str([(s["kind"], s["status"]) for s in c2["services"]]))

    # ================================================================
    rep.section("签署后撤回：未生效可撤回并作废计划；已生效不可撤回")
    reset()
    c = new_split_case()
    cid = c["id"]
    sign_all(cid, c)
    s_consent = next(x for x in c["consents"] if x["party"]["name"] == "陈静")
    call("POST", f"/bundles/cases/{cid}/consents/withdraw", "admin", {"consent_id": s_consent["id"]})
    c1 = case(cid)
    rep.check("生效前撤回 S 同意 -> withdrawn，计划作废",
              c1["status"] == "withdrawn" and c1["plan"] == {}, c1["status"])
    r = call("POST", f"/bundles/cases/{cid}/execute", "admin", {}, ok=False)
    rep.check("撤回后执行被拒（原计划作废）",
              r.status_code in (409, 422), f"{r.status_code}")
    # 已生效后撤回被拒
    reset()
    c = new_split_case()
    cid = c["id"]
    sign_all(cid, c)
    call("POST", f"/bundles/cases/{cid}/dependency-check", "admin")
    call("POST", f"/bundles/cases/{cid}/execute", "admin")
    tick(3)
    b_consent = next(x for x in c["consents"] if x["party"]["name"] == "陈晓")
    r = call("POST", f"/bundles/cases/{cid}/consents/withdraw", "admin",
             {"consent_id": b_consent["id"]}, ok=False)
    rep.check("已生效接管后撤回被拒 ALREADY_EFFECTIVE（不回滚）",
              r.status_code == 409 and r.json()["error"]["code"] == "ALREADY_EFFECTIVE",
              f"{r.status_code} {r.text[:160]}")
    c2 = case(cid)
    rep.check("拒绝撤回后 B 仍为 transferred",
              next(s for s in c2["services"] if s["kind"] == "broadband")["status"] == "transferred",
              "")

    # ================================================================
    rep.section("已生效后迟到取消记录：留痕但绝不回滚已生效责任")
    reset()
    cid = drive_split_to_settlement()
    call("POST", f"/bundles/cases/{cid}/schedule", "admin",
         {"kind": "late_cancellation", "service_kind": "broadband", "delay_min": 2})
    tick(3)
    c1 = case(cid)
    bb = next(s for s in c1["services"] if s["kind"] == "broadband")
    sched = next(s for s in c1["scheduled_actions"] if s["kind"] == "late_cancellation")
    rep.check("迟到取消记录 applied=false/已生效不撤销，宽带仍 transferred",
              sched["delivered"] is True and sched["applied"] is False
              and sched["ignore_reason"] == "already_effective_keep"
              and bb["status"] == "transferred",
              str((sched["applied"], sched["ignore_reason"], bb["status"])))
    rep.check("责任与生效时刻不被迟到记录改写",
              bb["effective_at_sim"] is not None and "已生效不撤销" in (bb["last_event"] or ""),
              bb["last_event"])

    # ================================================================
    rep.section("旧话单晚到：只对原持有人可见，新持有人看不到旧用户话单")
    reset()
    cid = drive_split_to_settlement()
    call("POST", f"/bundles/cases/{cid}/schedule", "admin",
         {"kind": "late_old_call_record", "service_kind": "main", "delay_min": 1})
    tick(2)
    staff = case(cid)
    old_view = case(cid, who=HOLDER)
    new_view = case(cid, who=MEMBER_B)
    rep.check("旧话单晚到进入台账（staff 可见）",
              any(x["note"].startswith("旧话单晚到") for x in staff["calls"]),
              str([x["note"] for x in staff["calls"]]))
    rep.check("原持有人能看到自己全部旧话单",
              len(old_view["calls"]) == len(staff["calls"]), str(len(old_view["calls"])))
    rep.check("新使用人看不到任何旧用户话单（可见性隔离）",
              len(new_view["calls"]) == 0, str(len(new_view["calls"])))

    # ================================================================
    rep.section("退款响应丢失：先查原请求，不能重复退款；重复回执被忽略")
    reset()
    cid = drive_split_to_settlement()
    call("POST", f"/bundles/cases/{cid}/faults", "admin", {"flags": {"refund_lose_response": True}})
    r = call("POST", f"/bundles/cases/{cid}/refund", "admin")
    refund_cmd = r.json()["command"]
    rep.check("退款指令已发（故障注入：网络成功但回执丢失）",
              refund_cmd["kind"] == "refund_deposit" and refund_cmd["status"] == "sent", "")
    tick(2)  # 到期适配器成功但回执丢失 + 宽限 -> unknown
    c1 = case(cid)
    rc = next(x for x in c1["commands"] if x["kind"] == "refund_deposit")
    rep.check("回执丢失后退款指令 unknown，状态 refund_unknown（未假设已退）",
              rc["status"] == "unknown" and c1["status"] == "refund_unknown",
              f"{rc['status']}/{c1['status']}")
    r2 = call("POST", f"/bundles/cases/{cid}/refund", "admin", {}, ok=False)
    rep.check("结果未知时不能重新发起退款 REFUND_IN_FLIGHT",
              r2.status_code == 409 and r2.json()["error"]["code"] == "REFUND_IN_FLIGHT",
              f"{r2.status_code} {r2.text[:120]}")
    rq = call("POST", f"/bundles/cases/{cid}/query-refund", "admin",
              {"command_id": rc["id"]})
    rep.check("查询原退款请求生成 query_command（关联原请求）",
              rq.json()["command"]["kind"] == "query_command"
              and rq.json()["command"]["relates_to_id"] == rc["id"], "")
    tick(2)
    c2 = case(cid)
    rep.check("查询落地：原退款 succeeded、状态 completed、退款 150 且唯一",
              c2["status"] == "completed"
              and c2["fee_summary"]["refund_paid"] is True
              and c2["fee_summary"]["refund_amount"] == 150
              and len([e for e in c2["ledger"] if e["kind"] == "refund"
                       and e["status"] == "refunded"]) == 1,
              str((c2["status"], c2["fee_summary"]["refund_amount"])))
    # 重复退款回执
    call("POST", f"/bundles/cases/{cid}/schedule", "admin",
         {"kind": "duplicate_refund_receipt", "delay_min": 1})
    tick(2)
    c3 = case(cid)
    sched = next(s for s in c3["scheduled_actions"] if s["kind"] == "duplicate_refund_receipt")
    rep.check("重复退款回执被忽略（applied=false），不产生第二笔退款",
              sched["applied"] is False
              and sched["ignore_reason"] == "duplicate_refund_receipt_ignored"
              and len([e for e in c3["ledger"] if e["kind"] == "refund"
                       and e["status"] == "refunded"]) == 1,
              str((sched["applied"], sched["ignore_reason"])))

    # ================================================================
    rep.section("金额未确认旧费：保持待核，不能填 0 结清；退款也不代表网络交接")
    reset()
    cid = drive_split_to_settlement()
    r = call("POST", f"/bundles/cases/{cid}/add-unconfirmed-fee", "admin",
             {"amount": None, "memo": "旧账期争议流量费"})
    c1 = case(cid)
    rep.check("未确认旧费保持待核(fee_review_required)，refund_due 不为 0 而是 None",
              c1["status"] == "fee_review_required"
              and c1["fee_summary"]["must_review"] is True
              and c1["fee_summary"]["refund_due"] is None,
              str((c1["status"], c1["fee_summary"]["refund_due"])))
    r2 = call("POST", f"/bundles/cases/{cid}/refund", "admin", {}, ok=False)
    rep.check("待核期间不能退款 FEE_REVIEW_REQUIRED",
              r2.status_code == 409 and r2.json()["error"]["code"] == "FEE_REVIEW_REQUIRED",
              f"{r2.status_code}")
    entry = c1["fee_summary"]["unconfirmed_arrears"][0]["id"]
    call("POST", f"/bundles/cases/{cid}/confirm-fee", "admin",
         {"entry_id": entry, "amount": 20})
    c2 = case(cid)
    rep.check("核实为 20 后应退 130（80+100-30-20），恢复可结算",
              c2["status"] == "settlement_pending"
              and c2["fee_summary"]["refund_due"] == 130,
              str((c2["status"], c2["fee_summary"]["refund_due"])))
    call("POST", f"/bundles/cases/{cid}/refund", "admin")
    tick(2)
    c3 = case(cid)
    rep.check("最终退款 130 并办结",
              c3["status"] == "completed" and c3["fee_summary"]["refund_amount"] == 130,
              str((c3["status"], c3["fee_summary"]["refund_amount"])))

    # ================================================================
    rep.section("结算必须建立于网络交接完成：网络未完成时不能进入押金/退款")
    reset()
    c = new_split_case()
    cid = c["id"]
    sign_all(cid, c)
    call("POST", f"/bundles/cases/{cid}/dependency-check", "admin")
    call("POST", f"/bundles/cases/{cid}/execute", "admin")
    tick(3)  # 只完成 B/S，主号未处理
    r = call("POST", f"/bundles/cases/{cid}/collect-deposit", "admin", {}, ok=False)
    rep.check("主号未处理时不能收新押金 NETWORK_NOT_DONE（不以退款代替交接）",
              r.status_code == 409 and r.json()["error"]["code"] == "NETWORK_NOT_DONE",
              f"{r.status_code} {r.text[:120]}")

    # ================================================================
    print("\n" + "=" * 64)
    if rep.failures:
        print(f"\033[31m组合验证未通过：{len(rep.failures)} 项失败，{rep.passed} 项通过\033[0m")
        for f in rep.failures:
            print(" - " + f)
        sys.exit(1)
    print(f"\033[32mALL BUNDLE CHECKS PASSED：{rep.passed} 项断言全部通过\033[0m")
    sys.exit(0)


if __name__ == "__main__":
    main()
