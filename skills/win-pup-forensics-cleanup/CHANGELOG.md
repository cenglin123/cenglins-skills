## 2026-12-06 · 1.0.13（锁屏/屏保广告分支、时间线口径与名单约束）

- 来源：2026-12-06 屏保/全屏广告案卷（修订版取证报告与证据包复核）。初版把已安装但未运行的画报程序当主因；现场采样后主因指向文件保险柜产品的锁屏扩展与 CEF 宿主，按「事实 / 推断 / 待验证」分层记录，未把“实际展示”写成已证实。复核同时发现年份误读、隐藏窗口表述、未归档哈希、漏记 BHO 与卸载数据风险等问题。
- `references/known-threats.md` 新增「锁屏/屏保广告线索」：Windows 屏保与第三方锁屏模块的区分、锁屏窗口类与 CEF 宿主、广告链与配置节、安装/启用/运行三态分辨、交互会话空闲周期采样与 `VIS`/`cefHit` 判读；家族线索表增加「锁屏/屏保宿主」行。
- `references/pitfalls.md` 的「取证与结论」新增五条：CEF/Chromium 日志不计年份且 URL 日期段不能定年、`VIS=False` 与 `cefHit=False` 的边界、安装/配置/运行分开归因、相近名按实际观测名匹配、外壳扩展与 BHO 是两个证据面。
- `SKILL.md`：任务路由增加「空闲后全屏壁纸/锁屏广告」分支；第 2 节补日志年份、`VIS` 与“未发现执行证据”口径；检测名单小节修正 `marker` 约束；第 4 节入口增加文件保险柜/加密容器的数据确认门槛（早于停服务、移除模块、删目录和卸载）；第 7 节补「正文哈希必须有归档输出」。
- `references/detection-list.md` 修正 `marker` 契约：路径必须以 `%APPDATA%\`/`%LOCALAPPDATA%\`/`%PROGRAMDATA%\` 开头并指到文件名，用户目录与机器级目录的展开范围分开；客户端对每条规则的每个展开目录按 `LastWriteTime` 降序最多取 20 个匹配文件，在每个文件前 65,536 字节内做不区分大小写子串匹配；补充 `publisher` 可独立命中但须交叉核对、`dir` 精确段匹配与 `bridge` 子串匹配的差异。
- `references/case-history.md` 新增 2026-12-06 案例：锁屏扩展与广告素材的区分、67 条日志与隐藏窗口判据、事实/推断/待验证分层、七项修正点、检测名单 76→83 的映射。
- 联动：生产检测名单由 76 条增到 83 条（`EasyHiderCrate`/`Easyhider`/`拂云科技`/`cef.log` 广告域名 marker、`LdsLite`、`LdsliteProtect`、`安易迅`），版本 `32f334848d65` → `8f98def2f8a4`，`source=custom`，客户端下次心跳拉取。marker 值已在归档 `cef.log` 前 65,536 字节内验证包含，终端实际命中待验证；`安易迅` 按驱动签名 CN 记录，与鲁大师的关系未单独证明。
- 回归：无脚本改动；Windows PowerShell 5.1 `tests/run-tests.ps1` **116 项外层用例通过、0 失败**（含 39 条嵌套快照/差异断言）。准则改动经独立八项复核，阻断项已修正。
- 发布：ZIP 内容通道，服务端按上传递增版本号，本版发布为 1.0.13。

## 2026-12-04 · 1.0.12（挖矿伪装形态线索、独立复核与证据留存等级）

- 来源：2026-12-04 `<host>`（Windows 7 SP1）挖矿与推广软件处置案（定稿报告三轮独立评审 + 本次技能改动八项复核）。该案 10 个假名服务中 9 项经转录确认为 srvany 类包装、第 10 项包装方式未单独留证；门控批处理条件为计数文件/网络连通/CPU 核数；矿池接口仅首次 200 且未存全文。
- `references/known-threats.md` 新增「挖矿伪装形态线索」一节：通用启动器包装的服务族（逐项取证与搜索口径）、条件门控（静态脚本不证明曾命中）、仿冒系统目录/文件名（候选不定性、不驱动删除）、直接硬件访问驱动（分控制集与运行态核对、fltmc 边界、标记删除另行核对终态）、矿池侧证据（初次成功响应全文归档；摘录/404 不支持休眠、跨主机归因、潜伏期与托管结论）。
- `SKILL.md`：description 与识别路由加入挖矿辨识入口；第 6 节新增远程处置后的独立复核要求（执行轮回读只作过程证据；启动类型/运行状态/SCM 对象/注册表键/落地文件分立核对并原样归档；载体副作用单独交代；脚本不可用时不记脚本 final PASS）；第 7 节新增证据留存等级〔归档〕〔记录〕〔自述〕〔未核验〕及各自可支撑的结论强度。
- `references/case-history.md` 新增同日案例条目（9/10 包装口径、未枚举已加载驱动等限制如实记录；钱包、矿池与样本指纹不入库）。
- 回归：无脚本改动；Windows PowerShell 5.1 `tests/run-tests.ps1`：**116 项通过、0 失败**；其中快照／差异专项调用的 Python 测试包含 39 条断言。
- 发布：ZIP 内容通道，服务端按上传递增版本号，本版发布为 1.0.12。

## 2026-12-03 · 1.0.11（远程取证、快照差异与检测名单联动）

- 来源：2026-12-01 两台终端案卷（一台 Windows 7 仅 SMB + 远程注册表 + SCM，一台 Windows 10 需先解除远程 UAC 过滤）与 2026-12-01 的 RAG 检测名单运维记录。
- 新增 `references/remote-forensics.md`：SMB 管理共享、远程注册表（`HKLM` 与 `HKU\<SID>`）、SCM 命名管道（445 上的 `\pipe\svcctl`）的通道、前提与覆盖矩阵；明确进程/内存/事件日志增量不可覆盖；记录“未建立已认证 IPC$ 会话”与“认证后被拒（远程 UAC 为候选原因之一）”的区分判据；通道建立归 `win-remote`，本技能只写取什么与怎么判定。
- 新增 `scripts/snapshot-pup-state.py`：只读状态快照（Python 3 + `winreg`，本机或 `--host` 远程），覆盖卸载项、服务/驱动、svchost 组（命名值）、自启动与 `StartupApproved`、Winlogon/AppInit/IFEO、IE 主页/SearchScopes（机器级在 Main 同级）、BHO/右键/叠加、计划任务、目录逐文件清单（每目录 `ok`/`missing`/`unreadable`/`unreachable`）、顶层目录、`PendingFileRenameOperations`、hosts、进程；输出 JSON + Markdown，按面记录 `ok`/`partial`/`unavailable`。远程全部注册面被拒时向 stderr 与 `meta.errors` 追加 IPC$ 会话提示；摘要表对 `partial`/`unavailable` 面不写 0；任务空 `<Settings/>` 显式判空，`enabled=null` 按默认启用处理。
- 新增 `scripts/diff-pup-snapshots.py`：前后快照差异（删除项、同一对象值变化含任务命令/参数、进程消失、文件数与释放空间、IE 主页变化、新增待重启项、hosts 变化），输出 Markdown + JSON；`--targets` 声明目标后可标出“意外变化”（新增项、越界删除、未声明主页值）。任一侧某面覆盖不是 `ok` 时，该面条目标为“不可判定”，不计入删除/新增计数；只有远程快照的进程面两侧都 `unavailable` 按设计性不可比处理，其余面双侧 `unavailable` 仍记缺口；目录/顶层目录按每个目录判定，不可读/不可达不算删除，`ok` → `missing` 仍算删除。JSON 只保留两侧 meta，不重复嵌入完整快照。第三方工具（HiBit/Geek 等）清理可用同一流程审计。
- 快照/差异判定修正：目录与顶层目录记录 `ok`/`missing`/`unreadable`/`unreachable` 四态，按每个目录判定，不可读/不可达/未采集/采集被截断/旧快照覆盖未知不计删除与释放空间，`ok` → `missing` 仍按真实删除；两侧 `unavailable` 只有远程快照的进程面可豁免缺口；svchost 改读命名值，机器级 SearchScopes 改读 `Internet Explorer\SearchScopes`，BHO 默认值用空字符串名读取；摘要对不可读目录显示“不可读”和 `-`，不写 0。
- `SKILL.md` 新增「清理前后快照与差异」「检测名单联动」两节；卸载器一节补充“无可用静默参数”的判据与清单式回退顺序；清残留补充注册表键名前导空格、`*` 键与 `winreg` 访问掩码；`PendingFileRenameOperations` 与 `-ScheduleLockedFiles` 对齐为单一说法（保留既有条目、`\??\` 前缀、空目标、目录登记、重启后双重复核）。
- 新增 `references/detection-list.md`：`dir`/`program`/`publisher`/`bridge`/`homepage` 与案件证据的映射、`marker` 的数量与路径约束、子串误伤（`so.com` → `//so.com` + `.so.com`）、`homepage` 两步部署、不得用“恢复内置名单”回退、无证据条目撤销、`expected_version` 并发保护。
- `references/pitfalls.md` 新增「注册表键名与访问掩码」「卸载器无静默参数」两节，并细化重启后删除规则；`references/plan-format.md` 在处置流程中加入快照与差异步骤；`references/case-history.md` 增补 2026-12-01 两台终端的远程取证与第三方工具审计案例。
- 新增 `tests/snapshot-diff-tests.py`（离线夹具：快照目录/截断、差异各节、意外新增、覆盖缺口），在 `tests/run-tests.ps1` 登记；`tests/run-tests.ps1` 全量回归通过。
- 发布：ZIP 内容通道；服务端版本号按上传递增，本版发布为 1.0.11。本版以 1.0.10 为基线叠加，保留外壳/COM 寄生与 07 段受限工作进程的既有改动。

