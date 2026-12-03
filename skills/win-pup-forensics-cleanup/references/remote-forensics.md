# 远程只读取证

目标机不能在本机运行采集器（只有 PowerShell 2.0、没有交互桌面、只有网络可达）时，可从分析机经远程通道读取证据。远程通道的建立、凭据、凭据复用与收尾归 `win-remote` 技能；本文件只规定取什么、怎么判定、哪些面覆盖不到。

## 适用与分工

- 适用：目标只开 SMB 445、远程注册表可用，或只能经 SCM 命名管道引导只读命令；WinRM 场景按 `win-remote` 的通道选择，采集内容仍按本文件。
- 不在本文件：如何开通道、如何免密、如何用 VNC、如何提权。通道失败先回 `win-remote` 排查。
- 本技能只读取证，不在目标上删除、改配置或安装软件。任何写操作都属于处置阶段，必须另行走清单与授权。

## 通道与前提

| 通道 | 用途 | 前提与判据 |
| --- | --- | --- |
| SMB 管理共享 `\\<主机>\C$` | 读目录清单、任务 XML、hosts、浏览器库副本、卸载器与程序文件 | 445 可达；**先建立已认证的 IPC$ 会话**：`net use \\<主机>\IPC$ /user:<账号> *`（密码交互输入、不回显）或 `win-remote` 的 `connect()`；该会话登录会话级、跨进程生效；账号对目标有管理员权限；`C$` 可列出目录即通 |
| 远程注册表 `\\<主机>\HKLM`、`\\<主机>\HKU` | 读卸载项、服务/驱动、自启、Winlogon/AppInit/IFEO、IE、BHO、右键、叠加、PendingFileRenameOperations | RemoteRegistry 服务运行（常被设为 `Start=4`）；**同一登录会话已有认证 IPC$ 会话**；`winreg.ConnectRegistry` 只证明惰性连接，必须 `OpenKey` 能打开 `SOFTWARE` 根并读到值才算通 |
| SCM 命名管道 `\pipe\svcctl`（常规走 445） | 引导一次性只读命令并取回文本（例如 `tasklist`、`reg query`、`sc query`） | 能创建并启动临时服务；启动返回 1053 属正常，等 `.done` 文件再删除服务。SCMR 也有 `ncacn_ip_tcp`（135）形态，135 是否可用不等于 SCM 能用；按应用层应答判通道 |

IPC$ 会话是 `winreg`、`reg.exe \\<主机>`、`sc.exe \\<主机>` 的共同认证前提。它只对当前登录会话有效，换用户/换会话/重登录后要重新建立；收尾用 `net use \\<主机>\IPC$ /delete` 撤销自己建立的会话，不要删除别人的。

SCM 引导的临时服务映像用 `cmd.exe /c powershell.exe -NoProfile -ExecutionPolicy Bypass -File <脚本>`；不要直接把 `powershell.exe` 当服务映像（起不来）。`StartService` 返回 1053 属正常，用脚本写出的 `.done` 文件判定完成后再删除服务。服务里 `cmd` 直接重定向 `tasklist`/`netstat` 可能得到 0 字节，改用 PowerShell 捕获；0 字节不等于命令未执行。

`HKU\<SID>` 与 HKCU 等价，但只对已加载的用户配置单元有效。未登录用户的 hive 不在 HKU 下，需显式 `reg load` 或在用户下次登录后补采；没有加载就读不到，不能据此判定该用户没有相应配置。

远程注册表读取时，`WOW6432Node` 用显式路径枚举，不依赖 `KEY_WOW64_32KEY` 的远程重定向。`winreg.OpenKey` 的访问掩码必须包含 `KEY_READ`（`KEY_READ | KEY_WOW64_64KEY` / `KEY_READ | KEY_WOW64_32KEY`）；只给视图标志时 `OpenKey` 抛 `[WinError 5] 拒绝访问`，代码把异常吞掉就表现为“读不到任何值”。

## 认证未建立与认证后被拒

先区分两种拒绝，不要混成一条：

- **没有已认证会话**：`winreg` 使用当前登录令牌，不读取凭据管理器里的密码；没有 IPC$ 会话时，即使 `winreg.ConnectRegistry(host, ...)` 返回成功（它是惰性的），`OpenKey` 也会全部 `[WinError 5]`，连 `HKLM\SOFTWARE` 根都打不开。表现为所有注册面同时拒绝、卸载项与 Pending 在摘要中标为不可用/不完整（不要按 0 条判读）。处理：先 `net use \\<主机>\IPC$ /user:<账号> *` 或 `win-remote` 的 `connect()`，确认 `net use` 能看到 `\\<主机>\IPC$` 再重跑。
- **认证成功但被拒**：`net use` 通过、`C$` 可列，仍拒绝写入或拒绝部分读取，同一账号在目标本机登录正常。常见候选是远程 UAC 令牌过滤（Remote UAC），也可能是目标 ACL、组策略或安全软件；先按本机登录、共享列目录、具体键/路径最小复现逐项排除，不要直接归因。候选出路：
  1. 在目标本机把该本地账号加入管理员并设置 `LocalAccountTokenFilterPolicy=1`；这是全局安全设置，需 IT 同意并记录原值。
  2. 改用内置 Administrator（不受该过滤影响）。
  3. 开 WinRM 走另一条通道。

不要反复重试密码。处置结束后恢复临时改动的设置，并在报告里列出恢复命令。

## 采集步骤

