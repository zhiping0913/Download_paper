# Download_paper — AI 友好的学术论文自动提取工具

## 项目简介

为解决 AI agent 在自主科研探索过程中**获取文献难**、**给 PDF 却难以正确识别文档格式和公式**等痛点，本推出本项目，便于 AI 高效获取和处理论文。

本项目通过**无头或有头浏览器直接访问论文网页**，从网页中提取格式正确的论文全文，并转为 **AI 友好的 Markdown 文件**进行保存，同时下载论文的 **PDF、全部高清原图和补充材料**以供研究。

### 优势

- ✅ **全文** — 不依赖摘要或片段，提取完整文章正文
- ✅ **排版正确** — 保留章节层级、段落结构
- ✅ **公式正确** — LaTeX 公式完整保留，MathJax/MathML 无缝转换
- ✅ **补充材料完整** — 自动发现并下载数据集、视频等附件
- ✅ **高清原图** — 优先获取期刊提供的高分辨率版本
- ✅ **Markdown 化** — 最终输出 AI 原生友好的 `.md` 文件
- ✅ **引用保真** — 参考文献按原网页的写法原样输出，并保留其中的链接（不再生成 BibTeX 代码块）

### 网络要求

本项目要求在有相关期刊访问权限的网络内使用（如**校园网**或机构 VPN）。

---

## 工作流说明

本文档说明 `complete_paper_extraction.py` 的主工作流、各个 publisher 的接口契约，以及新增 publisher 时需要遵守的边界。

## 环境变量快速配置

程序所有设备相关的路径、端口、超时、重试等参数都支持通过环境变量覆盖。在新机器上运行时，先根据本机情况 `export` 以下变量，再启动脚本即可，无需修改源码。

**Chrome / 浏览器相关：**

```bash
export CHROME_PATH=/opt/google/chrome/chrome          # Chrome 可执行文件路径
export CHROME_PROFILE=Default                          # profile 名称
export CHROME_DEBUG_PORT=9222                          # 主实例 CDP 端口
export CHROME_AUX_DEBUG_PORT=9333                      # 辅助（一次性）实例 CDP 端口
                                                       # 旧名 CHROME_PDF_DEBUG_PORT 仍可用
export DP_PDF_FRESH_CHROME=1                           # 0 = 禁用一次性实例
export CHROME_DOWNLOAD_DIR=/root/Downloads             # Chrome 默认下载目录
# ❌ HEADLESS / USE_CHROME_MODE 已删除：没有任何代码读它们。有头还是无头由
#    Phase 0 按出版商和预检结果自己判（HEADLESS_ACCESSIBLE_PUBLISHERS），
#    要强制有头用 --force-headed
export DP_HTTP_USER_AGENT="Mozilla/5.0 ..."            # 直接请求用的 UA（可选）

# 取数阶梯：request（带 cookies 的裸 HTTP）→ tab（现有浏览器新标签页）
#         → fresh（一次性 Chrome）→ referer（一次性 Chrome 先开来路页再点击跳转，仅下载类）
#         图片/补充材料默认止于 fresh；显式设 DP_FETCH_FIGURE / DP_FETCH_SUPPLEMENT 才会走到 referer
# 单个层名 = 「从哪一层开始」，失败自动向下回退（fresh → fresh+referer）
# 逗号列表 = 只用列出的这几层（request,fresh → 只有这两层，fresh 失败即失败；「fresh,」或「fresh,fresh」= 只有 fresh）
#            执行顺序固定为 request→tab→fresh→referer，与书写顺序无关
# fresh 层遇到浏览器直接显示的图片（含重定向后的地址，如 Optica）：从捕获取字节，不等超时、不再请求第二次
export DP_FETCH_ORDER=tab                              # 全局默认（默认 tab）
export DP_FETCH_PDF=tab                                # 单类覆盖：pdf
export DP_FETCH_FIGURE=tab                             #           图片
export DP_FETCH_SUPPLEMENT=tab                         #           补充材料
export DP_FETCH_API=tab                                #           API / 页面（如 IOP 的 /data）
export DP_HTTP_FIRST=1                                 # 旧开关：0 = 跳过 request 这一层
# 裸 HTTP 请求跟随系统代理变量；桌面终端导出的 ALL_PROXY=socks://… 会自动按 socks5h:// 处理（需 PySocks）

# profile（见下节「程序怎么用你的 Chrome profile」）
export CHROME_PROFILE_ROOT=/tmp/dp_profiles_ab12cd     # 抓取 profile 的根目录（可选）
export CHROME_PROFILE_SOURCE_DIR=/root/.config/google-chrome   # 播种来源（可选）
export FRESH_PROFILE=0                                 # 1 = 不播种，用空 profile
export DP_SEED_DROP_BOT_COOKIES=1                      # 播种时剔除反爬 cookie（0 = 整份照抄）
export DP_ALLOW_HTTP_INTERSTITIAL=0                   # 默认关掉 Chrome 的 HTTPS-First（"This site doesn't support a secure connection" 提示页）；1 = 保留 Chrome 默认
```

### 程序怎么用你的 Chrome profile

**你的真实 profile 只被读取，永远不会被写入或删除。** 程序抓取时用的是另外两个
一次性目录：

```
$CHROME_PROFILE_ROOT/
├── main_dir   ← 主实例（打开论文页、提取正文）
└── aux_dir    ← 辅助（一次性）实例：PDF、图片、补充材料、API 页面
```

**每次拉起 Chrome 都会重建这两个目录**（先 `rm -rf` 再新建），批量任务里每篇论文
结束后浏览器也会关掉，下一篇重来一遍。原因是被 CDP 驱动过的 profile 会累积自动化
指纹，用着用着 Cloudflare 就不放行了 —— 所以干脆不复用。

❌ 反检测补丁 `_stealth_js` 与 `DP_STEALTH_JS` **已整个删除**。实测（纯 CDP 读、
不注入任何补丁）我们自己启动的 Chrome 本来就报 `navigator.webdriver === false`
（boolean，实例无自有属性，`Navigator.prototype` 上是 `[native code]` getter）——
与真人逐项一致；`true` 只出现在带 `--enable-automation` 启动的 Chrome，那是
Playwright **自己启动**浏览器时才加的。补丁反而把这个正常的 `false` 改成真人不可能
的 `undefined`，并注入假 plugins（实测 `plugins=0`，所以那个分支一直在跑，而不是
此前记载的"永不执行"）。加 `--disable-blink-features=AutomationControlled` 也没有
任何区别。

重建时往里面填什么，只看两个条件：

| 条件 | 结果 |
|---|---|
| `FRESH_PROFILE=0`（默认）且 `CHROME_PROFILE_SOURCE_DIR` 有效 | 从你的真实 profile 复制 cookies 等文件（**播种**） |
| `FRESH_PROFILE=1`，或源目录无效 | 空 profile（零登录态） |

- **「有效」** = 该目录存在**且**含 `CHROME_PROFILE` 指定的子目录（默认 `Default`）。
  路径写错会被当作「没有源」，不会静默产出一个没 cookie 的 profile。
- **播种复制哪些文件**：`Cookies`、`Cookies-journal`、`Login Data`、`Preferences`、
  `Secure Preferences`、`Web Data`、`Local State`。不复制 History / Cache / 扩展 /
  Sessions —— 甩掉累积状态正是重建的目的。
  ⚠️ `Local State` 必须跟 `Cookies` 一起复制：它是 cookie 的加密密钥，只复制其一
  的话所有 cookie 都解不开。
- **什么时候该用 `FRESH_PROFILE=1`**：站点按浏览器指纹打分时（如 SPIE 走 Imperva
  Incapsula），播种进来的 cookie 反而扣分。代价是零登录态 —— 依赖机构订阅才能看
  全文的文章别开这个开关。

**`CHROME_PROFILE_ROOT` 默认值**是 `/tmp/dp_profiles_xxxxxx`，后缀按启动时间 + pid
做种随机生成，**每个进程一个**，所以并发跑多个批次天然互不干扰。
⚠️ 如果你显式指定了 root，并发的批次必须各给各的 —— 两个 Chrome 抢同一个 profile
锁会打架。

**运行结束时会自动清理**（正常退出、异常、Ctrl-C 都会走到）：自动生成的 root 整个
删除；你显式指定的 root 只清掉里面的 `main_dir`/`aux_dir`（连同旧名 `pdf_dir`），root 本身保留。被活着的
Chrome 占用的目录会跳过。

**安全护栏**：目标目录一旦解析成真实 Chrome profile（日常 profile、播种来源、或平台
默认路径），程序直接拒绝并改用临时目录 —— 重建是 `rm -rf`，不能让它落到你自己的
Chrome 数据上。