## 2026-12-03 · 1.0.10（07 段外壳/COM 枚举改为受限工作进程）

- 来源：同日 `<host>`（Windows 10）案卷——`collect-forensics.ps1` 在 07 段停留超过 3 分钟被人工终止。本机同版本对照实测：旧实现 **483 秒 / 342 行**，新实现 **约 1 秒 / 342 行**（去重前 673 行），同一台机器、同一只读范围。
- 原因：07 段用 PowerShell 注册表提供程序逐键 `Test-Path`/`Get-Item`。命中的键只要 2–20 ms，**未命中**的键在 `Classes`/`CLSID` 这类万级子键的父键下要逐个子键扫描，单次 0.74–1.11 s；`Classes\WOW6432Node\<文件类型类>` 物理不存在（API 侧同样为 False），所以 32 位视图的 shellex/shell 挂载点每次必然 miss 并各付约 0.9 s；CLSID 解析把该倍数乘进每个引用（224 个条目、126 个 CLSID）。不是死锁，是秒级变分钟级的累积。
- 改动：07 段移入 `bounded-worker.ps1` 的 `shell` 模式，父进程用 `-ShellProbeSeconds`（5–900，默认 120）硬超时；改用 `RegistryKey::OpenBaseKey` + `RegistryView` 读句柄，挂载点按 32/64 视图各枚举一次（此前 32 位挂载点恒 miss）；行数受 `MaxEntries` 约束，每 100 行提交检查点，被终止时保留最后一个完整检查点并把该段记 PARTIAL。`Invoke-BoundedProbe` 增加 `-Pattern` 传递候选正则。`-ShellProbeSeconds` 放在参数表末尾，避免既有位置参数错绑。
- 去重与视图：`Classes` 的共享分支会从两个视图各读到一次，完全相同的行只留一行；比较用 `Ordinal`，仅大小写不同也保留。服务器确实按视图分别注册时两行都保留。BHO 的未解析行补 `view=<32|64>`，不再丢掉来源视图。
- 证据格式变化（下游按行首解析的脚本需同步）：来源路径由 `Microsoft.PowerShell.Core\Registry::HKEY_...` 改为 `HKCU:\...`/`HKLM:\...`；`[scope/view]` 仍是注册所在 hive 与视图，路径是逻辑路径（32 位注册在 32 位视图中，不在 `WOW6432Node` 子路径下）；`SHELEX`/`SHELLCMD`/`BHO`、`CLSID=`、`<<< CANDIDATE`、`UNRESOLVED (requires review)` 不变。
- 错误与状态：工作进程的读错转录进该段并使其记 ERROR；预算截断（`entry-limit`/`time-limit`）只记 PARTIAL。工作进程被超时终止且没来得及写结果时算 PARTIAL（沉默是超时的结果，不是采集错误），没超时却没有结果才算 ERROR。解析过程中用完预算的引用不再被写成 `UNRESOLVED`。COM 服务器值保持原文（`DoNotExpandEnvironmentNames`，`%VAR%` 本身是证据），菜单命令仍用展开后的文本。
- 退出码：修正 `Complete-Collection` 把 DONE 写入返回值泄漏进输出的缺陷（1.0.9 起成功也返回 1）；现在成功 0、采集错误 1、纯预算截断 2。DONE 写失败时把 `collection-status.json` 改写回 `complete=false`，不再出现「状态说已收尾、退出码说失败」。
- 文档：`references/pitfalls.md` 补「即使只解析被引用的 CLSID 也不要用提供程序循环」（规范态，实测数字在本条 CHANGELOG）；`SKILL.md` 07 行补视图与去重契约；`references/performance-forensics.md` 补 `-ShellProbeSeconds`、检查点语义、续采规则与 `complete` 含义。
- 回归：本机全量冒烟（`-SkipHashes -SkipSruDatabase`）07 段 673 行去重后 342 行、约 1 秒，其余段状态正常；`tests/shell-collection-tests.ps1` 扩到 15 例纯夹具（替换 worker 的 `Open-ShellStore` 接缝，含双视图去重、视图差异保留、类别 GUID 键名优先、未解析 BHO 保留来源视图、条目上限、时间预算、不可读类别、退出码契约），`tests/bounded-probe-tests.ps1` 增加 07 段真实只读运行与「覆盖限制即 PARTIAL」各一例；Windows PowerShell 5.1 全量 **115 例通过**（新增去重按 `Ordinal` 精确比较、解析中途用完预算不报 `UNRESOLVED`、DONE 写失败回写状态三例断言）。
- 发布：ZIP 内容通道，服务端按上传递增版本号。