1. 建立并记录通道与会话：先确认 SMB 445、RemoteRegistry 状态，再建立已认证 IPC$ 会话（`net use \\<主机>\IPC$ /user:<账号> *` 或 `win-remote` 的 `connect()`）；记录通道、账号、会话建立时间与撤销方式。报告写“经 IPC$ 会话 + 账号 <账号>”，真实主机/地址占位化。
2. 注册表面：按本技能采集器的类别逐项读取（卸载项、服务/驱动、svchost 组、自启与 StartupApproved、Winlogon/AppInit/IFEO、IE 主页/SearchScopes、BHO/右键/叠加、PendingFileRenameOperations）。
3. 文件面：任务 XML、hosts、程序目录与数据目录清单（大小/时间）、浏览器库副本。目录清单按需限定根目录与深度，先记录总量再展开；不要在远程共享上做全盘递归。
4. 运行面：经 SCM 引导 `tasklist`/`sc query`/`reg query` 取当前进程与服务状态；输出写到临时文件再经 SMB 取回。0 字节输出不等于命令未执行——先确认服务映像与退出码。
5. 证据落盘：取回的文件复制到案件目录并计算 SHA256；注册表读取结果直接写 JSON/文本并记录读取时间。远程实时读取的结果不是唯一留档。
6. 覆盖状态：每个面记录 `ok` / `partial` / `unavailable`。网络中断、权限拒绝、RemoteRegistry 不可用都写 `unavailable` 或 `partial`，不能把空结果当“没有”。

## 覆盖矩阵

| 证据面 | 远程可读 | 说明 |
| --- | --- | --- |
| 卸载项（HKLM 64/32、各用户） | 是 | 需对应 hive 已加载；`HKU\<SID>` 等价 HKCU |
| 服务、驱动、svchost 私有组 | 是（注册表配置） | 是注册配置，不等于当前已加载；运行状态另经 SCM/WMI 取 |
| 自启值、StartupApproved | 是 | 含用户级；未加载用户读不到 |
| Winlogon、AppInit、IFEO | 是 | 两个注册视图都要读 |
| IE 主页、SearchScopes | 是 | 用户级、机器级与 32 位视图分别读 |
| BHO、右键扩展、图标叠加 | 是 | 需解析被引用 CLSID，不做 Classes 全树递归 |
| 计划任务（命令/参数/作者） | 是（SMB 读 `System32\Tasks` XML） | 不依赖 `Get-ScheduledTask`，可在 PS 2.0 目标使用；XML 未写 `<Enabled>` 时 `enabled` 为 null，表示未声明，按默认启用处理，不要当禁用 |
| 相关目录逐文件清单 | 是（SMB） | 受共享权限与网络稳定性影响；每个目录记 `ok`/`missing`/`unreadable`/`unreachable`，清单可能截断；不可读/不可达不是“目录被删” |
| PendingFileRenameOperations | 是 | 只读；不要为“看效果”而写 |
| hosts | 是（SMB） | 计算 SHA256、大小、修改时间与有效行数 |
| 进程清单 | 有限 | 只能经 SCM 引导 `tasklist` 或远程 `tasklist`；不是内存取证，不能枚举句柄、模块与命令行全量 |
| 已加载驱动/过滤驱动 | 有限 | 注册表只给配置；加载状态需 `fltmc`/WMI 或 SCM 引导命令 |
| 事件日志增量 | 否（常规范围） | 只能完整导出 evtx 后离线分析，不能做可靠增量；导出前记录日志大小与时间 |
| 内存、句柄、注册表事务 | 否 | 不在本技能范围 |
| 浏览器历史/下载 | 有限 | 复制库文件后离线读；运行中的库要处理 WAL，单复制主文件可能不完整 |

## 快照脚本的远程用法

`scripts/snapshot-pup-state.py --host <主机>` 读取远程注册表、任务 XML 与目录清单（走管理共享），用于清理前后对照；分析机需要 Python 3 与 `winreg`。限制：

- `--host` 不会自己建立认证会话；先按上文建立 IPC$ 会话（`net use` 或 `win-remote connect()`）。没有会话时远程注册面会全部 `WinError 5`，脚本会在 stderr 与 `meta.errors` 给出提示，摘要表不再把该面写成 0。
- 进程清单只在本机采集；远程快照把 `processes` 标为 `unavailable`，差异脚本不会把“没采到”当成“进程消失”。目录和顶层目录逐目录判定：可读目录的确认删除照常计入，只有未采集、截断、不可读/不可达或覆盖未知的目录不计入；其他面按面判定，任一侧非 `ok` 时只列为“不可判定”。只有远程快照的进程面两侧同为 `unavailable` 按设计性不可比处理，其余面两侧都 `unavailable` 仍记覆盖缺口并退 2。
- RemoteRegistry 未运行时注册表面会记 `unavailable`；先按 `win-remote` 的方式临时启动，采集后恢复原启动类型。
- 远程目录路径按 `C:\...` 映射到 `\\<主机>\C$\...`；其他盘符用 `--system-drive` 指定系统盘，数据盘按 UNC 直接传 `--dir`。
- 大目录加 `--max-files` 限制；截断会在快照里记 `truncated`，差异报告把该目录的变化标为不可判定，不计入删除与释放空间。

## 收尾

- 记录本次临时开启的通道与配置（RemoteRegistry 启动类型、防火墙、RDP、`LocalAccountTokenFilterPolicy`），处置结束后恢复，并在报告“对目标系统的配置改动与恢复命令”一节列出。
- 远程读取到的凭据、Cookie、浏览器库按敏感证据保管；报告占位化，不写真实账号与内网地址。
- 远程只读不等于证据完整。报告只能声明“在已读取的远程面内未发现”，不能声明全机无残留。