> **程序会用到两个 Chrome 实例，各占一个端口**，两个端口都可用环境变量指定：
>
> | 实例 | 端口变量 | 默认 | 用途 |
> |---|---|---|---|
> | 主实例 | `CHROME_DEBUG_PORT` | 9222 | 打开论文页面、提取正文；用 `main_dir`，每篇论文结束后关闭重开 |
> | 辅助（一次性）实例 | `CHROME_AUX_DEBUG_PORT` | 9333 | 取数阶梯最底层：PDF、图片、补充材料、API 页面；用 `aux_dir`，每次重建、用完即删 |
>
> 旧名 `CHROME_PDF_DEBUG_PORT` 仍会被读取（改名是因为它已不只用于 PDF）。
> 两个端口必须不同。辅助实例的端口若被占用会自动顺延（9333 → 9334 → …），
> 所以同时跑多个任务不会互相抢浏览器。有头运行时 PDF 优先走辅助实例，
> 无头运行时反过来 —— 先用主实例，失败了才起辅助实例（见「PDF 下载顺序」）。

**输出目录：**

```bash
export CAPTURED_DATA_DIR=captured_data                 # 捕获数据子目录名
export OUTPUT_DIR_DEFAULT=/home/coze/Download_paper/captured_data  # 完整输出目录路径
```

⚠️ **Windows：输出根目录越深，文章目录名就越短。** Windows 拒绝任何超过 MAX_PATH(260)
的路径，而且报的是 `[Errno 2] No such file or directory` —— 对一个明明存在的目录说
"不存在"，极具误导性。实测过一次：156 字符的标题放在
`C:\Users\…\captured_data` 下，补充材料路径达 272 字符（超 12），于是 `paper.pdf`
和图片都下来了、**只有补充材料全军覆没**。

现在 `organize_paper_output()` 会按根目录的实际长度反推标题上限（Linux 不受影响，
仍是 150）。所以在 Windows 上把 `OUTPUT_DIR_DEFAULT` 指向较短的路径（如 `D:\papers`），
能换来更完整的目录名；根目录深到连下限都放不下时，程序会明确告警而不是静默截断。

**ScienceDirect 同理，而且 Playwright 那一侧也瞎**：`query_selector` 够不到 closed
shadow root，`frame.frame_element()` 要走 DOM 找宿主元素所以一起失败（实测
`page.frames` 有 2 个 frame，而查找器返回 None）。两侧现在共用
`chrome_session.find_challenge_widget_box(send)` —— 预载那侧传裸 websocket，
Playwright 那侧传 `page.context.new_cdp_session(page).send`。⚠️ 另有一个**未解决**的
现象：框打勾、`cf_clearance` 到手之后，页面有时仍停在挑战页直到预算耗尽（随后走
Fallback，产出不受影响）；轮询方式、`Page.navigate`、点击后重新 pierce、doi.org
重定向链都逐项排除过，原因未明。

**Cloudflare 的验证框在 closed shadow root 里**：页面脚本（`querySelectorAll` /
`.shadowRoot`）**看不到**它，实测 APS 挑战页 `iframes=0`、`[id^="cf-chl"]` 是 0×0 的隐藏
input，而截图里复选框就在 (146,304)。所以查找走 CDP 的 `DOM.getDocument(pierce=true)`
+ `DOM.getBoxModel`（`_find_challenge_iframe_pierced`），它不是页面脚本、看得见 closed
root。原来兜底去点 `.main-content`，只会打印一句"点击挑战区域"而什么都没点，那一级已删除。
另：挑战页会印出你请求的 URL，**DOI 也在里面**，所以「DOI 见于捕获的响应」必须排除挑战页，
否则预载第一轮就误判"挑战通过"、点击代码一次都不跑。

**目录名的字符清洗**（`_clean_title_for_directory`）：先把 HTML/MathML 标签换成空格，
再按 **Windows 的规则**清字符（哪怕跑在 Linux 上 —— Linux 只禁 `/` 和 NUL）：
`/\:*?"<>|`、ASCII 控制字符 0x00–0x1F 与 DEL、以及**结尾的 `.` 和空格**（结尾那两种
必须在截断之后再去，截断本身就能把点露在末尾；Windows 会静默丢掉它们，于是创建的目录
和事后拼出的路径对不上）。半成品 LaTeX 也一并删掉：`$`、`{}`、`^`、`%`、`&`、`!` 在
文件系统层面合法，但反斜杠早被当非法字符删了，留下的 `$frac{1}{2}$` 到处都读不懂 ——
`$\alpha_{\rm s}$ in $e^+e^-$` 现在落成 `alpha_rm s in e+e-`。保留设备名
（`CON`/`COM1`…）不处理：目录名永远带 `{year}--` 前缀，不可能等于保留名。
⚠️ 既有存档的目录名不会跟着改，重跑同一篇会新建一个名字不同的目录。

长度上限有**两条**：`DIR_NAME_MAX = 150`（字符）和 `DIR_NAME_MAX_BYTES = 200`（UTF-8 字节，`truncate_to_bytes` 不切断多字节字符，`{year}--` 前缀也从这个预算里扣 —— 它和标题是同一个路径组件）。⚠️ 只数字符是不够的：文件系统数的是字节（ext4 每组件 255 字节），实测 UFN 的俄文标题 150 个西里尔字符约 300 字节，`mkdir` 直接 `Errno 36`，而那时文章已经抓完、产物会散落到输出根目录。ASCII 标题不受影响（字符上限先生效）。

**超时配置（单位：秒）：**

```bash
export DP_PAGE_LOAD_TIMEOUT=120
export DP_CLOUDFLARE_TIMEOUT=60               # 见下方说明，别随手调大
export DP_PDF_DOWNLOAD_TIMEOUT=30             # 判「下载是否开始」
export DP_PDF_DOWNLOAD_COMPLETE_TIMEOUT=60    # 判「下载是否完成」，慢网再调大
export DP_SUPPLEMENTAL_TIMEOUT=60
export DP_SUPPLEMENTAL_DOWNLOAD_COMPLETE_TIMEOUT=120  # 大文件 DOCX/MP4 再调大
export DP_SUPPLEMENTAL_MAX_BYTES=500M         # 下完一量超过就删（0=不限）
export DP_PDF=0                               # 跳过 PDF 下载（--pdf=False 同效）
export DP_FIGURE_TIMEOUT=60
export DP_INPAGE_FETCH_TIMEOUT=90             # 页面内 fetch / 读响应体的死锁断路器
export DP_HTTP_TOTAL_TIMEOUT=600              # 单个直接下载的总时限（视频靠它兜底）
```

⚠️ `DP_INPAGE_FETCH_TIMEOUT` 和上面几个不是一类东西。`page.evaluate()`、
`response.body()`、`download.save_as()` 都**不接受 `timeout=`、也不受
`set_default_timeout` 管辖** —— 网络一抖，页面内的 `fetch()` promise 永不
settle，整个批次就停在那里不动了（而不是报错重试）。这个值是**死锁断路器**：
慢链路调**大**，别调小。详见 CLAUDE.md「卡死防线」。

⚠️ 下载落盘一律用 `download.save_as()`，**不要** `path()` + `shutil.copy`：`path()`
给的是 Playwright 自己 artifacts 目录里的文件，页面一关就被删，于是「取到路径」到
「复制走」之间的每一行都可能把一次**已经成功**的下载弄丢（实测在 IOP 上丢过一次）。

**重试配置：**

```bash
export DP_MAX_RETRIES=5                       # 尝试次数（含第一次）；0 或 1 = 只试一次不重试
export DP_RETRY_DELAY=90                      # PDF：每次重试前固定等这么久（不递增），0 = 不等
export DP_IMG_RETRY_DELAY=10                  # 图片：单独一个小得多的间隔
export DP_IMG_MAX_RETRIES=3
export DP_SUPP_MAX_RETRIES=5
export DP_REFERER_PAGE_RETRIES=1              # 第 4 层来路页被拦时重载几次
```

⚠️ `DP_RETRY_DELAY` 是**一篇之内唯一的节流** —— `BATCH_SLEEP` 只隔开篇与篇。而这个
等待此前只写在 `except` 分支里，阶梯各层却是「返回 `None`」报告失败的，于是重试实际上
**零间隔连打**。对按 IP 计分的拦截器（IOP 的 Radware）来说那是最差的形状：实测零间隔
连打 5 次一次都没成。两次运行都是**封锁一解除就成功**，而不是第几次重试才成功：
零节流那次在第 4 次、约 4–5 分钟时成功；60 秒节流那次在第 5 次、约 6 分钟时成功，
且那一次完全没有出现挑战页。所以默认给到 **90 秒**（4 次间隔 ≈ 6 分钟纯等待）。

⚠️ 图片**不共用**这个值，走 `DP_IMG_RETRY_DELAY`（默认 10 秒）：取不到的图就是不存在，
一篇几十张，没理由让它们反复付 PDF 的反爬节流。次数由 `DP_IMG_MAX_RETRIES`（默认 3）管，
高清位和回退位各算一轮（各约 20 秒纯等待）。Key image 走同一条路径（`_download_image`）。

**启动示例：**

