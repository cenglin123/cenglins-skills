# 技能来源案例与证据索引

## 来源与使用范围

本摘要依据用户提供的《流氓软件取证与复盘报告》（文件名：流氓软件取证报告.md，报告日期 2026-10-10）整理。原报告保留在事件目录，本技能不携带其个人账户、浏览历史和完整网络清单。下面的证据编号指原报告章节，便于追溯；未在此次技能修订中重新获取原始浏览器库、样本、证书或系统状态。

这是技能形成案例的历史记录，不作为其他机器的操作授权。原报告中“主谋”“同团伙”“来源标记被清除”等表述包含归因推断，本摘要只记录其证据描述和可支撑的范围。

## 两条渠道与时间线

| 时间（原报告本地时间） | 报告记载 | 证据 |
| --- | --- | --- |
| 2023 年 | 360 软件管家管理的输入法及 360 浏览器已存在 | E01：§三、§10.1，卸载项和目录时间 |
| 2026-10-07 | 360 软件管家相关“系统盘清理”卸载项出现 | E01：InstallDate、SoftMgr 卸载入口 |
| 2026-10-08 14:25:08–12 | 下载并运行 腾讯会.议_bl384525263.exe | E02：§四，Edge 下载记录、文件时间和签名描述 |
| 14:25:30–14:31 | NStore、推广模块、FolderGlance、SysMate、LuDaShi 等集中落地 | E03：§三、§五，目录时间与卸载清单 |
| 2026-10-10 上午 | 多款软件更新时间变化，新增壁纸、游戏等推广产品 | E03：目录创建/修改时间；更新与新增应区别 |
| 2026-10-10 12:08 | 360看图安装日志含 --silent --lnk --auto | E04：§10.2，360DownLoad-pic360Setup.log |

E01 表明该机存在更早渠道，不能将全部推广归于 10/8 下载。目录时间关联需与下载、日志共同解释。

## 下载链与签名关系

E02：来源页 softmgr.ludashi.com/downloader/soft/url 登记目标为官方 TencentMeeting 安装包，实际落地文件来自 cdn-file-ssl.ludashi.com/downloader/temp_package/，文件名为 腾讯会.议_bl384525263.exe。

原报告记载该包、NStore 和鲁大师主程序共用代码签名证书，主体为成都奇鲁科技有限公司。渠道 siteid=2105 与 VendorID=byimp_2105 相符。此处引用原报告描述，未重新比对证书指纹；不能仅用签名主体断言公司控制关系。

E05：§10.5 记载 NStore 随后下载了腾讯签名的正版 WeMeet 安装文件。区分推广入口和后来真实软件，是此案例的关键。

原报告记载推广包带 SmartScreen 流但无 Zone.Identifier；只能确认报告观察到的缺失，不能据此证明是哪个程序清除了来源流。

## 驻留与推广证据

- E06：§6.1–6.4：任务 NStoreTray、WinClean、beijing-zipgo；服务 FolderGlanceGuardService、SysMateGuaurdService（拼写按报告保留）；组 FolderGlanceGp、SysMateGp；驱动 GHallProtect、LudashiProtect、ProtectFilter、ExtensionProtect。System/Manual/Auto 启动类型并存。
- E07：§6.5–6.7：BHO、COM 类、资源管理器菜单；IE WebBrowser CLSID 的用户覆盖指向浏览器。报告中的部分 CLSID 已省略，不能据此编造完整删除目标。
- E08：§7、§八：推广配置、跳转快捷方式、日志参数 /autorun --from=task；SDK 与保护文件共现。
- E09：§10.3–10.4：浏览器扩展脚本与主页锁定器；应按实际扩展权限、来源、用户意愿进一步评审。
- E10：§六记载未发现 AppInit、IFEO、Winlogon、WMI、WinSock 等劫持，仅适用于原报告观察时点与覆盖范围。

原报告建议先拆保护、重启、卸载、清残留。该文件是取证与处置建议，未给出完整清理后结果；因此本摘要不声明此次事件已经清理完成。

## 样本指纹（原报告 §10.8）

| 文件 | SHA256 |
| --- | --- |
| 腾讯会.议_bl384525263.exe | A216DEBACE43F80A4D28D73C4E1C8B492669F2107C6EBB2EEBCFB1AB2B3EC16D |
| ins38E.tmp.exe | 8D8959840031B7E2621265FABC7889233B71EFAE4AC33D0B4B8B1F9E61ACD86E |
| ins4BF2.tmp.exe | CA3719C29C37B8345DB6DDCA7548AB16CD19A0E1B802A4B21924E3E32D5DE14C |

指纹仅用于样本比对；版本变化后不能用未命中排除推广行为。

## 补充案例索引

以下记录只用于说明判据来源，不是其他机器的处置授权。日期为案件归档日。

### 2026-10 推广链（NStore / 鲁大师）

