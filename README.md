# 号卡更换与激活办理平台 + 家庭组合业务退出（SIM Replacement & Activation / Home Bundle Exit）

一个用于演练“客户申请换卡 → 身份核验 → 营业分配兼容卡 → 网络准备/停旧/启新 → 客户确认可用 → 结清”的全栈系统，
并新增演练 **家庭组合业务退出**：原持有人退出一组家庭通信服务（M 主号 + B 宽带 + S 家人副号，组合每月 40 元），
在**家人仍要继续使用**的前提下，通过“拆分承接”或“整体转让”重建服务责任，再办结旧账户。
**所有客户、证件、号码、ICCID/IMSI、套餐、身份结果、网络回执、家庭合同、话单与账户余额均为虚构，由项目内置适配器与虚构卡库模拟，不接触任何真实通信账户，也不构成真实法律或运营商账户。**

技术栈：React 18 + TypeScript + Vite、FastAPI + SQLAlchemy 2 + PostgreSQL 18；自带模拟时钟与网络/制卡/支付适配器。

---

## 1. 一键启动（Docker Compose）

```bash
docker compose up --build
```

- PostgreSQL 18：compose 网络内 `db:5432`，宿主映射 `127.0.0.1:5433`（避开本机 5432），库/用户/密码均为 `ccdev`
- 应用与前端：<http://localhost:8000>（FastAPI 直接托管 `frontend/dist`）
- 首次启动自动建表并写入虚构数据
- 接口文档（附加项，全栈项目不强制）：Swagger UI <http://localhost:8000/docs>，OpenAPI <http://localhost:8000/openapi.json>

> 说明：本交付工作容器内没有 `docker` 可执行文件，因此 Compose/Dockerfile 已按规范编写并通过 YAML 解析校验，但**镜像构建未在本工作区实际执行**；下列“本地验证”全部使用预装运行时真实执行通过。

---

## 2. 本地开发启动（已在交付环境真实验证）

环境已预装：Python 3.12.10、Node 22.14.0、PostgreSQL 18.1（127.0.0.1:5432，库/用户/密码 `ccdev`）。

### 2.1 启动后端