```bash
cd /path/to/Download_paper
export CHROME_PROFILE_SOURCE_DIR=/root/.config/google-chrome   # 播种来源（可选）
export CHROME_DEBUG_PORT=9222
export DP_PDF_DOWNLOAD_COMPLETE_TIMEOUT=600
export DP_SUPPLEMENTAL_DOWNLOAD_COMPLETE_TIMEOUT=1200
python3 -u complete_paper_extraction.py --doi 10.1063/5.0256231
```

> **提示**：
> - 涉及 Cloudflare / AIP / Radware 等反爬验证的站点，建议先用你**日常的 Chrome**
>   手动访问一次并过掉验证，让 cookies 落入真实 profile —— 抓取时会从那里播种。
>   注意别去改抓取用的 `main_dir`/`aux_dir`，它们每次启动都会被重建。
> - 路径类变量建议使用绝对路径，避免 relative path 在不同工作目录下解析错误。
> - 未设置的变量会自动使用上表中的默认值。

## 主工作流

入口函数是：

```python
complete_extraction_workflow(doi, output_file=None, force_headed=False,
                             link=None, extra_headers=None,
                             pdf_only=False, pdf_link=None,
                             by_chapter=False, force_publisher='',
                             metadata_overrides=None)
```

**pdf-only 模式**（`--pdf-only`，或 `--json` 里给 `pdf_link`）：老文章和会议短文的
网页常常没有正文，此时只要 PDF。`pdf_only=True` 时主流程照常访问论文页面拿到 PDF
链接并下载，但跳过图片/补充材料下载和 Markdown 生成；`pdf_link` 更进一步，连论文
页面都不访问 —— 跳过 Phase 0 预检和 `doi.org/{doi}`，元数据全部取自 Step 0 的
Crossref 响应，只为取文件起一次浏览器。两层的有头/无头都由同一个 Crossref 出版商
闸门决定（`_crossref_headless_publisher()`，主流程判 Phase 0 用的也是它）：不在
`HEADLESS_ACCESSIBLE_PUBLISHERS` 里的出版商直接用有头一次性 Chrome，`--force-headed`
无条件优先。两种情况都照常写 `metadata.json` 和
`crossref.json`；PDF 未下成则返回 `None`（批次记为失败），但 `metadata.json` 里
记着 `pdf_link`，可据此重试。

**输入的 DOI** 先经 `core.utilities.normalize_doi()` 修正不标准字符（U+2010 等横线 → `-`、全角 → 半角、删零宽字符；不改大小写），之后 Crossref、doi.org、落盘都用修正后的值。

**DOI 直接解析到 PDF** 时自动进入 `pdf_link` 那一层（没有文章页可访问）：导航前
Crossref 的 `resource.primary.URL` 以 `.pdf` 结尾就直接用它；否则无头预检的 goto 变成
下载、或有头预载 / 导航收到主框架的 `application/pdf` 时改道。有头预载期间浏览器禁止
下载（`chrome_session.downloads_denied`），免得 PDF 被 Chrome 自己存进用户的下载目录。

**`--by-chapter`**（书籍分章节模式，由 `extract_book_by_chapter()` 驱动）：
把书里的**每一章当成一个独立条目**下载 —— 各自有 `metadata.json`、`paper.pdf`、
`paper.md`、图片，目录名同样是「年份--标题」，放在书目录之下：

```
{year}--{书名}/                     metadata.json（书的 DOI、ISBN、ISSN、章节清单）
                                   + crossref.json + html/（+ 整本 PDF，如果有）
{year}--{书名}/{year}--{章节标题}/   一个正常的论文条目
```

由来是**有些书根本没有整本的 PDF，只有分章节的** —— 旧行为（书一条、各章 PDF 塞进
`supplemental/`）在那种书上会产出一个主交付物并不存在的目录。

- 章节清单从**落盘的** `metadata.json` 里读回来（`chapters` 键），不走内存：书那一条
  本来就该能离线说明自己装着什么
- ⚠️ 每一章都走完整的常规流程，只有 handler 是指定的（`force_publisher='nature'`）：
  章节 URL 是 `link.springer.com/chapter/…`，按常规判定会回到书 handler，而那个
  handler 会把章节 DOI 再归一回书 DOI
- ⚠️ **章节的 Crossref 记录常常没有年份**（实测这本书每一章的 `issued` 都是
  `[[None]]`，而书本身写着 1999），页面上也没印。目录名要的正是年份，所以书把自己
  知道的借给各章（`metadata_overrides`：年份、所属书名、ISBN、ISSN、`book_doi`、
  以及把书的 DOI 也放进通用键 `additional_doi: []`）——
  否则每一章都落在 `0000--…` 下面
- ⚠️ Front Matter / Back Matter **有 PDF 但没有自己的 DOI**，没法作为独立条目跑，
  日志里逐条列出来：否则计数会和目录对不上

**`--pdf`**（默认 `True`，也可用 `DP_PDF=0`）：`False` 时跳过 PDF 下载，链接仍写进
`metadata.json` 的 `pdf_link`；跳过时明确打印，否则「本来没有 PDF」和「叫我们别下」
在产出目录里分辨不出来。缺 PDF 此时**不算失败**。与 `--pdf-only` 同时给出等于什么都
不下 —— pdf-only 本就跳过图片、补充材料和 Markdown，只剩 `html/` + `metadata.json`
+ `crossref.json`。命令行优先于环境变量。

主流程只负责统一调度，不直接处理具体出版商的网页结构。它的职责是：

1. 准备输出目录。
   默认输出到项目下的 `captured_data`。每篇论文会先建立 DOI 缓存目录：
   `output_dir / doi.replace("/", "_")`。

2. 构造 DOI 跳转 URL。

   ```text
   https://doi.org/{doi}
   ```

3. 获取元数据并进行两阶段 publisher 判断。
   
   **阶段一（Crossref 元数据决策）**：先通过 Crossref API 获取 DOI 的元数据，检查 `publisher` 字段是否包含以下出版商名称：
   
   ```python
   HEADLESS_ACCESSIBLE_PUBLISHERS = ["nature", "aip", "cambridge", "springer", "oup"]
   ```
   
   - 如果匹配且 `force_headed=False`：进入阶段二（无头预检）。
   - 如果不匹配或 `force_headed=True`：跳过阶段二，直接使用有头 Chrome。
   
   **阶段二（Phase 0 无头预检）**：启动无头 Chromium 访问 DOI，根据最终跳转 URL 进行备选 publisher 判断。
   这是对阶段一的补充，确保在 Crossref 信息不完整或延迟高的情况下仍可做出正确决策。

4. 根据 URL/DOI 判断 publisher。
   规则位于 `publisher/orchestrator.py` 的 `detect_publisher_from_url()`。

5. 创建对应的 `PublisherHandler`。

6. 调用 handler 的统一接口：

   ```python
   await handler.extract_all(captured=captured_data)
   handler.convert_to_markdown(...)
   ```

7. 下载 PDF、图片、补充材料。

8. 保存 Markdown 和 metadata JSON。

### PDF 下载用独立 Chrome

共享浏览器从打开论文页起就被 Playwright 接管，带上了自动化指纹；而且不少出版商的
PDF 在**另一个域名**上（ScienceDirect 的 `pdf.sciencedirectassets.com`），论文页过了
Cloudflare 也不算数 —— clearance cookie 绑定在签发它的主机上。

所以 PDF 由 `chrome_session.py` 单独起一个 Chrome 下载：独立端口、独立 profile
（`aux_dir`，每次重建）、全程不接 Playwright，用完即删。

同一个实例现在也是图片、补充材料和 API 页面的最后一层 —— 它们的失败原因是同一个
（IOP 的 /data 页要人手点、Science 的补充材料要过 Cloudflare），所以用同一条出路。
`open_url_in_fresh_chrome(..., want_html=True)` 让它除了下载文件之外还能交出页面 HTML。

`chrome_session.py` 合并了原来的 `chrome_launcher.py`(启动/关闭)、`cf_bypass_cdp.py`
(纯 CDP 过挑战) 与 `fresh_chrome.py`(一次性实例) —— 三者做的是同一件事，且各自
重复实现了写下载偏好、轮询 CDP 端口、拼 Chrome 参数。主要接口：

- `launch_chrome()` / `kill_chrome()` — 共享实例的启动与关闭
- `bypass_cloudflare_cdp()` / `has_cf_clearance_cdp()` — 纯 CDP 过挑战
  ⚠️ 轮询里每条 CDP 命令的上限收进**剩余挑战预算**（`min(CDP_CMD_TIMEOUT, 剩余)`）。`Runtime.evaluate` 超时多半是**页面脚本占满了渲染进程主线程**（它不会自己恢复），所以发一条 `Runtime.terminateExecution` 掐断它（走 V8 中断，不需要主线程空闲）并只补一次预算；同时用 `_doi_in_captured_documents()` 问一次捕获。CDP 消息 id 用 `itertools.count`——复用 id 会让 Chrome 以 `-32600 Duplicate id` 拒掉超时之后的每一条命令。`_harvest_document_bodies()` 有总预算（`getResponseBody` 也由渲染进程供货）。`Network.enable` 把单个响应的缓冲调到 64 MB（默认 10 MB，超过就被驱逐）；文档响应体取不到时用 `Network.loadNetworkResource` 由浏览器进程重取（CDP 侧 `_refetch_document_via_browser`，Playwright 侧 `core.utilities.refetch_document_via_cdp`）