报告中的产品候选包括 WinClean、MasterPDF、AnyWhere、ProZip、EasyClean、OmniImage、CleanCut、AIBiZhi、TaskbarFX、ZipGo、YqdWxClean；守护对象包括 FolderGlance、SysMate、GHallProtect、LudashiProtect、ProtectFilter、ExtensionProtect；配置项包括 lockhomepage、StarGatherAge、DeskIcon{GUID}、keytask。核对下载链、共享签名证书描述、siteid=2105 / VendorID=byimp_2105、原始 ImagePath、ServiceDll 与组成员。正式采集以本机实际路径、签名和版本为准，不把这些名称复制成通用删除正则。

### 2026-11-06 卸载后驱动仍在运行

某机卸载 360 后，6 个驱动仍处于运行状态而注册键已缺失，WMI 仍能枚举到停止中的对象。由此确定复核必须枚举运行中的服务/驱动并核对注册与文件，不能只看注册表。

同案发现下载器把文件投放到系统盘之外的盘符（F:\360Downloads 一类），因此时间线采集必须覆盖非系统盘。

### 2026-11-11 注册表残留检索

某机靠 `reg query /f <词> /s` 在 HKCU\SOFTWARE 中额外找到两个按目录和卸载项遗漏的残留键；该方式成为删后收口复查的标准步骤。

### 2026-11-17 卸载器缺失与 ComHandler 任务

某影视软件的 unins000.exe 已缺失，按“文件清单 + 签名 + SHA256 + 注册表备份”留证后手工清除，没有另找绿色卸载入口。同案复核扫描 146 个内置任务，其中 79 个是 ComHandler 动作（无 Execute 属性），直接取属性会让整轮扫描报 ERROR，因此引入按动作类型防御式读取。

### 2026-11-26 安全软件残留与办公软件共享组件

某内网 Windows 7 主机（PowerShell 2.0，仅 WinRM 可达）残留 360 推广组件、猎豹浏览器驱动与用户数据、金山毒霸/卫士注册表与数据目录，WPS 与毒霸共用 `Kingsoft` 注册表根和 `ProgramData\kingsoft` 目录。处置按所有者拆分：`Antivirus`、`antivirus`、`kwspriEx`、`KISCommon`、`KISWsc`、`liebaocopy`、`KBROWSER` 及 `duba/kis/nse/kdata/kdesk/KSafeCommon/KIS` 等目录判为毒霸/卫士；`Office`、`wpscloud`、`KVip`、`PDF` 与两处 `office6` 判为 WPS 并逐项复核保留。归属不清的键值（`nemesis`、`kintranetauthsdk`、`kfp`、`Logger` 等）不删。

本案还确认：PowerShell 2.0 目标不能用完整采集器（`Get-CimInstance`、`Get-ScheduledTask`、`ConvertTo-Json`、`Get-FileHash` 均不可用），改用 WMI、任务 XML 与单文本输出；WinRM 会话里 `Shell.Application` 压缩会挂起，备份按文件取回并在分析机计算哈希；`robocopy` 退出码 1 表示已复制；`sc delete` 删除驱动后注册键可能仍在，需要补删。

本案的三类证据可直接复用（方法与判据复用，路径与名称按本机证据替换）：

- **主页/搜索**：IE `Start Page` 在 HKCU、HKLM 与 `HKLM\SOFTWARE\Wow6432Node` 三处均为 `https://hao.360.com/?a1004`，另有「360搜索」SearchScope（`so.com`）；默认搜索仍是百度，只看默认项会漏。
- **弹窗投放**：`C:\ProgramData\360sd\PopWndTrackerLog` 留有 2026-11-19、2026-11-20 的两张弹窗横幅图（300×59，文件名标注「biz_helper-右下角弹窗」），说明组件当时仍在生成弹窗素材；`%TEMP%` 里 2026-10-16 / 10-30 / 11-12 三个奇虎签名安装包（产品名取自安装包副本的 VersionInfo：360AI图片、360壁纸 服务组件、小程序中心 服务组件）串起推装时间线。
- **驱动残留**：`KNBDrv` 注册为 `FSFilter Anti-Virus`、四个驱动文件同在 `system32\drivers`；`fltmc filters` 只列系统自带的 `luafv` 与 `FileInfo`，WMI 状态为 `Stopped`，即当时未加载。

### 2026-12-01 两台终端：远程只读与第三方工具审计

两台终端，一台 Windows 7 只有 SMB + 远程注册表 + SCM 可达，一台 Windows 10 先遇到远程 UAC 令牌过滤。前者用 `HKLM`/`HKU\<SID>` 远程注册表加管理共享完成卸载项、服务、驱动、任务、自启、BHO、右键、叠加、主页、目录与进程采集；SCM 引导临时服务时 `StartService` 返回 1053 属正常，服务映像需用 `cmd.exe /c powershell.exe ...`，0 字节输出不等于命令未执行。

