# 外壳与 COM 寄生（无独立进程的 PUP）

适用于「进程表干净、已安装列表里也没有它，但双击文件弹出陌生打开方式、文件关联错乱、或不定时弹窗」这一类。它的落点不是常驻进程，而是**注册表里的一条引用 + 宿主进程内加载的一个模块**。

进程表干净不构成「干净」的证据：不建立常驻进程也能接管双击、也能弹窗。

## 三个装载层

| 层 | 载体 | 观察点 |
| --- | --- | --- |
| 文件关联 | `HKCU/HKLM\Software\Classes\<ProgID>\shell\open\command` | 命令指向的 exe 是否落在用户可写位置；`FileExts\<.ext>\UserChoice` 的 `ProgId` 是否指向它 |
| 外壳扩展 | `*\shellex\ContextMenuHandlers`、`Directory`、`Folder`、`AllFilesystemObjects`、`Drive` 下的处理器；`ShellIconOverlayIdentifiers`；BHO | 挂载点默认值/命名值是 CLSID，再按 CLSID 找 `InprocServer32` 的 DLL 路径 |
| 宿主内加载 | explorer、dllhost、以及第三方常驻宿主（即时通讯、浏览器） | 宿主进程的已加载模块中，路径落在用户可写目录的项 |

### 用户可写位置的判定

这是**路径启发式，不是权限核验**：不检查实际 ACL，只按位置归类。判据是**非管理员写入即可落入**的位置：当前用户或任意用户的 `%APPDATA%`、`%LOCALAPPDATA%`、`%TEMP%`、`%USERPROFILE%` 下的可执行落点，以及 `C:\Users\Public`、下载、桌面。`Program Files`、`Program Files (x86)`、`Windows` 属于特权位置，默认不报；例外是 `Windows\Temp` 与 `Windows\Tasks`（普通用户可写）。目录名里出现 `desktop`、`downloads`、`appdata` 时，只有整条路径位于 `\Users\` 下才算用户可写，避免把 `Program Files\Vendor\desktop\app.exe` 当成候选。

同一用户在 `%APPDATA%` 下有正常软件（浏览器扩展、办公插件）也落在这些目录，因此这条只是**候选条件**，必须结合签名主体、注册来源、用户是否知情再定性。

## 只读取证的顺序

1. `probe-shell-hijack.ps1` 出五个面：`user-choice`（按处理程序归并，一个启动器接管多个扩展只出一行）、`ext-class-default`（扩展名类默认值，另一种关联注册法）、`shell-extension`（按 CLSID+DLL 归并，列出挂载点）、`host-modules`、`orphan-task-actions`；`progid-open-command` 默认关闭，需要时加 `-IncludeProgIdSweep`。
2. 对每个候选按 `UserChoice → ProgID → command → exe` 反查，确认关联**实际生效**（用户级覆盖优先于机器级，注意「用户设置过默认应用」与「只是注册了 ProgID」是两件事）。
3. 外壳扩展只解析**实际被挂载点引用的 CLSID**；不要递归整棵 `Classes\CLSID`（数万键，几分钟也扫不完，且没有额外覆盖）。
4. 宿主模块按进程逐个读，读不到的进程记 ITEM ERROR，不能当成没有。
5. 需要覆盖其他用户时，先加载对应用户配置单元，不要用当前管理员的 `HKCU` 代替。

## 探针参数与输出

| 参数 | 作用 |
| --- | --- |
| `-OutFile` | 输出路径；默认 `%TEMP%\probe-shell-hijack.txt`，已存在时拒绝覆盖（`exit 2`），用 `-Force` 覆盖 |
| `-HostProcesses` | 要检查宿主模块的进程名单，默认 `explorer,dllhost`；覆盖即时通讯/浏览器时显式追加，例如 `-HostProcesses 'explorer,dllhost,wechat,qq'` |
| `-IncludeProgIdSweep` | 打开全量 ProgID 扫描；默认关闭，避免在一次取证里刷出上百条 |
| `-MaxProgIds` / `-MaxExtensions` | 两类枚举的预算，默认 800 / 2000；命中后输出 `# NOTE` 说明停在哪里 |
| `-MaxSignatures` | 签名检查预算（四个面共享），默认 60；超出时行内标 `sign=skipped` 并在末尾给 `# NOTE` |
| `-MaxLines` | 输出行预算，默认 4000；命中时文件末尾仍保留 `# TRUNCATED` 与 `# END` |

读法：