- `open_url_via_cdp(url, port, ...)` — 「不接 Playwright、纯 CDP 打开并过挑战」，
  论文页预载与 PDF 下载共用
- `open_url_in_fresh_chrome(url, ...)` — 起新 Chrome + 打开页面，返回 session
- `prepare_profile_dir()` — 「先删再建，再决定播种或留空」，两个实例共用这一条路径
- `cleanup_profile_root()` / `sweep_stale_profiles()` — 运行结束时清理、启动时扫掉
  上次崩溃留下的目录（只删没有活进程持有的）
- `seed_profile()` / `write_chrome_preferences()` — profile 播种与偏好写入

环境变量：`CHROME_AUX_DEBUG_PORT`(默认 9333，被占用会自动顺延；旧名
`CHROME_PDF_DEBUG_PORT` 仍兼容)、
`CHROME_PROFILE_ROOT`、`CHROME_PROFILE_SOURCE_DIR`、`CHROME_PROFILE`、
`FRESH_PROFILE`、`DP_PDF_FRESH_CHROME=0`(关闭该路径，直接走 Playwright)

## Publisher 判断

当前 `detect_publisher_from_url()` 的主要规则：

- `10.1038`、`nature.com`、`springer.com`、`s41...` -> `nature`
- `10.1103`、`journals.aps.org`、`prl/pre/pra` -> `aps`
- `10.1063`、`pubs.aip.org`、`aip.scitation.org` -> `aip`
- `10.1088`、`iopscience.iop.org` -> `iop`
- `10.1017`、`cambridge.org` -> `cambridge`
- `10.1093`、`academic.oup.com` -> `oup`
- `10.3390`、`mdpi.com` -> `mdpi`
- `10.3788`、`researching.cn` -> `researching` **(中国激光杂志社；域名判断需排在 DOI 之前)**
- `10.1117`、`spiedigitallibrary.org` -> `spie` **(正文走 POST API；`10.3788` 归中国激光杂志社，需用 `--json` 的 `link` 指定 SPIE 页面)**
- `10.1002`、`onlinelibrary.wiley.com` -> `wiley` **(view-source 取 LaTeX；表格 rowspan 需按网格渲染)**
- `10.1021`、`pubs.acs.org` -> `acs` **(Silverchair 平台；图/表/Scheme 共用包装但独立编号)**
- `10.1109`、`ieeexplore.ieee.org` -> `ieee` **(REST 接口取正文/引用/补充材料/脚注，公式为 LaTeX 原文；PDF 走通用取数阶梯，`get_pdf_url()` 返回 `/stampPDF/getPDF.jsp`，直接回字节)**
- `10.1145`、`dl.acm.org` -> `acm` **(开放获取的文章抓全文：正文/公式/算法图/补充材料/参考文献；仍被登录墙挡住的只有摘要。必须有头访问)**
- `10.1073`、`pnas.org` -> `pnas` **(Atypon，与 ACM 同一套页面骨架，PNASHandler 继承 ACMHandler；必须有头访问)**
- `10.1086`、`journals.uchicago.edu` -> `uchicago` **(Atypon，UChicagoHandler 继承 ACMHandler；元数据是 Dublin Core 不是 citation_*，卷/期/页取自页面的 core-enumeration / core-pagination；PDF 用页面的 a#downloadPdfUrl（`/doi/pdf/{doi}?download=true`，另有 pdfplus 版未采用）；必须有头访问)**
- `10.1051` -> `edp`（**不记域名清单**：EDP 一个刊一个域名且有几十个，导航前靠前缀，导航后靠 `detect_publisher_from_html()` 读页面自己的 `citation_publisher`） **(EDP Sciences；一个平台多个刊域名。正文/公式在原始响应里（`data-latex` 里是作者的 LaTeX；没有该属性的刊走 MathML→LaTeX，再不行才引用公式图），但**表格内容与高清图不在**：表在 `T<N>.html`、原图在 `F<N>.html` 的 `a.btn2.original`（.tif），Movies/补充材料在 `/olm/` 页（两种形状），参考文献在 `/ref/` 页 —— 这些页面全部取回、落盘到 `html/`，再对着本地文件解析。PDF 取 `citation_pdf_url`。⚠️ `doi.org` 可能落在 `/abs/` 摘要页，按 `citation_fulltext_html_url` 再跳一次并落盘 `full_html.html`；没有 full html 的（如 EPJ Web of Conferences）只产出摘要 + PDF。必须有头，且真实 Chrome profile 要**对每个域名各访问过一次**（DataDome，cookie 按域名隔离）)**
- `10.1142`、`worldscientific.com` -> `worldscientific` **(Atypon 旧皮肤，WorldScientificHandler 继承 ACMHandler；正文按 h2 平铺遍历，table.listgroup 其实是列表，元数据同样是 Dublin Core；PDF 构造 `/doi/pdf/{doi}?download=true`；必须有头访问)**
- `10.7498`、`*.iphy.ac.cn` -> `iphy` **(物理学报等中科院物理所刊；正文来自页面自己 POST 的 articleFulltextData XHR，可无头)**
- `10.1080`、`tandfonline.com` -> `tandf` **（完整正文；必须有头访问）**：公式取 MathML（没有时引用远端 GIF），
  原图取内联的 `tandf.tfviewerdata`，表格点页面的 Download CSV、落盘为 `html/table_T000N.csv` 再转成 md 表格
  （拿不到时用内嵌表格 HTML），补充材料先问 figshare 再补页面链接、按文件名去重
- `10.3367`、`ufn.ru` -> `ufn` **(abstract-only：俄英双版各有 DOI，俄文版为记录，英文版写进 additional_*；PDF 取俄文页；可无头)**
- `science.org`（含 `spj.science.org`）、`10.1126` -> `science`
- `sciencedirect.com`、`linkinghub.elsevier.com`、`10.1016` -> `sciencedirect`
  ⚠️ **主机判定排在 DOI 之前**：AAAS 的 Science Partner Journals 住在 `spj.science.org`，而文章保留原出版商的前缀，所以 `10.1016/j.csbj.2024.11.030` 落地的 URL 同时带两个信号；按 DOI 先判会把它交给 ScienceDirect handler，PDF 直接拿不到。`ScienceHandler` 的 PDF/图片/补充材料地址也一律用**落地主机**（`_site_base()`）而不是写死的 `www.science.org`。
- `epj-conferences.org`、`10.1051` -> `nature` (EDP Sciences 回退)
- `arxiv.org` -> `arxiv`
- 其他 -> `unknown`

handler 创建由 `get_publisher_handler()` 负责：

- `nature` -> `NatureHandler`
- `ieee` -> `IEEEHandler`
- `acs` -> `ACSHandler`
- `wiley` -> `WileyHandler`
- `spie` -> `SPIEHandler`
- `researching` -> `ResearchingHandler`
- `uchicago` -> `UChicagoHandler`
- `edp` -> `EDPHandler`
- `worldscientific` -> `WorldScientificHandler`
- `aps` -> `APSHandler`
- `aip` -> `AIPHandler`
- `iop` -> `IOPHandler`
- `cambridge` -> `CambridgeHandler`
- `oup` -> `OupHandler`
- `arxiv` -> 带 `journal_prefix="arxiv"` 的 `APSHandler`
- `unknown` -> 默认 `APSHandler`

## 离线工具（`tools/`）

不联网、只读产出目录里已有的 `html/`：

| 脚本 | 用途 |
|---|---|
| `tools/render_captured_sciencedirect.py DIR` | 用别处抓来的 SD 原始响应 + body JSON 生成 `paper.md` |
| `tools/rerender_cambridge_md.py --root ROOT`（或若干 DIR；`--dry-run`） | 按本地 `page_raw.html` 重算 Cambridge md 的 Abstract / Article Text 两段，其余段落不动；非 Cambridge 页面跳过 |

## 浏览器路径

当前主流程有三条路径。

### 1. 无头直连路径

如果 `force_headed=False`，主流程会先启动无头 Chromium 访问 DOI，并保存：

```text
captured_data/{doi}/page_raw.html   原始 HTTP 响应（JS 运行前）
captured_data/{doi}/page.html       渲染后 DOM —— 只在与原始响应不同时才写
```

（`headless_initial.html` 已取消：它存的就是上面两个之中的一个，实测存档里
5/5 与 `page_raw.html` 逐字节相同。）

Phase 0 会先访问 DOI resolver URL。如果 DOI 可以直接识别为 Nature，且 DOI resolver 访问失败，会继续尝试 Nature 文章直连 URL：

```text
https://www.nature.com/articles/{doi_suffix}
```

如果最终 publisher 在：

```python
HEADLESS_ACCESSIBLE_PUBLISHERS = ["nature", "aip", "cambridge", "springer"]
```

中，主流程直接把这个无头 `page` 传给对应 handler，然后进入统一处理阶段。

无头预检的登录态来自**播种的 profile**：`prepare_profile_dir()` 在建这个无头
context 之前，已经把真实 Chrome profile 的整份 Cookies 库复制过来（并剔除反爬
条目），所以订阅态本来就在。

❌ `.auth/headless_storage_state.json` 和 `--refresh-headless-auth` **已删除**：
导出的 storage_state 没有比播种的 profile 多任何东西，却要为此连一次用户自己的
Chrome，而 `storage_state()` 的实现是把一个页面导航到该浏览器碰过的每一个
origin。

### 2. 无头 Handler 自主管理路径

如果无头预检没有完整跑完，但 DOI 或最终 URL 可以识别为无头可访问 publisher，主流程不会连接有头 Chrome，而是创建一个没有 `page` 的 handler：

```python
handler = get_publisher_handler(
    publisher,
    captured_data_dir=captured_data_dir,
    doi=doi,
)
```

这时 publisher 需要在自己的 `extract_all()` 里处理 `page is None` 的情况。Nature 当前支持这种模式：当没有收到 `page` 时，它会自己创建无头浏览器访问 DOI。

### 3. 标准有头路径

如果 publisher 不在 `HEADLESS_ACCESSIBLE_PUBLISHERS`，或者用户传入 `--force-headed`，主流程会使用有头 Chrome。

流程是：

1. 检查 `127.0.0.1:9222` 是否已有 Chrome。
2. 如果没有，通过 `chrome_session.launch_chrome()` 启动。
3. 使用 Playwright CDP 连接：

   ```text
   http://localhost:9222
   ```

4. 创建页面。
5. 根据 DOI 初步判断 publisher。
6. 创建 handler，并在 `page.goto()` 前启动网络监听。
7. 跳转 DOI。
8. 根据最终 URL 再判断一次 publisher，必要时重建 handler。
9. 进入统一处理阶段。

APS 当前只能通过这条有头路径访问；IOP 也通过此路径。

### 路径决策总结

| 条件 | 提取阶段 | 下载阶段 | 说明 |
|------|---------|---------|------|
| `force_headed=False`, publisher 在 `HEADLESS` 列表内 | headless（共用 precheck page） | headless（新建） | Nature、AIP、Cambridge、OUP |
| `force_headed=False`, publisher **不在** `HEADLESS` 列表内 | headed CDP | headed（复用 context） | APS、IOP |
| `force_headed=True`, publisher **不在** `HEADLESS` 列表内 | headed CDP | headed（复用 context） | 用户显式要求有头，与上一条行为一致 |
| `force_headed=True`, publisher 在 `HEADLESS` 列表内 | headless（Handler 自主管理） | headless（新建） | `force_headed` 被忽略 —— 无头可访问 publisher 仍走无头 |

核心原则：提取和下载阶段使用同一个浏览器模式，`force_headed` 标识贯穿全流程。

## PublisherHandler 接口

所有 publisher 都继承 `publisher/base.py` 中的 `PublisherHandler`。

初始化参数统一为：

```python
PublisherHandler(page=None, captured_data_dir=None, doi=None)
```

含义：

- `page`：可选 Playwright 页面。有头模式或无头直连模式会传入；无头自主管理模式可以是 `None`。
- `captured_data_dir`：当前 DOI 的响应缓存目录。
- `doi`：当前论文 DOI。

handler 可以通过 `configure()` 更新上下文：

```python
handler.configure(page=page, captured_data_dir=captured_data_dir, doi=doi)
```

主流程真正依赖的核心接口是：

```python
async def extract_all(self, page=None, doi=None, captured=None) -> dict

def convert_to_markdown(self, metadata, article_text, **kwargs) -> str
```

其他抽象方法用于 publisher 内部组织，例如：

- `extract_metadata()`
- `get_fulltext_url()`
- `get_pdf_url()`
- `get_supplemental_url()`
- `extract_references()`
- `get_figures()`

## extract_all 返回契约

所有 publisher 的 `extract_all()` 必须返回统一结构：

```python
{
    "metadata": {
        "title": str,
        "authors": [str],
        "author_with_affiliations": [
            {
                "author": str,
                "affiliations": [str],
            }
        ],
        "abstract": str,
        "journal": str,
        "year": str,
        "volume": str,
        "issue": str,
        "pages": str,
        "doi": str,
        "publication_date": str,
        "corresponding_author_emails": [str],
        "references": [str],
    },
    "links": {
        "pdf_url": str,
        "pdf_fallback_urls": [str],   # 可选：同一篇的其它 PDF（如 UFN 英文版），主 PDF 失败后依次尝试
        "figure_urls": {
            "fig_1": {
                "url": str,
                "caption": str,
            }
        },
        "supplemental_urls": [str],
        "supplemental_descriptions": {
            "filename": "description",
        },
    },
    "fulltext_data": str | dict,
    "journal_prefix" or "journal_name": str,
    "access": bool,          # 可选，缺省 True
}
```

主流程不关心 `fulltext_data` 是 HTML 还是 JSON。APS 当前返回 JSON，Nature 当前返回 HTML。具体转换逻辑由各自的 `convert_to_markdown()` 实现。

### `access`（可选）

handler 若能从页面上**看出**出版商拒绝了这篇文章，就返回 `access: False`；主流程随即跳过
PDF、图片、补充材料和 Markdown，只保留 `html/` 与 `crossref.json`。这些资源受同一道
权限闸门管辖，继续下去只会把重试预算烧光，最后仍是 404 或被重定向回落地页。

⚠️ **看不出来就别返回这个键**。缺省是 True，代价是白下一次；而错误的 `False` 会**静默
跳过一篇本来能拿到的文章**，且日志里看不出异常。宁可多下一次，不可漏一篇。

当前实现：

| Publisher | 判定依据 | 无权限的取值 |
|---|---|---|
| Science | `data-article-access` 属性 | `"no"`（已见取值还有 `"free"`、`"full"`） |
| ScienceDirect | `div.content-meta-access-label` 的文本 | `Abstract only`、`No access`，**或该元素不存在** |

## 统一处理阶段

无论 publisher 是 APS 还是 Nature，只要进入 `process_with_handler()`，后续流程一致：

1. 调用 `handler.extract_all(captured=captured_data)`。
2. 取出 `metadata`、`links`、`fulltext_data`，以及可选的 `access`（缺省 True）。
3. 使用 Semantic Scholar 数据补全缺失的 `year/title`。
4. 创建最终论文目录：

   ```text
   {year}--{title}/
   ```

   并把抓取过程中的 HTML / API 响应搬进 `html/`。

   **若 `access` 为 False，到此为止**：保存 `crossref.json` 后直接返回，跳过下面的
   5–8 步。目录里只留 `html/` 和 `crossref.json`。

5. 调用 `_download_all_resources()` 下载资源。
6. 调用 `handler.convert_to_markdown()` 生成 Markdown。
7. 保存 `.md`。
8. 调用 `save_metadata_json()` 保存元数据 JSON。
9. 调用 `save_crossref_json()` 保存 Crossref 原始响应为 `crossref.json`。
10. 打印统计信息。

## 下载策略

PDF、图片和补充材料由主流程统一下载。publisher 只负责在 `links` 中提供 URL。

`_download_all_resources()` 会根据 `force_headed` 决定下载方式：

- `force_headed=False`：新建一个无头 Chromium 专门下载资源。
- `force_headed=True`：复用有头 Chrome context，并在需要时新建页面下载，避免破坏当前文章页面。

因此，publisher handler 不应该自己下载 PDF、图片或补充材料。它只负责发现链接和描述。

### 文件类型检测

`download_supplemental_materials()` 的 `tab` 层：导航用 `wait_until='commit'`，**拿到响应就说明 Chrome 在显示这个文件**（`text/plain`、图片、PDF）或者标签页里其实是一张网页 —— 两种情况都不会有 download 事件，所以此时只等 `DP_INLINE_SERVED_GRACE`（默认 5 s）而不是整份 `DP_SUPPLEMENTAL_TIMEOUT`（300 s），随后由既有的 `elif response` 分支读响应体落盘。真附件会用下载打断导航（`goto` 抛异常、`response is None`），长等待留给它。实测 Wiley `10.1029/2008JD009811` 的 5 个 `.txt`：改前每个先卡满 300 s，改后整段约 2 分钟。

`WileyHandler.extract_supplemental_from_html()` 现在返回 `{'url', 'filename'}` 条目，`filename` 取自链接的 `file=` 查询参数 —— Wiley 的 URL basename 是端点名 `downloadSupplement`，不给提示的话一篇里的多个补充材料会**互相覆盖**。

部分下载链接（如 figshare 的 `ndownloader.figstatic.com/files/{id}`）不含文件扩展名。`download_supplemental_materials()` 在保存文件后，会调用 `_detect_and_rename()` 通过 `python-magic` 读取文件头字节检测 MIME 类型，自动补齐正确的扩展名（`.pdf`、`.zip`、`.docx` 等）。MIME 到扩展名的映射定义在 `MIME_TO_EXT` 字典中。名字里已经有后缀时分两种：那个后缀是 `MIME_TO_EXT` 认识的内容后缀（且与字节不符）就**替换**它并打印一行，不认识的（`.cfm`、没有后缀）才**追加**；比较大小写不敏感。⚠️ 实测 Optica 的 `10.1364/OE.5.000196`：页面把 6 个文件列作 "GIF"、figshare 也按 `.GIF` 命名，而字节全是 JPEG —— 字节说了算；旧的「一律追加」会得到 `oe-5-10-196-m002.GIF.jpg` 和 `…m001.MOV.mov`。

## APS 当前实现

APS 由 `publisher/aps.py` 的 `APSHandler` 处理。

关键点：

- APS 不在 `HEADLESS_ACCESSIBLE_PUBLISHERS` 中，默认需要有头 Chrome。
- `setup_network_capture()` 会监听 APS 的 abstract、fulltext、supplemental 响应。
- `extract_all()` 依赖有头页面和捕获到的 JSON/HTML。
- 正文来自 APS fulltext JSON。
- references 从 abstract HTML 的 `ol.references` 提取。
- APS JSON → Markdown 正文转换由 `publisher/aps.py` 中的 `convert_json_data_to_markdown()` 完成。

## Nature 当前实现

Nature 由 `publisher/nature.py` 的 `NatureHandler` 处理。

关键点：

- Nature 在 `HEADLESS_ACCESSIBLE_PUBLISHERS` 中，可以无头访问。
- 如果主流程没有传入 `page`，`NatureHandler.extract_all()` 会自己创建无头浏览器访问 DOI。
- 正文来自页面 HTML。
- metadata、authors、images、references、supplementary 等由 Nature handler 从 HTML、JSON-LD、meta 标签中提取。
- Markdown 转换由 Nature handler 按页面 HTML 结构处理。

## AIP 当前实现

AIP 由 `publisher/aip.py` 的 `AIPHandler` 处理。

- `10.1063`、`pubs.aip.org`、`aip.scitation.org` 会被识别为 `aip`。
- AIP 在 `HEADLESS_ACCESSIBLE_PUBLISHERS` 中，可以直接使用 Phase 0 的无头页面。

### metadata 提取

从 HTML `<head>` 中的 `citation_*` meta 标签提取：

- `citation_author` + `citation_author_institution` → 作者及机构
- `citation_title`、`citation_doi`、`citation_journal_title`
- `citation_volume`、`citation_issue`、`citation_publication_date`
- `citation_pdf_url` → PDF 下载链接，传给主流程下载

### 正文提取

`extract_article_text_from_html()` 一次遍历完成摘要和正文提取，摘要与正文走同一套公式转换管道（MathML → LaTeX）。方法返回 `(abstract_md, body_md)` 元组，不再用独立的 `extract_main_abstract_from_html()` 产生重复解析。

注意：部分新版 AIP 文章所有 section 的 `data-section-parent-id` 都是 `"0"`（旧文章只有摘要 section 是 0）。当前代码通过检测 wrapper 内是否包含 `<section class="abstract" aria-label="Main abstract">` 来识别摘要，不依赖 `parent-id`。

⚠️ 正文遍历会跳过参考文献那一节，否则它会被当成普通章节再渲染一遍，在
`## Article Text` 里留下第二个（且残缺的）REFERENCES 块。标题按名字跳过；对应的
`article-section-wrapper` 按内容跳过 —— 判据是其中的 `div.mixed-citation`，也就是
`extract_references_from_html()` 依赖的同一个标志，因此不受标题措辞与大小写影响。

### 图片提取

`extract_figures_from_html()` 从 `.fig-section` 容器中提取图片 URL 和标题，通过主流程统一下载并插入 Markdown。

### 参考文献提取

`extract_references_from_html()` 从 `.mixed-citation` 容器提取参考文献，移除 Google Scholar/Crossref/ADS 等外部链接，保留 DOI 链接，转为 Markdown 格式。

### 补充材料提取

`_extract_supplemental_links_from_html()` 先取文章 HTML 里的直接补充材料锚点，再把其中的 figshare **记录指针**（collection DOI `10.60893/figshare.<刊>.c.<id>`、单条记录 `…figshare.<刊>.<id>` 或 `m9.figshare.<id>`）交给 figshare 公共 API 展开成文件清单（`_figshare_record` / `_figshare_record_files`）；两者都空手时再按文章 DOI 向 figshare 反查（`_figshare_articles_by_resource_doi`，只采用 `resource_doi` 等于本文 DOI 的记录）。⚠️ 只有 `ndownloader` / `figstatic.com` 的 URL 才是文件，落地页不是 —— 两条路并行而不是互斥。条目以 `{'url', 'filename'}` 传回，因为下载地址里不含文件名。

### Markdown 生成

`convert_to_markdown()` 生成完整 Markdown，结构为：

```markdown
# 标题
**Authors:**
作者名
机构

**DOI:** 10.1063/...

## Publication
## Abstract
## Article Text
## References
```

### Physics Today（`physicstoday.aip.org`）

同一个出版商、另一套 CMS：Physics Today 跑在 **Brightspot** 上，不是 Silverchair，
整页**没有一个 `citation_*` meta**，`.fig-section` / `.article-section-wrapper` 也
都不存在 —— 改之前 `10.1063/1.1897563` 产出的是「标题 AIP Article、0 位作者、
0 张图、没有 PDF」的空壳，而日志里一句异常都没有。

路由不用改（`physicstoday.aip.org` 早就映射到 `aip`），所以这次只在 `AIPHandler`
里加了容器选择器，公式 / 表格 / 列表 / 参考文献的管道全部复用：

| 东西 | 在哪 |
|---|---|
| 正文 | `div.RichTextArticleBody`（`PT_BODY_SELECTOR`），`<p>` / `<h2>` 平铺 |
| 元数据 | `h1.Page-headline`、`.Page-authors .IndividualCard__name`、`[data-doi]`、`meta[article:published_time]`；摘要是副标题 `.Page-subHeadline`（Physics Today 没有摘要）|
| PDF | **正文元素自己的属性** `div.RichTextArticleBody[data-pdf]`（brightspotcdn 的 `*.online.pdf`，无需订阅），不是 Crossref 给的 `pubs.aip.org/article-pdf` |
| 卷/期 | 从那个 PDF 文件名读（`PTO.v58.i3.39_1` → 58 / 3），与 Crossref 三篇全对 |
| 图 | `picture` → `_pt_images()`，按文档顺序编号 |
| 公式 | JATS 残留：`<disp-formula><math display="block"><label>` |
| 表格 | `div.HtmlModule` 里的 JATS `<table-wrap><label><caption><table><table-wrap-foot>` |
| 边栏 | `div.BlockTextModule`（渲染成 blockquote）|
| 参考文献 | `ol.BodyReference > li`，条目自带编号 |

踩过的坑：

- **高清图要取 CDN 上的原始文件**：页面上每个 URL 都是 dims4 派生图，但它的
  `?url=` 参数带着 S3 原件，`/brightspot/` 之后那一段就是 CDN 的裸路径 ——
  实测 `…/PTO.v58.i3.39_1.f3.jpg` 是 **657,109 字节 / 2096 px**，而最大的 webp
  派生图只有 88,362 字节。顺序是 `data-original-src` → 由 `?url=` 推出的裸路径 →
  webp srcset 的最后一项（2×、1640 px，作 `original_url` 回退）
  ⚠️ 裸路径是 `/brightspot/` **之后的整段**，不是 basename —— 作者头像住在
  `bc/c7/<hash>/feder.jpg`
- ⚠️ **灯箱是图注的第二份拷贝**（`bsp-modal-window` / `.ModalWindow`，"View larger"），
  不摘掉每条图注都会印两遍
- ⚠️ **图可以长在 `<li>` 或 `<p>` 里**（`10.1063/1.1595054` 的图 2）。片段转换器会把
  空白压成一行，留在原处等于把整条图注塞进句子中间 —— 所以先把 `.Enhancement`
  移到它所属的顶层元素之后，再按块渲染
- ⚠️ **`<math display="block">` 从 pandoc 回来已经是 `$$…$$`**（Silverchair 的没有这个
  属性），再包一层会在公式上下各留一个空的 `$$`
- ⚠️ **表格用 `gfm` writer**（`_convert_aip_table_to_md(writer=...)`，Silverchair 仍用
  默认的 `md`）：pandoc 的 simple 表格按列宽对齐，而 `10.1063/1.3455243` 的单元格长到
  会把表头和分隔线拆开、最后一行丢掉空单元格
- ⚠️ **只有书目 `<xref ref-type="bibr">` 才变 `[N]`**：表格/插图的 xref 是句子里的一个词，
  `(see table)` 不能变成 `(see [table])`（pandoc 还会把它转义成 `\[table\]`）
- ⚠️ **`AckTextModule` 不一定是致谢**：`10.1063/1.3455243` 里是
  `<ack><title>Basic research and applications</title></ack>` —— 一个塞错标签的章节标题

✅ 三篇实测（全部无头直连，3/3 成功）：

| | `10.1063/1.1897563` | `10.1063/1.1595054` | `10.1063/1.3455243` |
|---|---|---|---|
| md | 194 行 | 201 行 | 102 行 |
| 图 | 6（原始 JPEG，1003×715–2096×1269）| 6 | 1 |
| 公式 | 4 个独立公式（含 `((1))` 编号）| 0 | 0 |
| 列表 | 无 | 1 个 4 项列表（图 2 从 `<li>` 里提了出来）| 无 |
| 表格 | 无 | 无 | 1 张 pipe 表 + `^*^` 表注 |
| 边栏 | 3 个 blockquote | 无 | 无 |
| 参考文献 | 18 | 18 | 0（新闻稿没有）|
| PDF | 有 | 有 | 有 |

✅ 回归：pubs.aip.org 的存档（`10.1063/5.0294...` 那篇 Silverchair 文章）改前改后
正文 diff **只有 1 行** —— 一个页内锚点 `[Appendix](#app1)` 现在只留文字（md 里那是个
死链），图 12 个、参考文献 43 条完全一致。

## IOP 当前实现

IOP 由 `publisher/iop.py` 的 `IOPHandler` 处理。

- `10.1088`、`iopscience.iop.org` 会被识别为 `iop`。
- IOP **不在** `HEADLESS_ACCESSIBLE_PUBLISHERS` 中，默认需要有头 Chrome，经过标准有头路径访问。
- PDF 链接取 `citation_pdf_url`，经 `_normalize_pdf_url()` 归一：⚠️ 部分文章声明的是失效主机
  `cloudflare.iopscience.iop.org`（实测 `10.1088/1742-6596/2219/1/012030`）。保留路径 `/article/{doi}/pdf`，
  scheme + 主机**从最终页面 URL 截取**（不硬编码域名），声明主机与落地主机不一致就改写；相对路径同样补全。

### metadata 提取

从 HTML `<head>` 中的 `citation_*` meta 标签提取：

- `citation_author` → 作者姓名，机构从 DOM 元素提取
- `citation_title`、`citation_doi`、`citation_journal_title`
- `citation_volume`、`citation_issue`
- `citation_publication_date`、`citation_online_date` → 年份（优先 publication_date）
- `citation_pdf_url` → PDF 下载链接，传给主流程下载
- `citation_abstract` → 摘要文本
- `citation_keywords` → 关键词列表

### 正文提取

`extract_article_text_from_html()` 复用 `wildcard.find_generic_article_body()` 查找 `div.wd-jnl-art-full-text` 主内容容器，遍历其中的 heading/paragraph section，通过统一的公式转换管道（MathML → LaTeX）处理数学公式。摘要通过 `wildcard.extract_abstract_with_fallbacks()` 从 `<section data-title="Abstract">` 提取。

### 图片提取

`extract_figures_from_html()` 从 `div.wd-jnl-fig` 容器提取图片 URL 和标题，fallback 到 body 内的 `<img>` 标签。

### 参考文献提取

`extract_references_from_html()` 从 `meta[name="citation_reference"]` 提取参考文献，通过 `wildcard.parse_citation_reference_string()` + `wildcard.format_as_bibtex()` 转为 BibTeX 格式。

### Markdown 生成

`convert_to_markdown()` 生成完整 Markdown，结构为：

```markdown
# 标题
**Authors:**
作者列表

**DOI:** 10.1088/...

## Publication
## Abstract
## Article Text
## Figures
## References
```

参考文献以 ` ```bibtex ` 代码块输出。

## Cambridge 当前实现

Cambridge 由 `publisher/cambridge.py` 的 `CambridgeHandler` 处理。

- `10.1017`、`cambridge.org` 会被识别为 `cambridge`。
- Cambridge 在 `HEADLESS_ACCESSIBLE_PUBLISHERS` 中，可以直接使用 Phase 0 的无头页面。

### metadata 提取

从 HTML `<head>` 中的 `citation_*` meta 标签提取：

- `citation_author` → 作者姓名（无作者机构 meta 标签，机构从 DOM 提取）
- `citation_title`、`citation_doi`、`citation_journal_title`
- `citation_volume`、`citation_firstpage`、`citation_publication_date`
- `citation_pdf_url` → PDF 下载链接，传给主流程下载
- `citation_abstract` → 摘要文本
- `citation_keywords` → 关键词列表
- `citation_author_orcid` → 作者 ORCID

作者机构通过 `<div data-test-author="Name" class="row author">` DOM 元素提取，其中 `<dt class="title">` 为作者名（带 `*` 表示通讯作者），`<dd>` 内包含机构名称。通讯作者邮箱从 `<div class="corresp">` 和 `mailto:` 链接提取。

### 正文提取

`extract_article_text_from_html()` 一次遍历 `<div class="body">` 内的所有 section（`<div class="sec intro">`, `<div class="sec methods">` 等），返回 `(abstract_md, body_md)` 元组。正文通过统一的公式转换管道（MathML → LaTeX）处理 `<mjx-container>` 数学公式。摘要单独从 `<div class="article-abstract">` 提取。

### 图片提取

`extract_figures_from_html()` 从 `<section>` 内的 `<div class="fig-ada">` + `<div class="figure-thumb">` 组合中提取图片 URL 和标题。标题来自 `<div class="caption">` 内的 `<span class="label">` 和 `<p class="p">`，图片 URL 从 `<img data-src="...">` 获取。通过主流程统一下载并插入 Markdown。

### 参考文献提取

`extract_references_from_html()` 从 `<div id="references-list">` 容器中提取参考文献，保留 DOI 链接，通过统一公式管道转为 Markdown 格式。

### 补充材料提取

`_extract_supplemental_links_from_html()` 从 `<div class="notes supplementary-material">` 中提取补充材料链接。

### Markdown 生成

`convert_to_markdown()` 生成完整 Markdown，结构为：

```markdown
# 标题
**Authors:**
作者名
机构

**Email:** xxx@xxx
**DOI:** 10.1017/...

## Publication
## Abstract
## Article Text
## Supplemental Material
## References
```

## OUP 当前实现

OUP (Oxford University Press) 由 `publisher/oup.py` 的 `OupHandler` 处理。

- `10.1093`、`academic.oup.com` 会被识别为 `oup`。
- OUP 在 `HEADLESS_ACCESSIBLE_PUBLISHERS` 中，可以直接使用 Phase 0 的无头页面。

### metadata 提取

从 HTML `<head>` 中的 `citation_*` meta 标签提取，包括 `citation_author` / `citation_author_institution` 配对（按出现顺序匹配作者与机构）、`citation_title`、`citation_doi`、`citation_journal_title`、`citation_volume`/`citation_issue`、`citation_firstpage`/`citation_lastpage`、`citation_publication_date`、`citation_pdf_url`。

### 正文提取

`extract_article_text_from_html()` 遍历 `<div data-widgetname="ArticleFulltext">` 容器的直接子节点：

- `<h2 class="abstract-title">` + `<section class="abstract">` → 摘要
- `<h2 class="section-title">` / `<h3>` / `<h4>` → 各级标题
- `<p class="chapter-para">` → 段落（含内联公式、xref-bibr/xref-fig 链接）
- `<ul class="roman-lower">` / `<ol>` → 列表，递归处理嵌套 `<p>`
- `<div class="formula-wrap">` → 显示公式，`<span class="label title-label">(A1)</span>` 转为 `\tag{A1}`
- `<div class="block-child-p">` → 内联文字与多个 formula-wrap 混排块，通过占位符再注入
- `<div class="table-full-width-wrap">` → 表格（含标题 + caption + 渲染 `<table>` 的 `.table-overflow` 版本）
- `<div data-content-id="figN">` → 图注（图片由 `extract_figures_from_html()` 处理）

公式从原始响应读，两种形态都认：PTEP / MNRAS 是作者的 LaTeX 源码（独立公式 `div.tex-math`，行内 `|$…$|`），PNAS Nexus 是 MathML（走 `mathml_to_latex_pandoc`）。

### 图片提取

`extract_figures_from_html()` 从 `<div data-content-id="figN">` 内的 `<a class="download-slide">` 提取高清 URL。OUP 这个 `href` 是个 `/DownloadFile/DownloadImage.aspx?image=...` 重定向器，里面嵌入了 Silverchair CDN 的真实地址。`_clean_download_slide_url()` 剥掉重定向器前缀，并删除会话相关的 `sec`/`ar`/`xsltPath`/`imagename`/`siteId` 查询参数（保留 `Expires`/`Signature`/`Key-Pair-Id`，CDN 验签需要），得到可以直接下载的链接。

### 参考文献提取

`extract_references_from_html()` 遍历 `<div id="ref-auto-bib{N}" class="ref-content">`：

1. 把 citation 内容转成网页显示的样子（`<div class="surname">`/`<div class="given-names">`/`<div class="year">`/`<div class="source">`/... 用空格连起来），剥掉 `Crossref`/`Search ADS` 等 citation-links 装饰。
2. 从 `<div class="pub-id">` 抓 DOI。
3. 与 Crossref `references` 数据按 DOI 匹配，给每条引用追加一个只含 `year` + `doi` 的 `@misc{bibN, ...}` BibTeX 块。

### 补充材料提取

`extract_supplemental_from_html()` 找两个地方：

- `<div class="dataSuppLink">` 里的 `<a href="...stz656_supplemental_file.zip">` —— 真实下载链接。
- `<h2>SUPPORTING INFORMATION</h2>` / `<h2>Supplementary data</h2>` 后面的 `<p>` —— 拿来当文件描述（通常是 `<strong>filename.ext</strong>` 形式）。

### Markdown 生成

`convert_to_markdown()` 输出结构：

```markdown
# 标题
## Authors          # 含机构
## Publication      # 期刊 / 卷期 / 页 / DOI
## Abstract
## Article Text     # 标题 + 段落 + 公式 + 表格 + 嵌入图
## Acknowledgements # 单独抽出
## Supporting Information   # SUPPORTING INFO 文字 + 下载链接
## References       # 每条 + 对应 BibTeX 块
```

## wildcard.py — 共享提取模块

`publisher/wildcard.py` 提供跨 publisher 共享的提取函数，被 NatureHandler、IOPHandler、AIPHandler、CambridgeHandler、OupHandler 共同引用：

| 函数 | 用途 |
|------|------|
| `find_generic_article_body(soup)` | CSS 选择器级联查找文章正文容器 |
| `extract_abstract_with_fallbacks(soup)` | 多策略摘要提取 |
| `format_citation_as_text(parts)` | 解析后的引用 dict → 可读引文文本 |
| `generate_reference_text_from_crossref(ref)` | Crossref reference 对象 → 可读引文文本 |
| `prepare_mathjax_html_fragment(html)` | MathJax CHTML → placeholder 折叠 |
| `convert_html_fragment_to_markdown(html)` | HTML → Markdown + 公式还原 |
| `convert_mathml(mathml_str)` | MathML → LaTeX（通过 pandoc） |

新增 publisher 时应优先复用 wildcard 中的函数，减少重复代码。

## 顶层 API 文件

### complete_paper_extraction.py

主入口，可通过 `asyncio.run()` 作为 Python API 调用：

```python
import asyncio
from complete_paper_extraction import complete_extraction_workflow
md_path = asyncio.run(complete_extraction_workflow("10.1103/PhysRevLett.125.015001"))
```

也支持 CLI：`python complete_paper_extraction.py --doi "10.1103/PhysRevLett.125.015001"`
（⚠️ DOI 必须走 `--doi`，位置参数不被接受 —— `--doi/--file/--json` 是 `required=True`
的互斥组，漏掉就是 argparse 直接 exit 2）

### 批量处理

❌ `batch_process.py` 已删除 —— 主程序自己就是批处理器：

```bash
python complete_paper_extraction.py --file dois.txt
```

`--file` 走的是同一个循环，且**比那个脚本多做了两件要紧的事**：整批共享一个
`BrowserSession`，以及每篇之间 `retire_headed_browser()` 重建 profile。
那个脚本是逐篇调 `complete_extraction_workflow()` 而不传 `browser_session`，
等于把这两条都绕过去了。随机睡眠防拉黑（`config.py` 的 `BATCH_SLEEP_*`）也在主程序里。

## 反爬虫检测

`is_bot_challenge_page(url, html)` 在 Phase 0 无头预检阶段检测页面是否为反爬虫拦截页面（Radware Bot Manager、Cloudflare Turnstile、Distil Networks 等）。检测到拦截后自动回退到有头 Chrome 路径，并设置 `headless_blocked` 标志防止无头 handler 路径被错误触发。

## 参考文献格式化

**每篇文章只访问一次 Crossref**（Step 0），响应原样存为 `crossref.json`。不再逐条
参考文献去查 Crossref / Semantic Scholar —— 那样一篇综述就是几百次请求，且网络抖动
会决定某条有没有 BibTeX。

**不再输出 BibTeX 代码块**。这些 Markdown 是给 AI agent 读的，尊重原文的引文写法、
保留其中的链接即可；重排成 `@article{...}` 既丢信息又增噪声。

各 publisher 统一输出 `[n] 引文原文`。页面本身没有给出引文文本时（部分出版商只在
meta 里放裸 DOI），用 `wildcard.generate_reference_text_from_crossref()` 从 Step 0
那一次响应里**离线**生成可读文本，同样不产生网络请求。

`SAVE_WITHOUT_REFERENCES` 配置项（`config.py`）控制参考文献为空时是否仍然保存 Markdown。

## 新增 Publisher 的接入方式

新增 publisher 时按这个顺序做：

1. 新建 `publisher/{name}.py`，继承 `PublisherHandler`。
2. 实现 `extract_all()` 和 `convert_to_markdown()`。
3. 复用 `publisher/wildcard.py` 中的共享函数（正文查找、公式转换、BibTeX 格式化等）。
4. 如果需要缓存网页或 API 响应，实现 `setup_network_capture()`。
5. 在 `publisher/orchestrator.py` 的 `detect_publisher_from_url()` 中增加 DOI/URL 识别规则。
6. 在 `get_publisher_handler()` 中返回新的 handler。
7. 在 `publisher/__init__.py` 中导出新的 handler。
8. 如果该 publisher 可以无头完整访问，把名字加入 `HEADLESS_ACCESSIBLE_PUBLISHERS`。
9. 保持 `extract_all()` 返回统一结构，避免修改主流程。

核心原则：`complete_paper_extraction.py` 保持 publisher 不敏感；具体网页结构、API 响应、HTML 转 Markdown 的逻辑都放在各自的 `PublisherHandler` 中。

## Sci-Hub 取 PDF（`--scihub`）

`--scihub` 让脚本从 Sci-Hub 镜像取 PDF，**隐含 `--pdf-only`**（镜像上只有一个装着
别人 PDF 的查看器，没有可提取的论文页面）。两步：

1. `scihub.resolve_scihub_pdf_url(doi)` 依次问镜像 `{mirror}/{doi}`，从答复里读出
   PDF 地址（优先「保存」按钮那个带 `?download=true` 的，其次查看器的
   `<embed id="pdf">`）。镜像页**通过浏览器访问**（取数阶梯的一次性 Chrome），
   因为镜像在 DDoS-Guard / Cloudflare 后面
2. 地址交给 `_pdf_link_direct_download()` —— 和 `--json` 里给 `pdf_link` 完全同一条
   路：元数据全部来自 Step 0 那一次 Crossref 响应，只为取文件起一次浏览器

- 元数据以 **Crossref 为记录**；标题缺失时才用 Sci-Hub 页面上印的引用串补全
  （`complete_scihub_title`）—— 目录名的原料是标题，缺了会退化成 `0000--paper`
- 镜像列表：`DP_SCIHUB_MIRRORS`（逗号分隔，默认 sci-hub.**st** / .se / .ru ——
  `.st` 排第一是用户实测结果：这里访问不到 `.se`，而一个连不上的镜像照样要付
  一次 Chrome 启动 + 整个挑战预算才能报出「什么都没有」）；
  `DP_SCIHUB_HEADLESS=1` 改为无头取镜像页（默认有头）
- 也可在 `--json` 里逐篇写 `"scihub": true`
- 拿不到 PDF 地址就**返回 None，不回落到出版商页面**

```bash
python complete_paper_extraction.py --doi "10.1103/PhysRev.47.777" --scihub
DP_SCIHUB_MIRRORS=https://sci-hub.st python complete_paper_extraction.py --file dois.txt --scihub
```

### 镜像的「Are you a robot?」页

DDoS-Guard 后面的镜像会先给一页问句（`<title>Sci-Hub: are you are robot?</title>`），
页面上只有一个 `<div class="answer" onclick="check()">No</div>`。点它会启动 Altcha
的工作量证明（页面内算 SHA-256，POST 到 `/captcha/solution/<id>`，成功后自动重载）
—— 不需要人解题，只需要那一下点击。所以镜像页**不走 `fetch_html_via_ladder`**，
而是直接驱动一次性 Chrome（`scihub._fetch_scihub_html` / `_answer_robot_question`），
用 CDP 点 `No` 再等页面重载。这页上没有 Turnstile 框，本仓的挑战点击逻辑对它无效。