## 2026-12-02 · 1.0.9（外壳/COM 寄生：无独立进程型 PUP）

- 来源：2026-12-02 案卷（`<host>`，Windows 7 SP1）。进程表与卸载项都干净，实际是文件关联劫持（`FileExts` 的 `UserChoice` → 自定义 ProgID → 用户目录下的启动器）+ 外壳扩展 DLL 加载在 `explorer` 内；另有服务/任务/托盘三件套负责弹窗。取证入口与判据见 `references/shell-hijack.md`。
- 新增 `scripts/probe-shell-hijack.ps1`：纯 ASCII、PowerShell 2.0 兼容、只读、单文本输出。五个面 `user-choice`（按处理程序归并）、`ext-class-default`（扩展名类默认值）、`shell-extension`（按 CLSID+DLL 归并，列挂载点）、`host-modules`、`orphan-task-actions`；`progid-open-command` 由 `-IncludeProgIdSweep` 显式开启。签名主体作为分诊信息（四个面共享预算，超出标 `sign=skipped`）；`rundll32/mshta/wscript` 等中转命令会继续检查其参数里的路径；`C:\Windows\Temp` 不按特权位置排除；`ContextMenuHandlers\{GUID}` 这类以 CLSID 作键名、默认值留空的注册形态不再漏掉；任务目录/文件不可读记 `# ITEM ERROR` 并计入 `# SECTIONS WITH ERRORS`，行预算命中时仍保留 `# TRUNCATED` 与 `# END`。
- `SKILL.md`：任务路由增加「进程表干净但双击异常/不定时弹窗」分支；§1 与「仅 WinRM / PowerShell 2.0」补探针入口；文件入口与落位表同步。
- `references/shell-hijack.md`（新增）：三个装载层、用户可写位置的判定、探针参数与输出读法、注册与磁盘不一致的读法、宿主不止 explorer、处置与复核要点、局限。
- `references/pitfalls.md` 增加「外壳与 COM 寄生」四条：不得以进程表干净结案；注册引用与磁盘文件对不上时的读法；受保护键写入被拒时停止试写并转人工；重启 explorer 只释放 explorer 的句柄。
- `references/known-threats.md` 增加「双击异常」证据来源与「关联劫持 / 外壳扩展寄生」对象类别。
- 回归：`tests/shell-hijack-tests.ps1`（26 例纯夹具，覆盖 LOLBin 中转、Windows\Temp、GUID 作键名、图标覆盖、按处理程序归并、命令行保留与不同命令计数（含大小写）、截断收尾、签名主体完整性、宿主进程查询与模块读取失败、任务文件不可读、仅对间接宿主扫描参数且绑定到各自动作、引号/双写引号/变量参数、XML 解析（id、注释、命名空间）、子目录任务与部分枚举失败、DTD 拒绝与作用域限定（文档根 Task/Actions/Exec、嵌套同名元素不采）、短名根与同名 Tasks 子目录下的相对路径、关联行 cmd 尾字段与含竖线命令、以及一次真实运行确认收尾接线）注册进 `tests/run-tests.ps1`；Windows PowerShell 5.1 下全量 101 例通过。本机冷启动输出含两个关联面、外壳扩展（含图标覆盖）、宿主模块与孤儿任务四段，健康机上的候选经签名与归并后可人工分诊。
- 打包范围包含 `feedback/`（下游回馈约定目录）；1.0.8 因打包时漏掉该目录导致三份历史反馈被移除，1.0.9 补回。
- 发布：ZIP 内容通道，服务端按上传递增版本号。