```bash
cd backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt \
  -i https://pypi.tuna.tsinghua.edu.cn/simple

# 默认 DATABASE_URL 已指向 postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/ccdev
# 自动化验证建议关闭“自动走钟”，改为脚本显式 tick：
SIM_AUTO_START=0 ALLOW_RESET=1 \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

健康检查：<http://127.0.0.1:8000/api/health>

### 2.2 启动前端（二选一）

方式 A：Vite 开发服务器（热更新，`/api` 代理到 8000）

```bash
cd frontend
/opt/node-22/bin/npm install --registry=https://registry.npmmirror.com
/opt/node-22/bin/npm run dev
# 打开 http://localhost:5173
```

方式 B：构建后由后端统一托管（推荐演示，单端口）

```bash
cd frontend && /opt/node-22/bin/npm run build
# 产物在 frontend/dist，FastAPI 会自动挂载到 http://127.0.0.1:8000/
```

---

## 3. 测试账号（密码见下，均为虚构）

| 角色 | 账号 | 密码 | 能做什么 |
| --- | --- | --- | --- |
| 管理员 | `admin` | `admin123` | 全部界面与全部操作（推荐演示用） |
| 营业员（王岚） | `clerk01` | `test1234` | 受理、身份核验、分配/改分兼容卡、看卡库存 |
| 网络办理员（陈工） | `net01` | `test1234` | 挂失、准备配置、停旧、启新、查询原指令、刷新配置、推进模拟钟 |
| 客户 李明 | `13900001111` | `test1234` | 仅本人号码申请、核验、确认可用、结清 |
| 组合原持有人 陈建国 | `fam8` | `test1234` | 发起/签署退出、看本人旧话单、看旧账户结清 |
| 组合家人 陈晓（宽带 B 承接人） | `fam9` | `test1234` | 签署 B 受让、看生效后责任 |
| 组合家人 陈静（副号 S 使用人） | `fam10` | `test1234` | 签署 S 受让 |
| 组合整体受让新持有人 周敏 | `fam11` | `test1234` | 签署整体受让、接受全部后续义务 |

另有 7 个虚构号码 `13900001111` ~ `13900007777`，开户证件号见验证脚本 `IDCARD` 或订单详情的“填入开户证件号”提示。登录页可一键填充账号，也可“重置虚构数据”。家庭组合客户亦为虚构，证件号见 `scripts/verify_bundle.py` 或“⑤ 组合退出”页的核验提示。

---

## 4. 业务模型与关键规则（如何落到代码）

- **四类身份分离**：客户 `ss_customers`、号码 `ss_phone_numbers`、实体卡 `ss_sim_cards`、激活凭据 `ss_credentials` 各有独立 ID；订单 `ss_replace_orders` 只编排它们之间的关系。
- **唯一激活约束**：`ss_credentials` 上有 PostgreSQL **部分唯一索引** `ux_ss_credentials_one_active (number_id) WHERE status='active'`；服务层再对号码行 `SELECT … FOR UPDATE` 加锁。并发建单同样用号码行锁 + 在办单部分唯一索引 `ux_ss_orders_one_open_per_number` 双保险。
- **制卡完成 ≠ 激活**：准备配置成功只把新凭据置为 `prepared`（未激活就绪），只有启用回执成功才置 `active`。
- **配置继承**：准备时把当前已确认套餐、权限、账期日写入 `profile_snapshot`；已用流量/通话/权益计数与权益流水挂在号码/订阅上，**换卡不清零、不改账期**。准备期间若套餐变更获批（`plan_version+1`），快照变 stale，启用会被 `PROFILE_PLAN_STALE` 拒绝，必须 `refresh_profile` 后再启用。
- **两条办理时序**（模拟时长：准备 2 分钟、停旧 1 分钟、启新 1 分钟，总 4 分钟）：
  - `prepare_first`（旧卡在手的正常升级）：备 0–2、停 2–3、启 3–4；**预计中断 T+3~T+4**；准备失败时旧卡仍 active、零中断。
  - `stop_first`（旧卡不在手/先撤旧）：停 0–1、备 1–3、启 3–4；**预计中断 T+1~T+4**；若准备失败，客户已在中断中，需紧急改分卡重备，实际中断会拉长。
- **报失强制先挂失**：`reason=lost` 不允许 `prepare_first`，且没有成功的 `report_loss` 指令时，停旧/准备都会被 `LOSS_FIRST_REQUIRED` 拒绝。
- **指令四态 + 预计/实际时刻**：`ss_network_commands` 记录 `sent / succeeded / rejected / unknown`，分别保存预计完成时刻、适配器真实执行时刻、平台确认时刻；页面分“预计 vs 实际”展示。
- **停旧结果未知的纪律**：回执丢失时，适配器侧已成功但平台超时置 `unknown`，此时启用、改分/另开第二张卡都返回 409；只能对**原指令**发起 `query_command`，以适配器留底为准落地结果，中断起点按网络真实执行时刻追溯。
- **迟到/重复回执**：`ss_scheduled_receipts` 可编排未来回执；对已终态指令的重复/迟到成功回执只写 `ss_command_receipts`（`applied=false` + `ignore_reason`），不会复活旧凭据或产生第二个 active。
- **已启新不可一键回滚**：对已激活订单直接取消返回 `USE_CONTROLLED_EXCHANGE`；只能创建受控退换单，网络台停退新凭据（`returned`、卡 `quarantine`），**旧凭据保持 stopped 不恢复**，并留下营业重新发卡待办。
- **仍需办理的任务**：`ss_task_items` 在每个关键状态生成/完成/作废对应角色待办，四个界面与订单详情均可见。

### 4.1 家庭组合业务退出（新增，本题核心）

组合是一份“服务责任合同”，不是号码/卡的替代身份。`ss_home_bundles` + `ss_bundle_services`（M/B/S 三项服务）+ `ss_bundle_exit_cases`（退出案）共同编排。关键规则与落点：

- **组合与价格**：虚构家庭组合 M 主号 + B 宽带 + S 家人副号，组合月费 **40**；独立价 **B=50、S=10**。种子含原持有人预存 **80**、可退押金 **100**、已确认欠费 **30**。
- **两条路径**（`path=split` / `whole_transfer`，代码见 `services/bundle_domain.py`、`bundle_workflow.py`）：
  - **拆分**：B、S 分别由不同家人承接，原主号**真正注销**（`cancel_main_number`），责任分开，家人月费合计变 **60**。
  - **整体转让**：新持有人一次性承接 M/B/S，**保留 40 组合与号码**（主号走 `takeover_service` 而非注销），但须**接受全部后续义务并通过核验**。
- **不能跳过受让范围**：整体受让的新持有人确认必须覆盖**全部服务**（`validate_path_scope`），覆盖不全执行返回 `SCOPE_INCOMPLETE`；拆分则每个非主号服务须以单项范围单独签署（`SPLIT_SCOPE_INCOMPLETE`）。不能因为页面显示整体 40 更便宜就只挑部分服务。
- **未经同意不得关服**：每项服务的接管都要求覆盖它的使用人同意为 `agreed`，否则 `CONSENT_REQUIRED`。
- **主号最后**：`build_dependency` 生成依赖报告，`execute_plan` 只在 B/S 全部生效后才下发主号指令，提前注销返回 `MAIN_LAST_REQUIRED`。主号注销后组合优惠终止，但**不会**顺手关掉尚未承接的 B/S。
- **接管成功才停止旧账户承担新义务**：责任以**网络真实执行时刻**生效（`service.effective_at_sim`），并写“生效前/生效后”两条责任台账；仅改账面持有人不生效。
- **已生效不可回滚**：已 `transferred` 的服务，迟到取消记录（`late_cancellation`）只留痕（`applied=false / already_effective_keep`），撤回同意返回 `ALREADY_EFFECTIVE`，都不改回已生效责任。
- **新旧费用按实际生效划分**：`ss_bundle_ledger` 记录预存/押金/欠费/新押金/退款/责任前后；应退原持有人 = 预存 80 + 押金 100 − 已确认欠费 30 = **150**。
- **两笔押金独立**：新持有人（拆分由宽带承接人、整体由新持有人）须**另缴 100** 新押金；**先成功收新，才退旧**（未收新押金退款返回 `NEW_DEPOSIT_REQUIRED`）。新押金单列为 `new_deposit/collected`，**不计入旧用户 150 退款**。
- **待核费用不可填 0**：存在金额未确认的旧费时，条目 `amount=NULL`、状态 `unconfirmed`，案状态 `fee_review_required`，`refund_due` 返回 `null`，退款返回 `FEE_REVIEW_REQUIRED`；须先 `confirm-fee` 给具体金额。
- **退款丢失先查原请求**：退款回执丢失时指令转 `unknown`、案状态 `refund_unknown`；此时再发起退款返回 `REFUND_IN_FLIGHT`，只能 `query-refund` 查询**原请求**。重复退款回执只留痕忽略。
- **退款完成 ≠ 网络交接**：结算相关动作要求网络交接（含主号处理）已完成（`NETWORK_NOT_DONE`），退款成功不改写任何服务责任。
- **旧话单隔离**：`ss_call_records.visible_to_customer_id` 只指向原持有人；旧话单晚到（`late_old_call_record`）也只对原持有人可见，新持有人看不到旧用户话单，系统也不会让其自动承担未同意的旧债（`new_holder_old_debt=0`）。
- **待办与下一步**：`build_next_steps` 按事实状态生成“仍依赖旧人的服务 / 可继续办理的步骤”，页面展示。


---

## 5. 页面说明（对应题目四类界面）

顶部右侧是**模拟时钟**：可 `+1 分 / +5 分`、开关“自动走钟”（默认每 2.5 真实秒推进 1 模拟分钟，可用 `SIM_TICK_REAL_MS` 调整）。所有“2 分钟/1 分钟”均为**模拟分钟**，用手动 tick 可瞬间、确定地走完流程。

1. **① 客户申请**：选号码、换卡原因、旧卡是否在手；两张时序卡片实时说明中断窗口与失败恢复差异；可勾选“停旧回执丢失”故障注入。提交后在同页订单卡完成证件核验、运行可用性探测、确认新卡可用、结清，并能看到“失败后找谁”的联系人。
2. **② 营业办理**：卡库存状态统计、全量虚构卡库（外形/制式/profile）、营业待办、受理队列；完成身份核验、分配卡、准备被拒后改分兼容卡。
3. **③ 网络任务**：网络待办、unknown/sent 指令计数、最近指令表、快捷 tick；在订单详情中下发挂失/准备/停旧/启新/查询原指令/刷新配置。
4. **④ 激活核验**：全局凭据台账（每号 active 数、stale 配置、套餐版本）、待确认订单的探测与客户确认、已结清/退换订单。
5. **⑤ 组合退出**：家庭组合 M/B/S 与价格；**仍依赖旧人的服务**；**新旧费用**（应退 150、新押金 100 单列、待核标记）；发起“拆分/整体转让”退出案；**受让确认**（逐项签署/拒绝/撤回，已生效的撤回被禁）；整体受让**新持有人核验与受让范围**；**依赖检查与网络执行计划**（主号最后）；**受让后收费与旧账户结清**（先收新后退旧、待核费用核实、退款）；费用台账；**话单可见性**；网络指令四态；场景注入按钮。客户登录时仅见本人相关确认与本人话单。

订单详情是核心：分钟轴（预计中断描边格 + 实际中断红色格）、预计/实际时刻对照、全部指令四态、回执流水（含忽略原因）、任务清单、卡与配置快照、结算与受控退换、场景注入按钮。组合退出页的订单/案详情展示依赖服务、生效责任、新旧费用、可继续步骤与上述场景演示。

### 5.1 组合退出演示路线（3 分钟，admin 登录）

1. 进入 **⑤ 组合退出**，看组合 M/B/S、仍依赖旧人的服务、新旧费用（应退 150、新押金 100 单列）。
2. 选择 **拆分**，B 承接人=陈晓、S 承接人=陈静，点“创建退出案并收集确认”。
3. 在**受让确认**里逐个“签署受让同意”；只签 B、不签 S，再点“运行依赖检查/生成计划”——会因 S 待签署而阻断；补签 S 后计划生成（B、S 在前，主号注销最后）。
4. 网络员点“执行网络接管计划”，用顶部模拟钟 **+5 分**推进回执；B/S 生效、主号仍 active → 再点“执行网络接管计划”注销主号（或网络员耐心分波执行）。
5. 进入**受让后收费与旧账户结清**：先“收取新押金 ¥100”，回执后才可“退还旧押金/预存 ¥150”。
6. 用**演练场景注入**按钮演示：S 接管被拒（清除后重试，B 不回滚）、宽带迟到取消记录（已生效不回滚）、旧话单晚到（换 fam9 登录看不到旧话单）、退款响应丢失（再发起被拒、点“查询原请求”）、重复退款回执（被忽略）、新增未确认旧费（保持待核、退款被拒，核实金额后才可退）。
7. 想看**整体转让**：重置数据后新建案选“整体转让”，新持有人=周敏，签全部确认并通过证件核验，执行后主号保留并转给周敏，月费仍 40。

---

## 6. 自动化验证（推荐核对方式）

### 6.1 80 项端到端断言（覆盖原五场景）

先按 2.1 启动后端（建议带 `SIM_AUTO_START=0`），然后：

```bash
# 在仓库根目录，使用后端 venv（已含 httpx、psycopg）
backend/.venv/bin/python scripts/verify_scenarios.py
# 可选环境变量：
#   VERIFY_BASE_URL=http://127.0.0.1:8000
#   VERIFY_PG_DSN="host=127.0.0.1 port=5432 dbname=ccdev user=ccdev password=ccdev"
```

脚本先调 `/api/test/reset` 重建数据，可重复执行；通过 HTTP 黑盒驱动 + psycopg 直查数据库约束。结束时应输出：

```
ALL SCENARIO CHECKS PASSED：80 项断言全部通过
```

场景与核对点对照：

| 脚本段落 | 构造的场景 | 实际核对内容 |
| --- | --- | --- |
| 场景 1 | 8 个请求**同时**给 `13900001111` 换卡 | 恰好 1 个 200、其余 7 个 409 `ORDER_IN_PROGRESS`；先准备路径预计/实际中断均为 T+3~T+4；办结后每号恰 1 个 active 且为新凭据；旧凭据 stopped、旧卡 retired；配置继承 PLAN_5G_199 与权限；用量/账期不变；无遗留待办 |
| 场景 2 | 给 Mate70-X 分配 `K0001`（legacy_v1） | 准备指令 `rejected/PROFILE_INCOMPATIBLE`、订单 `prepare_failed`；旧凭据仍 active、零中断；出现 `reassign_card` 待办；K0001 释放回库；改分 K0003 后成功办结 |
| 场景 3 | 准备中批准套餐升 299 档 | plan_version 1→2 而账期/用量不变；准备完成快照 v1 且 stale；启新被 `PROFILE_PLAN_STALE` 拒；`refresh_profile` 后快照变为 PLAN_5G_299 且含“机场贵宾厅”；再启用成功，权益数据仍不变 |
| 场景 4 | 停旧指令注入 `lose_response` | 到期适配器真实成功但平台仍 `sent`，再 tick 变 `unknown/stop_old_unknown`；启用 409、改分卡 409 `STOP_UNKNOWN_QUERY_FIRST`；查询原指令后才落地 succeeded；中断起点追溯为网络真实执行 T+1；因 unknown+查询+重备，实际中断 T+1~T+6 |
| 场景 5 | 编排旧启用指令的 6 分钟后**重复迟到回执** | 回执留痕 `applied=false / duplicate_late_receipt_ignored`；active 仍唯一且为新凭据，旧凭据仍 stopped；已启新直接回滚 409 `USE_CONTROLLED_EXCHANGE`；受控退换后新凭据 returned、新卡 quarantine、旧凭据仍不恢复，并保留 `exchange_reissue` 待办 |
| 场景 6 | 客户报失 `13900006666` | 报失选 prepare_first 被 422 拒；未挂失先停旧被 422 拒；挂失→停旧→备→启名义窗口精确为 T+1~T+4；旧凭据 `loss_blocked`；结算 20 元 |
| 场景 7 | 先停旧路径再遇准备不兼容 | T+1 已实际中断且失败时无中断终点；改分后状态正确恢复为 `old_stopped`（不要求重新停旧）；重试成功，实际终点 T+6 |
| DB 级 | 直连 PG 插入第二个 active 凭据 | 触发 `UniqueViolation`，证明部分唯一索引是最终防线；卡库存总数守恒 20、reserved=0、retired=7、in_use=6、quarantine=1、in_stock=6 |

### 6.2 家庭组合退出 —— 56 项端到端断言

同一后端实例下（同样建议 `SIM_AUTO_START=0`）：

```bash
backend/.venv/bin/python scripts/verify_bundle.py
```

脚本先 reset 重建虚构数据（会重置上面 6.1 的数据，两者可各自独立重复运行）。结束时应输出：

```
ALL BUNDLE CHECKS PASSED：56 项断言全部通过
```

覆盖的场景与核对点：

| 段落 | 构造的场景 | 实际核对内容 |
| --- | --- | --- |
| 种子 | 虚构家庭组合 M+B+S | 组合 40、独立价 B=50 S=10；旧账 80/100/30 应退 150；新押金 100 单列不计入旧退款；三项服务初始均由原持有人承担 |
| 路径A-1 | 只同意 B、未同意 S | 依赖报告标出仍依赖旧人的 S、`ok=False`；S 未同意时执行被拒；补齐后生成“先 B、S 后主号注销”的计划 |
| 路径A-2 | 拆分执行 | 第一波只接管 B/S、主号仍 active；B→陈晓、S→陈静责任分开；第二波注销主号；月费变 60；按生效时刻写责任前后台账；宽带/副号费用体现 50/10 |
| 押金 | 拆分结算 | 未收新押金退款被拒 `NEW_DEPOSIT_REQUIRED`；收新 100（单列）后退旧 150；两笔押金各一条、互不混入 |
| 路径B | 整体转让 | 确认覆盖全 M/B/S + 新持有人；未核验依赖检查阻断；错误/正确证件号核验；主号被保留并转给新持有人（非注销）；三项服务均转周敏；保留组合 40；同样收新 100 后退旧 150 |
| 受让范围 | 整体受让只覆盖 M+B | 执行被拒 `SCOPE_INCOMPLETE`，不能贪 40 元便宜跳过受让范围 |
| 接管被拒 | 注入 S 接管被拒 | B 成功、S `takeover_failed`、主号仍 active；状态 `takeover_blocked`；提前注销主号被拒；清除故障重试 S 成功后 B 仍 `transferred` |
| 撤回 | 签署后撤回 / 已生效后撤回 | 未生效撤回→`withdrawn` 计划作废、执行被拒；已生效撤回被拒 `ALREADY_EFFECTIVE`，B 仍 `transferred` |
| 迟到取消 | 已生效后迟到取消记录 | `applied=false / already_effective_keep`，宽带仍 `transferred`，生效时刻与责任不改写 |
| 旧话单 | 旧话单晚到 | staff 可见；原持有人见全部；新使用人见 0 条（可见性隔离） |
| 退款丢失 | 注入退款响应丢失 | 指令转 `unknown`、状态 `refund_unknown`；再发起退款被拒 `REFUND_IN_FLIGHT`；查原请求落地后 `completed`、退款 150 唯一；重复退款回执被忽略 |
| 待核费用 | 新增未确认旧费 | 状态 `fee_review_required`、`refund_due=None`（非 0）、退款 `FEE_REVIEW_REQUIRED`；核实为 20 后应退 130 并办结 |
| 交接先行 | 主号未处理就想结算 | 收新押金被拒 `NETWORK_NOT_DONE`（不以退款代替网络交接） |

### 6.3 UI 渲染冒烟（可选）

```bash
cd frontend
/opt/node-22/bin/npm ci --registry=https://registry.npmmirror.com
npm run smoke:ui    # 需后端已在 :8000
```

用 jsdom 真实挂载整个 React 应用、注入 admin 登录态并切换五个页签（含组合退出页及其退出案详情），断言关键区块、订单详情与组合退出案（受让确认/依赖检查/结算/场景注入）均渲染，输出 `UI_SMOKE_OK`。

---

## 7. 本工作区实际执行过的验证结论

以下均为本交付过程中**真实执行**的结果（非推断）：

- `backend/.venv` 按 `requirements.txt` 安装成功；`reset_and_seed()` 建表、建部分唯一索引、写入 7 客户/号码/在用凭据、20 张卡，以及虚构家庭组合（4 个家庭客户、1 份组合、M/B/S 三项服务、旧账 80/100/30、旧话单）成功。
- uvicorn 多次启动成功，`GET /api/health` 200；`/docs` 200；`/openapi.json` 200（含 `/api/bundles*` 路由）。
- `scripts/verify_scenarios.py` 对运行中的 uvicorn + 预装 PostgreSQL 18 反复执行，最终结果：**`ALL SCENARIO CHECKS PASSED：80 项断言全部通过`，退出码 0**（脚本会先 reset，可重复）。
- `scripts/verify_bundle.py` 对运行中的 uvicorn + 预装 PostgreSQL 18 执行，最终结果：**`ALL BUNDLE CHECKS PASSED：56 项断言全部通过`，退出码 0**（含拆分/整体转让、受让范围、接管被拒、撤回、迟到取消不回滚、旧话单隔离、退款丢失查原请求、重复回执、待核费用、押金顺序等）。
- 上述两个脚本在改动后**再次回归**均通过（80 + 56 全绿），证明新增组合业务未破坏原有换卡逻辑。
- 前端 `npm run build`（`tsc --noEmit && vite build`）**通过**，产物约 205 KB JS / 9.4 KB CSS；FastAPI 托管后 `GET /` 与 `/assets/*.js` 均 200。
- `npm run smoke:ui`（jsdom 挂载真实 App）**通过**：客户申请、订单详情、营业办理、网络任务、激活核验、**组合退出页**及**组合退出案详情**（受让确认/依赖检查/结算/场景注入）全部渲染，`UI_SMOKE_OK`，未捕获致命运行时错误。
- `docker-compose.yml` 通过 YAML 解析校验；但本容器无 docker CLI，**未实际执行镜像构建/Compose 启动**，该路径需在装有 Docker 的环境用第 1 节命令做最终确认。

---

## 8. 目录结构

```
.
├── Dockerfile                 # 多阶段：node 构建前端 -> python 运行并托管 dist
├── docker-compose.yml         # db(postgres:18) + app
├── scripts/
│   ├── verify_scenarios.py    # 80 项端到端断言（换卡五场景 + 挂失/恢复/DB 约束）
│   └── verify_bundle.py       # 56 项端到端断言（家庭组合退出/受让/结清）
├── backend/
│   ├── requirements.txt
│   └── app/
│       ├── main.py            # FastAPI、异常处理、自动 tick、静态托管
│       ├── config.py db.py models.py enums.py schemas.py seed.py
│       ├── serializers.py
│       ├── serializers_bundle.py  # 组合业务序列化（含话单可见性过滤）
│       ├── routers/
│       │   ├── api.py         # 换卡 /api 路由
│       │   └── bundle_api.py  # 组合退出 /api/bundles 路由
│       └── services/
│           ├── auth.py clock.py tasks.py commands.py
│           ├── effects.py     # 换卡回执落地的状态机副作用
│           ├── bundle_domain.py   # 组合依赖检查/价格/责任/下一步（纯计算）
│           ├── bundle_workflow.py # 建案/同意/撤回/计划/执行/押金/退款
│           ├── bundle_effects.py  # 组合指令回执落地（生效责任/结算）
│           ├── simulator.py  # 虚构适配器 + tick/unknown/迟到/组合场景
│           ├── workflow.py    # 申请/核验/分卡/动作守卫/确认结清/退换
│           └── scenarios.py   # 套餐变更、迟到回执编排
└── frontend/
    ├── vite.config.ts         # dev /api -> 127.0.0.1:8000
    └── src/
        ├── App.tsx api.ts labels.ts ui.tsx styles.css
        ├── components/OrderDetail.tsx OrderBrowser.tsx
        └── pages/Login/Customer/Clerk/Network/Activation/BundlePage
```
