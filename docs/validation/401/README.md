# #401: the overview's opening sentence, round 2 on the DEV model

**Verdict: arm B fails B3, and round 2 stopped there under the plan's stop rule.** On the 24 seen
documents, arm B had 3 first openings rewritten for reasons other than kind or purpose. B3 allows
at most 2 over all 40 planned documents, so no result on the 16 unseen documents could bring B3
back under its bar. The plan says "if exceeded, stop and report" ([plan.md](plan.md), B3). The
other bars, counted on the seen documents only:

| Bar | Arm B on the 24 seen documents | Result |
|---|---|---|
| B1: 0 openings rewritten or dropped for kind or purpose | 0 (old: 5) | pass on the seen set |
| B2: 0 overviews without an opening | 0 | pass on the seen set |
| B3: other-reason rewrites at most 2 | **3** (p01, p05, the manual) | **fail** |
| B4: long documents no worse than old | 1 against old's 1 (the manual, in both) | pass on the seen set |
| B5: other sentences' rewrite rate no higher than old's | 4 / 100 against 11 / 100 | pass on the seen set |
| B6: standalone readers | not run (stop rule) | — |

Not run under the stop rule: the 16 unseen documents, the forced control of the second opening,
the blind standalone readers and matchers, and the paired A-against-B comparison. There is no
"improves" count. DEV spend was **US$4.6496** of the US$10.00 cap on round 2's own ledger, and
US$5.35 is unspent (the estimate for unseen plus forced was US$3.34).

