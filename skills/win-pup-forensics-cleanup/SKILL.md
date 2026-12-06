---
name: win-pup-forensics-cleanup
description: 排查和取证 Windows 流氓软件、捆绑软件及 PUP，追溯下载与推广来源，并在用户授权范围内清理和复核。用户遇到弹窗广告、主页被劫持、不认识的软件或桌面图标、软件卸载后自行恢复、软件管家静默推装，或要求分析这些软件如何安装、生成取证或清理报告时使用。疑似非自愿挖矿并出现仿冒服务、通用启动器或异常载荷时，可按本技能取证和复核。笼统的中毒排查只有出现推广软件线索时适用；纯报告请求只整理已有证据。勒索、凭据窃取等其他安全事件应转入适合该事件的响应流程。
compatibility: Windows 10/11；64 位 Windows PowerShell 5.1 或 PowerShell 7；快照与差异脚本需要 Python 3（标准库 + winreg）；系统处置和完整复核需要目标用户身份下的管理员权限。
---

# Windows 流氓软件取证与清理

目标是解释来源、清除已确认的非自愿安装及驻留，并给出有范围、有证据的结果。根据用户任务选择阶段，遇到证据缺口明确记录。

## 任务路由与边界

| 用户意图 | 执行范围 |
| --- | --- |
| 分析来源、是否可疑 | 只读取证、复盘和取证报告，完成后结束 |
| 根据现有材料写报告 | 阅读材料，标注缺口，不自动采集或清理本机 |
| 排查并清理 | 取证 → 确认处置清单 → 按需拆自保护（服务/驱动/Svchost）→ 任务 → 自启值 → 停止进程 → 目录与文件 → 注册表键 → 主页/搜索恢复 → 卸载 → 复核 → 报告 |
| 普通卸载，无自保护或回装证据 | 取证留档 → 正规卸载 → 残留检查和复核 |
| 空闲后出现全屏壁纸/锁屏广告，或带第三方标识的「屏保」 | 锁屏/屏保广告分支：核对 Windows 屏保、第三方锁屏扩展与 CEF 宿主、锁屏窗口类与厂商日志；用执行痕迹区分已安装与在运行，见 [锁屏/屏保广告线索](references/known-threats.md#锁屏屏保广告线索) |
| 进程表干净，但用户报双击文件弹出陌生「打开方式」、关联错乱或不定时弹窗 | 「无独立进程」分支：先跑 `scripts/probe-shell-hijack.ps1` 只读取证（关联/ProgID 劫持、外壳扩展、宿主模块、孤儿任务），再按 [外壳与 COM 寄生](references/shell-hijack.md) 判定与处置 |
| 已拆保护且等待重启，或重启后续办 | 读取案件状态与执行结果，核对当前机器、用户、目标后继续 |

- 清理只针对本次确认的精确目标。正则用于发现候选，不直接驱动删除。案例厂商名、保护驱动名、渠道号均不成为其他机器的默认目标。
- 先保存证据，再修改系统。用户主动安装并希望保留的软件不进入处置清单；保留软件的共享组件需单独核查。
- 将完整待处理清单和依据呈现给用户。已有明确授权覆盖该清单时沿用授权；新增目标、范围扩大或网络隔离需要补充授权。计划哈希用于绑定预览文件，不能代替用户授权。
- 默认保持网络连接。出现持续下载等行为时说明隔离的收益与影响，按已有授权决定。
- 不自动重启。执行结果若需要重启，先保存状态，让用户安排重启。
- 加载本机和项目适用规则。采集浏览器记录、其他用户配置前核对权限及范围；不自动上传样本或全量历史。

脚本运行前读 [安全与执行要点](references/pitfalls.md)；编制清单时读 [清单格式与操作方法](references/plan-format.md)。识别本例相关家族或补充取证来源时，按需读 [识别线索](references/known-threats.md) 和 [案例经过](references/case-history.md)。疑似非自愿挖矿，或发现仿冒服务、可疑包装器与异常载荷时，先读 [挖矿伪装形态线索](references/known-threats.md#挖矿伪装形态线索)。只做清理前后审计、或需要审计第三方工具（HiBit/Geek 等）的清理时，按本文件「清理前后快照与差异」执行。

目标机只有 WinRM、且 PowerShell 低于 5.1 时，见本文件「仅 WinRM / PowerShell 2.0」一节；完整采集器不能在该环境运行。目标机不能在本机运行采集器、只能从分析机经 SMB、远程注册表或 SCM 读取时，读 [远程只读取证](references/remote-forensics.md)；先建立已认证的 IPC$ 会话，通道建立归 `win-remote`。

登录/启动缓慢、周期调用系统工具或资源堆积时按需读 [性能与资源取证](references/performance-forensics.md)。通用方法可复用，未完成验证的归因链或软件关联不收录为技能案例。

## 1. 案件目录与只读取证

在独立案件目录保存 evidence、plan、运行日志、报告和恢复状态，位于所有待删除路径之外。原始数据不要放入技能目录或 Git 仓库；报告中的真实用户路径按本机规则占位化。使用本机目录，避免包含浏览记录等原始证据的目录自动同步或对外共享。

运行：
~~~powershell
& '<skill>\scripts\collect-forensics.ps1' -OutDir '<case>\evidence-01'
# 获得本机候选后，可另开目录补采：
& '<skill>\scripts\collect-forensics.ps1' -OutDir '<case>\evidence-02' -PupPattern '<本机候选正则>' -DnsPattern '<本机域名正则>'
~~~

OutDir 必须尚不存在，防止覆盖证据（-Resume 时除外）。首次发现不带案例特征，采集全量目录时间、服务和驱动，其他类别有下表所述限制。建议在目标用户身份下提权，不能用另一管理员的 HKCU 和 APPDATA 代替目标用户。

需要单独确认「没有独立进程却接管了双击」这一形态时，另跑只读探针：

~~~powershell
& '<skill>\scripts\probe-shell-hijack.ps1' -OutFile '<case>\evidence-01-shell-hijack.txt'
~~~

它只读注册表与进程模块，覆盖关联/ProgID 劫持、已挂载的外壳扩展、宿主进程模块与孤儿任务；判读方法与处置要点见 [外壳与 COM 寄生](references/shell-hijack.md)。

每个类别采集完立即落盘：`collection-status.json` 与 `evidence-hashes.json` 先写临时文件再替换，状态与哈希都成功后才写 `collection-done.json`（DONE 标记，最后写）。任一产物哈希失败时不写 DONE，退出码按采集错误处理。进程被中断（如被安全软件结束）后用 `-Resume` 继续：续采只接受同一计算机、同一用户 SID、同一参数集（含正则、预算、可选路径）与同一目录，并按 `evidence-hashes.json` 逐个核对保留文件；任一不符拒绝续采。已完成类别跳过，失败类别重新采集（旧文件保留为 `*.prev-<时间>`，执行痕迹的 raw 产物同样处理；备份失败时拒绝覆盖并另存 `*.unpreserved-<时间>`）；已有 DONE 标记的目录拒绝续采，必须换新目录。

| 文件 | 采集范围与限制 |
| --- | --- |
| 01-programs.txt | HKLM 两个视图和当前用户卸载项；候选图标所指文件签名，不保证是主程序 |
| 02-timeline.txt | 常见程序/数据根目录的第一层子目录创建时间；按来源限时、限项、限记录，保留截断状态 |
| 03-tasks.txt | 非 Microsoft 路径任务，以及候选动作命中的任务；动作和触发器类型 |
| 04-services.txt | 全部服务、ImagePath、ServiceDll 与签名、Svchost 组成员 |
| 05-drivers.txt | 全部内核驱动与签名；不能按是否位于系统目录判断厂商；含 fltmc filters/instances 过滤驱动挂载（需提权，失败按单项记录） |
| 06-autostart.txt | HKLM 两视图和已加载用户配置单元的自启值，含 StartupApproved 原始字节 |
| 07-shell-bho-com.txt | 指定文件类型根下的外壳扩展和菜单、BHO；读取命名处理器默认 CLSID，保留用户/机器及 32/64 位注册，标记候选。行内 `[scope/view]` 是注册所在 hive 与视图，路径为逻辑路径（32 位注册在 32 位视图中，不出现在 `WOW6432Node` 子路径）；同一注册被两个视图各读到时只留一行。由独立工作进程枚举，`-ShellProbeSeconds`（默认 120 秒）到点终止、保留最后提交的检查点并把该段记 PARTIAL；并非 COM 全量审计 |
| 08-injection.txt | AppInit、AppCertDlls、IFEO Debugger、Winlogon、WMI 订阅和部分 WinSock 路径 |
| 09-network.txt | 候选域名 DNS 缓存和候选进程 TCP 连接，不涵盖完整网络历史 |
| 10-hashes.txt | 下载/临时目录内符合时间或文件名条件的安装器哈希及来源数据流；受时间、项数、文件数和字节预算约束，可用 SkipHashes 关闭 |
| 11–14 可选证据文件 | 临时目录规模、系统工具调用者日志、显式配置调度/域名字段、目录创建时间桶；默认关闭，参数与限制见性能取证方法 |
| 15-execution-artifacts.txt | Prefetch 文件列表与时间、ShimCache 原始值（预算内保留 raw + SHA256）、BAM 逐用户执行记录（FILETIME 解码）、SRUDB.dat（-MaxSruBytes 内复制，-SkipSruDatabase 关闭；受保护路径不可读按单项记录） |
| 16-security-status.txt | SecurityCenter2 全部 AntiVirusProduct、WinDefend 服务与 Defender 策略值/排除项、MpPreference（模块不可用时按单项记录） |
| collection-status.json | 采集身份、环境、时间、完整参数集（`parameters`）、各类别状态/错误/覆盖限制、`hashErrors` 与 `complete` |
| evidence-hashes.json | 本次证据文件的 SHA256 清单（不含 collection-status.json、collection-done.json 与哈希文件自身）；不等于外部原始证据已全部归档 |

采集退出码：0 = 已启用类别在声明范围内无错误/截断；1 = 采集错误（含任一产物哈希失败或状态写入失败）；2 = 预算截断（PARTIAL）、非提权，或脚本内可判断的前置拒绝（OutDir 已存在、正则无效、续采身份/参数/哈希不符）。DONE 只表示执行到收尾，不代表结果干净，DONE 目录内仍可能有 ERROR/PARTIAL。状态分别记录未启用、无命中、完成、部分和错误；预算命中（记录数、字节数、raw 未保留）标记 PARTIAL，默认关闭的可选模块不单独导致退出码 2。PowerShell 错误和 DNS 原生命令非零退出码均进入对应类别错误，先处理错误，不能把空结果当成没有驻留。单项缺陷（属性缺失、受保护注册表不可读、fltmc 未提权）写入该类别 `itemErrors` 与证据中的 `# ITEM ERROR` 行，不把整段判为 ERROR；逐项防御已覆盖服务、驱动、执行痕迹与安全状态；01/07/08 等直接枚举类别中不可读的项会使该段 ERROR，需按错误处理后重采。整段错误仍按采集错误处理。

手工补查按线索选择：
- 浏览器历史与下载链、实际文件及签名、推广日志与配置。数据库正在使用时采用一致性快照；仅复制单个 SQLite 主文件可能遗漏 WAL 数据。
- 浏览器主页/扩展强制策略、扩展清单和权限；系统代理与 DNS 配置。
- 未加载用户配置单元、其他用户卸载项与启动目录。提权不会自动加载所有用户配置。
- COM 注册各视图、BHO 的 CLSID、菜单项实际引用；不要只看子键名。
- 如需保留安装包或日志原件，复制到案件目录并计算哈希，禁止为验证行为运行可疑安装器。
- 资源堆积场景先记录症状计时范围、目录规模与采集预算；按需读取系统工具调用日志和已存在的进程创建审计，不自动启用审计策略。

## 清理前后快照与差异

在清理前、每次外部工具清理后、最后重启后各取一次快照。第三方工具（HiBit、Geek、厂商卸载器）执行的删除也要能审计：先取基线，再让工具清理，取后快照做差集，报告才能说明“删了什么、释放多少、哪些变化不在目标内”。

~~~powershell
python '<skill>\scripts\snapshot-pup-state.py' --label baseline --out '<case>\snapshots\baseline.json' `
  --dir 'C:\Program Files (x86)\<Vendor>' --dir 'C:\ProgramData\<Vendor>'
python '<skill>\scripts\diff-pup-snapshots.py' '<case>\snapshots\baseline.json' `
  '<case>\snapshots\after-hibit.json' -o '<case>\reports\diff-baseline-vs-hibit.md' `
  --json '<case>\reports\diff-baseline-vs-hibit.json' --targets '<case>\targets.json'
~~~

- 快照覆盖：卸载项（HKLM 64/32 与已加载的用户配置单元）、服务、驱动、svchost 私有组、自启动值与 `StartupApproved`、Winlogon/AppInit/IFEO、IE 主页/搜索与 SearchScopes、BHO、右键扩展、图标叠加、计划任务（命令/参数/作者；`enabled=null` 表示未声明，按启用处理）、相关目录逐文件清单（大小/时间；每个目录记录 `ok`/`missing`/`unreadable`/`unreachable`）、顶层目录、`PendingFileRenameOperations`、hosts、进程清单。只读，不改系统；未加载的用户配置单元需另行加载或手工补采。
- 差异输出 Markdown，并默认在同目录写一份同名 `.json`（`--no-json` 关闭）。内容：删除的卸载项/服务/驱动/任务/自启/BHO/右键/叠加、同一对象的值变化（服务 ImagePath/Start、卸载项版本等）、进程消失项、目录删除/新增/变更文件数与释放空间、IE 主页/搜索变化、新增待重启项、hosts 变化，以及“意外变化”（新增项、不在声明目标内的删除、主页变为未声明值）。
- `--targets` 声明本次目标（`uninstall`/`services`/`drivers`/`tasks`/`autostart`/`paths`/`homepage`）；不声明时只能列变化，不能判断哪些删除超出范围。
- 覆盖与判定：任一侧某面覆盖不是 `ok` 时，该面条目列为“不可判定”，不计入删除/新增/释放空间，也不参与意外变化判断；只有“远程快照的进程面、两侧都因远程采集而 `unavailable`”按设计性不可比处理，其余面两侧都 `unavailable` 仍记覆盖缺口并退 2；两侧都 `skipped`（`--sections` 未请求）保持豁免。目录和顶层目录按每个目录单独判定：`unreadable`/`unreachable`、未采集（一侧没有该条目）和采集被截断的变化不计入删除与释放空间，`ok` → `missing` 仍是真实删除；可读目录的确认删除与越界变化照常报告。旧快照没有 `coverage` 字段时按不可判定处理；需要计数请用本脚本重新快照。
- 退出码：快照 0 完整、2 部分（某面不可读或截断）、1 失败；差异 0 无意外变化、2 有意外变化或覆盖缺口、1 失败。`unavailable`/`partial` 不等于“没有”，不能把空结果当干净。
- 远程：`--host <主机>` 支持注册表、任务 XML 与目录清单；进程清单只在本机采集，远程快照把 `processes` 标为 `unavailable`，差异不把“没采到”当成进程消失。RemoteRegistry 未运行时对应面记 `unavailable`，先按 [远程只读取证](references/remote-forensics.md) 处理并恢复启动类型。
- 快照 JSON 是证据：放案件目录，与证据一起归档；报告引用快照标签、时间和差异文件，不把实时读取当作唯一留档。

## 2. 复盘与证据判定

建立“下载入口 → 实际文件 → 运行/安装记录 → 落地程序 → 后续推送 → 驻留”的链条。用证据编号引用浏览器记录、日志、注册表值、签名状态和文件哈希，区分观察事实、关联推断与待验证问题。

目录 CreationTime 和卸载项 InstallDate 是时间线线索，不独立证明安装时间；更新、复制或恢复也会影响时间戳。相同签名主体说明签名关系，不能单独证明恶意、共同控制或公司关联；反之，签名有效只说明文件完整、来源主体可识别，不能说明行为无害——推广组件常带真实厂商签名，同样不能据此排除。Zone.Identifier 缺失只作为弱线索，不断言被掉包或被清除。

Chromium/CEF 日志行首是 `[MMDD/HHMMSS]`，不含年份；锁屏页 URL 里的日期段不能用来给日志定年，也不必然是页面版本。优先用能对应到该事件的带年份时间源，文件 `LastWriteTime` 只作旁证；无法确定时保留不确定性。窗口采样保留 `VIS` 标志，`VIS=False` 只说明采样时该窗口不可见，是否预加载或已展示需要日志、截图或可见窗口另证。

分别判断用户是否同意安装、是否静默推广、是否篡改设置、是否回装，避免凭产品名称、普通更新任务或 Protect/Guard 字样定性。案例包含更早渠道与后来渠道，不能把所有已有软件都归因于同一下载事件。

## 3. 编制与预览清单

按 references/plan-format.md 生成 schemaVersion=1 的 plan.json，绑定计算机、目标用户 SID，填写精确服务/驱动名称、原始 ImagePath、任务动作、注册表键或值、进程路径、文件/目录/快捷方式和允许根目录。WOW6432Node 视图前缀会剥离后检查共享分支，Policies、Clients 等共享区域不能整树删除；其已确认恶意配置使用精确值处置或单独评审的恢复流程。

仅填已证实且获准处置的目标。明确保留项与共享依赖，写入案件状态文件。运行 -DryRun，把日志和计划 SHA256 呈现给用户。正式执行使用同一份文件和 -ApprovedPlanHash；清单修改后重新预览与核对授权。破坏性脚本只接受本清单格式（schemaVersion=1）；PupPattern、GuardNames、residue.json 只是历史接口名，不是执行入口。

## 4. 按条件拆自保护、重启与卸载

目标是文件保险柜、加密容器或带数据保险箱功能的产品时，在停用相关服务、移除模块、删目录或卸载之前，先由用户确认无需取回数据，或完成导出并验证可读；无法确认时暂停相关改动。进入本节的处置预览前完成这个门槛，不能先拆自保护再问数据。

确有保护驱动、守护拉活或回装证据时，先运行 unprotect.ps1；只有普通程序时跳过。

清单内处置项按固定顺序执行：先注销计划任务（导出 XML 备份），再停用/删除服务与驱动，删除自启值，停止进程，然后删目录与文件，最后删注册表键；主页/搜索等恢复原值的操作单独手工完成（脚本不碰，见第 5 节），卸载程序放在最后。卸载器通常只删自己登记的文件，先卸载反而丢失可比对的现场；卸载器缺失时按下段处理。

两个脚本的分工与重叠：`unprotect.ps1` 负责服务、驱动、Svchost 组、任务、自启值和进程；`cleanup-residue.ps1` 同样处理任务、自启值、进程（目标已清时记 Already absent），因此跳过硬保护阶段时不会漏掉持久化项。先跑 `unprotect.ps1`、再跑 `cleanup-residue.ps1` 时两步都会执行；只有普通程序时可只跑 `cleanup-residue.ps1`。

自动备份范围：服务/驱动注册键、任务（XML）、注册表键与注册表值在修改前导出，并写入“备份文件 ↔ 目标”索引，导出为空或不可解析时阻止对应修改。目录与文件不自动备份，删除前只把路径/大小/时间写入本次运行的 `deletion-inventory.txt`；需保留的数据必须事先另行复制。文件删除没有撤销。

服务/驱动先备份、核对注册表原始 ImagePath，再停用、停止并删除注册；Svchost 先核对全部成员都在本次服务清单且已停用，再删除对应组值；任务导出 XML 并确认可解析后才注销。失败目标记录 ERROR，必须处理后再推进相关目标。

退出码 2 或 results.json 的 rebootRequired=true 表示需重启/继续处置，不能当成清理完成。保存 case-state.md 后让用户重启；回来后核对目标驱动/服务状态再卸载。StartMode 不能单独决定驱动能否在线卸载，重启必要性以实际状态和结果为准。

优先使用正规卸载入口。只有卸载失败或残留明确时考虑强制卸载工具；下载工具前告知用户，校验来源和签名。对未知来源卸载器先核实身份，不盲目运行。

卸载器缺失或指向失效时，先确认 UninstallString 与 QuietUninstallString 指向的文件是否还在；不在则按“文件清单 + 签名 + SHA256 + 注册表备份”留证后手工清除，不强行寻找绿色卸载入口。

卸载器存在但没有可用静默参数时，不要反复试参数。判据：在 SYSTEM/服务会话里运行 GUI 卸载器会挂起并锁住自身文件（例如 `Uninstall.exe /S` 长时间不返回）。先记录卸载项、安装目录与文件清单、签名和 SHA256，导出相关注册表键；停止相关进程与服务；按“任务 → 自启值 → 进程 → 目录与文件 → 注册表键”的清单手工清理；文件被占用时按 [安全与执行要点](references/pitfalls.md) 的 `-ScheduleLockedFiles` 规则登记，重启后复核。报告说明“官方卸载器不可用（静默参数挂起/锁文件），改用清单式清理”，附卸载器路径、尝试的参数与超时。

## 5. 清残留

用同一清单运行 cleanup-residue.ps1。执行顺序为任务 → 自启值 → 进程 → 目录与文件 → 注册表键；所有删除路径必须是 allowedRoots 的严格子路径，任一列出的根（含嵌套根）本身都不能是目标；拒绝盘符、用户/程序/数据根目录、Windows 目录及祖先路径，拒绝重解析点。目录先检查树，再按叶子到父目录删除。

快捷方式必须列出精确路径及期望目标。COM/BHO/外壳等残留用精确叶键或值表达，不按购物/AI 名称自动删除。对系统已有组件的覆盖式劫持，先判断应恢复原值还是移除用户覆盖，不盲删系统类。

注册表通用坑（细目见 [安全与执行要点](references/pitfalls.md)）：键名可能带前导/尾随空格（shell 扩展常见），删除前先枚举真实名，不 trim 后拼路径；注册表路径**一律 `-LiteralPath`**，裸 `*` 会被 provider 当通配、`-Recurse` 会连带删同级键；`winreg` 访问掩码必须 `KEY_READ | KEY_WOW64_*`，只传 WOW64 标志会让 `OpenKey` 抛 `[WinError 5]`。

主页与搜索恢复单独手工执行：先导出 HKCU/HKLM 的 Main、SearchScopes 及 32/64 位两视图，记录变更前的实际值和生效范围（浏览器、用户配置单元、企业策略），再把值改回变更前的原值并删除推广项。原值不可得时记录缺口并由用户确认替代值，不能把 about:blank 或 Bing 当作通用默认值；策略来自域或管理端时先确认来源，不直接改用户值。脚本不修改浏览器配置。

默认将删不掉的文件记为错误，不推断原因。只有确认来源、用户同意重启且重启后删除获准时使用 `-ScheduleLockedFiles`。脚本先备份 Session Manager 键，原样保留既有 `PendingFileRenameOperations`（既有条目对其他程序有效，不覆盖、不清空；条目数为奇数时停止并转人工）；每个删除登记为“`\??\` + 源路径”与空目标一对，空目标表示删除；目录也要登记，并按从深到浅追加。写入后立即读回并比较完整列表，只有核验通过的项才记 PENDING 并请求重启，登记失败记 ERROR。重启后复核值已清空或不再包含这些项，且文件/目录确实消失；只满足一项仍按残留或登记未完成处理。文件删除不提供自动恢复；重要数据先另行备份。

## 6. 复核与恢复状态

处置前运行 verify-clean.ps1 -Config '<case>\plan.json' -CaseDir '<case>' -Phase baseline；最终重启后用 -Phase final，作为基线与最终结果。自动检查覆盖清单内精确目标，并枚举全部运行中的服务/驱动核对注册键、原始 ImagePath 与可执行文件（缺失即残留，无法解析即 ERROR）；有 pupPattern 时另做发现扫描，按卸载项、目录、进程、任务、服务与启动值匹配名称/路径，不解析每个运行对象的注册与文件。没有 pupPattern 时发现扫描记 SKIP，复核退出码至少为 2（存在 FAIL/ERROR 时为 1）；发现扫描的命中是候选，仍需按案件证据判断。

复核要覆盖“孤儿驱动/僵尸服务”形态：服务状态为 Running 而 \CurrentControlSet\Services 下已无对应注册键，或注册仍在但 ImagePath 指向的文件已不存在。按运行状态枚举服务与驱动后逐一核对注册键、ImagePath 与文件，缺键或路径失效都按残留处理，不能因注册表查不到就判定干净。

远程处置完成后，另开一轮独立复核。执行轮的回读保留为过程证据。复核优先使用已获准的现有查询通道，分别核对服务启动类型、运行状态、SCM 中的服务对象、对应注册表键及落地文件；原样归档查询对象、输出和返回状态。权限拒绝、通道不可用或未执行的项目按对应状态列明，不判为不存在。通道建立与状态码判据见 `win-remote` 的 `references/bootstrap-channels.md`；这是手工复核要求，适用时配合 `verify-clean.ps1` 的基线／最终复核。脚本无法运行时，说明手工覆盖与缺口，不记为脚本 `final PASS`。

如获准使用会创建临时服务或文件的载体，查询与载体改动分别记录。用不会新建同类载体的查询核对其终态；无法核对就列为待复核。只有已经证实需重启完成的项目才写待重启，重启后再核验。

状态：PASS 已核验；FAIL 有残留；ERROR 查询/权限/执行失败；SKIP 未覆盖或缺少手工证据；PENDING 等待重启。处置/复核退出码 0 表示该阶段无错误和待办，1 表示 FAIL/ERROR，2 表示 SKIP/PENDING/待重启。

浏览器、COM/BHO、注入/WMI/WinSock、其他用户、重启后的回装观察和保留软件功能检查需要手工证据，写入 manualChecks。每个手工复核的 PASS/FAIL 必须绑定当前 reviewContext.id 和 phase，带有效的 reviewedAt 及案件内非空证据文件；自动检查的 PASS 只证明该查询在声明范围内未命中，不覆盖上述手工面。reviewContext.notBefore 表示本轮复核开始时间，基线与最终复核使用不同批次；外部卸载和最后重启完成后才建立 final 批次。

脚本在修改系统前及处置阶段结束时保存 last-mutation.json；存在该记录时，最终复核只接受不早于它和本轮起点的手工记录。记录缺失说明本案件没有经过脚本处置，需在 case-state.md 说明手工卸载/外部工具过程，否则不得以 final PASS 收尾。旧阶段、旧批次、无效/未来时间、缺失文件都显示 SKIP。文件存在与时间校验不代替内容审阅。更新复核记录后如需再次清理，重新预览变更后的计划哈希。

重启前在 case-state.md 保存：当前阶段、计划路径及哈希、目标身份、已确认授权范围、已执行结果目录、错误/待办、重启原因、下一步、保留软件。复核记录引用当前阶段证据，不能把清理前的 PASS 自动沿用到清理后。

报告只宣称“指定且已核验范围内未发现残留”。FAIL/ERROR/SKIP 未解决时列出未完成事项，不写“彻底清除”。重启后结合登录及已知触发条件观察回装，并检查保留软件功能。

## 7. 报告

只分析请求出取证报告；清理任务按需同时出清理报告，默认 Markdown 写入案件目录 reports/。

- 取证报告：任务范围与限制、证据清单、来源链、主体/签名关系、时间线、驻留与影响、待验证项和建议。
- 性能症状报告增加症状耗时与资源规模对照，明确观察时点、统计口径、完整/部分状态及处置前后变化；只用已经验证的证据支撑根因结论。
- 清理报告：授权清单和保留项、备份位置、执行结果、重启节点、清理前后对照（删除项与释放空间）、待重启项、对目标系统的配置改动与恢复命令、残留及未覆盖范围；涉及检测名单时另列名单变更与版本。
- 前后对照用快照差异生成：写清基线/后快照的标签与时间、删除的卸载项/服务/驱动/任务/自启/扩展数量、目录删除文件数与释放空间、IE 主页变化；外部工具清理同样按差异记录。没有后快照或覆盖为 `unavailable` 时，对照表标“未覆盖”，不估算。
- 待重启项单列：`PendingFileRenameOperations` 新增条目、等待重启的驱动/服务、重启后要复核的文件；不把 PENDING 写成已删除。
- 配置改动单列：本次临时开启或修改的 RemoteRegistry、IPC$ 会话、防火墙、RDP、远程 UAC 设置、采集账号与权限，逐条给出恢复命令与恢复后的核对方法。
- 每条关键结论引用证据，主文以连贯段落为主，软件清单与前后对照可用表格。
- 关键结论注明证据来源与留存状态。**〔归档〕**：原始输出或文件可在案件目录回读；**〔记录〕**：当时的观察仅保留转录、摘要或摘录；**〔自述〕**：人员陈述或程序自报，注明是否交叉核验，可同时标注留存状态；**〔未核验〕**：结论所需的证据尚缺。注册表查询可证明指定键值在查询时的内容，值里的文字本身不证明行为已经发生。“确认存在／消失”须有覆盖对应对象、范围与时点的直接归档证据；仅有摘要或自述时，写明观察来源及限制。正文引用的每个二进制 SHA256 都要有案件目录内的计算输出或样本副本；只有正文数字时按〔记录〕或〔未核验〕标注，不能冒充〔归档〕。因果或驻留判断仍按第 2 节区分事实、推断和待验证事项。
- 用户需要 Word 时使用当前可用的 Word/文档生成技能；指定公文模板技能存在时优先遵循。缺失时用可用替代技能并遵循其渲染验证流程，不依赖某一私有 Node/MSI 套件。

## 检测名单联动

需要把案件证据转成公司检测名单条目时，读 [案件证据与检测名单联动](references/detection-list.md)。要点：

| 证据 | 优先类型 | 约束 |
| --- | --- | --- |
| 卸载项 `InstallLocation`、确认的产品/数据目录 | `dir` | 不用公共父目录、用户目录或过短片段 |
| 稳定且不复用的可执行名 | `program` | 不用 `setup.exe`/`update.exe` 一类通用名 |
| 独占的签名主体 | `publisher` | 可独立告警，但必须与卸载项/文件/服务证据交叉核对；共用证书会误伤正版 |
| 服务/驱动/计划任务名 | `bridge` | 不用 `svchost` 等系统名或随机后缀 |
| 主页/搜索 URL 或域名 | `homepage` | 只写完整 host/URL，不用裸片段 |

- `marker` 只用于证据标注/存在性判定，按文件内容命中，不做名称模糊匹配；有数量上限（部署端校验，超出会被拒绝，需先删减再提交）。路径须以 `%APPDATA%\`、`%LOCALAPPDATA%\` 或 `%PROGRAMDATA%\` 开头（大写）并指到具体文件名，不能写案件目录、证据文件、相对路径、分析机路径或注册表路径。客户端只读文件前 64KB，追加型日志的标记值必须在文件前部；约束与示例见 [案件证据与检测名单联动](references/detection-list.md)。
- `homepage` 必须两步部署：前端若没有 ErrorBoundary/未知类型容错，读到未知类型会整页白屏；先上前端并确认能容错/识别新类型，再下发条目。
- “恢复内置名单”不能当回退手段（会落回含新规则的内置名单）。回退用管理员 API PUT 一份删掉对应条目的自定义名单，或回滚后端。
- 子串匹配会误伤：`so.com` 命中 `casso.com`/`piso.com`，用 `//so.com` 与 `.so.com` 两条；其他域名同理。
- 没有证据的条目不进名单：卸载清单里找不到、只有驱动版本信息里出现名字的规则要撤销；驱动版本字符串、相似名、单一时间戳都不算证据。
- 名单有版本号与 `expected_version` 并发保护，PUT 前先 GET 当前版本；冲突时重新 GET、合并后再 PUT。删除条目同样走 GET → PUT，并记录变更前后版本。

## 仅 WinRM / PowerShell 2.0

完整采集器要求 64 位 PowerShell 5.1+（使用 `Get-CimInstance`、`Get-ScheduledTask`、`ConvertTo-Json`、`Get-FileHash`）。目标机只有 WinRM 且是 PowerShell 2.0 时：

1. 经远程工具把 `scripts/collect-lite-ps2.ps1` 作为单个脚本发送执行（纯 ASCII，不依赖 `$PSScriptRoot`，不写 JSON）；默认输出 `%TEMP%\collect-lite.txt`，可用 `-OutFile` 指定。输出文件已存在时拒绝执行，需换新路径或显式 `-Force`。
2. 用同一通道取回该文件，在分析机计算 SHA256 并归档。不要把目标机 `certutil` 的输出当作可靠哈希，也不要用 `Shell.Application` 打包（WinRM 会话会挂起）。
3. 脚本为只读，覆盖身份、卸载项、服务、驱动、Run/RunOnce、计划任务 XML、IE 主页（HKCU、HKLM、Wow6432Node 三处）与 HKCU/HKLM 的 SearchScopes（32 位视图的 SearchScopes 需手工补）、BHO、安全中心、代理、近期临时安装器（仅路径/大小/修改时间，产品名与签名需另查）、Prefetch、启动目录、hosts 与 fltmc。浏览器配置、其他用户配置单元与注入面仍需手工补证。
4. 需要确认「双击异常」这一形态时，再单独发送 `scripts/probe-shell-hijack.ps1`（同样纯 ASCII、PowerShell 2.0 兼容、只读，结果为单文本），默认输出 `%TEMP%\probe-shell-hijack.txt`，已存在时拒绝覆盖（`-Force` 才覆盖）。
5. 状态看文本内的 `#` 行：`# SECTION ERROR` / `# SECTION ERRORS` / `# fltmc ... exit N` 表示该段或该命令不可读/不可用，不能当作“没有”。该脚本不做续采、不产出哈希清单，每次执行生成新文件。探针 `probe-shell-hijack.ps1` 的状态 token 是 `# ITEM ERROR`（单项读不到，如进程模块、任务文件）、`# SECTIONS WITH ERRORS: a,b`（末尾汇总哪些面出现了单项错误）、`# NOTE ...`（预算截断或分诊提示）与 `# TRUNCATED ...`（行预算命中，末尾仍保留 `# END probe-shell-hijack`）；这些行同样不能当作“没有”。

PowerShell 2.0 替代：`Get-CimInstance`→`Get-WmiObject`；`Get-ScheduledTask`→解析 `System32\Tasks` 下的任务 XML；`ConvertTo-Json`→逐行文本；`Get-FileHash`→取回后在分析机计算。

## 维护约定

- 本文件与 `references/` 正文保持规范态：只写现行规则与做法，不写改动经过、日期标记或旧做法；变更原因记 `CHANGELOG.md`。
- 落位：阶段与方法在本文件；执行安全规则在 [安全与执行要点](references/pitfalls.md)；清单格式在 [清单格式](references/plan-format.md)；识别线索在 [识别线索](references/known-threats.md)；性能取证在 [性能取证](references/performance-forensics.md)；外壳与 COM 寄生在 [外壳与 COM 寄生](references/shell-hijack.md)；案例分析在 [案例经过](references/case-history.md)；远程只读在 [远程只读取证](references/remote-forensics.md)；名单映射在 [案件证据与检测名单联动](references/detection-list.md)。
- 新增或修改规则必须来自可指认的事件（评审记录、案件记录或用户指令）；写不出来源的规则不入册。
- 新增案例只写可复用判据与规模数据，不写主机标识、样本指纹、精确到分钟的处置流水。
- 改脚本后运行 `tests/run-tests.ps1`；改准则、流程或增删规则后，派独立上下文的子代理按「结构 / 引用 / 收录标准 / 一致性 / 规范外问题 / 判断项 / 非回归 / 冷启动」八项复核，问题当次修正再提交。

## 文件入口

scripts/collect-forensics.ps1：只读取证（PowerShell 5.1+，64 位）。
scripts/collect-lite-ps2.ps1：PowerShell 2.0 兼容的只读降级采集（单文本输出）。
scripts/probe-shell-hijack.ps1：外壳/COM 寄生只读探针（关联与 ProgID 劫持、已挂载外壳扩展、宿主模块、孤儿任务）。
scripts/snapshot-pup-state.py：清理前后状态快照（Python 3 + winreg；本机或 SMB/远程注册表）。
scripts/diff-pup-snapshots.py：快照差异与意外变化审计（Python 3，输出 Markdown + JSON）。
scripts/unprotect.ps1：按清单拆自保护。
scripts/cleanup-residue.ps1：按清单清残留。
scripts/verify-clean.ps1：按清单和证据复核。
scripts/common.ps1：清单、路径、备份、身份与结果辅助。
scripts/bounded-probes.ps1 / bounded-worker.ps1：受限只读工作进程（目录、哈希、文本与 07 段外壳/COM 注册表枚举），超时保留已写出的结果并标 PARTIAL。
references/plan.example.json：占位化的清单示例，不能直接在本机执行。
references/remote-forensics.md：SMB/远程注册表/SCM 只读通道的覆盖范围与判定。
references/detection-list.md：案件证据到检测名单类型的映射、误报与部署规则。
tests/run-tests.ps1：回归检查。以临时夹具和模拟系统接口为主；个别用例只读枚举本机计划任务，或以无效参数运行采集器入口，均不修改系统状态。
