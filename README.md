# Codex 工程与研究工作台

在浏览器打开 [本地工作台](http://127.0.0.1:18765/)。可以提交工程或研究任务、指定一个已经停止的本地 Codex 聊天、查看恢复时间和审批、检索能力，以及比较同一任务的真实产物和用量。关闭页面或 Codex 桌面窗口后，Windows 计划任务继续工作。

## 无人值守运行

在项目根目录执行以下命令。首次安装需要当前 Windows 用户已通过 Codex CLI 登录，且可运行 Python 3.11 或更高版本。

~~~powershell
python -m workbench install
python -m workbench status
python -m workbench quota
~~~

安装注册两个当前用户登录触发的任务。CodexEngineeringWorkbench 负责工程队列、SQLite 和本地网页。CodexEngineeringWorkbenchGuard 每 15 秒检查运行状态，监督程序失去进程锁后请求重新启动。守护程序向 Windows 请求在无人值守期间保持系统唤醒，显示器仍可熄屏，锁屏仍可工作。显式睡眠、合盖策略、关机、断电及注销会影响运行；重启后在当前用户登录时继续。两个计划任务均可通过 Windows 任务计划程序查看。

监督程序每次开启模型轮次前复查与任务有关的账户额度。遭遇官方额度限制时保存原会话 ID、工作目录、操作记录和下一步，释放模型进程。若五小时和周窗口均用尽，会等到两个窗口都有可用额度。等待期间用本地计时器，每分钟左右检查提前刷新；到预定时间再次复查。确认恢复后用原 ID 调用 thread/resume 和 turn/start。登录失效、审批或无法判定是否已产生副作用的操作会进入待处理状态。计划任务有权限读取原账户登录信息，应用数据库不保存认证令牌。

~~~powershell
python -m workbench submit "描述交付物与验收条件" --cwd "D:\你的项目"
python -m workbench sessions
python -m workbench attach "继续原目标并验证交付物" --thread 会话ID --cwd "D:\原工作目录"
python -m workbench watch-chat --thread 会话ID --cwd "D:\原工作目录"
python -m workbench pause 任务ID
python -m workbench resume 任务ID
python -m workbench cancel 任务ID
python -m workbench reload
python -m workbench stop
python -m workbench start
~~~

新提交的工程位于独立工作副本，任务详情显示交付目录。干净 Git 仓库使用独立 worktree，其他项目复制当前文件并排除本地运行数据、依赖缓存及目录链接。显式接管聊天时使用原会话目录。reload 在正式轮次结束时更新进程；stop 停止模型调度并释放自动防睡眠请求。uninstall 注销两个计划任务，任务库和产物保留在磁盘。

**继续原来的桌面聊天。** 选择“监听这条聊天”，或运行 watch-chat。可以在聊天仍在工作时登记。独立守护程序读取所选聊天的最新轮次，只在它以官方 usageLimitExceeded 错误结束时安排续跑。恢复前再次核对轮次 ID；如果用户已手动继续，则交还给新轮次。恢复使用原聊天 ID，正常回复写回原聊天，完成后回到监听。当前状态和最近检查时间在任务页可见。暂停与终止可关闭这个监听。桌面列表中未选定的聊天不会自动登记。

**运行聊天自动归档。** 监督程序每分钟检查工作台自己创建的后台改进、领域准备、回放、对照评测和续跑验收。完成满 10 分钟后，再向 Codex 核对聊天状态和最后一轮。用户已接着聊过或已在服务端分组的聊天会保留。两轮续跑验收须完成第二轮，独立的桌面验收脚本则在标记验证通过后当场归档自己的临时聊天。归档记录写入 SQLite；手动恢复后不会因同一次运行再次归档。正式项目和手动托管的聊天由用户管理。归档聊天可在 Codex 的已归档列表找回，运行结果和用量仍可在工作台查看。

**按重置时间唤醒 Windows。** 额度等待入库后，工作台为最早的截止时间维护一个一次性 Windows 任务，启用 WakeToRun 和电池运行。它复查账户并唤起监督程序。从 2026-12-01 起，本机当前平衡电源计划的接电、电池 RTCWAKE 均按用户授权设为 1。可用下列命令核对。合盖可能进入新型待机；定时器能否把特定硬件从该状态唤醒还取决于系统和固件。关机及注销期间的本地工程在下次登录时恢复。

~~~powershell
powercfg /query SCHEME_CURRENT SUB_SLEEP RTCWAKE
Get-ScheduledTask -TaskName 'CodexEngineeringWorkbench*'
~~~

## 从陌生需求开始

在任务页提交完整交付需求。项目目录可留空，工作台会创建独立工作区。首轮会按需求选择通用交付、宿主扩展或科研流程，并记录可见的本地工具、候选 Skill、已配置的 MCP 名称和可用的项目能力。MCP 配置表示候选入口，实际调用前仍须核实权限和可用性。任务详情保留本次选择；初始计划允许按验证结果调整。

扩展任务先确认宿主版本和可复用的入口，再打通一个最小样例。共享的适配层可以供后续功能复用。[两个《杀戮尖塔 2》模组原型](pilots/spire2/README.md)展示了共享实现和测试边界。

任务完成时，工作台自动收集工作区中的 workflow-observation.json 候选。候选须指向本次工作的验收记录，可通过 workflow-candidates 查看。使用 workflow-record 登记已经复核的经验，同一条记录在两个不同领域各有独立材料后，才会进入对应工作流的后续提示。

~~~powershell
python -m workbench submit "给陌生宿主做一个可验证的插件原型"
python -m workbench submit "调研一个想法是否值得投入，给出最小复现实验" --kind research
python -m workbench workflow-candidates
python -m workbench workflow-record delivery 领域 "可复用的判断或步骤" 验收记录路径
~~~

## 能力积累与评测

从能力库授权本地 Keil 工程目录、Skills 目录或项目说明集合。条目带来源、版本、范围、验证依据和许可备注。清单解析、实际编译和硬件验证分别记录。空闲时监督程序会选择有新证据的候选，已有固件项目支持生成并验证组件头文件索引；有真实测试命令记录的项目支持在独立副本复验。只有通过验证的候选才进入能力库。当前假设均已验证时，服务持续观察来源变化和新任务；同一输入重复运行不会当成收益。能力库支持启用历史版本。

空闲改进开启后，正式队列清空时会轮流生成软件与集成、数据与自动化、科研与复现、硬件与嵌入式、交互与创作、文档与交付、运维与质量的模型任务。每次处理一个具体问题，记录可复用入口、最小验收、适用边界及下一轮待核验的点。后续轮转会重查上游并补充基线或边界。独立核对程序从公共 Git 仓库读取固定版本下的入口文件和许可材料，能定位的来源会进入能力库，供后续相关需求检索。本地安装、行为和许可适用性仍依赖任务里的实际验收。

在「任务 → 持续领域准备」可看到模型轮次、App Server 报告的 token 和等待时间。任务详情保留运行日志、会话 ID 和额度周期。正常完成后自动排入下一领域；收到额度限制时保留当前任务，等官方窗口恢复后继续。账户额度页面显示整个账户消耗，工作台用量账本可核对单条后台任务。关闭「空闲改进」可暂停后台队列，正式任务仍可提交。

Keil 组件索引在本机读取 `User/main.c` 和 `Hardware/*.h`，记录主程序提及的函数在本项目头文件中的唯一普通声明。注释、字符串、宏定义和重名冲突会被排除。任务请求具体函数时，工作台先核对当前副本的源码指纹，再提供对应头文件。空闲时约每五分钟检查变更，文件改名也会触发更新。该索引用于源码定位，条件编译、链接和上板须分别验证。

在源码指纹一致的 17 个历史工程上，旧索引流程记录了 1,998,998 token 和 993.39 秒模型执行时间。本地重放读取并解析同一批源码约 0.18 秒，使用 0 模型 token。旧答案的 69 项映射中，65 项一致。另 4 项来自已注释的串口调用或带全角分号的无效声明。本地扫描还找到 4 项旧答案遗漏的映射。这组数据只衡量索引生成。逐项目结果见[头文件索引重放报告](reports/header-index-replay.json)。

工作台从工程记录学习 Python unittest 入口时，会保留支持的发现目录和测试文件模式。在原任务和独立副本中，命令均须成功，并输出至少一项实际运行的测试，才会登记为可复用命令。全部跳过、零测试、没有计数或执行目录不符的记录不能作为通过依据。

首批真实案例使用本机 STM32 PWM 工程。用 LED 样本验证组件解析器，在隔离的 Keil 工程中完整链接，得到 0 个错误、3 个警告。随后对舵机和直流电机两个样本分别执行两次普通基线和两次工作台评测。8 次结果均正确识别 5 个参数。尚未进行实物上板测试。

| 单次中位数 | 普通 Codex | 工作台 |
|---|---:|---:|
| 参数核对得分 | 5/5 | 5/5 |
| 总 token | 55,215 | 46,222 |
| 执行时间 | 14.00 秒 | 11.29 秒 |
| 提交至完成，含队列和额度等待 | 45.48 秒 | 107.03 秒 |

样本少、基线先跑，且有两次工作台任务等待真实额度，结果只适用于此次任务。逐次答案、输入摘要、计量及波动保存在 [首份对照报告](reports/first-benchmark.json)。

~~~powershell
python -m workbench report 9faa60b9fa
python -m workbench benchmark "D:\beifen\STM32Project" --repeat 2
python -m workbench snapshot before-change
python -m workbench compare manifest.json --left before-change --right workbench --repeat 2
~~~

自定义清单包含 model、effort、cases。每个案例指定 id、goal、files 和 expected。files 是相对清单目录的输入文件列表。expected 是在执行前冻结的 JSON 字段和预期值；目标应要求模型在 result 中给出 JSON 对象。两个组使用独立副本和相同的只读权限。需要真实项目收益归因时，使用 link-benefit 配对满足相同输入、模型、任务和得分的记录。record-cost 可补录独立获知的建设成本。未知用量保留为空。

## 科研证据

研究页通过 Crossref 检索及核对 DOI、标题、作者、年份和出版物。可以导入已确认身份的全文片段或摘要，记录章节和逐字引文。工具验证引文位置；释义须单独核对语义，并记录判断理由。研究问题可以同时保留支持与反对证据。未取得全文的记录会标注摘要范围。

研究交付记录既有工作、基线或数据、反例以及复现条件四条检索轨迹，并写清可用资源、测量指标、失败条件和最小实验。事实可以引用已复核的数据库主张，或使用带版本的 arXiv HTML 原文短引文。监督程序回读作者原文，验证标题、章节和引文，再核对推断所指向的事实。选「开始试跑」还须同时具备四条检索轨迹、至少一条全文事实以及可用资源。资料不足时可交付暂缓或证据不足的结果。程序校验文献定位与交付条件，解释是否符合原文仍依赖独立语义复核。

~~~powershell
python -X utf8 -m workbench research-audit pilots/research/self-evaluation.json
~~~

## 复现与状态

~~~powershell
python -m unittest discover -s tests -v
python -X utf8 tests/replay_header_index.py
python tests/live_resume.py
python tests/live_wake.py
python tests/live_wake.py verify
python tests/live_desktop.py
node tests/ui_smoke.mjs
~~~

单元与进程测试使用独立临时库和模拟额度。live_resume 使用两次真实的低风险模型调用。live_wake 使用已经安装的实际监督程序，第一轮记住随机标记，插入短暂的模拟额度等待，第二轮由后台自行唤醒并取回标记。verify 只读验收结果。界面测试使用独立的本机 Edge 配置。

默认状态目录是 .workbench，可用 WORKBENCH_DATA 指向隔离的测试目录。运行时数据、会话关联、用量、脱敏事件、独立工作副本和能力验证记录保存在该目录，不提交到 Git。可在任务详情查看检查点和运行日志。版本控制包含实现、回归和首批评测结果。

跨夜实测中，正式工程在北京时间 2026-11-30 23:13:45 收到服务端用量限制，次日 09:51:10 由监督程序在同一会话启动新轮次。Windows 于 09:50:36 记录唤醒。续跑产出的只读巡检工具可用以下命令运行，既不调用模型，也不创建新任务。

2026-12-01 晚上的一次真实限额中，官方预计重置时间为 20:27:07，Windows 在 20:27:08 触发回调，工作台于 20:27:11 确认可用，20:27:18 已在原会话开工。此记录来自工作台任务。live_desktop 另行验证从工作台之外创建的会话，两轮模型调用和聊天历史回读均使用真实 Codex，仅将第一轮的终止分类注入为额度错误。

~~~powershell
python -X utf8 night_status.py --data .workbench
~~~
