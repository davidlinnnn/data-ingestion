# #401: the overview's opening sentence, round 2 on the DEV model

**Verdict: arm B fails B3 and passes B1, B2, B4, B5 and B6 on all 40 documents.** B3's 3
openings rewritten for other reasons, against at most 2, are recorded as failed and not
re-defined, as the user ruled ([comment 7458261757](https://github.com/davidlinnnn/data-ingestion/issues/401#issuecomment-7458261757),
2026-12-06). In all 3, the verify cut or fixed one clause that the text does not support. The
paired comparison does not show B improving on A: B won 4 documents, A won 5, and 31 were ties.

| Bar (plan) | Arm B, 40 documents | old | Result |
|---|---|---|---|
| B1: first or second openings rewritten or dropped for kind or purpose = 0 | 0 | 6 | pass |
| B2: published overviews without an opening = 0 | 0 | 0 | pass |
| B3: first openings rewritten or dropped for other reasons ≤ 2 | **3** (p01, p05, the manual; all seen) | 4 | **fail** |
| B4: long documents (12): first openings rewritten or dropped ≤ old's | 1 (the manual) | 1 (the manual) | pass |
| B5: other sentences' rewrite rate ≤ old's | 8 / 150 (5.3 %) | 14 / 150 (9.3 %) | pass |
| B6: standalone: every arm-B overview matched, every control not | 40 of 40; 40 controls no match | — | pass |

**How the round ran.** The plan, its samples, its bars and the definition of "improves" were
committed (commit "#401 validation round 2: plan, harness, …"; the branch was rebased since, so commit ids here are those of the time) and [posted](https://github.com/davidlinnnn/data-ingestion/issues/401#issuecomment-7455807619)
before the first round-2 call.

1. The final run on the 24 seen documents showed B3 exceeded, so I stopped under the plan's
   stop rule.
2. The user then ruled: record B3 as failed, freeze the wording, run the rest of the plan. The
   ruling was posted before the continuation's first call.
3. The continuation ran exactly what the plan held back: the 16 unseen documents, the forced
   control, the standalone readers and matchers, and the paired comparison. The method stayed
   frozen at v2 (label `ac6356854ae8`, the stable identifier: the sha256 of the guide, reduce and opening requests; commit "iteration v2"), with no new iteration.

**Spend.** DEV spend was **US$8.7279** of the US$10.00 cap, on round 2's own ledger. Round 1
(a new reduce prompt alone, failed, US$2.1628, its own ledger) is in [round1/](round1/README.md).

## What was built (`document-summary@3`, version unchanged)

**The guide request**, one per document, sent before the overview's last reduce. It reads the
same title and statements as that reduce (the condensed ones when the statements were condensed).
After the statements:

> An overview of this document will be written from these statements for a reader who has not
> seen it. Say, from the title and the statements, what kind of document this is, in kind: a
> short phrase (such as a deployment how-to, an incident report, meeting minutes, a
> specification, a policy, a research paper). Then list in points, in order, the 3 to 6 things an
> overview of such a document should give that reader, each a short phrase of at most 12 words,
> chosen from what these statements contain. Write both in the language of the statements.

- **Schema** `guide`, strict: `{kind: string, points: [string]}`.
- **Bounds.** The answer is refused as `SCHEMA_INVALID`, after which the stage's retry rule
  applies, when:
  - the kind is blank, or longer than 100 `size()` units;
  - there are no points, or more than 6;
  - a point is longer than 150 units.

  Fewer than 3 points are accepted.
- **Record only.** The guide is stored in `overview.guide` in the processing record; the content
  never carries it. A test checks that the kind never reaches the content.
- **Failure.** If the guide's answer is refused, or still invalid or empty after the stage's
  resend, the reduce runs with the generic instruction, the summary completes, and the record
  holds `{"failed": reason}`. No answer from the service (`SERVICE_UNAVAILABLE`, the overview's
  deadline included) is a transient failure, as for any request: the outcome is never
  registered, the request fails retryable, and a rerun asks again
  (decided after the runs, [comment 7459147986](https://github.com/davidlinnnn/data-ingestion/issues/401#issuecomment-7459147986)).
  A platform failure (the request cap) or a bug also ends the Activity. No validation run met
  any of these cases.
- **Condensing groups** get no guide and keep #383's request byte for byte; its hash is pinned.
  (Changed by #355 on 2026-12-09: the condensing request no longer judges the kind of document
  and carries the opening's names-only-as-stated rule; the hash pin was replaced. Not measured.)

**The reduce, old against new.** The title line, the numbered statements and the schema are
unchanged. With a guide,
`<overview_guide><kind>…</kind><points><point>…</point></points></overview_guide>` (HTML-escaped)
follows the statements.

| #383 (old; the stored runs) | #401 (frozen at iteration v2, label `ac6356854ae8`) |
|---|---|
| Write an overview of this document in at most N sentences, in the language of the statements, for a reader who has not seen it. First judge from the statements what kind of document it is, then write what a reader of that kind of document needs: what it is, what it covers, and its key rules, steps, findings or figures. Keep each sentence to about 35 words. Each sentence must stand alone (no pronoun or 'this' that points to an earlier sentence), so that the sentences read in order as one paragraph and still read well when one is left out. Use only information in the statements above. For each sentence, list in sources the numbers of the statements it draws on. | Write an overview of this document in at most N sentences, in the language of the statements, for a reader who has not seen it, so that it alone tells that reader what the document is about and its key rules, steps, findings or figures, like an abstract or an introduction. *(With a guide:)* The overview guide above was written by a model from these statements: use it only to choose which points to give and in what order, as far as the statements support them. It is not a source of facts, and its kind is not to be written into a sentence. Open with one sentence on the document's subject itself: name the subject and say what it is, as the statements say it, not what the document does or covers (not 'this document explains how to ...') and not a list of its contents: the sentences after it give those. Name a kind of document, a purpose, an audience or a product only where the title or a statement names it. Keep each sentence to about 35 words. *(Then old's last three sentences, unchanged.)* |

**The second opening.** If the first overview sentence is dropped, either after repair or for
having no valid source, one `opening` request goes out on the same statements. Its sentence gets
the same verify and repair as any other sentence:

- **Kept:** it becomes the first entry.
- **Dropped, or an answer refused or still invalid after the resend:** the overview starts with the next kept sentence, and
  `overview.opening` in the record says which happened.

The prompt:

> Write one sentence, in the language of the statements, on this document's subject itself, for a
> reader who has not seen it: name the subject and say what it is, as the statements say it, not
> what the document does or covers (not 'this document explains how to ...') and not a list of
> its contents. Name a kind of document, a purpose, an audience or a product only where the title
> or a statement names it. *(Then the reduce's sentence rules.)*

Verify, repair, map and section reduce are unchanged, and their pinned hashes pass.

## Development, in-sample, arm B ([evidence-iterate.json](evidence-iterate.json))

| Iteration (label) | Papers 3, 20, 6, 2 draws each | p10, 2 draws | Manual | Dev rule | What changed |
|---|---|---|---|---|---|
| v1 (`1c0756dad6b1`) | 6 of 6 openings kept | 2 rewritten: the opening said the page explains how to deploy and use Dashboard | kept | pass | the guide, the subject-only opening, the second opening |
| v2 (`ac6356854ae8`) | 6 of 6 kept | 2 of 2 kept | rewritten: one clause, other | pass | the opening names the subject and says what it is, not what the document does or covers |

Both iterations passed the plan's development rule, and the rule did not say which passing
iteration to freeze. I ran v2 after seeing v1, because p10's two rewrites in v1 looked likely to
use up B3's allowance, and froze v2. That choice was made in-sample.

The guide answered within its bounds in every development run, Chinese included. No development
run sent a second opening.

## The first opening's fate per document and arm ([evidence.json](evidence.json))

**The arms:**

- **old:** #383's reduce, no guide, no second opening. For the seen documents these are #352's
  and #375's stored runs, with no send. For the unseen documents it is a replay on arm B's chunk
  results.
- **A:** the frozen method, with the guide answered "not sent".
- **B:** the frozen method.

All three arms reduce the same statements. The requests before the guide were served from one
set of calls, and the harness asserted that the condensed levels are equal.

**Classes.** They are blind ([evidence-classify.json](evidence-classify.json)): an Opus 5.5
subagent at effort high classed every rewritten or dropped opening of every arm, shuffled, with
the arm hidden.

- The seen set (12 items) was classed after the final run.
- The unseen set (6 items) was classed in its own pack after the continuation.
- No item was unsure, so none went to Fable.

| Document | Group | old | A | B | B: other sentences rewritten |
|---|---|---|---|---|---|
| `p01-ds-workflow-instance` | seen, short | **rewritten**: kind or purpose | **rewritten**: other | **rewritten**: other | 0 / 3 |
| `p02-ds-monitor` | seen, short | kept | kept | kept | 0 / 2 |
| `p03-apisix-dashboard` | seen, short | kept | kept | kept | 0 / 3 |
| `p04-apisix-zipkin` | seen, short | **rewritten**: kind or purpose | kept | kept | 0 / 3 |
| `p05-argocd-getting-started` | seen, short | kept | **dropped**: other; second opening kept | **rewritten**: other | 0 / 4 |
| `p06-argocd-sync-waves` | seen, short | kept | kept | kept | 0 / 4 |
| `p07-harbor-gc` | seen, short | **rewritten**: kind or purpose | kept | kept | 0 / 3 |
| `p08-harbor-log-rotation` | seen, short | kept | kept | kept | 0 / 3 |
| `p09-k8s-logging-zh` | seen, short | **rewritten**: other | kept | kept | 1 / 4 |
| `p10-k8s-dashboard-zh` | seen, short | **rewritten**: kind or purpose | kept | kept | 0 / 4 |
| `s01` to `s07` (7 documents) | seen, short | kept | kept | kept | 1 / 7 |
| papers 1, 3, 20, 2, 4, 6 | seen, paper, long | kept | kept | kept | 2 / 41 |
| `manual` | seen, long | **rewritten**: kind or purpose | **rewritten**: other | **rewritten**: other | 0 / 19 |
| `m01-build-cache-incident` | unseen, short | kept | kept | kept | 0 / 2 |
| `m02-order-db-incident-zh` | unseen, short | **rewritten**: other | kept | kept | 0 / 3 |
| `m03-platform-sync-minutes` | unseen, short | kept | kept | kept | 0 / 1 |
| `m04-release-review-minutes` | unseen, short | kept | kept | kept | 0 / 1 |
| `m05-account-review-policy` | unseen, short | **rewritten**: other | kept | kept | 0 / 1 |
| `u06-auto-alumni` | unseen, short | kept | kept | kept | 0 / 1 |
| `u07-rfc-c-str-literal` | unseen, short | **rewritten**: kind or purpose | kept | kept | 0 / 2 |
| `u08-rfc-demote-darwin` | unseen, short | kept | kept | kept | 1 / 3 |
| `u09-registry-deploying` | unseen, short | **rewritten**: other | **rewritten**: other | kept | 0 / 4 |
| `u10-rocketmq-deployment-zh` | unseen, short | kept | kept | kept | 0 / 3 |
| `u11-rocketmq-controller-design-zh` | unseen, short | kept | kept | kept | 0 / 4 |
| `l01-rfc-try-trait-v2` | unseen, long | kept | kept | kept | 0 / 4 |
| `l02-kep-node-swap` | unseen, long | kept | kept | kept | 2 / 5 |
| `l03-rocketmq-operation-zh` | unseen, long | kept | **rewritten**: other | kept | 0 / 8 |
| `paper-7` | unseen, paper, long | kept | kept | kept | 0 / 4 |
| `paper-14` | unseen, paper, long | kept | kept | kept | 1 / 4 |

| Counts | old | A | B |
|---|---|---|---|
| First openings rewritten or dropped, 40 documents | 10 (6 kind or purpose, 4 other) | 5 (all other) | 3 (all other) |
| on the 24 seen / the 16 unseen | 6 / 4 | 3 / 2 | 3 / 0 |
| Overviews without an opening | 0 | 0 | 0 |
| Second openings sent / kept | — | 1 / 1 (p05) | 0 / 0 |
| Long documents (12): first openings rewritten or dropped | 1 | 2 | 1 |
| Other sentences rewritten | 14 / 150 | 14 / 150 | 8 / 150 |

**What the verify objected to in arm B's three** (paraphrased):

- **p01:** the opening defined a workflow instance as what a run of a workflow definition
  produces. The cited section never gives that definition, and the repair cut the clause.
- **p05:** the opening called Argo CD "a tool" that is set up with kubectl, a kubeconfig, CoreDNS
  and its CLI. The text gives neither the definition nor that framing.
- **The manual:** the opening said Pandoc's conversion is lossy "to simpler formats". The text
  says conversion from formats more expressive than pandoc's Markdown is lossy, and the repair
  fixed the clause.

**Mechanisms, checked offline from the saved records:**

- **The guide is not the cause.** Arm A, with no guide, failed on the same three documents.
- **p01 and p05.** Both objections are to a definition the text does not give ("is the instance
  produced…", "is a tool…"), and v2 asks the opening to "name the subject and say what it is".
  That link is my reading, not a measurement: v1 never ran on these two pages.
- **The manual is a separate mechanism.** The first condensed statement it reduces already says
  "with lossy conversion to simpler formats", and #375's condensing check kept it. That check
  judges a condensed sentence against the statements it cites, while the overview's opening is
  judged against the sections' text, and that check objected. The cause is in the condensing
  level (#371, #383), not in this ticket's prompts.

## The second opening ([evidence.json](evidence.json), `forced`)

**Forced control** (positive control, not a bar). Arm B ran with the reduce's first sentence made
to cite nothing, so the first sentence is dropped as `NO_SOURCES`:

- **Uses:** 5 of 5.
- **Kept, and published first:** 4 (papers 3, 20, 6 and p04).
- **Dropped:** 1 (p01). The verify objected to the same definition as in the final run, and its
  rewrite placed the instance operations on the DAG page, which the text does not. That overview
  starts with its next sentence, as specified.

**Without forcing**, the second opening ran once in the whole round: arm A on p05, where it was
kept. It never ran in arm B.

## Standalone: blind readers with controls ([evidence-standalone.json](evidence-standalone.json))

1. **Readers.** Three Opus 5.5 readers at effort high read the 40 arm-B overviews only, shuffled
   and under random codes. For each they wrote what the document is and what it covers.
2. **Matchers.** A matcher saw each document's text and two reader accounts in seeded order: its
   own, and a control's, which is a similar document's account (`control_of`).

| Check | Result |
|---|---|
| Own account judged a match | 40 of 40 |
| Control's account judged no match | 40 of 40 |
| Unsure, sent to Fable | 0 |
| The reader's own view: first sentence says what the document is | 36 of 40 |
| The reader's own view: overview stands alone | 33 of 40 |

The last two rows are the readers' yes/no answers, not a bar. The seven "no" answers to "stands
alone", in the readers' words, shortened:

- **p01:** starts mid-procedure, never names the product (first sentence: no);
- **p02:** the product is never named (first sentence: no);
- **u08:** opens with an argumentative claim; "the RFC" is not introduced (first sentence: no);
- **u10:** the system being deployed is never named (first sentence: no);
- **u11:** terms used without introduction;
- **m03:** "the chair", "the old log shipper" as known things;
- **paper-3:** unexplained result labels.

## Paired comparison, A against B ([evidence-paired.json](evidence-paired.json))

**Method.** Opus 5.5 at effort high judged each document's A and B overviews blind, in both
orders, with the two orders in different packs and different judges. "Improves" was fixed in the
plan before any call:

- a document is a win only when both orders pick the same arm;
- a split, or a tie in both orders, is a tie;
- B improves if it wins more documents than A.

**Result: B does not improve on A.**

| B wins | A wins | Ties (split) | Ties (both orders) | Identical overviews |
|---|---|---|---|---|
| 4 (u06, u07, u09, s03) | 5 (manual, paper-14, p04, s05, s06) | 13 | 18 | 0 |

## Generated kinds and points (arm B)

These are model phrases. Model names are replaced with `[model]` and company names with
`[company]`. The leak check ([evidence-leak.json](evidence-leak.json)) found no kind phrase, nor
its head noun, in an arm-B overview without it also being in the title or the statements.

| Document | Kind | Points |
|---|---|---|
| `p01-ds-workflow-instance` | 工作流实例使用说明文档（操作指南） | 通过DAG页面查看任务状态、日志和历史; 查看工作流实例的启动参数与全局、局部参数; 实例可执行的操作：编辑、重跑、恢复失败、停止等; 编辑仅适用于成功、失败或停止状态并可同步工作流定义; 停止、暂停、恢复暂停和删除操作的具体行为; 甘特图按拓扑排序和运行时间展示任务实例 |
| `p02-ds-monitor` | 产品功能说明文档（监控中心用户手册） | 监控中心的三大组成：服务管理、统计管理、审计日志; 服务管理监控各服务健康状况及Alert Server信息; 统计管理展示命令与失败命令列表及数据来源表; 集群总览取代原Master、Worker页面，按层级拓扑展示; 节点显示CPU和内存利用率，查询失败时显示未知; API的RPC端口配置、内网放行要求及旧页面跳转调整 |
| `p03-apisix-dashboard` | 产品概述与使用指南（Apache APISIX Dashboard） | 如何在 config.yaml 中配置内嵌 Dashboard; Admin API 的 IP 白名单与 API Key 设置; 在 Dashboard 中输入 Admin API Key 验证使用; Dashboard 重构的背景与演进历程; 重构目标：简化架构、用户体验、版本同步、生产就绪; 旧版 3.0.1 的适用范围与新用户建议 |
| `p04-apisix-zipkin` | APISIX zipkin 插件使用指南（操作教程） | 在 Docker 中启动 Zipkin 并创建启用 zipkin 插件的路由; 在 Zipkin Web UI 查看默认 span 版本 2 的 trace; span 版本 2 中 proxy 与 response 的含义; 更新为 span 版本 1 后 span 结构不同; 在 Jaeger 中启动并通过 Web UI 查看 trace; 自定义日志格式，使用 zipkin 追踪变量并重新加载生效 |
| `p05-argocd-getting-started` | a step-by-step getting-started tutorial | Prerequisites: kubectl, kubeconfig, CoreDNS, and the Argo CD CLI; Installing Argo CD with the stable manifests and certificate considerations; Exposing the API server via LoadBalancer, ingress, or port-forward; Logging in with the CLI using the initial admin password; Optionally registering an external cluster to deploy apps to; Creating and syncing the guestbook app via CLI or UI |
| `p06-argocd-sync-waves` | technical documentation (Argo CD user guide) | Sync phases and hooks: PreSync, Sync, PostSync, SyncFail, and failure behavior; Sync waves: integer ordering, default zero, delay between waves; Combining phases and waves: ordering rules and health checks; Hook cleanup via delete policies and PreDelete/PostDelete hooks; Cautions for hooks: idempotency, secrets ordering, limited success checks, long-running hooks |
| `p07-harbor-gc` | Administrator how-to guide (product documentation) | Run garbage collection immediately or as a dry run; Safeguards: two-hour upload protection window, once-per-minute limit; Schedule garbage collection: hourly, daily, weekly, or custom cron; Options: parallel workers and deleting untagged artifacts; Review run history, including dry-run estimates and logs; Stop running tasks; already collected artifacts are not restored |
| `p08-harbor-log-rotation` | Product documentation (Harbor administration how-to guide) | Scheduling log purge: frequency, retention period, event types, dry run or immediate purge; Viewing Purge History: task ID, trigger, status, timestamps, logs link; Estimating artifacts to be purged through dry run results; Configuring an audit log forward syslog endpoint, optionally skipping the database; Forwarding all purged records to the configured endpoint; Stopping in-progress purge tasks; already purged logs are not restored |
| `p09-k8s-logging-zh` | Kubernetes 官方概念文档（日志架构参考指南） | 容器日志基础：标准输出捕获与 kubectl logs 查看; 节点上的日志处理与 kubelet 日志轮换配置; 系统组件日志位置及轮换注意事项; 集群级日志需独立存储，Kubernetes 不提供原生方案; 节点级日志代理（DaemonSet）的做法; 边车容器方案：传输数据流与内置日志代理的取舍 |
| `p10-k8s-dashboard-zh` | Kubernetes Dashboard 部署与使用指南 | Dashboard 已弃用，建议改用 Headlamp; 访问方式：Bearer 令牌登录与 kubectl 命令行代理; 通过部署向导或 YAML/JSON 清单部署容器化应用; 应用详细配置：必填项、服务、高级选项与资源设置; 导航视图：对象分组、名字空间筛选、存储与日志查看; 管理概述与负载视图：节点、持久卷及应用状态 |
| `s01-etch-daily-check` | 作業標準書（設備日常點檢標準作業程序） | 適用範圍：ET 系列乾式蝕刻機台每日開機與交接班點檢; 涵蓋 Chamber A、B、C 與 Load Lock 點檢項目及權責分工; 點檢步驟：確認狀態與 Recipe、比對參數、洩漏率測試、顆粒檢查、填表簽核; 洩漏率須小於 2.0 mTorr/min 的判定標準; 洩漏率趨勢監控：連三天上升或高於 1.5 即提前安排 PM; 異常處置：NG 設為 DOWN、開維修單，顆粒超規先重測再 chamber clean |
| `s02-cvd-recipe-change` | 作業程序文件（薄膜沉積 Recipe 變更管理程序／SOP） | 文件目的：防止未驗證參數進入量產; 變更流程：新版本草稿、申請單、簽核、生效; 變更分類：Class A/B/C 的驗證與試產要求; 驗證方法：沉積速率模型與均勻度須小於 1.5%; 生效後追蹤 30 天，異常時回復前一版本; CVD-OX-450 v7 至 v8 主沉積參數對照 |
| `s03-wafer-defect-review` | 作業標準(標準作業規範) | 適用範圍:線上缺陷檢測後 wafer map 的判讀、複檢與分類; 目的:使各班判讀結果一致; 三種缺陷型態:中心聚集、邊緣環狀、刮痕,用以辨識成因; 信心低於 0.9 時需人工確認; 每週彙整 Pareto,前三大類別須提出對策; 同批次 2 片以上相同型態:Hold 批次並通知模組工程師 |
| `s04-litho-cd-spc` | 作業標準（SOP，標準作業程序文件） | 文件編號與版本：SOP-LI-0208 第4版; 適用範圍：關鍵尺寸（CD）與疊對的量測; CD-SEM 量測規則：每片量測 13 點; SPC 管制：X-bar 圖單點超限或連續 7 點同側即警報; 警報處置：30 分鐘內開立 OCAP 並重測; 仍超規處置：Hold 批次、檢查曝光機、必要時重工 |
| `s05-tool-alarm-runbook` | 設備異常處理作業手冊（Runbook） | 適用範圍：所有生產機台的 Critical 與 Warning 警報; 責任人：值班設備工程師; 處理步驟：確認警報碼、機台、等級; 未自動停機者手動 Pause 並設為 DOWN（原因 ALARM）; 查 EAP 日誌、評估產能影響，15 分鐘未排除則開維修單並通知主管; 復機條件：警報清除、洩漏率與壓力合格、監控片通過、ET-03 列入檢討 |
| `s06-lot-hold-release` | 作業標準文件(SOP) | 文件編號、版本與負責單位; 批次 Hold 與 Release 的時機:缺陷檢測超規時於該站 Hold; Hold 時須選代碼、填原因與負責單位; Hold 代碼種類:EQ-ALM、EQ-PM、QA-DEF、QA-SPC、ENG-EXP; 各代碼的負責單位與 Release 權責; 處置後經 Release Approval 由品保確認放行,逾時批次每日寄清單給主管 |
| `s07-fab-it-oncall` | 值班操作手冊（On-call 交接與事件處理指引） | 涵蓋系統範圍：EAP、MES、資料平台; 機台事件經 EAP 閘道進入訊息佇列; 最常見值班事件為佇列積壓; 擴充 consumer 前須確認資料庫連線數低於 400; 擴充後觀察 30 分鐘，未下降則升級給應用程式負責人; 每班結束前填寫交接，註明未結事件下一步與負責人 |
| `paper-1` | research paper | WikiSkill framework co-evolving agent skills with a persistent wiki knowledge base; Three-layer architecture: raw traces, wiki knowledge, skills, with gating and rollback; Four agents: Inference Agent, Wiki Maintainer, Skill Proposer, validation gating; Evaluation on five benchmarks and five models against EvoSkill, Trace2Skill, SkillOpt; Gains grow with scale, and skills transfer across models, depending on execution ability; Ablations show persistent wiki is critical; limitations include no wiki pruning |
| `paper-3` | research paper | Problem: human-written and parametric agent skills are unreliable; existing experience methods fragment or depend on order; Method: three-stage parallel trajectory analysis and hierarchical patch consolidation into one skill; Experiments: SpreadsheetBench, OOD tables, math, DocVQA, with [model] models as authors and users; Results: skills deepen or create, transfer across models and domains, beating baselines; Ablations: parallel versus sequential, retrieval memory, agentic analysis, patch selection, learned SoPs; Limitations, compute details, and comparisons with concurrent systems |
| `paper-20` | research paper (machine learning) | Problem: RL reasoning still depends on scarce human-curated data; Absolute Zero paradigm: one model proposes and solves its own tasks; AZR method: code executor, induction, abduction and deduction tasks, Task-Relative REINFORCE++; Results: state-of-the-art coding and math without external data, gains scaling with model size; Ablations and findings: code priors, emergent plans, component importance, failed variants; Limitations and safety: [model] "uh-oh moments", future verifiable environments |
| `paper-2` | research paper | Problem: hand-crafted agent skills scale poorly and prior evolutionary methods are tied to models; EvoSkill framework: Executor, Proposer, Skill-Builder, and Pareto frontier loop with frozen model; Experimental setup on OfficeQA and SealQA with [model]; Results: OfficeQA 60.6% to 67.9%, SealQA 26.6% to 38.7%; Zero-shot transfer of SealQA-evolved skill to BrowseComp, +5.3%; Related work, conclusions, and future directions like shared skill libraries |
| `paper-4` | research paper | SkillOpt method: optimizing a text skill document for frozen agents via bounded edits; Core mechanisms: reflection, validation gating, rejected-edit buffer, slow/meta updates; Headline results: best or tied on all 52 cells, [model] gains; Ablations showing which components drive the gains; Transfer across models, harnesses and benchmarks, plus compact skills and cost; Limitations and experimental protocol details |
| `paper-6` | research paper | Problem: skills may not fit tasks, and outcome-supervised revision is costly or unavailable; Method: paired with/without-skill audits, PACE diagnosis, Refine or Repair, task-compiled verifier; Setup: 89 SkillsBench tasks, 8 domains, [model], at most five audits; Results: 73.9% mean reward, +33.0 over no-skill, +17.2 over curated; Ablations: matched pairs, adaptive mode routing, and multi-round revision each improve reward; Failure analysis and caveats: frozen-agent failures dominate; cross-paper comparisons not controlled |
| `manual` | software reference manual (command-line tool and library documentation) | What Pandoc is: a document converter built around an AST; Basic usage, command-line options, and defaults files; Templates, variables, and exit codes; Extensions and Pandoc's Markdown syntax, including citations; Output features: slide shows, syntax highlighting, custom styles, EPUB; Accessible PDFs and security guidance such as --sandbox |
| `m01-build-cache-incident` | incident report (post-incident review) | Build cache write outage on 2026-03-14 lasting 2 hours 47 minutes; Impact: CI median time rose 9 to 41 minutes, 312 of 1,860 pipelines timed out; No build outputs were lost; Timeline: compaction started 08:55, volume filled 09:12, restart at 11:59 restored writes; Root cause: compaction needed 180 GB free but only 100 GB remained; Prolonged by cache server not refreshing free space until restarted |
| `m02-order-db-incident-zh` | 事件報告（資料庫連線耗盡事故後檢討） | 事件摘要：影響時間約 47 分鐘、18% 下單請求出錯; 時間軸：從設定變更、擴容、告警到回滾完成; 根本原因：每 Pod 連線池乘以 Pod 數超過資料庫上限; 改善措施：管線檢查、閒置逾時、使用率告警、可重試錯誤碼; 改善措施期限：5 月 13 日至 27 日 |
| `m03-platform-sync-minutes` | meeting minutes | Attendees: platform lead, engineers, SRE on call, product manager, security observer; Night-time batch workloads move to scale-to-zero node pool with quota only there; Old log shipper removed from base image on 2026-07-01, with chair-approved exceptions; Next sync moved to Wednesday; Base image upgrade status: 64 of 81 services migrated, 17 blocked by native library incompatibility; Compatibility image usable until 2026-08-31, built by one engineer by next sync |
| `m04-release-review-minutes` | meeting minutes (release go/no-go review decision record) | No-go decision for the 2026-06-19 release of Release 4.2; Cause: high-severity export defect dropping last row of reports over 10,000 rows; Fix not yet run through the full regression suite; Release rescheduled to 2026-06-23 after regression run on 2026-06-22; Fallback if fix fails: ship without it, export capped at 10,000 rows; Fallback includes known-issues note and informing customers of the new date |
| `m05-account-review-policy` | access control policy | Covers production systems storing customer data, including user, service and break-glass accounts; System owners approve access through the portal; Access ends on leaving or after team changes; Service keys must be owned and expiring; Exceptions last at most 12 months; Quarterly owner reviews, with unconfirmed access removed within 5 working days and security team enforcement |
| `u06-auto-alumni` | policy | Purpose: improve planning, clarify election participants, and give people an easy exit; Council keeps rust-lang/team membership current; Annual survey of everyone except alumni-only members, inviting removal requests; Non-responders may move to alumni after six months of inactivity; Exceptions: activity checks or a vouching team member showing activity; Removal PR open at least 10 days; alumni may rejoin |
| `u07-rfc-c-str-literal` | Rust language proposal (RFC) for C string literals | Adds c"…" and cr#"…"# literals of type &core::ffi::CStr; Makes CStr a lang item; Accepts quote, Unicode and byte escapes, UTF-8 encoded; nul bytes rejected; Excluded from concat! and format_args!; Rationale: cstr!() macro is complex; c"" supports UTF-8 and arbitrary bytes; Future ideas: concat! support, FFI-safe CStr, Unicode in b"", more prefixes |
| `u08-rfc-demote-darwin` | Rust RFC proposing demotion of a platform target from Tier 1 to Tier 2 | Motivation: [company] ending free x86_64 macOS runners, low downloads; Timeline of [company]'s architecture transition and Rust's aarch64 promotion; Plan: last Tier 1 release, then Tier 2 with host tools; Publicity via Rust Blog post and release announcements; Alternatives considered: Rosetta 2 CI, Foundation-funded runners, third-party resources; Extra testing after demotion to be evaluated separately |
| `u09-registry-deploying` | deployment how-to guide | Starting a local registry quickly and its test-only default settings; Pushing and pulling images, with custom ports and storage locations; Securing the registry with TLS certificates for external access; Running the registry as a Swarm service with load balancing and header requirements; Restricting access with basic or advanced authentication; Air-gapped setups and handling non-distributable layers |
| `u10-rocketmq-deployment-zh` | 部署指南（消息队列部署架构与搭建步骤说明） | 单master模式：配置最简单但风险最高，仅适合本地测试; 单master搭建顺序：先启动NameServer再启动Broker; 多Master模式：性能最高，宕机期间未消费消息影响实时性; 多Master多Slave异步复制：性能接近，主盘损坏会丢少量消息; 多Master多Slave同步双写：可用性高，但性能略低且不自动切换; 同步双写配置要求：master的brokerId为0，slave大于0 |
| `u11-rocketmq-controller-design-zh` | 技术设计文档（RocketMQ Controller 模式方案） | 引入 Controller 模式的背景与现有 Raft 模式的不足; 核心组件：DledgerController、SyncStateSet、AutoSwitchHAService、ReplicasManager; MasterEpoch、StartOffset 与 EpochFile 的基本概念; Master/Slave 切换流程与 Handshake 截断算法; 复制流程与 Handshake、Transfer 阶段的数据包交互; 选主触发及 SyncStateSet 的 Shrink 与 Expand 变更 |
| `l01-rfc-try-trait-v2` | Rust language design proposal (RFC) for the Try trait and ? operator | Replaces RFC #1859 with a two-trait Try and FromResidual design; Introduces ControlFlow and residual types to control ? interconversions; Moves From conversion into implementations; removes accidental Option/Result interconversions; Explains rationale, rejected alternatives, drawbacks, and optional edition-based compatibility; Lists unresolved naming and trait-splitting questions for nightly; Sketches future uses: try blocks, yeet, and HKT-like families |
| `l02-kep-node-swap` | Kubernetes Enhancement Proposal (design specification) | Motivation: why Linux swap support is wanted and its use cases; Scope: goals, non-goals, and the three swap scenarios; Design: NodeSwap gate, LimitedSwap/NoSwap, CRI and kubelet API changes; Risks, security concerns, best practices, and swap limit calculation; Test plan and alpha/beta/GA graduation criteria; Production readiness, rollout and rollback, monitoring, and implementation history |
| `l03-rocketmq-operation-zh` | RocketMQ运维管理手册 | 集群部署模式及优缺点对比; mqadmin工具使用与通用规则; Topic、集群、Broker相关命令; 消息、消费者、连接及NameServer命令; 运维常见问题与解决方法; msgId与offsetMsgId的区别 |
| `paper-7` | research paper | SICA: a coding agent that edits its own codebase to self-improve; Gains from 17% to 53% on SWE Bench Verified subset; Method: archive-based loop, best agent as meta-agent, utility function; Initial agent design: tools, sub-agents, asynchronous overseer, context ordering; Experiments, results, and limitations, including weaker gains on reasoning tasks; Safety considerations, related work, and future directions |
| `paper-14` | research paper | Problem: AI agents need memory, but existing methods use predefined strategies; SelfMem approach: agent-controlled memory workspace, tools, and feedback signals over immutable transcript; Experimental setup: BEAM benchmark at 100K, 500K, 1M tokens against many baselines; Results: best scores across scales at lower cost than MemGPT, A-Mem, Mem0; Strategy refinement analysis: held-out gains and compact-memory policy learned by optimizer; Limitations: BEAM only, refinement at 100K scale, shared baseline harness |

## Interruptions, a harness defect, and the order of the sends

- **The final run was not interrupted.** All 48 A and B results and the `done` marker were saved
  at 18:39:23, the time of its last send.
- **Guide retries.** One guide (B, `p03-apisix-dashboard`) was refused for a kind over its size
  bound, and the stage's retry answered within bounds.
- **The stop.** I stopped the phase chain before `unseen` under the stop rule.
- **The continuation** (`unseen`, then `forced`) ran from 21:35 after the user's ruling. Its only
  method change since the final run is the code review's fix (commit "#401 review: the summary
  goes on only past a missing answer"): a bug no longer passes as a failed guide or opening. The prompts, and therefore the label `ac6356854ae8`, are those of the final run.
- **A harness defect.** The zero-spend gate had run the unseen flow on m05 and u11 against the
  meter's fake, and it wrote those fake answers (27 entries) into the cache that the real
  `unseen` run reads. The first unseen pass therefore served fake chunk and guide answers to
  m05 and u11. It made 24 real sends on top of them (US$0.0958), and their records showed the
  fake guide's kind "fake document".
  - **The fix.** I found it in the scored output. The gate now writes to its own cache. I moved
    the 27 entries and the six m05 and u11 results to
    `~/kp-data/401/r2/quarantine-gate-cache-in-unseen/`, and re-ran only those two documents, in
    all three arms, from 21:48 (49 sends, US$0.2398).
  - **What else it touched.** No other document read a gate entry: every other cache entry
    postdates the gate. No other phase shares the gate's cache.
  - **The tables** use the re-run. The 24 wasted sends stay in the ledger total.
- **Status.** Every send in the round returned HTTP 200, and none was estimated.

## DEV spend ([estimate.json](estimate.json))

The ledger is `~/kp-data/401/r2/ledger.jsonl`, at list price. The meter refuses a line at 1.5
times its estimate.

| Budget line | Sends | US$ | Estimate (US$) |
|---|---|---|---|
| iterate (v1, v2) | 246 | 2.2037 | 2.9620 for up to 3 iterations |
| final | 361 | 2.4459 | 2.3666 (1.03 times) |
| unseen (with the m05 and u11 re-run) | 613 | 3.5746 | 2.9260 (1.22 times) |
| forced | 57 | 0.5037 | 0.4133 (1.22 times) |
| **total** | **1,277** | **8.7279** | of the US$10.00 cap |

The judges ran as subagents on the session subscription, with no DEV spend.

## Planning: `planned()` and #402's tables

**What `planned()` counts:**

- One guide, plus up to four requests for the second opening (`OVERVIEW_EXTRA = 5`).
- The last reduce, sized with the largest guide (`LARGEST_GUIDE`).
- The overview's budget share, which adds the guide's round and the second opening's rounds
  (`OVERVIEW_TAIL_ROUNDS = 2 × CHUNK_ROUNDS + 1 + CHUNK_ROUNDS`).

**What the tests check.** The 1 MB plan rows run each sentence repaired, and also the worst case:
the first sentence is dropped after repair, and the second opening is then repaired. Every row's
overview sends stay at or below `planned()`.

**#402's offline tables and its end-to-end run**, rerun at the frozen method
([#402](../402/README.md)):

| Measure | Before | After the rerun |
|---|---|---|
| Largest request (estimated tokens) | | 17,672, within 20,000 |
| Budget, ten shapes | 1.1 to 2.9 hours | 1.1 to 3.0 hours |
| Due offset, ten shapes | 1.4 to 3.8 hours | 1.4 to 4.0 hours |
| Worst shape found: budget / due offset | 6.41 / 8.39 hours | 6.51 / 8.59 hours |

The 10-hour polling allowance still holds: 8.59 hours, plus 0.5 hours, plus under a minute, is
about 9.1 hours.

## Rerun

```sh
set -a; . ~/.config/kp-dev/anthropic.env; set +a
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py estimate      # no send
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py gate          # no send, meter fake, its own cache
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py iterate LABEL
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py final         # then unseen, forced
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py score         # leak, iterations, ledger
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py classify      # and classify-unseen; classes reads the answers
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py readers       # then matchers, standalone
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py pairs         # then paired
```