## 2026-11-26 · 1.0.7（证据来源补强）

- 来源：同日的 Kingsoft/猎豹残留案卷（Windows 7、PowerShell 2.0、仅 WinRM）。
- `references/known-threats.md` 新增「常见证据来源」：推装时间线（临时/下载目录安装包的 ProductName、签名主体与文件修改时间；lite 采集器只给路径/大小/时间）、弹窗投放（厂商弹窗追踪目录中的素材/截图）、主页/搜索（用户级与机器级三处注册表、SearchScopes 覆盖范围与渠道号）。补一条 `fltmc` 只列已加载 minifilter 的判读说明。
- `references/case-history.md` 的 2026-11-26 案例补三类可复用证据：主页三处写入与「360搜索」项、`PopWndTrackerLog` 弹窗横幅图与 `%TEMP%` 三个奇虎签名安装包的推装时间线、`KNBDrv` 注册为过滤驱动但当时未加载的残留形态。
- `SKILL.md` 的识别线索入口与 lite 采集覆盖说明同步细化。
- 未改脚本，`tests/run-tests.ps1` 不受影响。

## 2026-11-26 · 1.0.6（独立审计修正）

- 来源：两个独立上下文的整体审计（含 `openai/gpt-6.2-sol`）对 1.0.5 的 12 项阻断/若干非阻断；同日 Kingsoft 毒霸/卫士残留案卷（Windows 7、PowerShell 2.0、仅 WinRM）暴露的处置与复核缺口。规则来源随案例记入 `references/case-history.md`。
- 处置归属：`cleanup-residue.ps1` 增加任务、自启值与进程处理，固定顺序为任务 → 自启值 → 进程 → 目录与文件 → 注册表键，跳过硬保护阶段不再漏项目；`unprotect.ps1` 的任务处置改用 `common.ps1` 的共享函数，XML 为空/不可解析/无 `Task` 元素时阻止注销。
- 安全边界：`Assert-SafeTarget` 拒绝任何已列出的 allowedRoots 根（含嵌套根）作为目标；`registryValues.name` 为 `null` 时拒绝清单（空串才表示默认值）。
- 重启后删除：删除异常先记为候选，只有 `PendingFileRenameOperations` 写入并读回核验成功后才记 PENDING 并请求重启；登记失败逐项记 ERROR。
- 复核：新增全部运行中服务/驱动的孤儿检查（注册键、原始 ImagePath、还原后的文件，svchost 宿主再核对 ServiceDll），缺键或文件缺失记 FAIL，无法解析记 ERROR；文档明确自动检查与发现扫描的覆盖差异。
- 持久化：`File.Replace` 的备份参数在 PowerShell 5.1 传 `$null` 会绑定失败，改用 `[NullString]::Value`；状态/哈希/证据写入显式检查返回值，失败时该段 ERROR 且不写 DONE；`reg export` 额外校验 `.reg` 头，任务 XML 要求 `Task` 元素且有主体。
- 降级采集：`collect-lite-ps2.ps1` 默认拒绝覆盖已有输出（`-Force` 才覆盖），达到行数上限仍写出 TRUNCATED/结束行，`fltmc` 非零退出与各段静默错误写入 `# SECTION ERRORS`，写文件失败时不再打印 saved。
- 采集完整性：产物哈希失败时不写 DONE 并退出 1；状态、哈希、DONE 按序原子写入（DONE 最后）；`-Resume` 绑定计算机、用户 SID、完整参数集与保留文件哈希，任一不符拒绝；Prefetch/BAM/ShimCache/SRUDB/DNS 的预算命中记 PARTIAL；fltmc 失败记 itemErrors；`collection-status.json` 增加 `parameters` 与 `hashErrors`。
- 新增 `scripts/collect-lite-ps2.ps1`：PowerShell 2.0 兼容的只读降级采集（WMI、任务 XML、单文本输出），供仅 WinRM 的目标使用。
- 文档：清理案例日期与单机细节移入 `case-history.md`；备份范围改为“注册表/任务自动导出，目录与文件只记清单”；浏览器主页/搜索改为按变更前证据恢复；补充状态与退出码契约、baseline/final 两轮清单流程、备份保管与准删条件、示例 `expectedPath` 使用原始 ImagePath。
- 回归：`tests/run-tests.ps1` 75 例在 Windows PowerShell 5.1.19041.7802 通过；新增嵌套根、任务独立处置、任务 XML 无效、PENDING 登记失败、孤儿服务、续采身份/参数/哈希、示例清单可加载等用例。
- 发布：ZIP 内容通道；服务端版本号按上传递增，本版发布为 1.0.6。