The plan, its samples, bars and the meaning of "improves" were committed (`dbe8955f`) and
[posted on #401](https://github.com/davidlinnnn/data-ingestion/issues/401#issuecomment-7455807619)
before the first round-2 call. Round 1 (a new reduce prompt alone, failed, US$2.1628, its own
ledger) is in [round1/](round1/README.md).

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
- **Bounds**, refused as `SCHEMA_INVALID` (the stage's retry rule then applies): a blank kind, a
  kind over 100 `size()` units, no points or more than 6, a point over 150 units. Fewer than 3
  points are accepted.
- **Record only**: `overview.guide` in the processing record; the content never carries it.
- **Failure**: the reduce runs with the generic instruction, the summary completes, and the record
  holds `{"failed": reason}`. A platform failure such as the request cap still ends the Activity.
- **Condensing groups** get no guide and keep #383's request byte for byte (its hash is pinned).

**The reduce, old against new.** The title line, numbered statements and schema are the same.
With a guide, `<overview_guide><kind>…</kind><points><point>…</point></points></overview_guide>`
(HTML-escaped) follows the statements.

| #383 (old; the stored runs) | #401 (frozen at iteration v2, commit `4c8dc346`) |
|---|---|
| Write an overview of this document in at most N sentences, in the language of the statements, for a reader who has not seen it. First judge from the statements what kind of document it is, then write what a reader of that kind of document needs: what it is, what it covers, and its key rules, steps, findings or figures. Keep each sentence to about 35 words. Each sentence must stand alone (no pronoun or 'this' that points to an earlier sentence), so that the sentences read in order as one paragraph and still read well when one is left out. Use only information in the statements above. For each sentence, list in sources the numbers of the statements it draws on. | Write an overview of this document in at most N sentences, in the language of the statements, for a reader who has not seen it, so that it alone tells that reader what the document is about and its key rules, steps, findings or figures, like an abstract or an introduction. *(With a guide:)* The overview guide above was written by a model from these statements: use it only to choose which points to give and in what order, as far as the statements support them. It is not a source of facts, and its kind is not to be written into a sentence. Open with one sentence on the document's subject itself: name the subject and say what it is, as the statements say it, not what the document does or covers (not 'this document explains how to ...') and not a list of its contents: the sentences after it give those. Name a kind of document, a purpose, an audience or a product only where the title or a statement names it. Keep each sentence to about 35 words. *(Then old's last three sentences, unchanged.)* |

**The second opening.** When the first overview sentence is still dropped after repair, one
`opening` request on the same statements asks for a sentence and that sentence gets the same
verify and repair as any other. Kept, it becomes the first entry. Dropped, or with no usable
answer, the overview starts with the next kept sentence, and `overview.opening` in the record
says which. The prompt:

> Write one sentence, in the language of the statements, on this document's subject itself, for a
> reader who has not seen it: name the subject and say what it is, as the statements say it, not
> what the document does or covers (not 'this document explains how to ...') and not a list of
> its contents. Name a kind of document, a purpose, an audience or a product only where the title
> or a statement names it. *(Then the reduce's sentence rules.)*

Verify, repair, map and section reduce are unchanged; their pinned hashes pass.

## Development, in-sample, arm B ([evidence-iterate.json](evidence-iterate.json))

| Iteration (label) | Papers 3, 20, 6, 2 draws each | p10, 2 draws | Manual | Dev rule | What changed |
|---|---|---|---|---|---|
| v1 (`1c0756dad6b1`) | 6 of 6 openings kept | 2 rewritten: the opening said the page explains how to deploy and use Dashboard | kept | pass | the guide, the subject-only opening, the second opening |
| v2 (`ac6356854ae8`) | 6 of 6 kept | 2 of 2 kept | rewritten: one clause, other | pass | the opening names the subject and says what it is, not what the document does or covers |

Both iterations passed the plan's development rule, which did not say which passing iteration to
freeze. I ran v2 after seeing v1, because p10's two rewrites in v1 looked likely to use B3's
allowance, and froze v2. That choice was in-sample. The guide answered in every development run
within its bounds, Chinese included; no development run sent a second opening.

## Final run on the seen documents ([evidence.json](evidence.json))

- **old**: #352's and #375's stored runs (no send).
- **A**: the frozen method with the guide answered "not sent".
- **B**: the frozen method.
- All three arms reduce the same statements: the requests before the guide were served from the
  stored runs' calls, and the harness asserted that the condensed levels match the stored ones.

The run was not interrupted: it saved all 48 A and B results and its `done` marker at 18:39:23,
the time of its last send. All 361 sends returned HTTP 200, none partial or failed, and no
document was drawn twice. One guide (B, `p03-apisix-dashboard`) was refused for a kind over its
size bound and answered within bounds on the stage's retry.

Classes are blind ([evidence-classify.json](evidence-classify.json)): an Opus 5.5 subagent at
effort high classed all 12 rewritten or dropped first openings of the three arms, shuffled, the
arm hidden. It marked none unsure, so no item went to Fable.

| Document | Group | old | A | B | B: other sentences rewritten |
|---|---|---|---|---|---|
| `p01-ds-workflow-instance` | Markdown | **rewritten**: kind or purpose | **rewritten**: other | **rewritten**: other | 0 / 3 |
| `p02-ds-monitor` | Markdown | kept | kept | kept | 0 / 2 |
| `p03-apisix-dashboard` | Markdown | kept | kept | kept | 0 / 3 |
| `p04-apisix-zipkin` | Markdown | **rewritten**: kind or purpose | kept | kept | 0 / 3 |
| `p05-argocd-getting-started` | Markdown | kept | **dropped**: other; second opening kept | **rewritten**: other | 0 / 4 |
| `p06-argocd-sync-waves` | Markdown | kept | kept | kept | 0 / 4 |
| `p07-harbor-gc` | Markdown | **rewritten**: kind or purpose | kept | kept | 0 / 3 |
| `p08-harbor-log-rotation` | Markdown | kept | kept | kept | 0 / 3 |
| `p09-k8s-logging-zh` | Markdown | **rewritten**: other | kept | kept | 1 / 4 |
| `p10-k8s-dashboard-zh` | Markdown | **rewritten**: kind or purpose | kept | kept | 0 / 4 |
| `s01` to `s07` (7 documents) | Markdown | kept | kept | kept | 1 / 7 |
| papers 1, 3, 20, 2, 4, 6 | paper, long | kept | kept | kept | 2 / 41 |
| `manual` | long | **rewritten**: kind or purpose | **rewritten**: other | **rewritten**: other | 0 / 19 |

| On the 24 seen documents | old | A | B |
|---|---|---|---|
| First openings rewritten or dropped | 6 (5 kind or purpose, 1 other) | 3 (other) | 3 (other) |
| Overviews without an opening | 0 | 0 | 0 |
| Second openings sent / kept | — | 1 / 1 (p05) | 0 / 0 |
| Long documents (6 papers, the manual): first openings rewritten or dropped | 1 | 1 | 1 |
| Other sentences rewritten | 11 / 100 | 9 / 100 | 4 / 100 |

**What the verify objected to in arm B** (paraphrased):

- **p01**: the opening defined a workflow instance as what a run of a workflow definition
  produces; the cited section never gives that definition. The repair cut the clause.
- **p05**: the opening called Argo CD "a tool" set up with kubectl, a kubeconfig, CoreDNS and its
  CLI; the text gives neither the definition nor that framing.
- **manual**: the opening said Pandoc's conversion is lossy "to simpler formats"; the text says
  conversion from formats more expressive than pandoc's Markdown is lossy. The repair fixed it.

**Mechanisms, checked offline from the saved records:**

- **Not the guide.** Arm A, with no guide, failed on the same three documents as B.
- **p01 and p05** both objected to a definition the text does not give ("is the instance
  produced…", "is a tool…"), and v2 asks the opening to "name the subject and say what it is".
  That link is my reading, not a measurement: v1 never ran on these two pages.
- **The manual is a separate mechanism.** The first condensed statement it reduces, kept by
  #375's condensing check, already says "with lossy conversion to simpler formats". That check
  judges a condensed sentence against the statements it cites; the overview's opening is judged
  against the sections' text, and that check objected. The cause sits in the condensing level
  (#371, #383), not in this ticket's prompts.

## Generated kinds and points (arm B, final run)

Model phrases, as generated; names of models a paper mentions are replaced with `[model]` here.
The leak check ([evidence-leak.json](evidence-leak.json)) found no kind phrase, nor its head
noun, in an arm-B overview that the title and statements do not contain. A test checks that the
kind never reaches the content.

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

## Not run, under the stop rule

The final run showed B3 exceeded, so I stopped the phase chain before `unseen`. Not run: the 16
unseen documents the plan lists, the forced control, the standalone readers and matchers with their controls, and the
paired comparison. Their packers, judge instructions and harness code are committed
([run.py](run.py)), so a later round can run them under a new plan.

**The second opening on the DEV model** ran once, in arm A on p05, and was kept; it never ran in
arm B. The zero-spend [gate](evidence-gate.json) ran it end to end on the meter's fake.

## DEV spend ([estimate.json](estimate.json))

Ledger `~/kp-data/401/r2/ledger.jsonl`, list price: 607 sends, all HTTP 200, none estimated.

| Budget line | Sends | US$ | Estimate (US$) |
|---|---|---|---|
| iterate (v1, v2) | 246 | 2.2037 | 2.9620 for up to 3 iterations |
| final | 361 | 2.4459 | 2.3666 (1.03 times; the meter refuses at 1.5) |
| **total** | **607** | **4.6496** | |

## Planning: `planned()` and #402's tables

`planned()` counts one guide and up to four requests for the second opening
(`OVERVIEW_EXTRA = 5`). The last reduce is sized with the largest guide (`LARGEST_GUIDE`), and the
overview's budget share adds the guide's round and the second opening's rounds
(`OVERVIEW_TAIL_ROUNDS = 2 × CHUNK_ROUNDS + 1 + CHUNK_ROUNDS`). #402's offline tables and its
end-to-end run, rerun at the frozen method ([#402](../402/README.md)):

- overview sends at or below planned on every row; the largest request 17,672 estimated tokens,
  within 20,000;
- the ten shapes' budgets 1.1 to 3.0 hours (was 1.1 to 2.9) and due offsets 1.4 to 4.0 hours (was
  1.4 to 3.8); the worst shape found 6.51 hours of budget and 8.59 of due offset (was 6.41 and
  8.39);
- the 10-hour polling allowance still holds (8.59 + 0.5 h + under a minute is about 9.1 hours).

## Rerun

```sh
set -a; . ~/.config/kp-dev/anthropic.env; set +a
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py estimate      # no send
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py gate          # no send, meter fake
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py iterate LABEL
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py final         # then unseen, forced
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py score         # leak, iterations
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py classify      # packs; classes reads answers
```