清理前、用户用 HiBit 清理后、我方补充清理后各取一次快照并做差集，复现了 13 个卸载项、1 个服务、5 个驱动、8 个任务、6 个右键扩展、579 个文件（约 594 MB）的删除，并列出 32 个新增待重启项；第三方工具的清理因此可审计。处置中还确认：GUI 卸载器 `/S` 在 SYSTEM 会话挂起并锁自身文件；`PendingFileRenameOperations` 需要保留既有条目、`\??\` 前缀、空目标与目录登记；shell 扩展键名带前导空格（按去空格的名字写路径就会"找不到"）；`winreg` 只给 `KEY_WOW64_*` 而不带 `KEY_READ` 时 `OpenKey` 抛 `[WinError 5]`，吞掉异常就表现为读不到值；`so.com` 子串会误伤 `casso.com`/`piso.com`。

检测名单从 55 条增到 76 条，新增条目按 `dir`/`publisher`/`bridge`/`homepage` 映射；`homepage` 需要先上前端再下发，不能用“恢复内置名单”回退，`expected_version` 用于并发保护。没有卸载项/文件/服务/任务/主页直接证据的产品不进名单。

### 2026-12-04 仿冒服务包装、挖矿载荷与独立复核

一台 Windows 7 SP1 终端的验收逐项查询了 10 个服务键。处置转录记录其中 9 项经同一 srvany 类启动器包装；第 10 项未单独留存包装方式。样本包括仿冒目录中的载荷、带计数／网络连通／CPU 核数条件的批处理门控及硬件访问驱动。驱动当时只核对了指定注册表位置及目录顶层，未枚举已加载驱动。形态识别线索见 [挖矿伪装形态线索](known-threats.md#挖矿伪装形态线索)；钱包、矿池地址与样本指纹留在案件目录，不收录本文件。

独立复核发现一项服务已禁用但仍在运行，验收载体自身也留下了临时服务痕迹。随后用独立查询分别核对服务状态、SCM 对象与指定临时文件。矿池接口首次成功响应仅留摘录，后续查询返回 404；无法据此重建完整响应或关联主机活动。

### 2026-12-06 屏保/全屏广告：锁屏模块与广告素材的区分

2026-12-06 一台终端报空闲后出现全屏壁纸轮播和屏幕正中广告，画面带「360 画报」标识。初版报告把已安装但未运行的画报程序当主因；当日现场 2 秒级采样后，主因修订为文件保险柜产品的锁屏/屏保扩展（`srclock.ext`，`CScreenSaverWnd`/`CAutoLocker` 类符号，PDB 指向 `lockscreen`）和加载锁屏页的 CEF 宿主。

按证据强度分开记录：

- **事实**：CEF 日志在 2026-12-06 记录 67 条广告/锁屏相关活动，15:43 有页面加载；同日志 2026-12-04 19:29 另有一条锁屏页记录。15:59 采样得到与屏幕同尺寸的锁屏窗口（`VIS=False`，属主为提权器进程），同一时段日志记录落地页加载。Prefetch/BAM 显示提权器与 CEF 宿主当日运行。Windows 屏保配置指向空白 `scrnsave.scr`，Prefetch 显示其在 12-05 执行过。锁屏页里的「360广告/自定义广告」是页面里的广告位，不能据此认定 360 产品在运行。
- **推断**：文件保险柜的锁屏模块与 CEF 宿主最能解释用户报告；画报程序在已核查的来源与时间范围内未发现执行证据（无进程、无自启/任务/服务、Prefetch/BAM 无记录）。
- **待验证**：广告是否实际展示、`VIS=False` 的窗口与具体广告页是否同一次事件；名单 marker 只在归档日志前 64 KiB 验证过，终端实际命中未验证。

本次修正/补齐的点：CEF 日志年份误读（URL 的 `/2025/0922/` 被当成日志年份，实际条目为 2026-12-04）；`VIS=False` 被写成「抓到全屏窗口」而未注明不可见；`15:47` 采样 `cefHit=False` 却写成发生广告页加载；三个主程序哈希只在报告正文出现、未归档计算输出；产品数据目录创建时间早于本次安装日，来源未追溯；漏记同一 CLSID 的外壳菜单/BHO 注册；处置建议未提示文件保险柜内数据风险。

检测名单由 76 条增到 83 条：EasyHider 的 `dir`/`program`/`publisher`/`marker`，`LdsLite` 目录、`LdsliteProtect` 驱动桥接，以及 `安易迅` 发布者规则（驱动签名 CN 为「成都安易迅科技有限公司」，与鲁大师的关系只按厂商字段记录，未单独证明）。新增条目按本案卸载项、锁屏窗口、执行痕迹与日志证据映射；marker 值已在归档 `cef.log` 前 65,536 字节内验证包含，终端命中待验证。未使用广告素材标识本身作为条目。

## 沉淀到技能的经验

优先还原下载链和多渠道时间线；采集系统宿主服务及驱动，不能按系统目录排除；持久化既有服务/驱动，也有任务、COM、菜单、浏览器和推广快捷方式。清单必须从现场证据生成，自保护处置、重启和卸载顺序按实际状态选择，最终结论依赖清理后的范围复核。