## 2026-11-26 · 1.0.5（执行要点补强）

- `references/pitfalls.md` 环境与编码：新增「解析采集结果要用字面量分隔符、不用 `awk -F` 带转义写法」；「用脚本改别的文件时按字面量匹配并断言命中」；「类型转换与成员访问要显式加括号」；「目标机为 PowerShell 2.0 时的 cmdlet 替代与 `ps @文件` 约束」；「WinRM 会话里 `Shell.Application` 压缩会挂起」
- `references/pitfalls.md` 取证与结论：新增「复核脚本里的键名/路径/服务名必须取自本次采集结果」「报不存在要用独立信号交叉核对」「驱动与服务路径需先还原 `\??\`、`\SystemRoot\` 与启动参数再判断」
- `SKILL.md` 新增「维护约定」节：规范态写作、内容落位、规则须有可指认来源、脚本改动跑回归、准则/流程改动派独立子代理按八项复核

## 2026-11-17 · 1.0.4（复核修正 R1）

- R1：`collection-status.json` 的 `resumeSkipped` 原用 `$( … )` 包装，空数组被拆包（PowerShell 5.1 序列化为 `{}`、7 为 `null`）。改为先构造局部 `[string[]]` 再赋值，与 `itemErrors` 同一写法；补断言——非续采运行时 `resumeSkipped` 必须是空数组，续采时须按列表序列化

## 2026-11-17 · 1.0.3（审计修正）

- F1（blocker）：`verify-clean.ps1` 任务扫描在严格模式下直取 `$_.Execute`，ComHandler 任务无该属性会抛 PropertyNotFoundException 使整面扫描 ERROR（11-17 案卷 errors:1）。新增 `Get-TaskActionText` 防御式取属性（按 `PSObject.Properties` 存在性判断、缺失时按 `CimClass` 分类），扫描改用该函数
- F2（major）：`Collect-SruDatabase` 在非提权时 `Test-Path` 抛 `ItemExistsUnauthorizedAccessError`（ErrorId 不在豁免名单），导致 15 段误判 ERROR、退出码 2→1。改为 try/catch 记单项 ITEM ERROR（`(SRUDB.dat path not accessible: …)`），`Get-Item` 同样防御；不再误报「not found」
- F3（major）：`-Resume` 时 15 段的 raw 产物（`appcompatcache.bin`、`SRUDB.dat`）就地覆盖且无 `.prev` 备份，违反证据保全承诺。新增 `Backup-EvidenceFile`：resume 覆盖前先移为 `*.prev-<时间>`（同秒撞车自动加 `-N` 后缀）；备份失败则不覆盖原文件（F6），Save 与两个 raw 产物均接入
- F4：`collection-status.json` 的 `itemErrors` 固定为 `[string[]]`（修复 0 条时序列化为 `{}`、1 条时为字符串的不稳定类型）
- F10：补回归测试——严格模式任务扫描（含真实任务列表）、SRUDB 拒绝路径、`.prev` 备份与同秒命名、备份失败不覆盖、`itemErrors` 类型、OutDir 已存在/非法 `-PupPattern`/`-DnsPattern`/32 位 PowerShell 拒绝
- 回归：`tests/run-tests.ps1` 71 例在 PowerShell 5.1 与 7 均通过；真机复跑 16 段，15 段 PASS 且 SRUDB/Prefetch/BAM 拒绝均记为 itemErrors，退出码恢复为 2（非提权）而非 1；续采实测 raw 产物生成 `.prev-*` 备份

## 2026-11-17 · 1.0.2（采集器脚本，第二批 A1–A5）

- A1 分段持久化与断点续采（`collect-forensics.ps1`）：每类别落盘后立即更新 `collection-status.json` 与 `evidence-hashes.json`（逐段哈希，含缓存），全部完成写 `collection-done.json`；新增 `-Resume`——完成/部分/跳过的类别跳过，失败类别重采（旧文件保留 `*.prev-<时间>`），已完成目录拒绝续采（exit 2）。修复 1.0.0 遗留问题：`ErrorActionPreference=SilentlyContinue` 下 `throw` 被降级继续执行（`OutDir must be new`、64 位校验实际从未生效），改为显式报错+exit；`OutDir` 创建失败、非法 `-PupPattern/-DnsPattern` 同样显式退出
- A2 采集项空值防御：服务/驱动逐项 `try/catch` 与空值占位（`(registry key missing …)`、`(n/a)`），单项失败记入该段 `itemErrors` 与 `# ITEM ERROR` 行，整段不再 ERROR；任务动作/触发器空元素、其他用户配置单元不可读（HKU）同样按单项记录；增量哈希遇到被占用文件记 `(hash-failed: …)` 而不污染下一段
- A3 执行痕迹专项：新增 `15-execution-artifacts.txt`——Prefetch 列表（时间倒序、限项）、ShimCache 原始值（`-MaxShimBytes` 内保留 raw + SHA256）、BAM 逐用户执行记录（FILETIME 解码）、SRUDB.dat（`-MaxSruBytes` 内复制，`-SkipSruDatabase` 关闭）；受保护键/目录不可读按单项记录
- A4 安全软件状态专项：新增 `16-security-status.txt`——SecurityCenter2 全部 AntiVirusProduct、WinDefend 服务、Defender 策略值（`DisableAntiSpyware` 等）、排除项注册表叶、MpPreference（模块不可用按单项记录）
- A5 过滤驱动挂载：`05-drivers.txt` 增加 `fltmc filters` / `fltmc instances`（未提权时记 `unavailable (exit N)`，不影响整段）
- 测试：新增 `tests/collector-upgrade-tests.ps1`（13 例，函数级提取 + 文件/注册表/CIM/原生接口夹具），覆盖逐段落盘/DONE/续采计划、逐项防御、四个新采集器与 fltmc；`tests/run-tests.ps1` 全量回归在 PowerShell 5.1 与 7 均通过；真机以 `-ProbeSeconds 3 -SkipHashes` 实跑 16 段 + DONE，续采 14 段跳过、2 段重采
- SKILL.md：采集表补 15/16 与 fltmc；说明逐段落盘、DONE 标记与 `-Resume`；补充单项缺陷与整段错误的界限