- 行格式 `[面] 名称 | 值`；`user-choice` 与 `ext-class-default` 按处理程序归并，行内 `exts=`/`progids=` 给出覆盖范围，`cmd=` 保留该组第一条完整命令行，`(+N distinct)` 是同组**不同**命令的数量；`cmd=` 是行内最后一个字段，按 ` | cmd=` 首次出现处切分（命令自身可能含 ` | `），字段定位同样适用。用户可写位置只是候选条件，先看 `sign=` 与 `signer=`，再回查安装来源（卸载项、安装目录）。
- 同一宿主下的模块行以 `pid=` 区分；`# host ... modules=N suspects=M` 给出该进程的规模。**读不到模块（拒绝访问、空集合、返回的不是模块对象）一律记 `# ITEM ERROR cannot read modules`**，不能当成「没有可疑模块」。
- `# ITEM ERROR` 表示该项读不到（权限、进程保护、任务存储不可读），**不能当作没有**；对应的面会出现在 `# SECTIONS WITH ERRORS` 里。
- 覆盖边界写在文件头部 `# coverage:`：当前用户配置单元 + 合并后的机器 `Software\Classes`；其他用户配置单元、只用变量表示的命令、非 Exec 动作类型不在覆盖范围。
- 任务面覆盖 `System32\Tasks` 及其子目录，**按 XML 解析 `<Exec>` 节点**（注释不参与、实体已解码、带 `id` 与命名空间前缀的动作同样处理），命令与参数在同一次动作内绑定；只有该动作本身是 `cmd/powershell/mshta/wscript/cscript` 这类间接宿主时才扫描它的 `<Arguments>`，避免把别的动作的参数算成孤儿。参数按 token 解析（引号内整段保留，`cmd /c ""a b""` 这类双写引号先归一再切分），`%VAR%` 先展开再判，展开后仍含变量才计入跳过。任务行输出相对任务目录的路径（先把根与文件路径都规范化再比较，兼容 8.3 短名根；子目录名恰好叫 `Tasks` 也不会被截断）；递归枚举部分失败时输出 `# ITEM ERROR partial task enumeration`，不把不完整当完整。解析时禁用 DTD 与外部解析器（目标机可能只有 .NET 2.0，默认保护不覆盖），只取**文档根**的 `Task/Actions/Exec`（嵌套同名元素不算），任务 XML 解析失败或根节点不符合任务命名空间时计入不可读而不是零动作。

## 注册与磁盘不一致

同一组件的磁盘文件名与注册表引用名可能对不上，常见形态是磁盘上留下 `xxx.dll.<数字>`（更新器的待替换名），而注册与宿主加载的是不带后缀的 `xxx.dll`。

处理原则：**注册表引用是判定「是否还在用」的依据，磁盘文件存在与否只用于解释形态**；两者不一致时分别记录（引用名、磁盘候选、`PendingFileRenameOperations` 记录），不要用「文件不存在」反推「注册已失效」，也不要断言改名者或改名时间。

## 定量与定性

- 「注册了多少个 ProgID」与「多少个扩展名的默认关联真的被它接管」是两件事，报告分开写。
- 关联被劫持不证明安装来源；来源仍需下载链、安装日志、执行痕迹。
- 同机可能还有别的推广组件（服务、计划任务、带 ARP 项的播放器），它们与本家族的机制不同，不要合并成一个结论。

## 处置要点

1. **关联与 ProgID 一起清**：只删目录或服务，双击异常会保留。清理前导出 `FileExts\<.ext>` 与相关 ProgID 分支，并把默认关联恢复为**本机已存在**的既有处理程序（先核对它的 `shell\open\command` 指向的文件确实存在）。
2. **外壳扩展与 Overlay** 按挂载点精确删除，保留共享组件；CLSID 注册只在确认无其他挂载点引用时删除。
3. **宿主释放**：重启 `explorer` 只释放 explorer 的句柄。其他宿主（即时通讯、浏览器）会继续持有已加载的模块，需按其自身生命周期退出或重启；这类残留按「待宿主退出/待重启」登记，不要判成清理失败。
4. 恢复默认关联只在 Win7 这类「按扩展名覆盖」的语义下直接改注册表；新系统的默认应用有额外校验与保护，不套用同一手法。
5. 受保护的键写入被拒时：记录访问结果、停止试写、转人工或管理端处理。不要反复尝试、不要取得整树所有权，也不要凭一次失败断言是某个具体安全驱动所为。

## 复核

- 关联：目标扩展名的默认处理程序指向既有程序，且该程序的命令行目标存在。
- 注册：ProgID 与挂载点已无相关引用。
- 模块：重启后对应宿主进程的模块列表不再出现目标路径。**只看 explorer 不够**，占用方可能是别的宿主。
- 观察期：一周后复扫同一面，确认没有回装。
- 覆盖范围：关联（`UserChoice` 与扩展名类默认值）、外壳扩展（上下文菜单/属性页/拖放，以及 `ShellIconOverlayIdentifiers` 图标覆盖）、宿主模块、孤儿任务；变量写法与非 Exec 动作类型不在面内，见文件头 `# coverage:`。

## 局限

- 只覆盖「注册引用 + 宿主加载」这一形态；驱动级、服务级、计划任务级各有自己的面。
- 读模块需要与宿主同会话、同位宽且具备足够权限；读不到时记 ITEM ERROR。
- 探针不判断文件是不是恶意，只按「引用指向用户可写位置」给候选。