## 2026-11-17

- 依据三份实战案卷（`pup-20261106`、`pup-case-20261111`、`20261117-LQSAP12`）评估结果补文档（第一批，文档级）：
  - pitfalls：`Get-ScheduledTask` 的 ComHandler 动作没有 `Execute` 属性（11-17 案 146 个内置任务中 79 个中招、整面扫描 ERROR）；CLSID 不做整树递归、只解析被引用项；`reg query /f` 做删后收口复查（11-17 案多抓到两个残留键）；多盘机器采集需覆盖非系统盘（11-06 的 F:\360Downloads、11-11 的 I:\Appbox）
  - SKILL §2：补"签名有效只说明来源主体可识别，不能说明行为无害"
  - SKILL §4：处置项固定顺序（注销任务 → 目录与注册表键（逐项备份）→ 主页/搜索恢复（手工）→ 卸载最后），任务路由表同步；新增卸载器缺失分支——`UninstallString`/`QuietUninstallString` 指向失效时按"文件清单 + 签名 + SHA256 + 注册表备份"留证后手工清除（11-17：影视大全 `unins000.exe` 缺失）
  - SKILL §5：主页/搜索恢复规范——先导出 `Main`、`SearchScopes` 的 32/64 位两视图再改值，主页恢复 `about:blank`，删推广 SearchScope、`DefaultScope` 回 Bing
  - SKILL §6：复核覆盖"孤儿驱动/僵尸服务"（Running 但 `CurrentControlSet\Services` 无注册键，11-06：六个 360 驱动）

## 2026-10-13

- 吸收跨设备反馈中的通用性能取证方法：症状与资源规模对照、系统工具调用者日志优先、审计配置变更边界；未收录反馈中的待验证软件归因或设备案例。
- 目录时间线与安装器哈希改为受限只读工作进程，限制时间、项数、输出记录、哈希数量与字节预算；增加默认关闭的临时目录规模、文本日志、显式配置字段及时间桶模块。
- 采集状态区分未启用、无命中、完成、部分和错误，截断退出码为 2；部分统计不作为总量，探针快照与诊断输出纳入证据哈希。

- 第二轮独立审计修复 COM/外壳采集遗漏：读取命名处理器的默认 CLSID 和直接 IconHandler，保留用户覆盖及机器/用户的各注册表视图，32 位 BHO 按相应视图解析；补充正确当前用户 32 位 COM 叶键的清单校验。
- DNS 原生命令采集增加退出码检查，非零退出明确写入采集错误，新增无系统副作用的真实原生 exit 5/0 夹具及外壳/COM 纯注册表夹具。

- 根据独立子代理评审修复共享注册表容器删除边界：统一剥离 WOW6432Node 视图前缀，拒绝视图根及 Policies、Clients 等共享分支，并增加执行入口拒绝测试。
- 手工复核新增 reviewContext、阶段/批次和 ISO 8601 时间校验，验证案件内证据文件存在且非空；处置维护 last-mutation.json，最终复核拒绝旧阶段、旧批次及修改前记录。
- 增加可变内存状态的系统接口模拟，验证成功备份后的服务/任务/注册表/进程/文件处置链、调用顺序、重启删除追加与结果核验，覆盖中途失败不继续删除。

- 按任务意图区分来源分析、已有材料报告、普通卸载、完整清理与重启后续办；自保护和重启按证据与实际状态选择。
- 依据《流氓软件取证与复盘报告》新增 `references/case-history.md`，保存两条推广渠道、下载链、样本哈希与章节证据索引，明确原始证据未重采、归因限制及缺少清理后结果。
- 新增版本化精确清单、格式说明和占位示例；破坏性脚本移除案例默认值及正则删除接口，绑定目标机器、用户 SID 和已审阅计划 SHA256；清单快照与执行内容使用同一份内存字节。
- 新增 `scripts/common.ps1`，提供路径根/祖先、允许边界、重解析点、注册表容器及共享 Svchost 组保护，注册表备份门控、原生工具退出码检查和结构化结果。
- 修正取证中系统宿主服务、系统目录驱动遗漏及同时间戳目录去重；补采 ServiceDll、Svchost 成员，记录采集身份、错误、覆盖范围和证据哈希，禁止覆盖已有证据目录。
- 清残留限定精确路径、快捷方式期望目标与注册表叶项；重启后删除改为显式开关，备份并保留已有操作，写入后核验。文件删除不宣称自动恢复。
- 复核区分 PASS、FAIL、ERROR、SKIP、PENDING，检查精确目标、运行中驱动与重启删除状态；浏览器等未自动覆盖类别需证据评审记录，不再将查询失败或未覆盖视为干净。
- 独立保存每次运行计划、日志、备份及结果，提供重启恢复状态模板；Word 报告使用可用文档技能回退，移除私有 runtime 的硬依赖。
- 新增离线回归检查，使用临时夹具与模拟接口验证误报、路径边界、重解析点、计划绑定、身份、共享组及备份门控，不执行真实系统清理。

## 2026-10-10 · 修订

- SKILL.md：主线调整为“取证 → 复盘 → 拆自保护并重启 → 卸载本体 → 清残留 → 复核 → 出报告”，复核移到出报告之前，并补充复核基线，使“清理前后对照”有据可依；新增处置原则（破坏性操作先确认、特征按本机定制）；取证阶段改为证据文件对照表，并区分脚本覆盖项与手工补查项；案例叙述移入 `known-threats.md`；修正“Clash 写入 Zone.Identifier”的错误说法
- `collect-forensics.ps1`：修复输出缓存变量 `$R` 被循环变量 `$r` 覆盖、导致 02–10 号证据文件全部为空的问题；修复 WOW6432Node 下 Run 键路径拼接错误；新增 `StartupApproved`、`AppInit_DLLs`、WMI 事件订阅、非微软 WinSock 提供程序、安装包 `Zone.Identifier` 采集；去除中文正则（无 BOM 时 PS 5.1 读乱）；DNS 过滤改为 `-DnsPattern` 参数
- `unprotect.ps1`：新增 `-DryRun`；`Run/RunOnce` 清理扩展到 HKLM 两个视图；守护驱动名、结束进程特征改为参数并锚定匹配；备份范围增加 Services 与 HKCU Run
- `cleanup-residue.ps1`：新增 `-DryRun`；删除注册表键前自动 `reg export` 备份；重启后删除按“先文件、后目录（由深到浅）”登记；改为纯 ASCII；JSON 按 UTF-8 读取
- `verify-clean.ps1`：默认特征与其他脚本对齐，去掉 `misc`、`_pp` 等过宽片段；新增 Run 键与开始菜单快捷方式核验
- references：`pitfalls.md` 新增变量大小写、匹配特征过宽两节并精简措辞；`known-threats.md` 通用识别清单前置，补充案例经过与本例特征串

## 2026-10-10

- 初始化 `win-pup-forensics-cleanup` skill
- 沉淀自一次完整的实战处置：从不请自来的软件出发，溯源到“鲁大师软件管家掉包下载→NStore 母体→全家桶”，经历取证、复盘、解除内核自保护、批量卸载、残留清理与出报告
- 提供四个可复用脚本：`collect-forensics.ps1`（只读取证）、`unprotect.ps1`（提权拆自保护）、`cleanup-residue.ps1`（清残留 + 重启后删除）、`verify-clean.ps1`（复核）
- 提供参考资料：`pitfalls.md`（踩坑与规避）、`known-threats.md`（家族识别参考）
