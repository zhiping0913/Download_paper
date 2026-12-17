# Download_paper 项目指南

本文档自动加载。详细版本见 `docs/CLAUDE.md`。

## 核心原则

**始终通过浏览器访问论文页面**，使用 `complete_paper_extraction.py`，不使用 `curl`/`wget`/`requests` 直接 HTTP 请求期刊网站。

例外：**图片和补充材料**先用 `requests` 直接下（带浏览器 UA + 文章页作 Referer），
拿不到才回退浏览器。这类文件几乎都放在不设防的 CDN 上（连 ScienceDirect 的
`ars.els-cdn.com` 都直接给），逐个开标签页纯属浪费。PDF 和论文页面**不在**例外之列。
见 `_http_download_to()`；`DP_HTTP_FIRST=0` 可整体关闭，`DP_HTTP_USER_AGENT` 覆盖 UA。
⚠️ 判定成功看**字节**不看状态码：200 但内容是 HTML（Cloudflare 挑战页 / 登录页）是最常见
的失败形态，照存就会得到一个其实是网页的 `.jpg`

**所有元素使用同一套公式转换管道** — 正文段落、图注、表格单元格等所有包含潜在 LaTeX 公式的元素，都必须通过 `_convert_iop_paragraph_to_md()` (IOP) 或对应的公式转换函数处理，不能直接使用 `get_text()` 提取纯文本。

## 快速命令

```bash
source /home/zhiping/research-env/bin/activate
cd /home/zhiping/Projects/Download_paper
# ⚠️ DOI 必须用 --doi 传，不是位置参数：--doi/--file/--json 是一个
#    required=True 的互斥组，少了就直接 argparse 报错退出（exit 2）
python complete_paper_extraction.py --doi "<DOI>"
python complete_paper_extraction.py --doi "<DOI>" --force-headed  # 有头模式
python complete_paper_extraction.py --doi "<DOI>" --pdf-only      # 只下 PDF，不生成 md
python complete_paper_extraction.py --file dois.txt         # 批量（主程序自己就会批处理）
```

## 补充材料大小上限（`DP_SUPPLEMENTAL_MAX_BYTES`，默认 500 MB）

超过上限的补充材料**不保留**：照常下载，下完一量超了就删。接受 `500M` / `2G`，
`0` 表示不限。

- 📌 **由来是会议录像**：ACM 的 `10.1145/3712285.3771783` 带一个 **364 MB 的
  报告视频**，它不是论文，却比目录里其它所有东西加起来还大
- ⚠️ **但 500 MB 的默认值会把那个视频留下来**（364 < 500）。上限从 200 MB 调到
  500 MB 是用户的选择，代价要说清：这类「不是论文的大附件」现在默认**保留**，
  想回到旧行为就 `DP_SUPPLEMENTAL_MAX_BYTES=200M`。本仓见过的最大补充材料在
  200–400 MB 这一档（另有 `10.1103/PhysRevLett.127.114801` 的 200+ MB），
  所以这个默认值实际上接近「不限」
- 📌 **刻意不做传输前预检**。❌ 第一版发 HEAD 读 `Content-Length` —— 实测 ACM 的
  补充材料主机**用验证页回答 HEAD**，预检什么也学不到；而且声明长度不等于落盘大小
  （有 `Content-Encoding` 时那是压缩后的尺寸）。为它再加一条「出版商页面上印的大小」
  的旁路，等于为一个判断维护三个来源。现在只有**一条规则、量真实文件**，代价是为一个
  注定要拒的文件白花带宽
- ⚠️ **这是「留不留」的上限，不是死锁断路器**。管「传不完」的仍是
  `DP_HTTP_TOTAL_TIMEOUT` 和涓流看门狗，两者没动
- ⚠️ 「因超限丢弃」「下载失败」「这篇本来没有」是**三个不同的答案**，日志分别打印 ——
  否则产出目录事后没法自证
- ⚠️ 判断放在**重试循环之内、成功分支之后**，而且超限要 `break` 不能 `continue`：
  `continue` 会让同一个文件每次重试都重新判一遍 —— 实测 ACM 那个视频被宣布跳过 **5 次**
- ⚠️ **日志里的大小别写死成 MB**：`%.0f MB` 会把 100 KB 的上限印成
  `超过上限 0 MB`，看着像上限坏了。用 `_fmt_bytes()`（B/KB/MB/GB 自适应）
- ✅ 实测（`10.1145/3728480` + `DP_SUPPLEMENTAL_MAX_BYTES=100K`）：219 KB 的补充材料
  下载后被删，日志 `⏭️ 丢弃：214 KB 超过上限 100 KB`，`supplemental/` 目录不再生成，
  而 md 里**照常列出那个链接**（指向远程）

## Cloudflare 的框在**关闭的 shadow root** 里（`DOM.getDocument(pierce=true)`）

❌ **用户报告：APS 的挑战页上「日志写了点击区域，实际没点」。已完整复现。**

- 📌 **故意暴露自动化指纹就能稳定复现**（`--enable-automation` +
  `HeadlessChrome/152` 的 UA + `FRESH_PROFILE=1`），不必等 APS 那个小概率事件
- 📌 实测那张挑战页（link.aps.org，Ray `a4704dab3eaee047`）：**截图里复选框明明
  在 (146,304)–(446,369)**，而页面里问到的是

  | 问法 | 答案 |
  |---|---|
  | `document.querySelectorAll('iframe').length` | **0** |
  | `[id^="cf-chl"]` | 命中，但是 **0×0** —— 那是隐藏的 `..._response` input |
  | 形状像 widget（200–520 × 40–120） | 只有 `<h1>` |

  成因：widget 在一个 **closed shadow root** 里。`querySelectorAll` 不穿透 shadow
  DOM，而 closed root 的 `.shadowRoot` 是 `null` —— **页面内的脚本没有任何办法够到它**
- ❌ 于是四级兜底一路落到最后一级 `.main-content`，日志印出
  `🖱️ 点击挑战区域 (32, 646) [main-content]` —— 一句**声称点了、其实点在空白处**的话。
  这一级**已删除**：报告"找不到目标"比一个不可能生效的点击有价值
- ✅ **正解是 `DOM.getDocument(depth=-1, pierce=True)`**（`_find_challenge_iframe_pierced`）：
  它不是页面脚本，**看得见 closed root**。实测直接报出那个 iframe
  （`title="Widget containing a Cloudflare security challenge"`、
  `src=challenges.cloudflare.com/.../turnstile/f/av0`），`DOM.getBoxModel` 给出
  **300×65 @ (146,304)**，与截图逐像素吻合
- ✅ 点下去（left+32、垂直居中 → `(178, 336)`）**确实点到了**：页面当即变成
  *"Verifying you are human. This may take a few seconds."* + 转圈，`cf_clearance`
  随后出现。⚠️ 最终没放行是我**故意**把指纹做烂的结果 —— 这条验的是"点没点到"，
  不是"过没过"
- 📌 `Page.bringToFront` **不需要**：带与不带的对照里点击都送达了（body 260→281 同样
  发生）。没有证据就不加

### ❌ 另一个病根：挑战页里也有 DOI，于是预载第一轮就宣布"挑战通过"

预载的最高优先级判据是「DOI 出现在捕获的响应里」。**而 Cloudflare 的挡板页会把
你请求的那个 URL 原样印在页面上** —— 实测那份 6,209 字节的挡板
（`_cf_chl_opt`×7、`Just a moment`×1）里 DOI 出现 **3 次**。

- ❌ 后果不是"点歪了"，是**整段点击代码一次都没跑**：第 1 轮就
  `✅ DOI […] 见于捕获的响应，挑战通过（页面 260 字）`，循环退出，handler 随后对着
  挡板页提取
- 📌 判据改成「DOI 在**不是挑战页**的响应里」。标记判定搬进
  `core/utilities.html_looks_like_bot_challenge()`（`chrome_session` 要用，而它不能
  import 主文件 —— 与 URL 那半同样的理由），主文件的 `is_bot_challenge_page` 改为委托，
  **两处不再各留一份会漂的清单**
- ⚠️ 另加一道保险：同一轮里 `is_challenge` 为真时**不认** DOI 判定 ——
  服务器发的那份看着没问题、但标签页还停在挡板上，那就继续干活
- ✅ 同一条 DOI、同样的烂指纹，改后日志变成：
  `🤖 检测到 Turnstile iframe (300x65) 点击 @ (178, 336) [challenges.cloudflare.com/…]`
  —— 从"点 `.main-content` 的空白"变成"点真的框"
- 📌 **Playwright 那一侧本来就是对的**（`auto_solve_bot_challenge` 用 Playwright 的
  frame 列表，跨域 frame 它看得见），实测同一次运行里它照常
  `✓ Cloudflare Turnstile 已通过`。坏的只有纯 CDP 预载这条路

### ScienceDirect 的框也在 closed shadow root 里（Playwright 那一侧同样瞎）

❌ **用户报告：SD 的框不会点，CDP 打开的和 Playwright 打开的都不点。** 已复现。

- 📌 **复现条件是「全新空 profile」，不是伪造指纹**。⚠️ 伪造自动化指纹
  （`--enable-automation` + HeadlessChrome UA）时 SD **直接给硬封页**
  （"There was a problem providing the content you requested"，连框都不出）——
  那条路什么都测不到。`FRESH_PROFILE=1` 的干净 Chrome 才会拿到 Turnstile
- 📌 实测（Ray `a4903937089ce581`）：复选框在 **(295.6, 216) 300×65**，而
  `document.querySelectorAll('iframe')` 是 **`[]`** —— 和 APS 一样是 closed shadow root
- ❌ **`page.frames` 那条兜底也救不了**：`frame.frame_element()` 要通过 DOM 找到宿主
  元素，closed root 同样挡住它。实测 `page.frames` 有 2 个 frame，而
  `_find_turnstile_iframe()` 返回 **None** —— 整个 Playwright 路径没有可点的东西
- ✅ 两侧现在共用 `chrome_session.find_challenge_widget_box(send)`：`send` 在预载那侧
  是裸 websocket、在 Playwright 那侧是 `page.context.new_cdp_session(page).send`
- ✅ 实测 Playwright 侧：`旧路（DOM/frame_element）: None` →
  `新路: 300×65 @ (270.2, 216)` → `page.mouse.click` → **+2s 文章就出来了**

### 点框不能只点一次（Cloudflare 会再发一个框）

❌ **用户报告：APS 上点了第一次，Cloudflare 随后又要求点框，而程序不点了。**
预载那侧有个一次性闸门 `turnstile_tried`，Playwright 那侧有 `click_attempts >= 3`
上限 —— 两个都会在"还有框等着点"的时候停手。

- 📌 现在两侧都**只由挑战预算收口**：框还在就继续点。预载那侧点完**重新上膛**
  （`widget_rounds` 归零，于是下一次点击天然隔一轮，不会变成猛敲）；Playwright
  那侧删掉 3 次上限，由 `deadline` 兜底
- ✅ 实测 APS（`--enable-automation` + `FRESH_PROFILE=1`，故意拿不到放行）：
  预载连点 **6** 次、Fallback 预载连点 **5** 次、Playwright 侧 **2** 次 ——
  改之前这三处各只点 1 次
- ⚠️ **顺带修掉我自己引入的一个假"通过"**：Playwright 侧判据是「之前见过 widget、
  现在没了 → 通过」，而新加的「首次见到先等一轮」会在**一次都没点**的情况下把
  `saw_widget` 置真，于是 CF 一重绘框就打印 `✓ 已通过`并把挡板页交给调用方
  （实测出现过一次）。判据改成**点过至少一次**才算通过
- 📌 生产里通常只要点一次；这条针对的是"对方不认账、反复发框"的情形 ——
  多点几次的代价是几个鼠标事件，少点一次的代价是整篇文章

### Science：文章页通常不被挑战，框出现在**补充材料**那一步

验证 APS / Science 能否自动点框时的实测（`--enable-automation` + `FRESH_PROFILE=1`）：

- **APS**：文章页必被挑战，程序**找到并点**（`300x65 @ (178,336)`），
  且现在会**反复点**（见上一节）
- **Science**：文章页三次运行都**没有**被挑战（正文、图片照常提取）；
  挑战出现在 `Step 5 下载补充材料` 那一步的下载标签页上
- 📌 那个补充材料页**确实有框**：独立探针在同一 URL 上拿到
  `300x65 @ (146,304)`（closed shadow root），`_challenge_widget_box` 和
  Playwright 的 DOM 老路**都能找到**，点下去页面立刻变化。所以不是"看不见框"
- ⚠️ **但那次生产运行里，这个 tab 的验证框 iframe 变成了 `chrome-error://chromewebdata/`**
  （超时时打印的 frame tree 第二行就是它）—— 框自己没加载出来，页面上没有任何可点目标。
  这是**另一类问题**，与 closed shadow root 的瞎无关，尚未定位
- 📌 顺手补上的两件事：
  1. **JS 挑战等待循环里也要找框**。进到那个分支只说明**初始 4 秒**没看到框，
     不代表这页没有框 —— 以前它会干等 60 秒再也不看一眼
  2. **CDP 会话建不起来要明说**。没有它，查找退化成"只看 DOM 可见部分"，
     而在当前的 Cloudflare 上那等于永久失明，却会报成"这页没有框"

#### ❌ Science Partner Journals 住在 `spj.science.org`，而 DOI 还是原出版商的

用户报告 `10.1016/j.csbj.2024.11.030`：**DOI 看着像 ScienceDirect，落地却在
science**，而程序一路当它是 sciencedirect，于是 **PDF 没拿到**。
实测 `doi.org` 的 302 指向

```
https://spj.science.org/doi/10.1016/j.csbj.2024.11.030
```

—— 一个**同时带两个信号**的 URL。两个独立的缺陷：

- ❌ **路由**：`detect_publisher_from_url` 里 `10.1016` 这条排在 `science.org`
  **前面**，于是落地后的重新判定仍答 sciencedirect —— SD 的选择器在 AAAS 页面上
  一个都不命中，而它推出来的 PDF 地址在那边根本不存在。现在**主机先判、DOI 后判**
  （与上面 SPIE/researching 的 10.3788 同一个教训：一条 URL 带两个信号时，
  主机才说得清文章住在哪）。⚠️ 导航**之前**仍按 `10.1016` 猜 sciencedirect ——
  那时只有 DOI，而两家都要有头，猜错不影响
- ❌ **PDF 地址写死了 `www.science.org`**（`SCIENCE_BASE`）。Partner Journal 不在
  那个主机上，所以链接指向一篇不存在的文章。现在 `_site_base()` 取**落地主机**
  （`actual_base_url`，退而取钉住的 `_landing_url`）—— 图片和补充材料本来就是这么做的
- ❌ **顺带：这一页没有任何 `citation_*`**（整份响应里只有
  `citation_fulltext_world_readable`），而 handler 的 journal 兜底是字面的
  `'Science'` —— 于是 `metadata.json` 宣称这篇发在 *Science* 上，而它其实是
  *Computational and Structural Biotechnology Journal*。兜底改成空串，并给主流程
  补上**一条 Crossref 的 journal 合并**（只在 handler 没给时填 —— 以前
  `journal` 压根不参与 Crossref 合并，页面不印刊名就只能空着或留下一个假值）
- ✅ 实测同一条 DOI：`✓ 检测出版商: SCIENCE` →
  `链接: https://spj.science.org/doi/pdf/10.1016/…?download=true` →
  `paper.pdf` **1.24 MB**、md **731 行**、4 张图落盘；`metadata.json` 的 journal
  改后是 *Computational and Structural Biotechnology Journal*

📌 **现在是通用规则，不再逐家挪顺序**：`detect_publisher_from_url` 先判「去掉 DOI 之后的 URL」，
答得出来就用它，答不出来（`doi.org`、裸 DOI）才看前缀。用户报告 `10.1093/bjps/axy060`：BJPS 从 OUP 搬到
UChicago、前缀没变，落地在 `journals.uchicago.edu/doi/10.1093/…`，却走了 OUPHandler。
✅ 改后 UChicagoHandler，md 560 行 / 12 图 / 23 个独立公式 / PDF；本仓示例与文档里 1230 个 URL/DOI
新旧对照，只有这篇的两个 URL 变了

### ⚠️ 未解决：框打勾了、clearance 到手了，页面有时就是不往下走

- 📌 实测产线（`FRESH_PROFILE=1`）：点击 → `✓ Turnstile 验证已通过（iframe 消失）`
  → `cf=✓`（clearance 已写入）→ **title 一直是 'Just a moment...'**，直到预算耗尽
- 📌 同一个站、同一套坐标逻辑，**独立探针 3s 后点击 2s 内就进文章**。逐项试过都**不是**
  原因：产线式轮询、`Page.navigate`（而非命令行启动导航）、点击后每秒重新 pierce
- ❌ **我一度下结论说是 `doi.org` 重定向链的锅，那是 n=1 的错误结论** ——
  同一条探针随后两次都通过（❌✅✅）。记在这里是为了别人不要再从这个方向出发
- 📌 **卡住时产出不受影响**：捕获照常落盘，Fallback 之后照常提取；普通 profile 跑
  同一篇是预载一次通过、md 600 行、10 图

## 「This site doesn't support a secure connection」：启动时关掉 HTTPS-First

用户报告 `10.1093/mnras/sts161` 等 OUP 文章下载失败，Chrome 里显示的是这张整页提示，而且**时有时无**，
不止 OUP 一家。这是 Chrome 的 HTTPS-First / HTTPS-Upgrades：重定向链里只要有一跳是 `http://`，Chrome 就先改成
`https://`，升级失败就停在这张要人点「继续」的提示页上。之所以时有时无，是因为它的几个变体
（"typically secure user"、"engaged site"）会**按浏览历史自己开启**，而播种的 Preferences 也可能带着用户自己的
「始终使用安全连接」。

- 📌 `chrome_session.chrome_common_args()` 给**每一个**抓取用的 Chrome 加 `--disable-features=HttpsUpgrades,HttpsFirstModeV2,…`
  （列表见 `_HTTPS_FIRST_FEATURES`；版本里没有的名字 Chrome 会忽略）。三条启动路径共用这一份：CDP 起的 Chrome（`chrome_argv`）、
  Playwright 起的无头 context（主流程两处），以及 `wildcard.init_extract_all_page` 的兜底浏览器
- 📌 `write_chrome_preferences` 另把 `https_only_mode_enabled` / `https_only_mode_auto_enabled` /
  `https_first_balanced_mode_enabled` 设为 False，管的是设置那一侧（flag 管的是 feature 那一侧）
- ⚠️ 提示页在页面脚本看来是**空的**（title 和 body 都是空串），日志里就是 `body=0`，看着像页面没加载或被拦了
- ✅ 实测（Chrome 158，`http://http.badssl.com/`）：打开「始终使用安全连接」时 `document.title`、`innerText` 都为空；
  改后正常显示页面。回归 `10.1093/mnras/sts161`：无头直连，md 610 行，PDF 正常
- `DP_ALLOW_HTTP_INTERSTITIAL=1` 恢复 Chrome 的默认行为。⚠️ **证书错误不在此列**：那是另一张提示页，本仓没有忽略它

## `ALL_PROXY=socks://…`（桌面终端导出的代理写法）

❌ 用户报告 Crossref 失败：`Unable to determine SOCKS version from socks://127.0.0.1:11081/`。GNOME 桌面终端
导出的就是 `socks://`，Chrome 认、urllib3 不认，于是**所有** requests 请求（Crossref、图片、补充材料）全失败。

- 📌 `core.utilities.requests_proxies(url)` 归一成 `socks5h://`，每个 `requests` 调用都传它（新增调用也要传）
- ⚠️ 不写回 `os.environ`：起的 Chrome 会继承环境，不认 `socks5h`。必须按 http/https 给键，不能给 `all` ——
  requests 在重定向时会重读环境，把缺的那个键又补成 `socks://`
- 依赖 PySocks（`requests[socks]`）
- ❌ **环境变量是终端打开那一刻的快照，Chrome 读的是实时的系统代理**。用户用的是**滚动出口**：隧道端口在运行中
  不断变（实测 11086 → 11087 → 11088），于是 requests（Crossref、图片、补充材料）全是 `Connection refused`，
  浏览器照常。现在 `requests_proxies` **每次调用都读当前 GNOME 系统代理**（`gsettings`，缓存 2 秒），有答案就用它，
  系统设为不走代理就直连（`''`，重定向时 requests 也不会从环境补回去）；端口变了打印一行 `系统代理已切换`。
  只有读不到系统设置（非 GNOME、PAC）时才退回环境变量。顺带让裸请求和浏览器走**同一个出口 IP** —— 机构权限看的就是它
- ⚠️ **不能在启动时读一次就钉住**：那和环境变量是同一个毛病。本机地址（localhost）一律直连

## 目录名怎么清洗（`_clean_title_for_directory`）

`{year}--{title}`，标题取 `metadata['_dir_title'] or metadata['title'] or crossref title`。

- **标记先剥**：`<[^>]+>` → 空格，所以 MathML 只剩裸字符。⚠️ 代价是 `10<sup>21</sup>`
  变成 `10 21`，指数关系丢了 —— 看着像两个数，但目录名不是语料，不为它重建结构
- ❌ **半成品 LaTeX 以前会进目录名**。`$`、`{}`、`^`、`%` 都不在非法字符表里，而反斜杠
  恰好在，于是 `$\frac{1}{2}$` 落成 **`$frac{1}{2}$`** —— 每个文件系统都合法、
  到处都读不懂。现在 `${}^%&!` 一律**删掉**（不是换成空格：`e^+e^-` 要读作 `e+e-`
  而不是 `e + e -`）
- ❌ **目录名的上限原来只数字符，而文件系统数的是字节**。用户报告 UFN 那篇俄文标题
  `2008--Генерация быстрых заряженных частиц…` 报
  `OSError: [Errno 36] File name too long` —— 150 个西里尔字符约 **300 字节**，
  而 ext4 每个组件只收 **255 字节**。⚠️ 失败的时机最坏：文章已经抓完，
  `organize_paper_output` 在 `mkdir` 这一步崩，于是 PDF、md、html **全部散落在
  `captured_data/` 根目录下**（那次运行留下 7 个游荡的文件），下一篇还会覆盖它们
- 📌 现在另有一条 `DIR_NAME_MAX_BYTES = 200`（`truncate_to_bytes`，**不切断多字节
  字符**），且 `{year}--` 前缀也从这个预算里扣 —— 它和标题是**同一个路径组件**。
  200 而不是 255 是为去重/临时后缀留余量
- 📌 **ASCII 标题一个字节都没变**：1 字节/字符时 150 的字符上限先生效，所以既有语料
  的目录名不会改。实测俄文 → 199 字节 / 108 字符、日文 → 197 字节 / 75 字符、
  英文 → 150 字符 / 150 字节（不变）
- ⚠️ **这不是 UFN 一家的事**：J-STAGE 的日文标题、iphy 与 opticsjournal 的中文标题、
  RCSI 的俄文标题走的是同一条路
- ✅ 端到端重跑 `10.3367/UFNr.0178.200808b.0823`：目录建成、`paper.pdf` 0.53 MB、
  md 38 行、`html/` 三份、`metadata.json` 的 doi/year/additional_doi 齐全
- **按 Windows 的规则清字符**，哪怕本机是 Linux（Linux 只禁 `/` 和 NUL）：
  `/\:*?"<>|`、**ASCII 控制字符 0x00–0x1F 与 DEL**、以及**结尾的 `.` 和空格**
- ⚠️ **结尾的点和空格必须在截断之后再去**：截断本身就能把一个点露在末尾。
  Windows **静默**丢掉结尾的点，于是「创建的目录」和「事后用同一个字符串拼出的路径」
  不是同一个名字 —— 又一个「对一个明明存在的目录说不存在」
- 📌 **保留设备名（`CON`/`PRN`/`COM1`…）刻意不处理**：目录名永远带 `{year}--` 前缀，
  不可能等于保留名。加一条永不触发的分支，就是本文档反复说的那种"看着在生效、其实
  谁都走不到"的配置
- ✅ 实测：`$\alpha_{\rm s}$ in $e^+e^-$` → `alpha_rm s in e+e-`；
  `100% & more!` → `100 more`；`Title ending with a period.` → 去掉句点；
  制表符/换行 → 空格；全是 `$$$` 的标题 → 回落 `paper`
- ⚠️ **既有存档的目录名不会跟着改**（本机 captured_data 里命中这些字符的有 0 个），
  重跑同一篇会**新建**一个名字不同的目录

## 输入的 DOI 先修正不标准字符（`core.utilities.normalize_doi`）

用户要求。从 PDF / 网页复制来的 DOI 常带「长得像 ASCII」的字符：`10.1088/0031‐9155/45/2/317` 里的是 **U+2010**
不是 `-`，带着它问 Crossref、开 doi.org 都是查无此文。现在读入时（`--doi`/`--file`/`--json`，并在
`complete_extraction_workflow` 开头再过一遍，`--by-chapter` 的章节也覆盖）做 NFKC（全角 `／` → `/`）、各种横线
（U+2010–2015、U+2212、全角/小号连字符）→ `-`、删软连字符与零宽字符、去首尾空白；改了就打印一行。
Crossref、doi.org、`metadata.json` 用的都是修正后的那份。
- ⚠️ **不改大小写**：程序此前也从不小写化 DOI（DOI 本身不分大小写，但 APS 路径分，见 APS 一节）
- ✅ 实测上面那条：`↪ DOI 含不标准字符，已修正` → Crossref 命中、`metadata.json` 的 `doi` 是 `10.1088/0031-9155/45/2/317`

## 跳过 PDF（`--pdf=False` / `DP_PDF=0`）

默认 `True`，照常下。`False` 时**只跳过 PDF 下载**，链接仍写进 `metadata.json`
的 `pdf_link` —— 可以据此事后重试。

- ⚠️ 要**明确打印跳过了**：产出目录里「这篇本来没有 PDF 链接」和「叫我们别下」
  长得一模一样
- ⚠️ **缺 PDF 不再算失败**：pdf-only 的两条路本来都是
  `return ... if downloads['pdf'] else None`，不改的话一个刻意不下 PDF 的
  pdf-only 运行会把整批记成失败
- 📌 **与 `--pdf-only` 同时给出等于什么都不下**：pdf-only 本来就跳过图片、
  补充材料和 Markdown，于是只剩 `html/` + `metadata.json` + `crossref.json`
- ⚠️ 命令行优先于环境变量（同 `--supplemental`）

## 跳过补充材料（`--supplemental=False` / `DP_SUPPLEMENTAL=0`）

默认 `True`，照常下。`False` 时**只跳过下载**，链接仍写进 Markdown ——
产出目录里「本来就没有补充材料」和「叫我们别下」长得一模一样，所以跳过时
明确打印跳过了几个。

- 📌 **书籍是这个开关的由来**：OUP 的书把**每一章**都列成补充材料 PDF。实测
  `10.1093/acprof:oso/9780198562641.001.0001` 有 **19 个** `.ag.pdf`、约 60 MB，
  占掉整次运行的大部分墙钟时间 —— 而要的只是书本身
- ⚠️ 命令行优先于环境变量；两个都不给才用默认。`--supplemental` 不带值等于 `True`

## pdf-only 模式

很多老文章和会议短文的网页**根本没有正文**，生成 md 是白费功夫。两层，越往下访问越少：

| | 怎么触发 | 还访问论文页面吗 | 产出 |
|---|---|---|---|
| 第一层 | `--pdf-only` | 是，照常走全流程拿 PDF 链接 | `paper.pdf` + `metadata.json` + `crossref.json` |
| 第二层 | `--json` 里给 `pdf_link` | **否** | 同上 |

- 第一层只是在 `_download_all_resources` 拿到 PDF 后直接 return（图片、key image、
  补充材料都是给 md 引用的，不生成 md 就没有下载的理由），并跳过 `convert_to_markdown`
- 第二层走 `_pdf_link_direct_download()`：跳过 Phase 0 预检和 `doi.org/{doi}`，
  元数据**全部取自 Step 0 那一次 Crossref 响应**（目录名要的 title/year 就在里面），
  只为取文件起**一次**浏览器。有头时就是那个一次性 Chrome（profile 照常播种），
  无头时是 `_download_all_resources` 自建的那个
- 有头/无头**两层都按同一个 Crossref 出版商闸门**判：`_crossref_headless_publisher()`
  把 `crossref_data['publisher']` 按词边界匹配 `HEADLESS_ACCESSIBLE_PUBLISHERS` ——
  主流程用它决定要不要 Phase 0，第二层用它决定直接上有头还是无头。不在表里的
  （ScienceDirect、SPIE、IOP、APS…）PDF 域名多半要点验证框，直接给有头；
  `--force-headed` 无条件优先。判定只读 Step 0 已拿到的响应，不额外发请求
- ⚠️ **词边界不能省**：`oup` 会在 "Optica Publishing **Group**" 里误命中，
  把 Optica 的文章错判成可无头直连
- ⚠️ 两层都**以 PDF 为准**：PDF 没下来就返回 None（批次记为失败）。但 `metadata.json`
  照常落盘且记着 `pdf_link`，可以据此重试
- `--force-headed`、`FRESH_PROFILE`、`BATCH_SLEEP`、各种 `DP_*` 超时全部照旧 ——
  两层都走同一个批次循环，没有另一套旋钮

### DOI 直接解析到 PDF：自动按 pdf-only 处理

用户要求。有些 DOI 根本没有文章页，`doi.org` 直接 302 到一个文件：
`10.3367/ufnr.2024.06.t139` → `ufn.ru/tribune/trib139.pdf`、
`10.3788/col201210.121101` → `researching.cn/ArticlePdf/…pdf`、
`10.59277/romjphys.2025.70.909` → `rjp.nipne.ro/…/RomJPhys.70.909.pdf`。
以前的结果：无头 `Page.goto: Download is starting` 后 handler 对着空页面产出一个
20 行的空壳；有头预载**把 PDF 下进用户自己的 `~/Downloads`**，再白等两轮各 60 秒。
现在三处都会认出它，然后走 `_pdf_link_direct_download`（与 `--json` 给 `pdf_link`
同一条路：元数据全部取 Crossref，只为取文件起一次浏览器）：

1. **导航前**：Crossref 的 `resource.primary.URL`（就是 doi.org 的跳转目标）路径以
   `.pdf` 结尾（`crossref_direct_pdf_url`）。上面三篇都在这一步命中，**零导航**。
   给了显式 `link`、`--by-chapter`、`force_publisher` 时不走这条
2. **无头预检**：goto 抛 `Download is starting`（`is_download_start_error`），
   不再接着试下一个候选（doi.org 只会把同一个文件再下一遍）
3. **有头预载 / Playwright 导航**：主框架收到 `Document` + `application/pdf`
   （`chrome_session.direct_pdf_url_in`；octet-stream 加 `.pdf` 路径也算）。
   预载随即 `Browser.cancelDownload` 掉浏览器自己发起的下载并交回 `direct_pdf_url`
- ❌ **光取消不够**：600 KB 的文件在 downloadWillBegin 事件到达之前就下完了，实测仍落进
  `~/Downloads`。所以预载期间整个浏览器 `Browser.setDownloadBehavior: deny`
  （`downloads_denied`）。⚠️ **这个覆盖只活在设置它的那个 CDP 会话里** —— 第一版设完就关
  socket，文件照样落盘；现在 socket 一直开到预载结束，关掉后 profile 自己的设置自动恢复。
  只能用在 Playwright 连上**之前**（它连上时会设自己的下载行为）
- 📌 `rjp.nipne.ro` 的证书链不全（缺中间证书，openssl 报 `unable to get local issuer
  certificate`），但 **Chrome 会自己按 AIA 补链**，一次性 Chrome 直接下到了 —— 不需要
  忽略证书错误，所以没有加 `--ignore-certificate-errors`
- 📌 顺带：Crossref 有的记录 `given` 和 `family` 都写全名（COL 那篇
  `given = family = "Huiqiang Liu"`），拼起来名字印两遍。两者相同时只取一个
- ✅ 实测三篇（Crossref 前置判据）全部拿到 PDF，目录名/作者/刊名/年份齐全；
  用 `link=https://doi.org/…` 绕过前置判据强制走运行时：COL（有头预载）与 UFN（无头预检）
  都识别并拿到 PDF，`~/Downloads` 里不再多出文件

### Sci-Hub 作为第三条取 PDF 的路（`--scihub`）

`--scihub` 先问镜像 `{mirror}/{doi}` 要出 PDF 地址，然后走的**就是上面第二层**
（`_pdf_link_direct_download`）—— 所以它天然继承那条路的一切：元数据全部来自
Step 0 那一次 Crossref 响应、只为取文件起一次浏览器、以 PDF 为准。

- 📌 **它隐含 `--pdf-only`，而且要明说**。Sci-Hub 上没有可提取的论文页面，
  只有一个装着别人 PDF 的查看器 —— 一个悄悄改变模式的开关比没有更糟
- 📌 **镜像页也走浏览器**（取数阶梯的一次性 Chrome，`page=None` 时只剩 `fresh` 这一层），
  和别处访问出版商页面同一套：镜像在 DDoS-Guard / Cloudflare 后面，裸请求多半只换回
  一张挡板页。默认**有头**（`DP_SCIHUB_HEADLESS=1` 可改），`DP_SCIHUB_MIRRORS`
  覆盖镜像列表
- ⚠️ **默认顺序是 `.st` → `.se` → `.ru`，`.st` 排第一是实测结果**（用户报告：
  这里访问不到 `.se`）。镜像顺序不是审美问题 —— 一个连不上的镜像照样要付一次
  Chrome 启动 + 整个挑战预算，才能报出「什么都没有」
- ⚠️ **「镜像答复了」和「镜像有这篇」是两个答案**，日志分别打印：前者是「换下一个镜像」，
  后者是「这篇不在 Sci-Hub 上，再试也没用」。镜像之间不共享同一份库，所以后者也照常
  试下一个
- ⚠️ **PDF 地址取「保存按钮」优先于查看器**：按钮的 `location.href` 带
  `?download=true`，服务器据此回 `Content-Disposition: attachment` —— 浏览器才会
  **下载**而不是用内置阅读器**渲染**（本仓那条「浏览器会显示的文件不触发 download 事件」
  同一个坑）。查看器的 `<embed id="pdf">` 作次选，锚点再次之
- ⚠️ 地址有**三种写法**要归一：协议相对（`//zero.sci-hub.st/…`）、站内相对、
  以及带 PDF.js 视图参数的 `#navpanes=0&view=FitH` 片段（片段要剥掉）
- 📌 **标题只在 Crossref 没给时才用 Sci-Hub 补**（`complete_scihub_title`）：
  目录名的原料是标题，缺了就退化成 `0000--paper`，而镜像页上印着出版商自己的引用串
  （`作者 (年). 标题. 刊名…`）。Crossref 是记录，这只是补空
- ⚠️ **拿不到就返回 None，绝不回落到出版商页面**：`--scihub` 是一条明确的指令，
  静默改道会让产出说不清自己是从哪来的

#### 「Are you a robot?」那一页：要点那个 `No`（用户报告）

镜像前面是 **DDoS-Guard**，连着问几次之后它不给文章页，而是给自己的问句页
（`<title>Sci-Hub: are you are robot?</title>`，body 只有 19 个字）。

- 📌 **页面上只有一个圆圈 `<div class="answer" onclick="check()">No</div>`**。
  点下去启动的是 **Altcha**（`/captcha/challenge/<id>`）—— 一道**在页面里算
  SHA-256 的工作量证明**，算完 POST 到 `/captcha/solution/<id>`，成功就
  `location.reload()`。**工作量证明不需要人，只有那一下点击需要** ——
  而点击是能写的（`el.click()` 就触发 `onclick`，不必是受信任点击）
- ⚠️ **本仓的挑战点击机器对它完全无效**：这页上**没有 Turnstile 框**，
  `_CHALLENGE_DOM_JS` 找不到任何东西可点，于是预载把整个预算等满、
  报一句「挑战未通过」—— 而真相是「有一个 `No` 等着点」。所以这一页由
  `scihub.looks_like_robot_question()` 单独认、`_answer_robot_question()` 单独点
- 📌 **因此镜像页不走 `fetch_html_via_ladder`**（本仓取页面的常规路）：阶梯只交回
  markup，而这里**必须留着那个 tab 去点一下**。所以直接驱动阶梯最底层那个一次性
  Chrome（`open_url_in_fresh_chrome(want_html=True)`），用它 `result['ws_url']`
  发两条 CDP：点 `No`，然后每 2 秒读一次 `outerHTML` 等重载
- 📌 **镜像页的超时刻意给得短（25s）**：一次性 Chrome 自己的通过判据是
  「DOI 出现在响应里」或「body > 5000 字」，而 Sci-Hub 的页面**两条都不满足**
  （body 117 字），所以默认预算只是在推迟读那份早就到手的 HTML
- ✅ 实测 `10.1103/PhysRev.47.777`（镜像正在发问句页）：
  `🤖 镜像先问「Are you a robot?」` → `🖱️ 点了 'No'` →
  `✓ 已通过机器人问句（31,267 字符）` → `✓ PDF: …/einstein1935.pdf` →
  `paper.pdf` 264,355 字节（APS 1935 年那篇，pdfinfo 的 Title/Author 对得上）

#### ❌ 镜像会把文章交给**另一个站**：sci-net.xyz（用户报告）

实测 `10.1086/112164`：`sci-hub.st/{doi}` 点掉机器人问句之后，**落在
`https://sci-net.xyz/10.1086/112164`** —— 一个 4,487 字节、结构不同的页面
（`div.pdf > iframe[src]` 装着 PDF，没有 `citation_pdf_url`、没有 `.download`
锚点、整页一个 "Sci-Hub" 都不写，它叫 **Sci-Net**）。症状是
`⊘ 这个镜像没答出可用页面`，**三个镜像全军覆没**，而页面明明是对的。

三层叠在一起，缺一层都还是拿不到：

- ❌ **`_is_scihub_page` 要求 HTML 里有 "sci-hub"** —— 于是一个好页面被报成
  「这个镜像不可用」，而那句话看着跟「这篇不在 Sci-Hub 上」一模一样。
  判据加上 `sci-net` / `scinet`
- ❌ **第二道、也是最隐蔽的一道：`html_looks_like_bot_challenge` 把它判成挡板页**。
  它最后那条弱判据是「页面 < 5000 字节 **且**含 `verify|challenge|captcha|robot|bot`
  之一」，**而且是子串匹配** —— sci-net 的内联 CSS 里写着 `margin-bottom`，
  **"bot" 在 "bottom" 里**。改成**词边界**匹配，与本仓早就记过的
  `url_looks_like_bot_challenge`（`challenges-in-tokamak-control` 那条）同一个教训。
  ⚠️ 词表**一个词都没加**：我一度顺手加了 `verification`，而它会把
  "Verification of a laser model" 这种标题判成挡板页 —— 已去掉
- ❌ **第三道：PDF 地址是根相对的 `/storage/…/x.pdf`**，拿**请求的** URL 做 base
  会得到 `sci-hub.st/storage/…` —— 一个哪里都不存在的 URL，而下载层只会说
  「没拿到文件」（与 `urljoin` 那条同源：base 错了，`urljoin` 也救不了）。
  现在读 tab 自己的 `location.href` 当 base，Referer 也用它
- ⚠️ **`ws_url` 在这条路上通常是 None**：一次性 Chrome 的通过判据是「DOI 在响应里」
  或「body > 5000 字」，而 Sci-Hub/Sci-Net 的页面两条都不满足（body ~100 字），
  走的是超时路径 —— 那个路径返回的 dict 里 `ws_url=None`，而 tab 其实好好地
  加载着。所以 `_tab_url` 像 `fetch_page_html_via_cdp` 一样**按端口去问 tab**
- ✅ 实测同一条 DOI：`↪ 落在 https://sci-net.xyz/10.1086/112164` →
  `✓ PDF: https://sci-net.xyz/storage/2024/…/A-numerical-approach-….pdf` →
  `paper.pdf` **1.17 MB**（1977 年 *The Astronomical Journal*，pdfinfo 对得上），
  目录 `1977--A numerical approach to the testing of the fission hypothesis`

#### ❌ 顺带修掉：没有浏览器时 `tab` 层会把整条阶梯堵死

`--scihub` 第一次跑就卡在这里：`⚠️ 无可用浏览器上下文，无法回退导航下载`
**连报 5 次、每次隔 90 秒**，而 `fresh` 那层一次都没被调用。

- 📌 成因：`download_pdf` 只在 `ladder[0] == 'fresh'` 时才走一次性 Chrome，而默认
  阶梯是 `('tab','fresh','referer')`；`page` 和 `context` 都是 None 时它走到那句
  「没有浏览器上下文」就 `return None` —— **于是有头的 `pdf_link` 直连模式一次
  下载都发不出去**，哪怕那条路径的注释写着它本来就打算只起一次性 Chrome
- 📌 **没有浏览器时 `tab` 不是「排第一」而是「根本不存在」**：现在把这一层
  **摘掉**（`ladder = tuple(t for t in ladder if t != 'tab')` 并打印新顺序），
  而不是拿它否掉后面两层。✅ 实测改后 `↪ 没有浏览器上下文，跳过 tab 层 →
  fresh/referer` → 一次性 Chrome 首轮就触发下载
- ⚠️ 这个毛病**不是 Sci-Hub 带来的**，`--json` 给 `pdf_link` 且出版商不在无头名单里
  （APS、SPIE、IOP、ScienceDirect…）时一直是这样
- ⚠️ 另一处同样怪它：**PDF 地址的相对路径要用 `urljoin`，不要自己拼**。第一版
  把 `/storage/…/einstein1935.pdf` 的开头斜杠剥掉再接在页面路径后面，得到
  `sci-hub.st/10.1103/PhysRev.47.777/storage/…` —— 一个哪里都不存在的 URL，
  而下载层只会报「没拿到文件」。根相对和路径相对是两件事，`urljoin` 本来就分得清

## 常见提取陷阱

编写或修改 publisher handler 时注意：

- **图注必须有公式** — 图注 `<p>` 必须走公式转换管道（`_convert_iop_paragraph_to_md`），不能 `get_text()`
- **表格单元格必须有公式** — `<td>`/`<th>` 需走 `_process_table_cell`（IOP）或对应转换，不能 `get_text()`
- **去重** — IOP 图注的 `<p>` 内已包含 `**Fig. N:**`，需用 `re.sub(r'^\*\*Fig\.?\s*\d+[.:]\*\*\s*', '', caption)` 去重
- **不要手动拼接 HTML** — 始终用 BeautifulSoup 解析后操作

## 可复用函数

`html_to_md_converter.py` 中的函数可独立调用：
- `convert_html_to_markdown(html)` — HTML→MD（pandoc，含 MathJax 公式）
- `cleanup_markdown(md)` — 清理 LaTeX 不兼容命令、HTML 实体
- `mathml_to_latex_pandoc(mathml)` — MathML→LaTeX

`publisher/wildcard.py` 中的共享工具：
- `find_generic_article_body(soup)` — 正文容器查找
- `extract_abstract_with_fallbacks(soup)` — 摘要提取
- `format_as_bibtex(parts)` — BibTeX 格式化
- `convert_html_fragment_to_markdown(html)` — HTML→MD+公式还原

## 支持的 Publisher

| DOI 前缀 | Handler | 浏览器 | 覆盖范围 |
|---|---|---|---|
| `10.1038` | NatureHandler | 无头 | 完整 |
| `10.1103` | APSHandler | 有头 | 完整 |
| `10.1063` | AIPHandler | 无头 | 完整（含 Physics Today，另一套 CMS，见下）|
| `10.1088` | IOPHandler | 有头 | 完整 |
| `10.1017` | CambridgeHandler | 无头 | 完整 |
| `10.1093` | OupHandler | 无头 | 完整 |
| `10.1145` | ACMHandler | **有头** | 完整（开放获取有正文，gated 的只有摘要）|
| `10.1073` / pnas.org | PNASHandler | 有头 | 完整（复用 ACM 那套 Atypon 遍历）|
| `10.7498` / iphy.ac.cn | IPhyHandler | 无头 | 完整（正文来自单独的 XHR）|
| `10.1080` / tandfonline.com | TandFHandler | 有头 | 完整（表格取页面的 Download CSV）— 见下 |
| `10.3367` / ufn.ru | UFNHandler | 无头 | **abstract-only**（俄英双版）— 见下 |
| `10.1109` | IEEEHandler | 有头 | 完整（REST 接口） |
| `10.1021` | ACSHandler | 有头 | 完整 |
| `10.1002` | WileyHandler | 有头 | 完整 |
| `10.1117` / spiedigitallibrary.org | SPIEHandler | 有头 | 完整 |
| `10.3788` / researching.cn | ResearchingHandler | 有头 | 完整 |
| `10.1086` / journals.uchicago.edu | UChicagoHandler | **有头** | 完整（继承 ACM 的 Atypon 遍历）|
| `10.1142` / worldscientific.com | WorldScientificHandler | **有头** | 完整（Atypon 旧皮肤，继承 ACMHandler）|
| `10.1051` / aanda.org 等 | EDPHandler | **有头** | 完整（表格与高清图在各自的独立页面上）|
| opticsjournal.net | OpticsJournalHandler | 有头 | 完整（无补充材料） |
| jstage.jst.go.jp | JStageHandler | 无头 | abstract + 参考文献 + PDF |
| journals.rcsi.science | RCSIHandler | 无头 | metadata + PDF（页面没有正文）|
| jstage.jst.go.jp | JStageHandler | 无头 | **abstract + PDF** — 见下 |

### APS 的四个教训（2026-09-20，另一台机器的实跑日志）

- ⚠️ **PDF 链接必须用页面 URL 里的 DOI 拼**：APS 路径大小写敏感。DOI 列表给
  `10.1103/physreva.79.020103`，拼出的 `/pra/pdf/10.1103/physreva.79.020103` 不是文章；
  而页面停在 `/pra/abstract/10.1103/PhysRevA.79.020103`。`_url_doi()` 就是干这个的
  （`_fetch_fulltext_json` 一直在用），`extract_all` 的兜底漏了它 —— 同一份日志里
  补充材料链接是对的，因为那条从 URL 生成
- ❌ **APS 自带的那套旧监听器已删**（`core/network_capture`，Nature 仍在用）。它每条响应
  打一行 `[200] …`、**把看到的每个 HTML 文档写进论文目录**（一次被挑战的运行留下
  4 个 0.25 MB 的 Cloudflare 挑战页），拿不到数据时还会自己再导航一次。现在统一用
  主流程那份捕获
- 📌 **补充材料先看捕获，捕获里没有就主动问一次接口**（见下文 APS 一节「捕获里没有不等于没有」）
- ⚠️ **预载不要在 widget 还没渲染出来时就判失败**。实测那台机器：预载 60 秒里状态行
  只有一条 `title='Just a moment...' iframes=0`，**Turnstile 根本还没出现**，三次兜底
  点击点在 `.main-content` 的空白处；随后 Playwright 那轮找到了真的 300×65 iframe，
  点一次就过。现在「检测到挑战且到点时仍停在挑战页」会再等一轮
  （`DP_CHALLENGE_EXTRA_WAIT`，默认与超时等长，**只延长一次**）

### access 判定（handler 可选返回，缺省 True）

handler 若能从页面上看出出版商拒绝了这篇文章，就在 `extract_all()` 的返回里带上
`access: False`。主流程随即跳过 **PDF、图片、补充材料、Markdown**，只保留 `html/`
和 `crossref.json` —— 这些资源受同一道权限闸门管辖，继续下去只会烧光重试预算，
最后仍是 404 或被重定向回落地页。

- ⚠️ **看不出来就别返回这个键**。缺省 True 的代价是白下一次；错误的 `False` 会
  **静默跳过一篇本来能拿到的文章**，日志里还看不出异常
- **Science**：读 `data-article-access`。**只在等于 `"no"` 时判无权限**（否定式，
  不是白名单）—— 实测取值还有 `"free"`、`"full"`，而 2017 年那篇存档**根本没有这个
  属性**。写成白名单的话，Science 日后新增一个取值就会让整批文章被静默跳过
- ❌ **ScienceDirect 的判定已默认停用**（`DP_SD_ACCESS_CHECK=1` 才开）。原判据是读
  `div.content-meta-access-label`，`Abstract only`、`No access`、**或该元素不存在**
  都判无权限 —— 坏就坏在最后那一条：实测 `10.1016/j.rinp.2021.104097`（用户确有
  访问权限）被判成无权限。⚠️ **成因不是"标签藏在选择器够不到的地方"**（我最初这么
  写过，是猜的）：抓下来的两份 HTML 里，`content-meta-access-label` 与
  `content-meta-labels` **出现次数都是 0** —— 原始响应里没有，渲染后 DOM 里也没有，
  连侧栏推荐那些同类名的 `<span>` 都没有。这一篇根本就没有 access 标签元素，
  而检测器把"没有标签"直接当成了"没有权限"。（存档是某一时刻的快照，不能排除标签
  在更晚阶段才注入，但至少在 handler 读取的那一刻它不存在。）
  而 `access: False` 会连 PDF、图片、补充材料、Markdown 一起跳过，**日志里看不出
  异常**，等于静默丢掉一篇本来拿得到的文章
- 📌 处理方式是**不返回这个键**，而不是返回 True：契约里「看不出来就别返回」正是
  为此而设，主流程 `extraction_result.get('access', True)` 读到缺键即当作有权限。
  检测代码保留在 `_access_opinion` / `detect_access_from_html` 里，将来修好再开
- ⚠️ **ScienceDirect 必须限定标签名和容器**，不能用裸的 `.content-meta-access-label`：
  「推荐文章」侧栏里每条推荐都带一个**同类名的 `<span>`**，显示的是**别人文章**的权限。
  实测一份存档页有 5 处命中 —— 本文 1 个 `<div>`、邻居 4 个 `<span>`，其中两个写着
  "Open access"。用裸类名去取，一篇无权限的文章只要侧栏推荐了开放获取论文就会被
  判成有权限

### 删掉的死配置：`USE_CHROME_MODE` / `HEADLESS`

两个都**没有任何代码读取** —— 只是被定义、被打印。而每次运行都会打出来的那行
`- Chrome模式: persistent` 还在说反话：它的说明是「persistent = 复用现有 profile」，
可抓取 profile 是**每篇论文先删再建**的（`prepare_profile_dir`），从不复用。
`HEADLESS` 同理：有头/无头由 Phase 0 按出版商和预检结果自己判
（`HEADLESS_ACCESSIBLE_PUBLISHERS` / `--force-headed`），环境变量插不上手。

📌 **一个打印出来、看着像在生效、实际谁都不读的开关，比没有更糟** —— 它会让人
据此调参、据此解释现象。

### SPIE 正文 API：族只问一次，`hasAccess` 就是结论

❌ **旧行为是三连撞**：判定出的族先试，失败就把另外两个族也 POST 一遍。理由曾是
「问错族不报错，只回 hasAccess=False 的空壳，看着像没权限」—— 但**页面已经说了是
哪个族**，第二三次只是在重问一个已有答案的问题，而对象是本仓最严的 Imperva。

实测 `10.1117/12.209459`（1994 年的会议论文，只有 PDF 版）：捕获里已经是
`hasAccess=True` 且**没有 `fullTextHtml`**，旧代码把它读成"族判错了吧"，又发了
两次 POST，最后三条日志都在说没有正文。

现在：

| 响应 | 处理 |
|---|---|
| `hasAccess=True` + 有 `fullTextHtml` | 用它 |
| `hasAccess=True` + **没有** `fullTextHtml` | **这篇没有 HTML 正文**，收工 |
| `hasAccess=False` | 没有正文权限，收工 |
| **没收到响应**（超时/网络波动/异常） | **只有这一种才重试**，`FULLTEXT_TRIES=3` |

- ⚠️ **关键在于把"服务器说没有"和"根本没连上"分开**。`_post_fulltext` 原来两种都
  返回 `''`，长得一模一样 —— 那正是旧循环敢继续撞下两个族的原因。现在没响应返回
  `None`，收到就返回 payload，重试条件才写得对
- 📌 **捕获里若已有结论就一次都不发**。实测该篇：`↪ 请求正文 API` **0 次**
  （旧代码 3 次），PDF 727,866 字节照常拿到
- 📌 「SPIE 说这里没有正文」也落盘成 `fulltexthtml.json`（125 字节）——
  产出目录应该能离线说明**为什么**没有正文，而不是留一片空白

### SPIE 的补充材料

- ❌ 旧注释写着「没见过带补充材料的 SPIE 文章」，**已被 `10.1117/1.APN.4.3.036004` 推翻**
- 📌 **补充材料有自己的 DOI：文章 DOI + `.sNN`**，正文里这样引用：
  `<a target="xrefwindow" href="https://doi.org/10.1117/1.APN.4.3.036004.s01">Supplementary Material</a>`
  实测这篇引用了 **3 次**（都指向同一个 `.s01`），而 **landing page 里 `supplemental`
  出现 0 次** —— 所以判据是 `.sNN` 后缀，不是链接文字（文字受语言和措辞影响）
- ⚠️ **必须限定是本文的**：`supp_doi.startswith(本文DOI + '.s')`。参考文献里若引用了别人
  论文的 `.sNN`，不加这条就会把别人的补充材料当成我们的下下来
- ⚠️ 同一份文件正文里引用多次，**要去重**
- 📌 另有 `/api/{family}/article/supplemental` 端点，**页面加载时自己会调**。实测
  `10.1117/12.3071462` 预载成功那次捕到了，`supplemental.json` 正常落盘：
  `{"hasAccess":true,"data":{"urlId":"…","supplementalFiles":[]}}`
- ❌ **我一度以为"从没捕到过"，那是错的** —— 那几次的预载都被 Imperva 拦下走了
  Fallback，而 **Fallback 的 `result["responses"]` 当时被直接丢弃**（`absorb_cdp`
  只在第一次预载那个分支里调用）。所以不是页面没发，是我们没收。已修
- ⚠️ 条目在 `data.supplementalFiles`（**不是** `data` 本身、也不是 `data.items`）。
  实测形状（`10.1117/1.APN.4.3.036004`）：

  ```json
  {"fileNameRemote": "APN_4_3_036004_ds001.pdf",
   "url": "/journals/supplementalcontent/10.1117//1.APN.4.3.036004/APN_4_3_036004_ds001.pdf",
   "sequence": 1, "title": null, "abstract": null,
   "doi": "10.1117/1.APN.4.3.036004.s01"}
  ```

  条目里的 `doi` **就是正文链接里的那个 `.s01`** —— 两条路找的是同一份文件
  （都是 453,957 字节、PDF 1.7、5 页），但 API 这条给的是**出版商自己的文件名**
  （`APN_4_3_036004_ds001.pdf`，而不是从 DOI 推的 `1.APN.4.3.036004.s01.pdf`），
  所以优先用它。没有文件的文章回一个**空列表**，那是答案不是落空
- 📌 **SPIE 有两种补充材料，可以同时存在**：正文里的 `.sNN` DOI，以及**会议海报**
- **海报的判据在 landing page 的内嵌 JSON：`"hasPoster":true`**。36 篇存档零例外 ——
  26 篇会议论文是 `false`、2 篇是 `true`（`12.3071462`、`12.2668643`）、4 篇期刊论文
  **根本没有这个字段**（期刊没有海报）。**绝不能靠"撞一下看有没有"**来判断
- ⚠️ **这个标记只在原始响应里**：`page_raw.html` 有 `hasPoster":true`×1、
  `ViewPoster?urlId=`×2，而 SPIE 的 `landing` 一直读 `page.content()` ——
  这个功能本会**静默失效**。已把 `landing`、`extract_metadata`、`get_pdf_url`
  全改成 `get_page_html()`，SPIE 现在零 `page.content()`
- 下载链接优先取页面自己给的 `/proceedings/ViewPoster?urlId=<doi>&download=true`
  （`DownloadPoster` 在所有存档里出现 **0 次**，虽然它也能下），取不到才按 DOI 构造
- ⚠️ **SPIE 的 `convert_to_markdown` 原本没有补充材料段**（它以前没有补充材料）。
  文件下到磁盘、md 里却不提，等于"下了没人知道"。补上了，且**只在真有内容时才输出标题**
- ✅ 端到端实测：`✓ 补充材料（正文中的 .sNN DOI）: 1 个` →
  `supplemental--1.APN.4.3.036004.s01.pdf`，453,957 字节、PDF 1.7、5 页；
  md 里三处引用都渲染成了指向该 DOI 的链接。海报：`10.1117/12.3071462` →
  `supplemental--10.1117_12.3071462_poster.pdf`，750,717 字节、PDF 1.5、1 页，
  md 里有 `## Supplemental Material` 段

### J-STAGE（`jstage.jst.go.jp`，日本各学会期刊）

**abstract + PDF only.** 目前见到的每篇都只有抄録和 PDF，出版商不提供正文，
所以没有正文/图片/补充材料提取，接口留空而不是猜。

- ⚠️ **只按域名路由，绝不按 DOI 前缀**：J-STAGE 托管几百个学会，各自前缀不同
  （レーザー研究是 `10.2184`，别家另有），列前缀迟早漏且会错
- 📌 **同一篇有日/英两个页面，而且不是同一条记录的翻译**：
  `doi.org/{doi}` 落到 `…/_article/-char/ja` 还是 `/-char/en` 取决于浏览器，
  两页各有自己的标题和作者写法：

  | | `meta[title]` | `meta[authors]` |
  |---|---|---|
  | `-char/ja` | 高強度レーザーパルスによる非線形Compton 散乱の モンテカルロ法 | 瀬戸 慧大 |
  | `-char/en` | Monte Carlo Method for Nonlinear Compton Scattering … | Keita SETO |

- ⚠️ **`citation_*` 两页完全相同、而且永远是日语** —— 所以英文标题**不可能**从
  `citation_title` 拿到，必须真的去访问另一个语言的页面。语言相关的值一律取
  `meta[name=title]` / `meta[name=authors]`，不取 `citation_*`
- ⚠️ **作者列表优先取 DOM**（`div.global-authors-name-tags a.customTooltip`，
  一个作者一个锚点），`meta[authors]` 只作兜底：它把所有作者塞在一个字符串里，
  而多作者时的分隔符尚无样本，拆分就是在猜
- 两份 HTML 都落盘（`page_ja.html` / `page_en.html`）—— 每份都有对方没有的东西
- **PDF 从落地 URL 构造**：`_article` → `_pdf`，`/-char/...` 全部丢掉。⚠️ 不能拿 DOI 拼
  —— 路径里是期刊自己的卷/页标识（`/article/lsj/51/5/51_337/`），`10.2184/lsj.51.5_337`
  推不出来
- 产出：`metadata['title']` 是**「日语 English」合并串**（metadata.json 检索两种语言都
  命中）、`authors` 是 `["瀬戸 慧大", "Keita SETO"]`；而**目录名只用日语标题** ——
  靠新增的 `metadata['_dir_title']`，`organize_paper_output` 优先读它
- md 里**不输出 `## Article Text` 空段**：空标题看着像提取失败，而这里是出版商本来
  就没有正文。`fulltext_data` 返回 `''`，所以也不会生成 `page.html`
- 引用文献**原样照抄** `citation_reference`（「1）」编号、中日英混排都保留），只进
  `paper.md`；`metadata.json` 不写 references（`crossref.json` 里有 Crossref 自己那份）
- ✅ 实测 `10.2184/lsj.51.5_337`：目录 `2023--高強度レーザー…`、PDF 0.88 MB、
  md 114 行、40 条引用文献、抄録 450 字符、无头直连零挑战

### 找回预载页面：`targetId` 匹配是假的，只能按 URL

预载在 Playwright 连接**之前**打开文章页，之后要在 Playwright 的 pages 里把那个
tab 找回来。原先有三条路，**只有第三条真能用**：

- ❌ **按 CDP `targetId`**（曾被注释称为"精确、与 URL 无关、适用于任何 publisher"）
  —— **实测两组 id 毫不相交**。同一浏览器、同一时刻、同一个 J-STAGE 页面：

  ```
  Chrome /json（= 预载的 ws_url 末段）  D77BDB56D0CEDB5ABC2E3EF2438BE303
  Playwright 会话里 Target.getTargetInfo  2CA3FA09A46E6AAD4567ACD33E2260E6
  ```

  三次枚举全部不命中。函数已删除。⚠️ 我曾以"Playwright 还没枚举到 tab"解释它偶发
  落空并加了 3 次重试 —— **那是猜的，且重试在重复一个不可能成功的比较**。
  浏览器级会话（`new_browser_cdp_session` + `Target.getTargets`）确实能拿到 /json
  那套 id，但要映射回 Playwright 的 Page 仍然只能靠 URL
- ❌ **`url in pg.url`** —— `url` 是 `https://doi.org/{doi}`，而页面早已重定向。只有
  最终 URL 仍含 `doi.org/<doi>` 才可能命中，**没有出版商是这样**
- ✅ **按 URL**（`_pick_page_by_url`）：**精确 URL 优先**（容忍尾斜杠），其次
  **URL 里含 DOI**（IOP/Optica 这类有效；J-STAGE 用 `lsj/49/6/49_349`、
  ScienceDirect 用 PII，都不含 DOI）。精确 URL 来自
  `PageCapture.article_url()` —— 捕获里那份文章响应自己的 URL
- ❌ **不做 host 兜底**：`want_host` 取自 `landed_url or url`，唯一能走到它的情形是
  `landed_url` 为空 —— 那时 host 是 `doi.org`，不可达。⚠️ 我一度用"它会选中上一篇
  的残留 tab"为它的删除辩护，**那个实测来自被探针污染的浏览器**；生产是一篇一个
  Chrome、跑完即关，不会有别篇的 tab
- 📌 找不到页面**是安全答案**：捕获里有文章就离线继续；捕获里没有，才由
  `_pick_article_page`（逐个读页面 HTML）去认
- ✅ 实测 Optica：`✓ 按URL 完全一致选定页面: …/fulltext.cfm?uri=oe-30-1-389` →
  `✓ 找到预载页面，直接复用`，`paper.md` md5 `7d3143c4` 不变

⚠️ **探针不要占用主端口**：我的探针用 `launch_chrome(headless=True)` 在 9222 上留了
一个**无头** Chrome，随后主流程（本该有头）复用了那个端口，于是以无头身份撞上
Optica 的 Radware —— 拦截页 URL 的 `sst=` 参数里明写着 `HeadlessChrome/152.0.0.0`，
产出降级成 `2021--Optica Article`。调试脚本请换 `CHROME_DEBUG_PORT`。

### 无头判据：先看 Crossref 的 `link` 域名，再退回 publisher 名

`_crossref_headless_publisher()` 原来只按 **Crossref 的 publisher 名**做词边界匹配。

- ❌ **平台托管多个出版社时，这个判据必然失效**：Crossref 记的是**出版社**而不是
  **平台**。J-STAGE 上是 `Laser Society of Japan`（几百个学会，列不完），
  `10.2184/lsj.49.6_349` 因此永远匹配不上 —— 而它的
  `message.link[0].URL`（`https://www.jstage.jst.go.jp/…/_pdf`）直接说明文章住在哪。
  Springer、Wiley 是同一种形状
- 📌 现在的顺序：**① `link` 第一条的域名**，交给 `detect_publisher_from_url`
  （与落地之后用的是同一个检测器，两处不会漂）；**② 没有 link 或域名未知**时才看
  publisher 名
- ⚠️ **link 认出一个"已知但不在无头名单里"的出版商时直接返回 None，不回退看名字** ——
  那是一个**答案**（该用有头），回退会让更模糊的名字匹配推翻更可靠的域名判断
- ⚠️ 名字那条路**保留词边界**：`oup` 不能在 "Optica Publishing **Group**" 里误命中
- ⚠️ **日志要说清是哪个来源决定的**。改完后那句还在打印
  `根据Crossref publisher 'laser society of japan' 判断出版商为 JSTAGE` ——
  一个**不可能**得出该结论的输入。credit 错了输入的日志，会让错误判断一直隐形
- ✅ 实测六种输入：J-STAGE(link) → `jstage`；Optica(link) → None（正确，它要有头）；
  Nature(link) → `nature`；无 link 名字命中 → `oup`；无 link 名字不中 → None；
  link 域名未知 → 回退名字 → `oup`。端到端：J-STAGE 从有头变 **🟢 无头直连**，
  AIP 仍无头（367 行、12 图不变），Optica 仍有头（md5 `7d3143c4` 不变）

### ⚠️ `metadata.json` 的 title/year 改为 handler 优先

`save_metadata_json` 原来是 `s2_data.get('title') or metadata.get('title')`
（Crossref 优先），而 `organize_paper_output` 一直是 handler 优先 —— 于是**目录名和
metadata.json 可能对同一篇论文给出不同的标题**。J-STAGE 正是被它咬到：handler 特意
拼出的「日语 English」被 Crossref 的英文标题静默顶掉。两处现已统一为 handler 优先。

⚠️ 影响面**超出 J-STAGE**：其它出版商的 `metadata.json` 里 title/year 以前取 Crossref、
现在取页面。实测 Optica `10.1364/OE.444043` 的 title/year 不变、`paper.md` md5 也不变。

### researching.cn（中国激光杂志社，`10.3788`）

- `doi.org/10.3788/...` 就跳到这里。Photonics Insights 等与 SPIE 联合出版的，
  SPIE 上还有一份镜像 —— 想要 SPIE 版就在 `--json` 里传 `link`（见 examples/spie.json）
- ⚠️ **路由顺序**：SPIE 那份的 URL 路径里**含 `10.3788`**，所以域名判断必须排在
  DOI 判断前面，否则 SPIE 链接会被抢回 researching
- ⚠️ 图片是**懒加载**：`src` 是 `loading.gif`，真实地址在 `lay-src`
- ⚠️ **整页没有任何 `<h*>` 标签**：章节标题是 `p.text_index`，形如
  "2.1.1 Physics origin"，层级只能从编号推
- 正文根是 `div.text_area`（`div#mainView` 还包着站点导航和页脚）
- 关键词是一串**没有分隔符的 `<a>`**，按文本切会连成一坨
- ⚠️ `p.figure` 是**所有 float 的图注**（图和表共用）。图注跟在 `p.text_pic` 后面，
  由 `_render_figure` 一起输出；**表格没有 `p.text_pic`**，无脑丢掉 `p.figure`
  会把表标题（"Table 1. Summary of..."）吞掉而表格本身照常渲染。靠前一个兄弟
  节点区分（见 `_render_float_caption`）
- 表格的图注在**表格后面**，这是原页面顺序，不调整
- 有的文章页面里确实**没有 `<table>` 元素**（表格在原网页就没渲染），
  那就尊重原页面，不重建

### opticsjournal.net（中国光学期刊网，中文刊）

- 中国激光杂志社的**另一个站点**，登的是中文刊（中国激光、光学学报……）。
  `10.3788` 的 DOI 解析到 researching.cn，**不解析到这里**，所以只能按域名路由，
  域名判断必须排在 `10.3788` 的 DOI 判断前面
- 整页服务端渲染，元数据全在 `citation_*`；PDF 就是 `citation_pdf_url`
  （`/Articles/GetArticlePDF/<id>`）。注意 `citation_doi` 写成 `doi:10.3788/...`，要剥前缀
- ⚠️ **两个摘要**：`div.abstract-cn` 有两块，标题分别是「摘要」和「Abstract」，
  `dc.description` 只有中文那份。英文那份用 **`<title>` 当小标题**
  （Significance / Progress / Conclusions and Prospects），拍平就丢了结构
- ⚠️ 中文摘要块里混着**语音播报组件** —— `<audio>` 的降级文本「您的浏览器不支持 audio 元素」
  和「AI语音播报」链接，不滤掉就成了摘要开头两行
- 正文根是 `div.fullText-con`，章节是 `h2`，编号和标题之间是**表意空格 U+3000**
  （"1　引言"）。层级只能从编号推——所有章节都是 `h2`
- 图是 `div.ArticleFigure-list`，⚠️ **懒加载**：`src` 是 `/NV_LEGCY/images/` 的占位图，
  真实地址在 `data-src`
- 表是 `div.tableDirectory`，⚠️ **表格嵌套**：`div.tableDiv` 里是 `table#topTable`，
  它唯一的单元格里才是真表格。渲染外层会得到一个 1×1 的格子，整张表拍平在里面
- 图和表都有**两个 `<h4>` 图注**（中文「图 1. 」/「表 1. 」+ 英文「Fig. 1. 」/「Table 1. 」），
  两份都留——英文那份常带中文压缩掉的细节
- 公式是 MathML（`<disp-formula>` 和行内 `<math>`），没有 annotation，走 pandoc
- ⚠️ **章节标题写成 `<p><h2>1　引言</h2></p>`**，又是一处无效标记。HTML5 规定 `<h2>`
  会先把未闭合的 `<p>` 关掉，所以浏览器和 lxml 看到的 h2 是段落的**兄弟**，而
  `html.parser` 把它留在 `<p>` 里 —— 实测 `10.3788/CJL231490` 的 **5 个章节标题
  全部退化成正文**，整篇没有一个 `##`。正文和图片都改用
  `wildcard.parse_article_html()`（两处必须用同一种解析，否则文档顺序会漂）
- 📌 **这家的 publisher token 在主流程里是 `researching` 而不是 `opticsjournal`**：
  判定发生在重定向落地**之前**，按 `doi.org/10.3788` 猜。两个 token 现在都在
  `RAW_HTML_PUBLISHERS` 里，所以行为一致；但拿它做别的判断前要知道这件事
- 目前没见过带补充材料的文章，`get_supplemental_url()` 返回 None

### SPIE (`10.1117`、spiedigitallibrary.org)

- landing page 只有元数据（`citation_*` + `ld+json`），正文在
  `/api/{family}/article/fulltexthtml`（POST，body `{"urlId": "<doi>"}`，DOI 不分大小写）。
  响应存 `fulltexthtml.json`
- 📌 **这个请求页面自己会发，不必我们再发一次**。实测 `10.1117/1.OE.64.11.115106`：
  预载 sink 里有 `POST /api/journals/article/fulltexthtml` 200、**118,628 字符**，
  而 handler 随后又请求了同一个资源。预载发生在 Playwright 连接**之前**、handler 的
  POST 在**之后**，所以那条必定是页面自己发的。现在 `fetch_fulltext_html()` 先查捕获，
  命中就用（照常落 `fulltexthtml.json`），只有解析失败 / `hasAccess=False` / 捕获为空
  才回落到主动 POST，并打印原因
- ⚠️ 这条对 SPIE 尤其值钱：它跑 **Imperva**、是本仓最严的一家，而那次
  `_post_fulltext` 是正文页上**唯一**的页面内 `fetch()`。捕获命中时，SPIE 正文页
  只剩导航和被动监听。实测复用后 `paper.md` 逐字节相同（264 行、5 图、正文 27,704 字符）
- ⚠️ 测 SPIE 用专属 profile：`CHROME_PROFILE_SOURCE_DIR=/home/zhiping/.config/google-chrome-spie`
  （`FRESH_PROFILE=0` 播种）。这与下面「SPIE 用 `FRESH_PROFILE=1`」那条不冲突 ——
  后者针对的是**日常 profile**（播种会带进 bot manager 的案底），而这个是专为 SPIE 备的
- ⚠️ **接口按内容族分三个**：`journals` / `proceedings` / `ebooks`。**问错了族不报错**，
  只回一个 `hasAccess=False` 的空壳，看着像没权限（会议论文集 `10.1117/12.x` 就踩过）。
  族名从 landing page 的 `<meta name="citation_article_type">` 读——SPIE 自己声明的；
  缺失时按 URL 路径段兜底（`/conference-proceedings-of-spie/` → proceedings）。
  **不要去解析 JS bundle**：里面那个映射的变量名（`ar`/`ir`/`lr`）每次构建都会变
- ⚠️ 正文里 **`div.fig.panel` 不都是插图** —— 行内/独立公式也用它包，且用同一个
  `FigureImages/` 目录存 jpg。带 `<h2 class="label">` 的才是真插图（本例 37 个里只有 4 个）。
  无标签的当公式图渲染，不能编号成 `Fig. N`
- ⚠️ **图注里也嵌公式图**，而真正的图片链接在 **caption 之后**（div 里最后一个链接）。
  取第一个 `FigureImages` 锚点会抓到图注里的公式 —— 必须跳过 `div.caption` 内的锚点
- 公式 jpg **不下载**，在 md 里引用远程 URL：下载键是按 panel 编号的，一个图注里有好几张
  塞不进去；而且公式图片本身没法用（要还原公式得对 PDF 做 OCR）
- 正文 API 被拒时（`hasAccess=False`）landing page 上图还在，`extract_figures_from_landing()`
  兜底。它靠 `DetailFigure-module__buttonContainer`（"Download"/"Full-size Image" 按钮）
  认图，不能直接扫 `FigureImages/` —— 那页上有 ~50 个，绝大多数是公式
- ⚠️ **必须在文章自己的页面上调这个 API**：实测在 SPIE 首页上调用没有响应，
  在文章 `.full` 页上调用返回 926 KB
- ⚠️ `10.3788` **不是 SPIE 的前缀**，是中国激光杂志社，doi.org 会跳到
  researching.cn；Photonics Insights 这类是 SPIE 联合出版的镜像。所以
  **不按 `10.3788` 路由**，要用 SPIE 版就在 `--json` 里传 `link`
- 正文里 **每个 float 都包在 `<p>` 里**（`div.fig`/`div.disp-formula`/
  `div.article-table` 的父节点都是 `<p>`），段落只按行内渲染会把公式、图片
  占位、表格全部拍平成正文
- 章节号和标题是**两个独立的 heading**（`<h2 class="label">2.1.</h2>` +
  `<h3>标题</h3>`），要合并；表格的 label 在表**外面**，接到 caption 上
- `<!-- named anchor -->` 是注释，bs4 的 Comment 是 NavigableString 子类，
  不特判会把"named anchor"当正文输出
- 图片优先 `FigureImages/`（高清），`WebImages/` 是预览

### ❌ Optica 老文章的补充材料全军覆没：少了一个 `/oe/`

用户报告 Optica 下载补充材料失败。实测 `10.1364/OE.5.000196`（1999 年，页面上
`Suppl. Mat. (7)`）：**7 个文件一个都没下来**，而且每个都要付满重试预算
（5 次 × 间隔 90 秒），整次运行因此跑不完。

- ❌ **病根是拼 URL**：表格里的 href 是 `viewmedia.cfm?uri=oe-5-10-196&seq=1`
  —— **相对于刊目录 `/oe/`**，而代码拿 `OPTICA_BASE + '/' + href` 拼，得到
  `opg.optica.org/viewmedia.cfm?...`：一个哪里都不存在的 URL，而下载层只会说
  「没拿到文件」。**根相对和路径相对是两件事**，`urljoin` 本来就分得清 ——
  现在以**落地的文章 URL**（`handler._landing_url`，退而取 `page.url`）为 base
  （与 sci-net 那条同源：base 错了，`urljoin` 也救不了）
- ⚠️ **第二层：每个 Optica 页面的页脚都链向 `https://opticapreprints.figshare.com/`**。
  `_resolve_viewmedia_link` 的兜底是「页面里**任意**一个 figshare 链接」，于是落在
  错页面时那个页脚链接被当成补充材料 —— 7 个文件全「解析」成预印本服务器首页，
  一个完全合法的 HTML 页。判据改成**必须像一条记录**（`/articles/`、`ndownloader`、
  `m9.figshare`、`10.6084`），光是域名含 figshare 不算
- 📌 **Optica 把老文章的 media 搬到了 figshare，一个文件一条记录**：
  `viewmedia.cfm?...&seq=1` 重定向到
  `figshare.com/articles/Media_1_…/4952162`。⚠️ **而那个页面对我们是
  `403 Forbidden`**（`document.title === '403 Forbidden'`、一个锚点都没有），
  所以「在 figshare 页面上找 `a[href*=ndownloader]`」永远找不到。浏览器这一步
  只用来取**记录 id**，文件清单问 figshare 的公共 API（`aip._fetch_figshare_collection`
  用的就是它）—— 它还给出出版商自己的文件名 `oe-5-10-196-m001.MOV`，而下载地址
  `ndownloader.figshare.com/files/8322332` 里什么名字都没有
- 📌 **另有一条不开浏览器的兜底**：Optica 把每条 media 记成 `{文章 DOI}.mNNN`
  （实测 `.m001`…`.m007` 命中、`.m008` 为空），按 DOI 检索即可。⚠️ 这个命名是
  **推出来的，所以要验不要信**：记录标题必须写着 `Media <n>` 才采用 ——
  一个猜出来的 DOI 恰好解析到别人的文件，比没有补充材料更糟
- ⚠️ **顺带修掉 `_detect_and_rename` 的双后缀**：它在检测类型与名字不符时一律
  **追加**后缀，于是得到 `oe-5-10-196-m002.GIF.jpg`、以及 `.MOV.mov`
  （后者只是**大小写**没按统一大小写比）。现在：大小写不敏感地比；名字里的后缀
  是我们认识的内容后缀时**替换**它并打印一行；不认识的（`.cfm`、没有后缀）
  仍然追加。📌 实测这篇里 Optica 列作 "GIF" 的 6 个文件**字节全是 JPEG** ——
  **字节说了算，标签说了不算**（同「判定看字节不看状态码」那条），而这个分歧
  值得打印出来：否则看页面和看目录的人只能自己猜谁在说谎
- ⚠️ **同一份补充材料会来两次，于是白付一整轮重试**：现代文章里它既以 figshare 的
  DOI 出现在「Supplementary Material」标题下，又以 viewmedia 行出现在表格里 ——
  实测 `10.1364/OE.444043` 因此排了 **2 个**条目，其中那条 `doi.org/10.6084/…`
  解析出的页面回 **403**，整轮重试（5 次 × 90 秒）只是为了下一个已经在手的文件。
  📌 两条路问 API 得到的是同一个下载地址，所以**按下载 URL 去重**；而
  `10.6084/m9.figshare.<id>` 里那个数字**就是 figshare 的记录 id**（实测它和
  viewmedia 那条都答出文件 52753223），所以这种链接连浏览器都不用开
- ✅ 实测 `10.1364/OE.444043`（现代版式）：补充材料 **2 → 1 个**，
  `supplemental--5521812.pdf` 1.68 MB（PDF 1.7、10 页），`paper.md` md5
  `3ff76933` 与去重前**完全相同**，244 行 / 10 图 / 3 个独立公式
- ✅ 实测同一条 DOI：`✓ 补充材料: 7 个` → 7 个全部落盘
  （`supplemental--oe-5-10-196-m001.MOV` 401,029 字节，`file` 答 Apple QuickTime；
  m002–m007 共 6 个 `.jpg`，`file` 全答 JPEG，尺寸 800×341 … 1280×457），
  md 151 行、3 图、`paper.pdf` 0.30 MB

### Wiley (`10.1002`, onlinelibrary.wiley.com)

- 服务端渲染，无正文 API。用 view-source 取源码（同 Optica），存 `source.html`
- 公式：`<annotation encoding="application/x-tex">` 里就是作者原始 LaTeX，MathJax
  一跑连 annotation 带 MathML 一起换掉 —— 所以必须用源码。没有 annotation 时
  退回 MathML→LaTeX
- PDF **不是** `citation_pdf_url`（那是阅读器），要用
  `/doi/pdfdirect/...?download=true`
- ⚠️ 这个链接必须**基于最终落地 URL 构造，不能拿原始 DOI 拼**：Wiley 会把部分 DOI
  重定向到**另一个 DOI**（`10.1002/andp.200910370` 落到
  `/doi/10.1002/andp.200952110-1106`），用原始 DOI 拼 pdfdirect 直接 404。
  `_pdfdirect_from_landing()` 取落地 URL 的路径，把 `/doi/` 后面的视图段
  （`full`/`abs`/`epdf`/`pdf`）换成 `pdfdirect` 再加 `?download=true`；
  落地 URL 不可用时才退回 DOI 拼接。落地 URL 在 `extract_all` 开头就钉住
  （`self._landing_url`），因为 handler 后面可能自己导航
- 表格有 `rowspan`（Table 2 的数据集列 rowspan=4）。按位置读单元格会让后续每行
  整体左移，表格看着正常但数值全串到错误的列 —— 必须按网格放置
- `div.article-section__table-footnotes` 是表下的 `Note:`，要跟着表格走
- 参考文献：`ul.rlist.separator` 的每个 `<li>` 去标记取文字即可
- 公式有**三种**形态，优先级：MathML annotation > 图片
  1. `<math>` 里带 `<annotation encoding="application/x-tex">` → 直接是 LaTeX
  2. 老文章（2010 年的 10.1002/cssc.201000245）没有 MathML，是预渲染 GIF
     `tex2gif-eqn-N.gif`，编号在 `span.inline-equation__label`（写作 `((1))`）
  3. **`<math>` 是空的**（De Gruyter 转到 Wiley 的刊，如 10.1515/nanoph-2021-0059），
     公式图在 `span.fallback__mathEquation` 的 `data-altimg` 里
- ⚠️ `span.fallback__mathEquation` **每个公式都有**，不能无脑当占位符删掉，也不能
  无脑当图片用 —— 旁边 `<math>` 有内容时用 LaTeX，空的时候才用图
  （见 `_needs_equation_image()`）。2、3 两种情况不抓的话整篇公式全丢
- `div.graphical-abstract` = Graphical Abstract，配图即 key_image
- 图片/公式 GIF 的编号由 `_number_assets()` **在解析前统一打到 `data-dp-asset`**：
  图片扫描和正文遍历是两次独立解析，各自计数迟早会错位（ACS 就踩过），
  从标记里读编号就不会

#### ❌ 补充材料全叫 `downloadSupplement`，而且每个文件先卡满 300 秒

用户报告 `10.1029/2008JD009811`（JGR，5 个 `.txt`）：新标签页打开后
**一直卡住不走下一步**，直到收尾才把 txt 存下来，而文件名是
`supplemental--downloadSupplement.txt` —— **5 个文件互相覆盖**。两个独立的缺陷：

- ❌ **文件名**：Wiley 的链接是
  `/action/downloadSupplement?doi=…&file=jgrd14686-sup-0001-t01.txt`，
  basename 就是端点名。现在 `_supplement_filename()` 从 `file=` 参数取出版商
  自己的文件名（URL 解码、只留最后一段 —— 参数里真写了路径的话 `/` 会被当成
  目录分隔符），条目改成 `{'url', 'filename'}`（同 T&F / iphy / AIP）。
  ⚠️ `convert_to_markdown` 的那个循环也要跟着认 dict，否则 md 里的链接变成
  一串 `{'url': …}`
- ❌ **卡住的那 300 秒**：Chrome **会显示**它能显示的一切（`text/plain`、
  图片、PDF、HTML），于是**永远不会触发 download 事件** —— 而导航已经
  committed、响应就在手上。旧代码照样等满 `DP_SUPPLEMENTAL_TIMEOUT`
  **（300s，每个文件各一次）**，然后在 `elif response` 分支里读的正是同一份
  字节。📌 **判据是「导航 committed 出了一个响应」**：真附件会用下载打断导航，
  `goto` 抛异常、`response` 是 `None` —— 那才是长等待存在的理由。有响应时
  只留 `DP_INLINE_SERVED_GRACE`（默认 5s，为「挑战页通过后才真的开始下载」留口），
  并明说是哪一种（`↪ 浏览器把它显示出来了（text/plain）` / `↪ 标签页里是网页不是文件`）
- ⚠️ 这条**不是 Wiley 专有的**：任何出版商的 `.txt`/`.csv`/图片/PDF 补充材料
  走到 `tab` 层都是这个形状。与「浏览器会播放/显示的文件用
  `Network.loadNetworkResource` 取」那条同源，只是这里连取流都不必 ——
  导航的响应本身就够
- ✅ 实测同一条 DOI：5/5 落盘且**名字各不相同**
  （`supplemental--jgrd14686-sup-0001-t01.txt` 870 B … `-0005-ta1.txt` 515 B，
  与页面上印的 870 B / 805 B / 787 B / 1.1 KB / 515 B 逐个吻合，内容是
  制表符分隔的 Table 1–4 和 A1），整段补充材料约 **2 分钟**而不是 25 分钟；
  md 392 行、20 图、`paper.pdf` 8.61 MB。⚠️ 这 5 个文件**裸请求全是 403**，
  所以回退到标签页是正常路径，不是故障

#### ❌ 老文章的补充材料是一条外链，不是 `downloadSupplement`

用户报告 `10.1002/ange.200600356`（Angewandte 2006）补充材料 0 个。页面上没有 `downloadSupplement` 链接，
"Supporting Information" 折叠区（`div.support-info__table-wrapper`，标题 `#support-information-section`）里只有一句
"available on the WWW under http://www.wiley-vch.de/contents/jc_2001/2006/z600356_s.pdf"。现在这个区域里的外链都当补充材料
（区域本来只为列文件存在），文件名取 URL 末段；md 的说明段也读这个区域，出版商的免责声明（`p.disclaimer_text`）不再印进去。
✅ `supplemental--z600356_s.pdf` 0.62 MB（PDF 1.3、5 页，request 层直接下载），md 173 行；本机 8 份 Wiley 存档离线对照只有这篇多出文件

### ACS (`10.1021`, pubs.acs.org)

- Silverchair 平台，服务端渲染，无正文 API：元数据来自 `<meta name="citation_*">`，
  正文在 `div.article-body div.content`
- **图/表/Scheme 共用 `div.fig.fig-section` 包装，但各自独立编号** —— 同一篇里
  "Figure 1" 和 "Scheme 1" 并存。图片占位符必须用**文档顺序**编号（与
  `extract_figures_from_html` 的 key 一致），用 `data-id` 里的数字会撞车
- 标签要读渲染出来的 `div.label`（"Scheme 11."），不能假定是 "Figure"
- 公式在 `span.mathFormula`；MathJax 跑过之后该 span 被清空，只剩
  `mjx-assistive-mml` 里的 MathML —— **绝不能把 assistive MathML 当噪声删掉**
- 图片全尺寸链接 = 内联图去掉 `m_` 前缀。"Download to Slide" 的 `image=` 参数
  ACS 自己都会写错（本例 Figure 2 指向一个无关的行内公式 GIF），只在 basename
  一致时才采信
- `div.fig-modal` / `div.table-modal` 是灯箱副本，会重复整段图注和脚注，要删
- 不能用「跳到下一个 h2」来切段：摘要 h2、正文、各个后置 h2 是**同级兄弟**，而
- ❌ **Visual Abstract 也是 `div.fig.fig-section`，被算进了图的槽位**（用户报告 `10.1007/s13361-016-1377-1`：md 里 Figure 1 引的是
  `js8b05306_0007.gif`，那是 Visual Abstract）。正文遍历把 `div.graphical-abstract` 删掉，而 `_iter_floats` 照数，于是
  **所有图整体错一位**（Figure N 下面是 Figure N−1 的图）。现在 `_iter_floats` 跳过 graphical-abstract 里的 float（它另作 key image 下载）。
  ⚠️ 影响面很大：本机 43 份 ACS 存档里 **30 篇**（凡带 Visual Abstract 的，主要是 pubs.acs.org 上的 JASMS 与 JACS）都错位，需重跑。
  ✅ 该篇重跑：Figure 1–6 对应 `_0001`–`_0006`，md 293 行
- ❌ **表注可以是 `div.table-wrap-foot` 里的裸 `<p>`、没有 `div.fn`**（pubs.acs.org 上的 JASMS，
  `10.1007/s13361-016-1377-1`：Table 1 怎么算出来的那段说明没进 md）。`_render_float_notes` 现在也取它们；
  本机 43 篇 ACS 离线对照：6 篇各多出表注，其余逐字节相同
  正文自己没有 h2，那样会把整篇论文丢掉。改为按标记直接删除不需要的小节

### PDF 下载顺序（有头 / 无头）

- **有头和无头现在都是 `tab` 优先**，一次性 Chrome 退到第二层
- ❌ **曾经有头是「先一次性 Chrome」，这条已被实测推翻**。当时的理由是「共享浏览器
  自打开正文页起就被 Playwright 接管，带自动化指纹」，听上去成立，方向却是反的：
  一次性 Chrome **根本没有自动化指纹**（Chrome 自己的启动导航去取页面，`_stealth_js`
  只注入 Playwright 的 context，它拿不到），可它偏偏是被拒的那一层。实测 EPL
  `10.1209/0295-5075/122/14004` 全流程：**4 次尝试里一次性 Chrome 每次都落到
  `validate.perfdrive.com`**，而最后拿到 PDF 的是**共享的 Playwright 浏览器**——全场
  最「自动化」的那一个——且**全程没有任何挑战**
- 📌 **结论：bot manager 在这里判的是「会话连续性」，不是指纹**。刚读完正文的浏览器
  要 PDF，给；一个没有历史、没有 Referer 的全新浏览器直接要 `/article/{doi}/pdf`，
  那是直取资源的爬虫形状，拦。把 `fresh` 排在前面，代价是白付 3 次失败 + 约 4.5 分钟
  重试节流才轮到 `tab`
- 无头本来就该 `tab` 优先：能无头访问到的出版商本来就没在拦我们，每篇都弹一个窗口
  就失去无头的意义了。现在两种模式的理由统一了
- ⚠️ 但**正文域名过的 Cloudflare 对 PDF 域名（如 `pdf.sciencedirectassets.com`）
  不算数**这一条仍然成立 —— 那是跨主机的 clearance 问题，与本条排序无关，
  `fresh`/`referer` 两层留着正是为它
- ⚠️ 一次性 Chrome **跟随本次运行的模式**：无头运行时它也必须无头启动
  （`headless` 一路传到 `spawn_chrome`，由 `chrome_argv` 加 `--headless=new`）。
  这条链路早先不传该参数，兜底一触发就弹窗——上面那句「失去无头的意义」是意图，
  不是当时的实现
- ⚠️ **无头浏览器也要自己的 profile**（`$CHROME_PROFILE_ROOT/headless_dir`，用
  `launch_persistent_context` 而非 `launch`）。`always_open_pdf_externally` 存在
  Preferences 里，缺了它**真实 Chrome 会把 PDF 渲染在内置阅读器里**，download 事件
  永不触发，每篇白等 30 秒再落到兜底。Playwright 自带的 Chromium 没有 PDF 阅读器，
  导航到 PDF 必然下载——所以这个缺陷在改用 `CHROME_PATH` 之前一直被掩盖着
- 补充材料没有独立浏览器路径，一直用传进去的 page/context，所以无头时本来就是无头下载
- `DP_PDF_FRESH_CHROME=0` 两种模式下都彻底禁用一次性 Chrome
- ⚠️ **下载目录的基线必须是空的**。一次性 Chrome 的下载目录由 `mkdtemp` 每次新建，
  里面出现的任何文件都属于本次下载。`bypass_cloudflare_cdp` 曾用 `os.listdir` 给
  `_dl_baseline` 播种，于是「在附着期间就落盘」的文件被当成已存在、永远不算新文件，
  循环空等到 `DP_CLOUDFLARE_TIMEOUT` 耗尽（当时 launch.sh 下是 600 秒，现默认 60）才由收尾的 5 秒
  兜底捡回来。Optica 这类**现场渲染几秒**的出版商每次都踩：实测 PDF 阶段
  **128 秒 → 6 秒**，且改为循环首轮正常检出；ScienceDirect 不受影响（点框仍 +11 秒、
  完成 +16 秒）
- ⚠️ **一次性 Chrome 的「快路径探测」必须短**。`open_url_in_fresh_chrome` 在启动浏览器后、
  附着 CDP 点验证框**之前**，先等一小段看 PDF 会不会自己落盘（`fast_path_wait_s`，默认 3 秒）。
  这个顺序不能反：下载可能在附着前就完成，而挑战流程的目录基线是附着后才取的，
  反过来会把已成功的下载误判为失败。但它**曾经是 20 秒**——对 ScienceDirect 这类必然弹框的
  出版商，文件永远不会落盘，那 20 秒纯粹是在推迟点框（其后附着还要最多 10 秒找 tab + 固定 2 秒）。
  未被挑战的 PDF 在启动后 1~2 秒内就落盘，短探测不会有损失

### 批量处理就用主程序的 `--file`（`batch_process.py` 已删除）

`--file` 和那个脚本走的不是同一套：主程序的批次循环**整批共享一个
`BrowserSession`**，并在每篇之间 `retire_headed_browser()` 重建 profile；
而 `batch_process.py` 是逐篇调 `complete_extraction_workflow()` 且**不传
`browser_session`**，两条都绕过去了 —— 也就是说它跑长批次时 profile 不会逐篇重建，
与「抓取 profile 永不复用」正好相反。`BATCH_SLEEP` 防拉黑休眠本来也在主程序里。

### 两个 context 之间不再搬运 cookie（已整条删除）

- 📌 **不靠搬运也有登录态**：无头 context（整批建一次）和有头浏览器（每篇重建）
  **各自**在建的时候由 `prepare_profile_dir` → `seed_profile` 从真实 Chrome profile
  播种。日志里无头 context 那句 `载入 0 个cookies` 指的是从 `storage_state` 载入的
  数量 —— 它的订阅态全部来自播种
- ⚠️ **而同步搬的是"这一篇累积的全部 cookie"（实测 1,291 条）**，其中就有
  ShieldSquare / Radware / perfdrive 在本次访问里写下的信誉状态 —— 正是
  `_strip_bot_cookies` 在播种时刻意撕掉的那份案底。它被倒进**整批唯一长寿**的无头
  context，于是撕掉的案底又被拼回去，**而且逐篇累加**
- ❌ 早先 headed→headless 那一侧还用 `storage_state()`：它为了收集 localStorage 会
  开一个页面**挨个导航到这个 context 碰过的每一个 origin**（一篇下来几十个），
  表现为关浏览器前闪过一个飞速滚屏的新 tab。那是整篇干完之后又回去批量触碰各站点
- 📌 `latest_headed_state` 一并删除。**`--refresh-headless-auth`、
  `.auth/headless_storage_state.json`、`DOWNLOAD_PAPER_HEADLESS_AUTH_STATE`
  也全部删除** —— 导出的 storage_state 没有比播种的 profile 多任何东西，却要为此
  连一次用户自己的 Chrome，而 `storage_state()` 的实现正是把一个页面导航到该浏览器
  碰过的每一个 origin。登录态现在只有一条路：**播种的 profile**
- ✅ 实测：AIP `10.1063/5.0326077` 仍走 `🟢 无头直连路径`（无头预检靠的就是订阅态），
  43 条参考文献、12 图、367 行；Optica `10.1364/OE.444043` md5 仍是 `7d3143c4`；
  两篇的 `cookie同步` 日志行均为 0

### 浏览器会「播放/显示」的文件，用 `Network.loadNetworkResource` 取

图片、视频、音频导航过去时 Chrome **渲染**它们，不下载：download 事件永不触发。
视频更糟 —— 播放器只按需取 **range**，所以连捕获里都只有第一块。

- ❌ **实测踩过的最坏形态**：IOP 的 `ppcf045005_suppdata.mp4`（1,140,156 字节）
  从捕获里取到 **26,044 字节**，而且那一份**完整、`loadingFinished` 已触发、
  与自己的 `Content-Length` 一致** —— 除了「它是 206 分片」之外每一项检查都通过，
  存到磁盘和好文件一模一样。判据是 `status == 206` 或带 `Content-Range`
- 📌 **正解是 `Network.loadNetworkResource` + `IO.read`**（`download_via_cdp_stream`）：
  让浏览器的网络栈整个取一遍，不经播放器 → 没有 range；带这个 tab 的 cookie、IP
  和 TLS 指纹 → 正是 `fresh` 层想要的身份；**纯 CDP 命令，渲染进程里什么都不跑**
  → 页面看不到脚本痕迹。实测：mp4 **1,140,156 字节**、jpg **96,193 字节**，与
  期望逐字节一致
- 📌 顺序是「等下载事件 → 取流 → 从捕获取字节」，且**取流必须排在挑战流程之后**：
  点击过了，clearance cookie 就在这个 profile 里，`includeCredentials` 会带上
- ⚠️ 取流照样过三道校验：拿回 HTML（挑战页/登录页）→ 拒绝；声明长度对不上 → 拒绝；
  空 body → 拒绝
- ⚠️ **`result.setdefault("ws_url", …)` 是空操作**：那个 dict 构造时就带着
  `ws_url=None`，`setdefault` 只在**键不存在**时才写。取流因此一直拿到空 socket、
  静默失败。要显式赋值
- ⚠️ **别在 `result["responses"]` 上边迭代边 `await _send`**：`_send` 是本模块唯一
  读 socket 的地方，它会把新事件写进同一个字典 → `dictionary changed size during
  iteration`，被外层吞成一句「CDP 连接异常」。遍历快照

#### ❌ 图片明明显示出来了，fresh 层却等满超时（用户报告，Optica）

- 📌 病根是判据要求「响应 URL == 请求的 URL」。实测 `viewmedia.cfm` 先回一张 **202** 的
  JS 校验页（`checkjs.cfm`），自动重载后被重定向到 `getimagev2.cfm` —— 图片字节早已完整
  在捕获里，只是 URL 不同。于是每张图白等 `DP_CLOUDFLARE_TIMEOUT`，再**重新请求**一次原
  URL 取流；那次若又拿到校验页就整张失败，字节丢弃
- ✅ `_is_target_response()`：URL 相同，**或**是主框架导航的响应（`requestId == loaderId`
  且 `frameId` 等于 target id；iframe 只满足前一半）。捕获里已有完整字节就直接落盘，
  不再发第二次请求；取流兜底改用重定向后的地址
- 📌 页面上没有验证框时，超时不再说成 "Cloudflare 挑战未通过"
- ✅ 实测（空 profile）：`oe-25-10-11556` 图 1 213,357 字节、`oe-25-12-13481` 图 2
  2,437,929 字节，两张合计 19 秒。回归（三类都只走 fresh）：IOP 7 图 + mp4 1,140,156 字节、
  AIP 4 图 + 补充材料 PDF
- ⚠️ 视频仍要等满超时才取流（捕获里只有 206 分片）。Optica 被限流时拿回的是真网页，
  这条修复救不了

### `DP_FETCH_SUPPLEMENT` 曾经不生效（两条没看阶梯的路）

设 `fresh` 却仍从 request 开始，因为补充材料下载有**四条路，只有两条看了阶梯**：

| 顺序 | 做什么 | 原来 |
|---|---|---|
| ① | `_http_download_to`（裸 HTTP + 会话 cookie） | ✅ `'request' in ladder` |
| ② | `context.request.get()`（Playwright APIRequestContext） | ❌ **无条件执行** |
| ③ | `download_page.goto(url)`（开标签页） | ❌ **无条件执行** |
| ④ | 一次性 Chrome | ✅ `'fresh' in ladder` |

②归入 `request` 档（无标签页、无导航，就是一次 fetch），③归入 `tab` 档。
⚠️ ③ **不能只拦住那句 `goto`**：后面还有三处在等它的结果 —— 等 `download` 事件
（没有导航就永远等不到，会白烧满 `DP_SUPPLEMENTAL_TIMEOUT`）、
`auto_solve_bot_challenge`（在空白页上找验证框）、内联音频的 body 等待。
统统跟着 `_use_tab` 一起关。

### 嵌入播放器的补充视频（HLS / m3u8）用 yt-dlp

用户报告 `10.1007/s11104-011-0983-8`：补充材料是一个视频，以前要人工用 yt-dlp 下。页面上**没有文件链接**，只有
movingimage 的播放器 `iframe[data-src="//e.video-cdn.net/watch?video-id=…"]`（`[data-video-selector]`），
真正的文件是 HLS 分片 —— request/tab/fresh 每一层拿到的都只是播放器网页。

- 📌 `NatureHandler._supplemental_videos()` 认这种播放器，条目 `{'url': 播放器地址, 'filename': 'MOESMn.mp4'}`，说明取播放器下方的图注
- 📌 下载器里 `_is_stream_url()`（video-cdn 播放器或 `.m3u8`）直接交给 `_download_stream_video()`：yt-dlp 取最高画质、
  ffmpeg 合成 mp4，Referer 用文章页，代理同 `requests_proxies`；按字节判（存下的是网页就丢弃）。需要 `yt-dlp` 与 `ffmpeg`。
- 📌 **yt-dlp 带上浏览器会话**（用户：手动下载时必须显式传浏览器的 cookies 和 UA）：浏览器 context 的全部 cookie 写成一个临时
  Netscape cookie 文件（各带自己的域，yt-dlp 自己按请求的主机挑，等同 `--cookies-from-browser`），UA 用 CDP `Browser.getVersion`
  读到的真实值（`HeadlessChrome` 改写成 `Chrome`）—— clearance 之类的 cookie 绑定 UA。文件用完即删
  ✅ 回归 `10.1007/s11104-011-0983-8`：`supplemental--MOESM1.mp4` 18.4 MB [yt-dlp]，md 403 行⚠️ `yt_dlp` 在主文件顶部 import，没装就启动即报错（提示 `pip install yt-dlp`），不再到下载时静默跳过
- ✅ 实测：`supplemental--MOESM1.mp4` 18.4 MB，1280×720 H.264 + AAC、78 s；md 里那行图注变成指向本地文件的链接
- 📌 本机 594 个 Springer/Nature 页面里还有 7 篇带这种视频（共 34 个，`10.1038/s41598-…` 一篇就有 20 个），以前全部漏下
- ❌ 顺带修掉：补充材料 `request` 层成功后直接 `break`，**跳过了 `DP_SUPPLEMENTAL_MAX_BYTES` 判断**。上限判断现在是一个
  `_enforce_cap()`，每条成功路径都调

### Nature/Springer：框（Box）里的插图会让图号整体错位

用户问「别的出版商有没有 Cambridge 附录那种漏段」之后，对本机 452 个产出做了逐段比对（页面里每个长段落是否出现在 md 里），
Nature 这一家查出两个真问题，都在 `10.1038/s41578-019-0124-1`（综述，带 Box 1–3）上：

- ❌ **Box 2、Box 3 整段消失，Fig. 2 印在它们的位置上**。正文是用正则切块的，插图块的正则是
  `c-article-section__figure … (.*?)</figure></div>`；Box 里的插图也是 `div.c-article-section__figure`，
  **但没有 `<figure>`**，于是非贪婪匹配一路跑到下一张真图的 `</figure>`，中间的东西全被当成"图里的内容"跳过。
  现在匹配体不能跨过另一个插图 div 的开头（判据是**精确的类名 token**：真图自己的子元素
  `__figure-item` / `__figure-description` 不能挡住它 —— 第一版就因此把全部真图弄丢了）。
  Box 插图另作一块，输出 `![](…)`（无 alt：它没有图号和图注）
- ❌ **更隐蔽的：Fig. 3–8 下面印的是别的图**。下载槽位按页面上**所有**图片编号（Box 插图 Figa/b/c、Scheme、
  graphical abstract 都占槽位），而 md 里把远程图换成本地文件是「URL 里的 Fig3 → 槽位 3」—— 于是 Fig. 3 下面是 Figb、
  Fig. 5 下面是 Fig2。现在先按 **URL 的文件名**匹配本地文件（下载时保留了它），槽位只作兜底，且槽位文件名写着别的
  `FigN` 时拒绝。本机 84 篇 Nature/Springer 离线新旧对照：73 篇不变，其余全是改进 —— 除这篇外还有 3 篇图被错配
  （`s11581-021-04099-6` 的 Scheme、`s10053-021-…` 与 `s11082-018-1377-4` 的 Figa）
- ⚠️ 既有存档的 md 不会自己变，要重跑或离线重渲染

### 「下载完成」只有一个判据（`complete_downloads_in`）

三条下载路径此前各判各的，**而且只有两条是对的**：

| 路径 | 判据 | |
|---|---|---|
| `tab` 层（共享浏览器） | Playwright 的 `Download` API，`save_as()` 自己知道何时完成 | ✅ **不能也不需要合并** —— 它有 API，另两条只能看文件系统 |
| `fresh` 层挑战循环（`_await_download`） | 扫目录、跳 `.crdownload`、等大小稳定 | ✅ 一直正确 |
| `fresh` 层收尾（`_finalize_downloaded_pdf`） | 拿 `.crdownload` 路径**去掉后缀猜**最终名 | ❌ 坏的那个 |

后两条是**同一件事做了两遍**，而错的那遍在最后一步，把已经下好的文件丢掉。
现在"什么算完成"只有一处定义：`core.utilities.complete_downloads_in()`
（跳过 `.crdownload`/`.tmp` 与 0 字节，按大小排序），等多久、要不要等大小稳定
由调用方自己决定。

⚠️ `tab` 那条**刻意不合并**：硬合并会让一个知道传输何时结束的 API 退化成猜文件系统。

### `.crdownload` 完成后 Chrome 会改成**服务器给的**文件名

❌ **实测（用户报告，Cambridge PDF）**：日志写 `⏳ 等待下载完成（上限 600s）` →
约一分钟后 `⏰ 下载在 600s 内未完成`，而**实际只等了一分钟，且下载已经成功**。

- 成因：`base` 是把 `.crdownload` 去掉得到的（`Unconfirmed 821706`），可 Chrome 完成
  时改成的是**服务器给的文件名**（`S0263…pdf`）——`Unconfirmed 821706` 这个名字它
  从来不用。于是 `os.path.isfile(base)` 永远为假，`src` 一消失就从
  `if not os.path.isfile(src): break` 退出，循环外只看见 `src` 仍以 `.crdownload`
  结尾，就报了超时
- ⚠️ **那条消息两处都错**：时间不是 600 秒（是文件消失的那一刻），结论也不是"未完成"
  （是已完成）。而且**下载到的文件被直接丢弃** —— 又一次「产出成功、程序报失败」
- 📌 修法是**去看目录**而不是靠字符串推名字（`_newest_complete_download()`）：
  下载目录每次尝试都新建且为空，里面任何完整文件都属于本次下载，多个就取最大的
- ⚠️ **两种失败要分开报**，它们该采取的行动不同：
  `⏰ 下载在 Ns 内未完成`（等满预算）vs `⚠️ 下载文件在 Ns 后消失，且目录里没有成品`
- ✅ 四种情形逐项验过（可控的假下载目录）：改名成真实文件名 → 4 s 拿到；文件消失
  但无成品 → 如实报；一直没完成 → 等满预算才报超时；Chrome 保留 stem
  （`paper.pdf.crdownload` → `paper.pdf`）→ 原有路径不变。
  另跑 Cambridge `10.1017/hpl.2019.36` 端到端：PDF 7.12 MB、md 1,683 行

### `.crdownload` 的完成预算按文件种类给

❌ **实测踩过（用户报告，10.1126/sciadv.abn7627）**：`DP_SUPPLEMENTAL_DOWNLOAD_COMPLETE_TIMEOUT=500`
设了却不生效，一个需要 1–2 分钟的补充材料 ZIP 在 **45 秒**被放弃 —— 那 45 秒来自
`DP_PDF_DOWNLOAD_COMPLETE_TIMEOUT`。

- 成因：一次性 Chrome 拿到文件后统一走 `_finalize_downloaded_pdf()`，而它把 PDF
  的预算**写死**在函数里。讽刺的是它自己的 docstring 早就写着
  「Nothing here is PDF-specific, and the messages must not claim otherwise」——
  名字和注释都提醒过，预算却还是 PDF 的
- 📌 现在预算由**调用方按种类**传：PDF → `DP_PDF_DOWNLOAD_COMPLETE_TIMEOUT`；
  补充材料 → `DP_SUPPLEMENTAL_DOWNLOAD_COMPLETE_TIMEOUT`；图片 →
  `DP_FIGURE_TIMEOUT * 3`（**保持收紧**：一张图拖这么久就不会来了，而一篇有几十张，
  这个上限要反复付）
- ⚠️ 日志把上限打出来（`上限 500s`），否则"设了没生效"这种事只能靠读源码发现
- ✅ 用户实测：改后那个 ZIP 完整落盘

### 补充材料的两个等待都默认 300 秒

补充材料是大文件所在：实测 APS `10.1103/PhysRevX.7.041003` 一个 37 MB 视频、
AIP `10.1063/5.0321661` 六个 7–10 MB 的视频，本仓还见过 200+ MB 的
（`10.1103/PhysRevLett.127.114801`）。

| 旋钮 | 旧 | 新 | 管什么 |
|---|---|---|---|
| `DP_SUPPLEMENTAL_TIMEOUT` | 60 s | **300 s** | 导航 + 等下载事件触发 |
| `DP_SUPPLEMENTAL_DOWNLOAD_COMPLETE_TIMEOUT` | 120 s | **300 s** | 下载**已开始**后等写完 |

- ⚠️ **两个必须一起放宽**。只放宽前一个，大视频会在"传输正在进行"时被后一个
  砍掉 —— 一个正常工作的下载在 120 秒被丢弃，和在 60 秒被丢弃是同一类损失
- ⚠️ **这两个是"预算"，不是"死锁断路器"**，别把它们和下面这两条混为一谈
  （后者**没有**跟着改，也不该改）：`DP_HTTP_TOTAL_TIMEOUT`（600 s，request 层
  总时限）、以及涓流时 `sock.shutdown()` 的看门狗。预算调大是让好的下载跑完；
  断路器不动，是保证坏的连接仍然有界 —— **两个不同的钟，各管一种故障**

### 图片 / 补充材料默认走 `request` 层（2026-09-21）

核心原则里「图片和补充材料先用 requests 直接下」**一直没生效**：
`_fetch_ladder('figure')` 和 `_fetch_ladder('supplement')` 取的都是**裸默认**
`('tab','fresh')`，`'request'` 不在里面，于是那两个 `if 'request' in ladder`
分支除非有人设 `DP_FETCH_FIGURE` / `DP_FETCH_SUPPLEMENT` 否则**从不执行**。
现在两者默认都是 `('request','tab','fresh')`。

- ⚠️ 顺带补上 `DP_HTTP_FIRST` 的作用域：它原本只在**显式配置**那条路上被检查，
  默认值里的 `'request'` 不受它管 —— 不补的话它会变成一个说了不算的开关
- ✅ 实测三篇带 mp4 的：APS `10.1103/PhysRevX.7.041003`（pdf 812,331 B +
  video.mp4 37,477,380 B / ffprobe 31.28 s）、IOP `10.1088/1361-6587/aaa57d`
  （1,140,156 B / 20.58 s）、AIP `10.1063/5.0321661`（6 视频 + 1 docx）。
  无截断、无 0 字节，magic 嗅探全部正确
- 📌 **这一层不只是省个标签页，它还带着正文页会话的 cookie**：实测 APS 那个
  mp4 的**冷请求是 403**（不带 cookie 的 HEAD 回 `text/html`），程序这层能拿到
  是因为 `_cookies_for_requests` 按 host 把 cookie 带上了
- ✅ 回退机制在真实场景里生效过：figshare 的 `ndownloader.../files/<id>` 对裸
  请求回的是网页，日志打印「直接请求拿到的是网页（text/html），回退到浏览器」，
  随后浏览器层拿到真文件 —— 没有这条判据就会得到 7 个其实是网页的 `.mp4`

### AIP 的 figshare 补充材料

#### ❌ 第三种形状：页面上一个线索都没有（按 `resource_doi` 反查）

用户报告 `10.1063/5.0201401` 的补充材料下载不了。实测：日志干脆就是
`✓ 补充材料: 0 个`，而这篇实际有 **4 个 `.avi`、约 380 MB**。

- 📌 **这篇页面上没有任何可用的标识**：`div#articlefulltext_figshare` 是空的
  （它的锚点一向由 figshare 的 JS 注入），而且带着
  `data-loaddoisbycollection="False"` —— 整份响应里**没有**
  `10.60893/figshare.<刊>.c.<id>`，`figshare` 四次命中只是那个 wrapper 和
  widget 的 `<script src>`。widget 是按**文章自己的 DOI** 去查文件的
- 📌 所以加第三条路：`_figshare_articles_by_resource_doi` —— POST
  `api.figshare.com/v2/articles/search` 带 `{"resource_doi": 本文DOI}`。
  ⚠️ **搜索是一个查询，不是一个声明**，所以结果要验：逐条取
  `/articles/<id>`，只有 `resource_doi` **等于本文 DOI** 才采用，不等就打印
  原因并跳过（同 Optica 那条「推出来的 DOI 要验不要信」）
- 📌 **只在前两条路都空手时才问**（`not records and not links`），所以
  collection 那种文章一次多余请求都不会发
- ✅ 实测 `10.1063/5.0201401`：`↪ figshare 按 resource_doi 命中 4 条记录` →
  4/4 落盘，`70424_SF-_MANTIS.avi` 104,585,612 字节、
  `77067_SN_MANTIS.avi` 143,262,344 字节、`77021_JF_MANTIS.avi` 125,921,974、
  `70424_SF-_Fastcam.avi` 7,593,270（`file` 全答 AVI / Motion JPEG，
  2540×2064 等），与 API 声明的 size 逐个一致；md 569 行、22 图。
  ⚠️ 这四个文件都在 `DP_SUPPLEMENTAL_MAX_BYTES` 默认 500 MB 以内，所以照常保留
- ✅ 回归（离线，同一份 `page_raw.html`）：collection 那篇
  `10.1063/5.0243358` 仍是 1 个 `AdditionalMaterial.pdf`，**不走新路**

#### ❌ 又坏一次：第一条路把 collection 的落地页当成了文件

用户报告 AIP 的补充材料又下不了了。实测 `10.1063/5.0243358`：日志写
`✓ 找到 1 个直接补充材料链接`，而**那一个链接是**
`<a class="link link-doi" href="https://doi.org/10.60893/figshare.pop.c.7580147">supplementary material</a>`
—— 一条 figshare **collection 的 DOI**，不是文件。`metadata.json` 里
`supplemental: []`。

- ❌ 病根是 `_looks_like_download` 的判据里有 `figshare` **子串**，于是那个落地页
  被当成下载项；而 Method 1 一旦非空就 **`return`**，figshare API 那条路
  （唯一知道文件在哪的那条）**一次都没跑**。下载层拿回来的是一张网页
- 📌 现在直接链接要**分类**：只有 `ndownloader` / `figstatic.com` 才是文件，
  `10.60893/figshare.<刊>.c.<id>`（collection）、`10.60893/figshare.<刊>.<id>`
  与 `m9.figshare.<id>`（单条记录）都是**记录指针**，一律交给 figshare API
  展开（`_figshare_record` / `_figshare_record_files`）。两条路不再互斥
- 📌 **顺带拿到了出版商自己的文件名**：条目改成 `{'url', 'filename'}` dict
  （Optica 那条先例），因为 `ndownloader.figshare.com/files/<id>` 里一个名字都没有
  —— 以前 6 个视频落盘成 6 串数字
- ✅ 实测 `10.1063/5.0243358`：`supplemental--AdditionalMaterial.pdf`
  1,340,931 字节（`file` 答 PDF），md 206 行、4 图；
  回归 `10.1063/5.0321661`：**7/7**（`salt droplet evaporation-SI.docx` 237,068 字节
  + 6 个 `Supplement Video N (…).mp4`，7.0–10.1 MB，`file` 全答 ISO Media），
  md 369 行、12 图

- ❌ **闸门判错了东西**：`_extract_supplemental_links_from_html` 的第二条路要求
  先从 `div#articlefulltext_figshare` 的 `<a>` 里找出 article id 才肯调
  `_fetch_figshare_collection` —— 而那个函数**根本不用这个 id**，它自己从页面
  正文的 `10.60893/figshare.<刊>.c.<id>` 正则出 **collection id**。
  这道闸门以前能过，仅仅因为 figshare 的 JS 已经把那些 `<a>` 注入进了渲染后
  DOM；改读服务器响应后 wrapper 是空的，于是 `10.1063/5.0321661` 报
  「补充材料: 0 个」，而它实际有 **6 个视频 + 1 个 DOCX**
- 📌 **不要用那个 widget XHR**：`widgets.figshare.com/public/files?articleResourceDOI=…`
  确实回同一份清单（还带 `size`），但它是 figshare widget **跨域 iframe** 发的，
  而我们只附着主页面的 CDP target，OOPIF 的网络事件不在这个 session 里 ——
  靠它会时有时无。而且它给视频的是 `s3-…/video_preview.mp4?X-Amz-Expires=3600`
  的**预览版**（降质、1 小时过期），collection API 给的 `ndownloader` 才是原件
- ⚠️ figshare 按 `/files/<id>` 发文件，落盘名只有一串数字。出版商自己的标题
  （"Supplement Video 1"）只存在于 descriptions 里，而那份 descriptions 是按
  **URL** 建索引的、与落盘名对不上 —— 所以 `downloads['supplemental_descriptions']`
  另存一份**按落盘名**索引的，md 才配得上号
- ⚠️ AIP 的 `convert_to_markdown` 原本**没有补充材料段**（同 SPIE 旧病）：
  文件下到磁盘、md 里只字不提。已补，且只在真有内容时才输出标题

### AIP 图下的视频：Cadmore Media 嵌入（「Multimedia available online」）

用户报告 `10.1063/5.0206434`：图下面有视频（HLS），以前一个都没下。它们不是链接，是 Cadmore 的嵌入：
正文里每个视频一个 `div.js-cadmore-embed-placeholder[data-cadmoreid="10.1063_5.0206434.1"]`，紧跟在所属的图后面，
播放器由 `stream.cadmore.media/Scripts/PicturePop.js` 注入。

- 📌 **播放器要 access code，而它就在原始响应里**：`div.js-cadmore-data[data-videoaccess]` 是 `[{"id", "access"}]` 的
  JSON。不带它，`stream.cadmore.media/v{id}` 只回一页 `Unauthorized.`
- 📌 **解析链全是普通 GET**（Cadmore 是补充材料主机，不是出版商页面）：`stream.cadmore.media/v{id}?parameters=true&delayedAccessCode=…&parent=<文章>`
  → 重定向到播放器壳页，壳页里写着 `play.cadmore.media/_player/<guid>` 和 `cadmoreLoadToken` → 那个 payload 的 JSON 里有
  **`Download`**（作者上传的原始 mp4，blob 存储的签名 URL，几小时有效）和 **`Source`**（Cloudflare Stream 的 m3u8）
- 📌 **优先取 `Download`**：普通文件、作者自己的字节，走常规下载阶梯；没有它才用 m3u8，交给 yt-dlp（见下面「嵌入播放器的补充视频」）
- ❌ **`Download` 里的 `&` 是 `\u0026`**（用户报告 `10.1063/5.0003114`，7 个视频全 401）：payload 是塞在 JS 字符串里的 JSON，
  取值的正则遇到反斜杠就停，于是 URL 只剩 `?sv=2018-03-28`，SAS 签名整个丢了，blob 回 `401 application/xml`，后面各层白跑。
  现在转义序列（`\uXXXX`、`\/`）算值的一部分、取出后再解码。`10.1063/5.0206434` 的 payload 恰好没有这种转义，所以当时没暴露。
  ✅ 改后 7/7 走 request 层直接下载（6.4–10.0 MB，`file` 全答 MP4），md 1068 行
- ⚠️ **access code 会过期**：11 月存档里的那批已被拒（`Unauthorized.`），所以只能在运行时解析，离线重放不行
- 文件名用 Cadmore 的 id（`10.1063_5.0206434.1.mp4`），说明写成 `Multimedia N (FIG. k)`（取前面最近的图号）
- ✅ 实测 `10.1063/5.0206434`：5/5 取到原始文件、走 request 层直接下载（4.45–9.64 MB，ffprobe：H.264，1080p 三个 + 756p 两个，
  10–28 s），md 452 行，补充材料段写着 `Multimedia 1 (FIG. 1)` … `Multimedia 5 (FIG. 15)`（与正文「movies 1a–1c、15a–15b」对得上）

### ❌ AIP 的图注是 `<figcaption>`，不是 `<div class="caption">`

用户报告「现在 AIPHandler 没法获取图片的图注了」。已复现：md 里每张图只剩一行
`**FIG. 1.**`，**后面什么都没有**，而图片照常下载、行数照常 367 ——
产出看着完整，图注全丢。

- 📌 病根是一个**标签名**：正文遍历问的是
  `child.find('div', class_='caption')`，而 AIP（Silverchair）发的是
  `<figcaption class="caption fig-caption">`。bs4 的 `find(tag, class_=…)`
  要求标签也对得上，于是**每一张图都返回 None**，只剩 `fig-label` 那个真 `<div>`
  打印出来 —— 一个「成功了一半」的分支，不报错、不打印任何异常
- ⚠️ **这是 AIP 一家的事，别顺手改别家**。同样写法还在 ACS / OUP / Cambridge 里，
  但实测 ACS 存档的 13 个 `caption` 元素**全是 `<div>`** —— 那几处现在是对的，
  按「看着像同一个坑」去改等于在没有证据的地方动手
- ❌ **顺带暴露出同一件事有两份实现，而坏的那份是活的**：`_convert_aip_figure()`
  用的是**标签无关**的 `select_one('.caption')`（正确），可它**一个调用者都没有**
  —— 修它什么都不会发生。正文遍历里自己抄了一份，抄的那份才在跑。
  现在遍历改为调用它，重复的那段删掉：**「AIP 的图怎么渲染」只有一个定义**
  （与 IOP `metadata['_tables']` 那条同一个教训 —— 死代码会让人把修复加在
  错误的路径上还以为修好了）
- 📌 `extract_figures_from_html()` 里那个 `caption` 字段原来只装 label
  （`"FIG. 1."`）。**目前没有任何代码读它**（md 的图注来自正文遍历），但一个
  与自己名字矛盾的字段是给下一个人挖的坑，已改成 label + 图注全文
- ⚠️ 图注里有公式（本篇 FIG. 3 是 `$H_{y}$`），所以它必须走
  `_convert_aip_html_fragment_to_markdown`，不能 `get_text()` —— 这正是核心原则
  里「所有元素使用同一套公式转换管道」那一条
- ✅ 实测 `10.1063/5.0326077`：12 张图的图注全部回来，`**FIG. 1.** Two-dimensional
  schematic of a surface plasmon-based ICR-DLA…`，FIG. 3 的 `$H_{y}$` 正常

### AIP 的书籍章节（`pubs.aip.org/books/…/chapter/…`）

同样是 Silverchair 的内容标记，只是外层不同，所以 `_normalize_book_chapter()` 先把章节改成期刊页
的形状，正文遍历一行没改：`div.widget-BookSectionsText` 里的 `div.content-section[data-statsid]`
补上 `article-section-wrapper` 类和 id，h2/h3 补 `data-section-title`。期刊页没有这个 widget，是空操作。

- 交叉引用全是 `href="javascript:;"`，只留文字（数字引文仍走 `[N]`）；图的署名/分图说明在
  `.attrib`，不在 `.caption` 里，要并进去
- 没有 `citation_pdf_url`，取工具栏的 `a.section-pdfLink`；页面 meta 不印书名，journal 留空由 Crossref 补
- 图号是 "FIG. 9.1"（无句点），插图的正则两种都认
- ❌ 顺带修掉（期刊也受益）：表格 `.strip()` 吃掉表头的前导空格，pandoc simple 表格靠它对齐列
- ✅ 实测 `10.1063/9780735423916_009`：md 618 行、11 图、4 表、10 个独立公式、137 条参考文献、PDF 1.25 MB；
  期刊 `10.1063/5.0326077` 改前改后正文只差那一行表头
- ⚠️ 这一章的原始响应正文里**没有 `<ul>`/`<ol>`**，列举都写在句子里（"(i)…(ii)…"），所以章节里的列表
  走的是期刊那条路，没有真实样本验证过

- ❌ **用户报告章节又不行了（`10.1063/9780735423916_003`），两层原因，都不是章节解析坏了**：
  ① 无头预检拿到 Cloudflare 新样式的挑战页（标题 `Checking your Browser…`、页面被 616 KB 内联脚本撑到 651 KB），
  旧标记 `checking your browser before` 对不上，>100 KB 时只命中 2 个标记，于是被当成文章 → 产出 `AIP Article` 空壳。
  标记改成 `checking your browser`（36 份存档零误判）；② 退到有头后落在 `chapter-abstract…?redirectedFrom=fulltext`
  —— **没有权限**：系统 SOCKS 代理换到了另一家机构的隧道，Chrome 跟着系统代理走。同一本书 11 月 30 日成功的 `_009`
  现在也一样。handler 现在会明说「跳到了摘要页、没有全文权限」，不再只写 "text not found"

### Physics Today 是另一套 CMS（`physicstoday.aip.org`，同在 AIPHandler 里）

❌ **同一个出版商、不同的 CMS，于是产出一个空壳而且不报错**：Physics Today 跑在
**Brightspot** 上，整页**没有一个 `citation_*` meta**，`.fig-section` /
`.article-section-wrapper` 也都不存在 —— 实测 `10.1063/1.1897563` 改之前得到
「标题 `AIP Article`、0 位作者、0 张图、没有 PDF」，日志里一句异常都没有。

📌 **路由本来就对**（`physicstoday.aip.org` 早已映射到 `aip`），而页面里仍是
**JATS 残留**（`<disp-formula>`、`<table-wrap>`、`<xref>`、`<label>`），所以只加了
容器选择器，公式/表格/列表/参考文献的管道全部复用：正文 `div.RichTextArticleBody`、
标题 `h1.Page-headline`、作者 `.Page-authors .IndividualCard__name`、
摘要用副标题 `.Page-subHeadline`（Physics Today 没有摘要）、参考文献
`ol.BodyReference > li`、边栏 `div.BlockTextModule`（渲染成 blockquote）。

- 📌 **PDF 链接是正文元素自己的属性**：`div.RichTextArticleBody[data-pdf]` →
  brightspotcdn 的 `PTO.v58.i3.39_1.online.pdf`，不需要订阅；Crossref 给的
  `pubs.aip.org/physicstoday/article-pdf/…` 则要。卷/期也从这个文件名读
  （`v58.i3` → 58/3，与 Crossref 三篇全对）；⚠️ 后面那个数字是**首页页码**
  （39，而文章是 39-46），所以**不写进 `pages`** —— 一个和自己名字矛盾的字段
  比空着更糟，真正的页码范围在 `crossref.json` 里
- 📌 **高清图取 CDN 上的原件**：页面每个 URL 都是 dims4 派生图，而它的 `?url=`
  参数里带着 S3 原件，`/brightspot/` **之后那一整段**就是 CDN 的裸路径（不是
  basename —— 作者头像在 `bc/c7/<hash>/feder.jpg`）。实测
  `…/PTO.v58.i3.39_1.f3.jpg` **657,109 字节 / 2096 px**，而最大的 webp 派生图只有
  **88,362 字节**。顺序：`data-original-src` → 由 `?url=` 推出的裸路径 → webp
  srcset 的最后一项（2×、1640 px，留作 `original_url` 回退）
- ⚠️ **灯箱是图注的第二份拷贝**（`bsp-modal-window` / `.ModalWindow`，"View larger"）——
  不摘掉每条图注印两遍
- ⚠️ **图可以长在 `<li>` 或 `<p>` 里**（`10.1063/1.1595054` 的图 2）。片段转换器把空白
  压成一行，留在原处等于把整条图注塞进句子中间 —— 所以先把 `.Enhancement` 移到它
  所属的顶层元素之后
- ⚠️ **`<math display="block">` 从 pandoc 回来已经是 `$$…$$`**（Silverchair 的没有这个
  属性），再包一层会在公式上下各留一个空 `$$`
- ⚠️ **表格用 `gfm` writer**（`_convert_aip_table_to_md(writer=…)`，Silverchair 仍走默认
  的 `md`）：pandoc 的 simple 表格按列宽对齐，而 `10.1063/1.3455243` 的单元格长到会把
  表头和分隔线拆开、最后一行丢掉空单元格
- ⚠️ **只有 `<xref ref-type="bibr">` 才变 `[N]`**：表格/插图的 xref 是句子里的一个词，
  `(see table)` 不能变成 `(see [table])`（pandoc 还会转义成 `\[table\]`）
- ⚠️ **`AckTextModule` 不一定是致谢**：`10.1063/1.3455243` 里是
  `<ack><title>Basic research and applications</title></ack>`，一个塞错标签的章节标题
- ✅ 三篇实测（无头直连，3/3）：`1.1897563` md 194 行 / 6 图 / 4 个独立公式 / 3 个
  blockquote 边栏 / 18 条参考文献；`1.1595054` 201 行 / 6 图 / 1 个 4 项列表；
  `1.3455243` 102 行 / 1 图 / 1 张 pipe 表 + `^*^` 表注；三篇都拿到 PDF
- ✅ 回归：pubs.aip.org 那篇 Silverchair 存档改前改后正文 diff **只有 1 行**
  （页内锚点 `[Appendix](#app1)` 现在只留文字 —— md 里那是个死链），12 图、43 条
  参考文献完全一致

### 取数阶梯（所有资源共用一套回退顺序）

PDF、图片、补充材料、API/页面（如 IOP 的 `/data`）走的是**同一条三层阶梯**：

| 层 | 做什么 |
|---|---|
| `request` | 裸 HTTP，带上**正文页会话的 cookies**（按目标 host 作用域过滤） |
| `tab` | 在已打开论文的浏览器里**新开一个标签页**，用完即关 |
| `fresh` | 全新播种 profile 的一次性 Chrome（辅助实例，`aux_dir`） |
| `referer` | 一次性 Chrome **先打开来路页**，再从它**点击跳转**到目标（仅下载类） |

- 环境变量给的是「**从哪一层开始**」，失败自动向下回退：全局 `DP_FETCH_ORDER`，
  单类覆盖 `DP_FETCH_{PDF,FIGURE,SUPPLEMENT,API}`，取值 `request|tab|fresh|referer`
- ❌ **图片和补充材料曾经没有 `referer` 层，图片的 tab 层还不看阶梯**（用户报告
  `DP_FETCH_FIGURE=referer` 仍走 tab）。`download_figure` 的标签页那段无条件执行，
  `referer_url` 也只传给了 PDF。现在三类下载都接上；图片/补充材料的**默认**仍止于
  `fresh`，显式配置（截断语义）才会走到 `referer`
- 📌 图片、视频点击后是**显示**出来的，没有 download 事件：先用
  `Page.getResourceContent` 取点击那次的响应（不再发请求），取不到（AIP 的 CDN）或是
  媒体则取流。⚠️ 每张图要起一次 Chrome 并重载来路页，很慢
- ✅ 实测 `DP_FETCH_FIGURE=referer`：Optica `10.1364/OE.444043` 10/10（有头）、
  AIP `10.1063/5.0326077` 12/12（无头）、IOP `10.1088/1361-6587/aaa57d` 7/7，
  加 `DP_FETCH_SUPPLEMENT=referer` 其 mp4 为 1,140,156 字节
- ⚠️ **`referer` 层为什么必须用「点击」而不是设 HTTP 头**：实测（本地服务器抓真实请求头）
  —— 直接启动到 PDF 链接会发出「无 Referer + `Sec-Fetch-Site: none`」的请求，形同凭空直达；
  而用 CDP 的 `Network.setExtraHTTPHeaders` 补一个 Referer，又会造出「有 Referer 却**缺**
  `Sec-Fetch-User`」的组合，比不带更可疑。只有**受信任的点击**能同时给出 Referer、
  `same-origin` 和 `Sec-Fetch-User: ?1`，与真人点击逐字段一致
- 实现在 `chrome_session._download_via_referer_click()`：在 `document` 上挂**捕获阶段**的
  一次性监听器，`preventDefault()` 掐掉页面自己的跳转，再 `location.href` 跳到目标。
  两点是关键：捕获 + `preventDefault` 使得**点在哪都行**（哪怕正好点中「在线阅读器」链接
  —— Wiley 那类点了只开阅读器的场景正因此可绕过）；而 `preventDefault` **不会**消耗
  用户激活，所以 `Sec-Fetch-User` 仍在（这点是实测确认的，不是推断）
- 来路页从哪来：普通流程用主流程钉住的 `metadata['_landing_url']`，**零配置**；
  `--json` 里可用顶层 `referer` 指定，缺省读 `header.referer`。**都没有就不走这一层**
  —— 不拿 `link` 顶替（pdf-only 模式下 `link` 不一定给，给了也不一定是本文的文章页）
- ✅ **已在真实 IOP 验证可用**：`DP_FETCH_PDF=referer` 强制只走这一层，
  `10.1088/0741-3335/51/3/035013` 拿到 694,344 字节的真 PDF（13 页），
  与不带 Referer 的对照组字节数完全一致
- ⚠️ **附着前必须等文档真正提交**。`/json` 对**正在加载**的标签页报告的是**待定 URL**，
  照它附着会落在**预提交的 `about:blank` 文档**上；把点击监听器挂在那上面，真正的页面
  一提交就连监听器一起销毁，于是点击落空、却只报一句「没拿到文件」。实测踩过：
  日志显示「来路页实际停在 about:blank」、点击后停在文章页。修法是轮询
  `location.href` + `document.readyState`，确认已离开 `about:` 且解析完成再挂
- ⚠️ **「点击后没导航」不等于失败**。目标若以 `Content-Disposition: attachment` 响应，
  浏览器按**下载**处理，标签页本来就不动。成败只看下载目录是否落盘 ——
  早先把这句报成「未发生导航」，差点据此误判该层无效
- ⚠️ **来路页自己也可能是拦截页，那时这一层的前提就已经没了**。从验证码页点击，
  发出去的请求 Referer 是验证码页 —— 比不带 Referer 更糟，而且会静默烧掉一次尝试。
  实测 IOP `10.1088/1361-6587/aaa57d`：连续 **3 次外层尝试全死在这里**，每次都已先付掉
  两次 Chrome 启动 + 两轮 20 秒验证码等待；第 4 次成功的唯一原因，就是它的来路页恰好
  加载出来了。所以**重载来路页的重试必须放在这一层内部**（`_REFERER_PAGE_RETRIES`，
  一次导航），交给外层重试等于整条阶梯从头再来
- ⚠️ **判定拦截页只能匹配主机名或完整路径段，绝不能拿 URL 做子串匹配**。
  `core/utilities.url_looks_like_bot_challenge()` 里 `captcha`/`challenge`/`blocked`
  这类弱词用子串匹配看着等价，实则会把 `/article/…/challenges-in-tokamak-control`、
  `10.1002/challenge.20250101` 判成拦截页 —— 实测 4 个普通文章 URL **全中招**。
  判据放在 `core/utilities`（`chrome_session` 也要用，而它 import 主文件会成环），
  主文件的 `is_bot_challenge_page()` 在它之上再加 HTML 标记判断
- ⚠️ 而且两个调用方的**误报代价不对称**，所以不能图省事共用整张表：无头预检误报只是
  升级到有头（可容忍）；referer 层误报是**拒掉一个本来好好的来路页**、白白重载、
  再放弃一条能走通的路 —— 比它要防的问题更糟
- ⚠️ **`fresh` 层的启动导航若落在拦截器页面，立即放弃本层**。继续走 CDP 流程不但无益，
  而且有害：那套流程是按**主机名**去找启动时的 tab，而拦截页的主机名不等于目标的，
  于是匹配失败（日志里那句「未找到启动时打开的 tab」），接着它**新建一个 tab 直开目标
  URL** —— 等于从一个刚被标记的浏览器再发一次**不带 Referer** 的请求。实测 IOP：
  这一层连续 3 次各付掉一次 Chrome 启动 + 20 秒验证码等待，而那三次**不可能成功**
- 📌 同一份日志还说明了**这四层为什么必须各留各的**：那次直连 `/pdf` 的导航
  **4 次全被拦**（`fresh` 层无一例外），真正拿到文件的是「先开文章页、再点击跳转」。
  也就是说，成败的变量不是「第几次重试」，而是**走的哪条路**
- ❌ **「重载来路页就能清掉拦截」是错的，已被数据否定**。这个假设曾让
  `_REFERER_PAGE_RETRIES` 默认为 3；实测一轮 5 次尝试共重载 **10 次，无一次清掉**。
  所以默认降为 **1** —— 只做前提校验、不点击，**不再为一个从未奏效的重载多发请求**。
  想再试可用 `DP_REFERER_PAGE_RETRIES` 调大，但要先有证据
- ⚠️ **一篇之内的重试原本完全没有节流**。`retry_download` 的 `sleep` 只写在
  `except` 分支里，而阶梯各层报告失败的方式是**返回 None**（不抛异常），于是那句
  `await asyncio.sleep(retry_delay)` 从来没被执行过；`BATCH_SLEEP` 只隔开**篇与篇**，
  不隔开重试。对按 IP 计分的拦截器来说，「零间隔连打 5 次」是最差的形状 ——
  实测唯一成功的那次，恰恰发生在已经过去好几分钟之后。现在每次重试前**固定等
  `DP_RETRY_DELAY`（默认 90 秒），不递增**
- 📌 **90 秒是按实测标定的，不是拍脑袋**。两次运行都是「封锁一解除就成功」，而不是
  「第几次重试才成功」：零节流那次在第 4 次、约 4–5 分钟时成功；60 秒节流那次在第 5 次、
  约 6 分钟时成功，且**那一次明显是干净的**——完全没有 Cloudflare 挑战，一次性 Chrome 的
  启动导航也直接落到 PDF 而不是 `validate.perfdrive.com`。这种**锐利的转折**是惩罚到期的
  样子，概率抽样不会这样。4 次间隔 × 90 秒 ≈ 6 分钟纯等待，对观测窗口留了余量。n=2
- ❌ **设成 0 曾经不生效**（用户报告：`DP_MAX_RETRIES=0`、`DP_RETRY_DELAY=0` 照样 5 次 × 90 秒）。四个旋钮都经
  `env_seconds()` 读，而它把 `<= 0` 当非法值退回默认 —— 对超时是对的，对间隔和次数是错的。现在间隔与次数传
  `allow_zero=True`；次数走 `_env_attempts()`，**下限 1**：这几个名字叫 RETRIES，循环却当作**尝试次数**读
  （`range(n)`），不钳住的话 0 等于一次都不下。所以 `0` 和 `1` 都是「只试一次」。超时类变量设 0 仍退回默认
- ⚠️ **图片不共用这个值**，走 `DP_IMG_RETRY_DELAY`（默认 10 秒）。图片和 PDF 不是同一个
  问题：取不到的图就是不存在，而一篇有几十张，让它们反复付 PDF 的反爬节流纯属浪费。
  次数由 `DP_IMG_MAX_RETRIES`（默认 3）管：高清位、回退位各约 20 秒（若共用 90 秒则各 180 秒）
- ❌ **高清位曾误用 `DP_MAX_RETRIES`**（`DP_IMG_MAX_RETRIES` 只管到回退位），key image 则
  绕过重试只试一次。现在都走 `_download_image()`，图片怎么重试只有这一处定义
- ⚠️ **提速不等于改进**。让阶梯更快放弃（`fresh` 层遇拦截即退）在单层上是对的，
  但它同时压缩了整轮的墙钟时间；如果对手的惩罚按时间衰减，**跑得更快就是跑反方向**。
  改动这条链路时，请把「每轮耗时」和「请求条数」当成两个独立的指标一起看
- **默认 `tab`**。`request` 那层对普通 CDN 很有效，但对正在挑战你的站点基本无效——
  Cloudflare 的 clearance cookie 绑定 UA、IP 和 **TLS 指纹**，`requests` 三样都对不上
- ⚠️ **显式配置是截断语义**：从指定那层起、连同其后各层。`DP_FETCH_PDF=fresh`
  得到的是 `('fresh','referer')` 而**不是**只有 fresh；要真的只跑一层，得指定最后
  那层（`DP_FETCH_PDF=referer` → `('referer',)`），或写成列表
- 📌 **逗号列表是精确语义**：`DP_FETCH_FIGURE=request,fresh` 就只走这两层，fresh 失败即
  失败；`fresh,`（带逗号）= 只有 fresh。四类资源和 `DP_FETCH_ORDER` 都认。执行顺序固定为
  request→tab→fresh→referer，与列表里的书写顺序无关。不认识的层名忽略并警告一次；
  列表里的层全被 `DP_HTTP_FIRST=0` / `DP_PDF_FRESH_CHROME=0` 关掉时**不会**补一层 tab
- ❌ 顺带修掉：PDF 只在 `ladder[0] == 'fresh'` 时才走 fresh，于是没有 tab 而 request 在前的
  阶梯（`request,fresh`，以及没有浏览器上下文时的 `DP_FETCH_PDF=request`）会漏掉 fresh
- 而调用方给的 `default` 是**完整顺序**：PDF 默认 `('tab','fresh','referer')`，
  **有头无头一样**（理由见上面「PDF 下载顺序」——`fresh` 优先那版已被实测推翻）。
  截断语义表达不了「重排」，所以 `fetch_ladder()` 仍把「截断」和「默认顺序」
  分成两种语义，只是 PDF 这一类目前不再需要按模式重排
- ⚠️ **浏览器层必须校验拿回来的是不是目标页面**。挑战页、登录页、404 都是合法 HTML，
  「非空」什么也证明不了。`fetch_html_via_ladder(expect=...)` 收一个子串或谓词；
  不校验的话挑战页会被当成正常页解析出「0 个结果」，而不是继续回退
- ⚠️ 但 `expect` **不能写成「必须含目标内容」**：IOP 大量文章本来就没有补充材料，
  若要求页面含 `#supplementarydata`，这些文章会把整条阶梯走完，最后还报错误结论。
  判据应是「是真页面且不是挑战页」，有没有内容交给解析器答
- 📌 **但真正的省法是压根别去**。「页面回来了却是空的」这种浪费，最好在**发起之前**
  就避免，而不是靠 `expect` 在回来之后补救。IOP 的补充材料就是这么办的：绝大多数
  文章根本没有补充材料，而**文章页自己会说**——有内容时才渲染
  `<a id="supplDataLink" href="/article/{doi}/data" ...>`。`iop.extract_all` 以它为闸门，
  没有这个 anchor 就不碰 `/data`，于是多数文章不再为一个空页面走完整条阶梯（在 IOP
  上还顺带少惹一次 Radware 挑战）
- ⚠️ 这类闸门要**只在「拿到了标记性 HTML 且其中没有该标记」时才跳过**。HTML 取空时
  必须照常访问 —— 否则一次 `content()` 抖动就会让所有文章静默失去补充材料，
  那比白跑一次严重得多
- 阶梯放在 **`core/utilities.py`** 而不是主文件：publisher handler 也要用，而依赖方向
  是单向的（主文件 → publisher），handler 反向 import 主文件会造出本仓第一个循环依赖
- 兼容：`DP_HTTP_FIRST=0` = 跳过 `request` 层；`DP_PDF_FRESH_CHROME=0` = 摘掉 `fresh` 层
- ⚠️ **`fresh` 这一层必须跟随本次运行的有头/无头模式**，即
  `headless=not handler.is_headed_run()`。无头的一次性 Chrome 是我们能拿出的
  **最可疑**的浏览器，而这一层的全部意义恰恰是「看起来像从没被自动化过的真人」。
  实测：有头运行 IOP 的 `/data` 页时误以无头启动，直接撞上
  `Radware Bot Manager Captcha`，阶梯各层全灭
- **怎么拿这个状态**：handler 问不到 Playwright（`Browser` 上没有 headless 标志，
  而靠 UA 判断在 Chrome 的新无头模式下已失效），所以由主流程在 `extract_all`
  **之前**挂到 `handler._force_headed`（与 `_landing_url` / `_raw_server_html`
  同一套惯例），handler 统一经基类的 `is_headed_run()` 读取
### 书籍分章节模式（`--by-chapter`）

❌ **旧行为在「没有整本 PDF」的书上产出一个主交付物不存在的目录**：书是一条，
各章 PDF 塞进 `supplemental/`。而有些书（实测 `10.1007/BFb0105906`，
*Dynamical Systems, Plasmas and Gravitation*，LNP 1999）**根本没有整本的 PDF**，
只有分章节的。

`--by-chapter` 把**每一章当成一个独立条目**，目录名同样是「年份--标题」：

```
{year}--{书名}/                     metadata.json（书的 DOI、ISBN、ISSN、chapters[]）
                                   + crossref.json + html/（+ 整本 PDF，如果有）
{year}--{书名}/{year}--{章节标题}/   一个正常的论文条目（metadata.json / paper.pdf
                                   / paper.md / 图片）
```

- 📌 **书那一条只产出书自己**：`SpringerBookHandler` 读 `handler._by_chapter`
  （主流程钉上去的，与 `_force_headed` 同一套惯例），于是跳掉两件让整本模式变贵
  的事 —— 把每章 PDF 当补充材料下、以及走进每个章节页把正文拼成一份大 md。
  md 里**明说**各章是独立条目，不留一个空的 "Chapters" 标题
- 📌 **章节清单从落盘的 `metadata.json` 读回来**（`chapters` 键，带 doi / title /
  pdf_url），不走内存：书那一条本来就该能离线说明自己装着什么，而且据此可以只重跑
  章节
- ⚠️ **每一章走完整的常规流程，只有 handler 是指定的**（新参数
  `force_publisher='nature'`）：章节 URL 是 `link.springer.com/chapter/…`，
  常规判定会答 `springer_book`，而那个 handler 会把章节 DOI **再归一回书 DOI**
  —— 于是每一章都会去抓整本书。`force_publisher` 在**四个**判定点统一生效
  （`_resolve_publisher()`，有头/无头两条分支都经过它），否则两条路会给出不同答案
- ⚠️ **章节的 Crossref 记录常常没有年份**：实测这本书**每一章**的 `issued` 都是
  `[[None]]`（书本身写着 1999），而 Springer 的章节页上也没印年份。目录名是
  `{year}--{title}`，所以不借就是**每一章都落在 `0000--…` 下面**。新参数
  `metadata_overrides` 让书把自己知道的借给各章（年份、所属书名、ISBN、ISSN、
  `book_doi`），在 Crossref 合并**之后**覆盖，且只覆盖给出的键
- ⚠️ 顺带：`journal` 也要借。NatureHandler 给章节填的是 **"Nature"** ——
  一个 Springer 书的章节不是 Nature 的文章
- ⚠️ **Front Matter / Back Matter 有 PDF 但没有自己的 DOI**，没法作为独立条目跑。
  日志里逐条列出来，否则计数和目录对不上
- ⚠️ `complete_extraction_workflow()` **返回的是 `paper.md` 的路径**（pdf-only 时
  才是目录）。按"是目录"去拼章节清单会得到
  `…/paper.md/metadata.json`，报一句 `[Errno 20] Not a directory` ——
  第一版就是这么坏的，已改为归一化
- ✅ 实测 `10.1007/BFb0105906 --by-chapter`：书那一条
  `1999--Dynamical Systems, Plasmas and Gravitation/metadata.json` 带 `doi`、
  `ISBN: [9783540654674, 9783540492511]`、`ISSN: [0075-8450, 1616-6361]`、
  `chapters` 40 条、`supplemental: []`、`pdf: null`（这本书确实没有整本 PDF）；
  40 章里 **2 条没有自己的 DOI（Front Matter 与 Back Matter，逐条列出后跳过）**，
  其余 **38 章**各自产出
  `1999--<章节标题>/` 下的 metadata.json + paper.pdf + paper.md。
  整本跑完 **38/38 成功、0 失败**，38 个目录里三件产物一个不缺，`0000--*` 零个，
  每章的 `year` 都是 `1999`、`journal` 都是书名（不是 "Nature"），
  `book_doi`/`ISBN`/`ISSN` 都借到了。书的 DOI 在每章的 `metadata.json` 里出现**两处**：
  `book_doi`（说明"属于哪本书"）和 `additional_doi: []`（本仓既有的"这条记录还知道
  哪些 DOI"那个键，UFN 的双语版、OUP/Springer 书的章节清单都用它）—— 按通用键去读的
  人不必先知道 `--by-chapter` 这个约定。⚠️ 代价是**约 2 分钟一章**（整本约 75 分钟）：
  每章都走完整的常规流程

### springer_book：读捕获了，但 MathJax 拦截摘不掉

三处 `page.content()` 已改（落地页、`extract_metadata`、**目录分页页** —— 分页页
和章节页一样走 `goto_and_capture_document`），A/B 三轮 `paper.md` **md5 完全相同**
（`4441dd1e`，2076 行、431 行公式）。

- ⚠️ **但它进不了 `RAW_HTML_PUBLISHERS`，而且那一轮 noblock 是空跑**：拦截的决策点在
  **导航之前**，那时只有 DOI。而 `detect_publisher_from_url('10.1007/…')` 答
  **`unknown`** —— 识别靠的是 URL 路径里的 `springer.com/book`，重定向落地后才知道。
  于是三轮日志里 `不拦 MathJax` 都是 **0 次**，`DP_RAW_HTML_PUBLISHERS=springer_book`
  一点作用都没有
- ⚠️ **不能靠 `10.1007` 前缀去补**：Springer 的期刊也是这个前缀，走的是 NatureHandler。
  按前缀猜会把期刊一起判成 book
- 📌 所以**不要把 `springer_book` 加进那个集合** —— 加了是空操作，却会让人以为拦截
  已经摘掉了。章节走 NatureHandler 读原始响应，拦截留着只是多一层保险，不伤产出
- 📌 **书籍默认不下载补充材料**（`SUPPLEMENTAL_DEFAULT = False`）：书的"补充材料"
  就是它自己的每一章。显式的 `--supplemental` / `DP_SUPPLEMENTAL` **压过**这个默认，
  所以必须能区分"没设置"和"设成了 True"，这就是 `DP_SUPPLEMENTAL_SET` 的用处

- ⚠️ **绕过主流程的路径要自己传**：`springer_book` 会直接构造 `NatureHandler`
  并调它的 `extract_all()`，`process_with_handler` 根本不会为那个内层 handler 运行，
  于是 `_force_headed` 永远挂不上。这类嵌套调用必须手动把状态传过去
- `fetch_html_via_ladder(headless=...)` 的默认是 **True**：忘记传时宁可在无头批次里
  不弹窗（较安静的那个错误答案），但对有头运行它依然是错的 —— **显式传**

### 卡死防线（`evaluate` / `body()` / 下载落盘 都没有超时）

Playwright 里这几个调用**都不接受 `timeout=`**，也不受 `set_default_timeout` 管辖：
`page.evaluate()`、`response.body()`、`download.save_as()`、`download.path()`。
别处的等待全都有上限，所以「一次网络抖动把整批任务钉死」的地方就只剩它们 ——
而它们恰好在最热的路径上：每一张图、每一次页面内 API 取数、每一个补充材料、
每一个 PDF。防线在 `core/utilities.py`（publisher 也要用，依赖方向单向）。

⚠️ **`page.content()` 是第五个**，一样没有 `timeout=`。渲染进程崩溃时（Chrome 显示
"Something went wrong while displaying this page. **Error code: 9**"）它既不成功也不失败，
就一直等。实测 ScienceDirect `10.1016/j.jcpx.2019.100006`：预载已经捕到 10 条 API
响应、`page_raw.html` 也已落盘，随后标签页崩溃，整次运行**停在
`🛡️ 复用预载页面…` 再也不动** —— 需要的东西全在磁盘上。用 `content_with_timeout()`
（超时返回 `''`，不抛异常，因为所有调用点本来就把空 HTML 当"这页不行"）。

📌 **清点一次就会发现漏网**：报"某家已零 `page.content()`"之前要把
`extract_metadata` 这条路径也数进去 —— Cambridge、IEEE 的 `extract_metadata` 和 APS 的
参考文献兜底都是这么躲过检查的（已改）。取数阶梯的 `tab` 层和挑战通过后的重载读 DOM
也都包上了超时。当前剩余的 `content()` 只有三类：`get_page_html()` 自己的契约回落、
各家**声明过的**最后手段/纯归档、以及**尚未改造的 8 家**
（`acm`/`mdpi`/`oup`/`oup_book`/`opticsjournal`/`researching`/`science`/`springer_book`
—— 它们还在拦 MathJax，靠拦截保住公式，现状是自洽的）

📌 **但真正的修法不是加超时，是别去问那个页面**。原来的流程是"先让实时页面自证
（`page.content()`），失败了才回头看捕获" —— 顺序反了：捕获是**已经在手、已经落盘**的。
现在是：`_pick_page_by_url()` 只读 `page.url`（Playwright 自己的状态，不往渲染进程发请求，
**不可能卡**）选出页面，**捕获里有文章就直接离线继续**，只有捕获拿不出文章时才值得去问
实时页面。常规路径上主流程对正文页**一次 `content()` 都不调**。

⚠️ 其中 `download.path()` **本仓已不再使用**，`download_path_with_timeout()` 也随之
删除 —— 不是因为它会卡（那一层早就包住了），而是因为它交出的路径指向随页面消失的
临时产物，见下面那条。要落盘就用 `save_as()`，别把 `path()` 请回来。

⚠️ 还有**第四处，且不在 Playwright 里**：`_http_download_to()` 的流式循环。
`requests` 的读超时只在**套接字空闲**时触发，服务器一点一点吐字节就永远不算空闲。
实测：每 0.4 秒 1 字节的响应，在 `timeout=(15, 2)` 下**连流 24 秒，2 秒读超时一次都没响**。
补充材料里的视频最容易踩 —— 它们是唯一大到能让劣化链路「看着一直在动」好几个小时的东西。
所以那个循环另有一条 `DP_HTTP_TOTAL_TIMEOUT` 总时限，与读超时是**两个不同的钟**，
各管一种故障。

这条总时限**踩了两个坑，都是实测出来的**。改这段之前务必先读完：

- ⚠️ **只在循环体里看表是死代码**。`iter_content(chunk_size=64KB)` 会**阻塞在 urllib3
  内部**直到攒够一整块才 yield，所以涓流时循环体**一次都不会执行**。实测：60 秒里每
  0.3 秒 1 字节，迭代次数是 **0**；最后结束它的是「服务器自己停了 + 读超时」，与循环
  里那句判断毫无关系。第一版修复就是这么写的，看着合理，实则从未运行
- ⚠️ **关闭不等于取消**。要唤醒一个已经阻塞在 `recv` 的线程，只有
  `sock.shutdown(SHUT_RDWR)` 管用。同一个涓流服务器、都在 1.5 秒时动手，四种手段实测：

  | 手段 | 结果 |
  |---|---|
  | `r.raw.close()` | 8.81 s —— **没打断**（等于什么都没做） |
  | `r.close()` | 8.81 s —— **没打断** |
  | `r.raw._fp.close()` | 8.81 s —— **没打断** |
  | `sock.shutdown(SHUT_RDWR)` | **1.50 s —— 打断了** |

  所以看门狗线程走 shutdown；`close()` 留在后面只是为了归还连接池
- **两条分支都要，各管一种形状**：看门狗管「涓流」（循环体根本进不去），循环内判断管
  「稳定但永远传不完」（块正常到达，只是到不了头）。3 秒上限下两者都实测在 3.0 s 中断
- ⚠️ **`requests` 不校验 Content-Length**。服务器中途挂断时迭代**不会抛异常**，截断的
  传输看起来和完整的一模一样 —— 视频就会留下一个损坏文件却报成功，而本来能拿对的
  浏览器各层再也不会跑。所以落盘前比对声明长度（仅在没有 `Content-Encoding` 时可比，
  gzip 会改变长度）。中途**静默但不挂断**的服务器则由读超时兜住 —— 两种都有界，
  但走的是两条不同的路

- **为什么是「卡住」而不是「失败」**：连接停住不报错，页面内的 `fetch()` promise 永不
  settle，`evaluate` 就永不返回。而 `retry_download` **只在抛异常时重试** —— 于是一次
  卡死会把重试、回退低清链接、`fresh` 那一层**全部跳过**，后面什么都不再发生。
  这就是「这张图没下来」（没事，会重试）和「批次停在凌晨三点」（要命）的区别
- 两层都要，各自补对方的盲区：

  | 层 | 做什么 | 补的是对方哪个盲区 |
  |---|---|---|
  | 页面内 `AbortController` | 浏览器自己掐断请求，落进 snippet 原有的 `catch` | 悬着的传输会让**下一次** `goto(wait_until='networkidle')` 永远等不到 idle |
  | `asyncio.wait_for` | 真正的兜底 | 渲染进程本身卡住时，页面内的 `setTimeout` 根本跑不起来 |

- `DP_INPAGE_FETCH_TIMEOUT`（默认 90 s）和 `DP_HTTP_TOTAL_TIMEOUT`（默认 600 s）都是
  **死锁断路器，不是性能旋钮**：只该在传输真的不会结束时触发，不该去管「慢」。
  慢链路调**大**，别调小 —— 一个 500 MB 的真视频必须还能下完
- 图片的总时限单独收紧成 `DP_FIGURE_TIMEOUT * 3`：一张图拖这么久就不会来了，而一篇论文
  有几十张，这个上限是要反复付的
- ⚠️ **落盘一律用 `download.save_as()`，不要 `path()` + `shutil.copy`**。
  `path()` 返回的是 Playwright **自己 artifacts 目录**里的文件，而那个文件在
  页面/上下文关闭时就被删掉 —— 于是「取到路径」到「复制走」之间的每一行，都是一个
  **已经下载成功的文件会凭空消失**的窗口。而这些调用都在 `on('download')` 事件回调里，
  **没有任何地方 await 它们**，外层却会关掉 `download_page`（有头时那是新建标签页）。
  实测 IOP：`tab` 层已经拿到 PDF，却死在
  `[Errno 2] ... /tmp/playwright-artifacts-.../...`，还被当成「网络波动」去重试 ——
  等于把一次成功的下载丢了。补充材料那条更宽：取路径与复制相隔上百行，中间还夹着
  一次 `close()`
- `save_as()` 在 Download 仍存活时落盘，窗口不存在。⚠️ 但它**和 `path()` 一样没有超时**，
  所以照样要包一层（`download_save_as_with_timeout()`），否则只是把一种卡死换成另一种。
  它返回 `None`，**唯一诚实的成功判据是文件本身**：存在且非空
- `evaluate_with_timeout()` **抛**异常、`read_body_with_timeout()` **返回 `b''`** ——
  差异是故意的，为的是两者都不必改调用点：前者每处都已有 `except Exception` 兜底，且
  `retry_download` 认异常；后者每处都已把空 body 当成「没拿到，继续下一个」
- ⚠️ **`INPAGE_ABORT_JS` 必须拼进函数体*里面***：
  `"""async (u) => {""" + INPAGE_ABORT_JS + """ ...rest... }"""`。
  拼在箭头函数**前面**会让整个表达式变成两条语句，而 Playwright 对「看起来不是函数」的
  表达式是按表达式求值的 —— 每次调用、每个出版商都会立刻 SyntaxError。
  用 node 逐个 `--check` 过一遍再提交（7 处 snippet 全部验过）
- ⚠️ 毫秒值用 `.replace('__MS__', ...)` 而**不是** `%`：这些 snippet 满是 JS 花括号
- ⚠️ **空 body 绝不能算保存成功**。`download_figure` 里一旦返回文件名就等于告诉
  `retry_download`「成了」，于是重试、回退低清链接、`fresh` 层全被跳过，只留下一个
  0 字节的 `.jpg` —— 事后还分辨不出它和真图的区别

### ❌ IOP 的 `citation_pdf_url` 可能指向一个失效的主机

用户报告 `10.1088/1742-6596/2219/1/012030`：页面声明
`https://cloudflare.iopscience.iop.org/article/{doi}/pdf`，而真正的 PDF 在
**`/article/{doi}/pdf`，主机是文章页自己的 `iopscience.iop.org`**。
`cloudflare.iopscience.iop.org` 现在 CNAME 到一个 CloudFront 分发，不是站点
（多半是旧链接残留）。

- 📌 `IOPHandler._normalize_pdf_url()`：**保留路径和查询串，scheme + 主机取最终页面 URL**
  （`actual_base_url`，即 `page.url`；页面没了退而取钉住的 `_landing_url`）；
  相对路径用 `urljoin` 补全。⚠️ **主机名不硬编码**：判据是「声明的主机 ≠ 落地主机」，
  不是「是不是某个已知的坏子域名」—— 落地 URL 是唯一知道文章住在哪的东西。
  主机一致时原样不动；改写时打印一行，免得日志里的链接和页面上的对不上；
  两个 URL 都不知道时原样返回（相对路径会明说补不全），不去猜一个主机
- ✅ 实测同一条 DOI：`↪ citation_pdf_url 的主机 cloudflare.iopscience.iop.org 已失效`
  → `链接: https://iopscience.iop.org/article/…/pdf` → `paper.pdf` **3.64 MB**
  （PDF 1.4、7 页），`metadata.json` 的 `pdf_link` 也是改后的地址

### ❌ IOP 的 md 里残留 `{xmlns:xlink="http://www.w3.org/1999/xlink"}`

用户报告。**命名空间声明不是内容**，而 pandoc 会把它不认识的属性原样写成花括号
后缀（本仓已记过三次：ACM 的 `data-style`、OUP 的 `path-from-xml`、MDPI 的
`aria-label`）。IOP 的标记是 JATS 转出来的，`xmlns:xlink` 留在元素上。

- 📌 **结构层**：`wildcard.prepare_mathjax_html_fragment` 里把所有
  `xmlns` / `xmlns:*` 属性删掉。⚠️ **必须排在 `<a xmlns:xlink>` 那个 unwrap
  之后** —— 那条判据认的正是这个属性，先删就等于把它关掉
- 📌 **文本层兜底**：`cleanup_markdown` 再删一次 `{xmlns…="…"}`。整篇文档那条
  转换路径（`convert_html_to_markdown`）不经过片段准备函数，只改一处会漏
- ⚠️ 本机 `captured_data` 里已经没有 IOP 存档，所以**没有端到端复跑**：验证是
  `git worktree` 的改前/改后对照 —— 带 `xmlns:xlink` 的 `<a>`/`<span>` 片段现在
  输出干净文本，而五个不含该属性的代表性片段（公式、表格单元格、引用、
  `style` 属性）**逐字节相同**

### IOP 表格：符号表、脚注、以及一次没人读的重复转换

用户报告 `10.1088/2515-7647/ac9e2f` 的 `### List of symbols` / `### List of
abbreviations` 在 md 里是**空白**，Table 9 的脚注也不见了。一个报告牵出三层：

- ❌ **`div.tableBox` 两条路都不认**。那两节的内容是**没有 `data-toolbar-type` 的
  普通 `<table>`**（30 行 / 110 行），而正文遍历只递归 `div.article-text`、只渲染
  `table[data-toolbar-type="table"]`。现在正文遍历认 `div.tableBox`
- ⚠️ 改完暴露出**标题兜底在向前扫整个文档**：`find_previous('strong')` 抓到了分页
  按钮，符号表标题成了 `**Next**`。搜索范围收进表格自己的容器
  （`div.boxout` / `div.tableBox`），且必须在表格**之前**；找不到就**不输出标题行**
  —— 原来会输出一个空的 `****`，看着像渲染 bug
- ❌ **IOP 把表格脚注放在表格外面**：`div.boxout` 里表格之后的 `<p><small>`。只提取
  `<table>` 必然丢，而它们正是"这些数字什么意思"的定义（Table 9:
  `^*^ Kerr coefficient is defined in the paper as K = Δn/λE²`）。
  `_table_footnotes()` 取它们，走同一套公式管道
- ⚠️ **脚注必须加在 `_table_element_to_md()` 里**：IOP 的表格由**两个不同的遍历**
  到达（`_walk_iop_body` 的 `div.boxout` 分支，以及裸 `<table>` 分支），只有这个函数
  是两条路的公共点。我第一版加在 `extract_tables_from_html()` 上，离线测试显示
  "脚注有了"，**md 里却什么都没有** —— 因为那条路的产出没人读（见下）
- ❌ **`metadata['_tables']` 从头到尾没有任何代码读取**。md 里的表格来自正文遍历，
  而 `extract_tables_from_html()` 的结果赋给 `_tables` 后就再没被碰过。在表格多的
  文章上这是**单项最贵的开销**：实测 46 秒，把 6,428 个单元格**第二遍**转成 Markdown
  然后扔掉。已删除该调用
- 📌 **教训**：这种"算出来、存进 metadata、没人读"的死代码不会报错，只会让每篇多花
  一倍时间；更糟的是它会**让人把修复加在错误的路径上还以为修好了**。改之前先确认
  产出到底从哪条路来
- ✅ 实测该篇：md **3,634 → 3,804 行**，表格行 **823 → 963**，Kerr 脚注 1 处、符号表
  2 处、图片 8 个不变；另一篇无表格的 IOP（`10.1088/0741-3335/51/3/035013`）
  115 行、33 条参考文献，不受影响

### `RAW_HTML_PUBLISHERS` 的 handler 不回落渲染后 DOM

`get_page_html()` 的回落链现在是：**捕获 → view-source 重取 → 空**。不再有
`page.content()` 那一层。

- ⚠️ **渲染后 DOM 不是原始响应的"弱化版"，它是另一份文档**：MathJax 已经把 TeX
  换成 SVG，剩下的只有无障碍朗读串。拿它产出的 md **看着完整、公式全丢**，而且
  事后分辨不出它和正常产出的区别 —— 混进语料库比缺一篇更糟
- 📌 **而且它几乎救不回什么**：捕获没拿到、view-source 重取也失败，说明页面本身
  多半就没加载出来，实时 DOM 大概率同样是空的
- 📌 这不是新规矩，是补齐：Cambridge 和 Wiley 的 **handler 级**回落早就因为同一
  理由删掉了，漏的是契约里低一层的这处
- ⚠️ **只对集合里的 handler 生效**。没有声明 `PUBLISHER`、本来就是按渲染后 DOM 写的
  handler 仍保留 `content()` 回落，`content_with_timeout` 那层也必须留着 ——
  那条路径的卡死风险依旧存在
- ✅ 实测：IOP `10.1088/2515-7647/ac9e2f` 正常路径不受影响（3,634 行、823 行表格、
  8 图）；构造 view-source 失败的场景，IOP 返回空并打印
  `⛔ view-source 也失败 —— 返回空正文，不读渲染后 DOM`，而未声明 `PUBLISHER` 的
  handler 仍拿到 DOM

### pandoc 的 `--mathjax` 写法按版本探测，不写死

新版 pandoc 对 `--mathjax` 每次转换都打一行
`[WARNING] Deprecated: --mathjax. Use --math-method=mathjax[:URL] instead.`
—— 而这个调用是**按公式**发生的，公式多的文章会把日志埋掉。

- ⚠️ **但两种写法在版本间不重叠，哪个都不能写死**。实测本机 pandoc **3.1.3**：
  `--mathjax` 正常且**无 warning**，`--math-method=mathjax` 直接
  `Unknown option --math-method.` —— 直接换写法会让旧版机器全部报错
- 📌 `_mathjax_args()`：进程内探测**一次**（拿一个 `<p>x</p>` 试），**新写法优先**，
  失败退回 `--mathjax`，两个都不行就不带 math 参数（宁可转换质量降级，也不要不转）
- ✅ 实测：本机探测出 `('--mathjax',)`、`MathML→LaTeX` 仍是 `$E = mc^{2}$`；
  模拟新版 pandoc（让新写法成功）探测出 `('--math-method=mathjax',)`；
  表格产出与基准**逐字节相同**

### ❌ 新版 pandoc 的 `gfm` 公式带反引号（`normalize_gfm_math`）

本机 pandoc 从 3.1.3 升到 **3.7.0.2** 之后，`gfm` writer 把行内公式写成 `` $`x`$ ``、独立公式写成
`math` 围栏。`mathml_to_latex_pandoc` 用的正是 gfm，而调用方只剥美元符号，于是反引号
**留在公式里面**（`` $$ `Y = …`\tag{1} $$ ``）—— **所有走 MathML 的出版商都受影响**，
实测 ScienceDirect 的存档 `10.1016/j.crme.2014.06.011` 有 83 行中招，需重跑。

- 📌 在共用函数里把输出归一回 `$x$` / `$$x$$`；不靠 `gfm-tex_math_gfm` 关扩展 ——
  旧版 pandoc 不认识这个名字，会直接报错。旧写法经过它不变
- 另有三处直接用 gfm 转表格：`wildcard` 和 `tandf` 的公式先换成占位符，不受影响；AIP 的已补

### 表格多的文章曾像卡死：每个单元格都在起 pandoc

❌ **实测**：IOP `10.1088/2515-7647/ac9e2f`（*"…data tables and best practices"*，
HTML 1.8 MB、**6,428 个表格单元格**）停在 `Step 3.5️⃣ 生成Markdown` 不动。
**不是死锁** —— CPU 一直在 10% 左右，只是慢到看不出在动。`faulthandler` 的栈：

```
extract_tables_from_html → _process_table_cell → convert_html_fragment_to_markdown
  → pypandoc.convert_text → _validate_formats → get_pandoc_formats()
      └─ subprocess.communicate
```

两个叠加的原因：

1. **`pypandoc` 每次转换前都另起一个 pandoc 去问"支持哪些格式"**，答案一个进程内
   永不改变 → 每格 **2 次**进程启动。`html_to_md_converter` 里 memoize 掉
2. **`_process_table_cell(str(cell))` 传的是整个 `<td>…</td>`**，不是内容。改成
   `decode_contents()`
3. 片段级 `lru_cache` —— 单元格重复率高（2,276 个 pandoc 片段里只有 1,803 个不同）

**100.4s → 45.9s，pandoc 6,428 → 2,972 次，表格输出与基准逐字节相同。**

- ❌ **试过"纯文本跳过 pandoc"的快路径（28.8s），已回退**。它不等价：pandoc 的
  Markdown writer 会规范化标点、转义标记字符 —— 实测 `100–150 ps` 出来是
  `100--150 ps`、`&lt;38 MHz` 出来是 `\<38 MHz`。手工复制那套转义是在猜，而
  **表示悄悄漂移会让新旧产出再也无法比对**。宁可慢一倍
- ⚠️ 判断"是不是死锁"要看 **CPU 时间是否在增长**（`/proc/<pid>/stat` 的
  utime+stime），不要只看没有输出。这次正是靠它区分"慢"与"卡"
- ⚠️ `pypandoc.convert_text` **本身没有超时** —— 这次只是慢，但 pandoc 真挂住时
  整个批次会无声停住，与本仓那一串「没有 timeout= 的调用」同源。尚未处理

### 我们自己造的文件名也要有上限（`safe_download_name`）

❌ **实测报错**：`OSError: [Errno 36] File name too long:
'/tmp/dp_dl_.../div-class-title-51-5-w-monol…'` —— 某个 PDF 的 URL 路径段里塞着
整篇标题（实测 basename **469 字节**），而 `download_via_cdp_stream` /
`_save_captured_body` 直接拿 basename 当文件名。

- ⚠️ **最坏的时机**：字节**已经取回来了**才在写盘这一步失败，于是整层报「未拿到文件」
- 📌 `core.utilities.safe_download_name()`：按**字节**截到 200（ext4 每组件 255，留出
  `.crdownload`、`_1` 这类后缀的余量），**保留扩展名**（下游的 `_detect_and_rename`
  和媒体类型判断都看它），并且不切断多字节 UTF-8 字符
- ⚠️ **它和产出目录那套上限不是一回事**，别混：`MAX_STEM_BYTES`（补充材料）、
  图片的 `name_cap`、`WINDOWS_CHILD_RESERVE` 是**一组**，共同约束**最终产出路径**；
  `safe_download_name` 只管**临时下载目录里由 URL 推出来的名字**
- ✅ 实测：469 字节的 basename 走完取流路径，落盘 50,016 字节、文件名由调用方给的
  `paper.pdf`，不再有 Errno 36

### Windows 路径预算（`organize_paper_output`）

Windows 拒绝任何超过 **MAX_PATH(260)** 的路径，且报的是
`[Errno 2] No such file or directory` —— 对一个**明明存在**的目录说「不存在」。
实测：156 字符的标题放在 `C:\Users\…\captured_data`（55 字符）下，补充材料路径达
**272 字符**（超 12），于是 `paper.pdf` 和图片都下来了、**只有补充材料全军覆没**。

- ⚠️ **原有的长度保护全是「单个组件」上限，挡不住这个**：标题 150 字符、补充材料
  stem 200 字节（ext4 的 255 字节/组件）、图片名 180 字符 —— 它们各自都合法，
  加起来仍然超。Windows 限的是**整条路径**
- 所以 `organize_paper_output()` **按输出根目录的实际长度反推**标题上限：
  `259 - len(root) - 1 - WINDOWS_CHILD_RESERVE - len("{year}--")`，
  钳在 `[20, 150]`；根目录深到连下限都放不下时**明确告警**，不静默截断。
  Linux 不受影响，仍是 150（否则会悄悄改变既有语料的目录名）
- ⚠️ **预留值必须按"最长的尾部"算，不是"最深的那条路径"** —— 这两者不是一回事，
  我第一版就栽在这：只算了补充材料（更深），漏了图片（更长，且直接躺在论文目录下）：

  | 尾部 | 长度 |
  |---|---|
  | `\supplemental\` + stem(80) + `.docx` + `_100` | 103 |
  | 图片名（Windows 上限 80）+ 分隔符 | 81 |
  | `\html\page_raw.html` | 19 |

  `WINDOWS_CHILD_RESERVE = 104` 覆盖三者
- ⚠️ **三个常数是一组，改一个就要重算这张表**：`WINDOWS_CHILD_RESERVE`
  （`core/utilities.py`）、`MAX_STEM_BYTES`（补充材料）、`name_cap`（图片）。
  第一版把预留写成 96 而最坏尾部是 100 —— **差 4 个字符，等于把要修的 bug 放回去**，
  是逐项相加才发现的，不是看出来的

### 一份 HTML 只落一次（`page.html` 已删除）

- 产出目录里正文页只有 **`page_raw.html`** —— 服务器发的那份。**不再写 `page.html`**
- ❌ 它原本是"渲染后 DOM，且只在与原始响应不同时才写"。全部 handler 转完后，
  **没有任何东西能产出既不同、又是新视图的那份**，实测：

  | handler | 会写进 page.html 的是 | 实测 |
  |---|---|---|
  | 其余 17 家 | 与原始响应相同 | 分支恒为 no-op |
  | IEEE | REST body | 与它已落盘的 `rest.html` **逐字节相同**（68,270 B）|
  | SPIE | fulltext HTML | 与 `fulltexthtml.json` 里的 `fullTextHtml` **62 行逐行相同** |

  也就是说它只是把目录里已有的文件再抄一份，名字却承诺"第二个视图"
- 同时删掉的还有 `PageCapture.land()` 的 `rendered_html` 参数 —— 两个调用者早就不传了
- ⚠️ 旧目录里残留的 `page.html` / `source.html` 不会被自动清理（实测存档里有 74 个），
  看时间戳，别把上次运行的产物当成本次的
- 📌 **已改造的 handler 不再专门取一份渲染后 DOM 来归档**。ScienceDirect 和 Optica 原本
  为此调一次 `page.content()`，产出的 `page.html` 与 `page_raw.html` 字节相同、而且没人读。
  现在 `fulltext_data` 直接交回原始响应，`page.html` 自然不再出现
- ⚠️ **也不再有"退回渲染后 DOM"的最后手段**（Cambridge、Wiley 原本有，且是声明过的）。
  那份 DOM 上 MathJax 已经把公式换掉，产出**看着完整、公式全丢**；现在返回**空正文**
  并打印，理由同「宁可保留一个空正文的 md」
- 📌 **主流程也不再读渲染后 DOM**。`navigate_with_capture` 原本每次导航后都
  `page.content()` 一次（喂挑战检测、并在无头路径上落 `page.html`），两件都不需要它：
  挑战页的标记就在**服务器发的那份**里（`_cf_chl_opt`、`Just a moment` 标题、
  `challenge-platform` 路径，均实测于 `page_raw.html`），而 `page_raw.html` 就是归档。
  挑战通过后的重载同理，直接取监听器新收到的那份文档
- 📌 **全流程只剩一处 `content()`**：`_looks_like_article_page`，且**只在捕获里没有文章时**
  才调用 —— 那时问页面正是唯一的办法
- ⚠️ `fulltext_data == raw_server_html` 这个判断**不泄露**（纯字符串比较，两个值分别来自
  handler 和捕获）。它现在只为**尚未改造的 8 家**存在；对已改造的 11 家恒真、永远走
  "不另存"。**最后一家改完时，这个分支连同 `page.html` 一起删掉**
- ⚠️ 旧目录里残留的 `page.html` / `source.html` 不会被自动清理 —— 看时间戳，别把上次运行的
  产物当成本次的
- ⚠️ handler 大多把原始响应原样交回当 `fulltext_data`，于是两个名字装同样的字节 ——
  实测存档 **57 篇里 30 篇** `page.html` 与 `page_raw.html` 逐字节相同。现在"有 page.html"
  才真的意味着存在第二个视图
- ❌ `headless_initial.html` **已取消**：它写的是 `raw or rendered`，也就是上面两个之中
  的一个，实测 **5/5** 与 `page_raw.html` 逐字节相同
- ⚠️ 正文页的 HTML **只由主流程落盘**。handler 侧剩下的写入都不是正文页：
  Wiley / Optica 的 `source.html` 仅在 view-source 救援触发时写（写了就说明预载捕获落空，
  是个要查的信号）；Cambridge 的 `page_shell.html` / `page_fr.html` 是重取阶梯的证据；
  IOP / APS 写的是**补充材料页**

### 预载的 DOI 判定看捕获，不看页面

- ❌ 旧判据只读 `document.body.innerText`。**客户端渲染的页面永远过不了**：
  IEEE 把书目元数据以 JSON 塞在 `<script>`（`xplGlobal.document.metadata`）里，
  Angular 之后才填 DOM。实测 `10.1109/pac.1997.752724`：标题正确、`cf=✗`、
  `body=2465` —— DOI 判据和 `>5000 字` 兜底**都不可能触发**，于是每篇 IEEE
  都空等满 60 秒，最后报一句根本没发生的「挑战未在 60s 内通过」
- ❌ **第一版修复是在页面里查 `outerHTML`，那是错的方向**：它要让渲染进程把整份
  DOM 序列化成几百 KB 再传出来 —— 又重又不像真人浏览器的动作，而要找的 DOI
  本来就在**已经到手的响应**里
- 📌 现在**先看捕获**（`Network.getResponseBody`，纯 CDP 命令，渲染进程里什么
  都不跑、页面无从观察），捕获里没有文档时才问页面，且**只问 `innerText`**
  —— 循环本来每轮就在读它。实测 IEEE：`✅ DOI […] 见于捕获的响应，挑战通过
  （页面 3793 字）`，仍远低于 5000 的兜底门槛
- ⚠️ 日志要说清**哪一份**答的。旧措辞「已出现在页面」配上 `（0 字）` 看着像 bug，
  其实是服务器发的那份在说话 —— 而那正是好情况
- 📌 同一条原则也用到了 `want_html`（取数阶梯 `fresh` 层取 HTML 页面）：一次性
  Chrome 既然已经先附着再导航，响应就在手，优先从捕获里取（用
  `pick_raw_article_html` 选，不是 `[-1]`），取不到才回落
  `fetch_page_html_via_cdp()` 的 `outerHTML`
- ⚠️ **轮询循环里仍有页面内调用**，去不掉：`document.title`、`body.innerText`、
  挑战 DOM 标记 —— 挑战 widget 是脚本**注入**的，服务器发的那份里没有它

### 交给调用方判定的那份 HTML，也必须用 `pick_raw_article_html()`

❌ **实测踩过（2026-09-20）**：把预检从"读渲染后 DOM"改成"读捕获的文档"时，
`navigate_with_capture` 返回的是 `capture.documents[-1]` —— 而它一路传给
`is_bot_challenge_page()` 做拦截判定。后果是 **AIP 每一篇都被判成拦截页、
每一篇都退到有头**，而日志里同时印着 `DEBUG: is_challenge_page=False`、
真文章 URL、真标题、`page_raw.html` 419,015 字符。

- 📌 成因就是 `[-1]`：监听器记下**每一个** ok 的 HTML 文档 —— doi.org 跳转、
  挑战页、以及文章拉进来的**每个 iframe 文档**（AIP 文章页有 10 个）。
  `[-1]` 取的是"谁最后加载完"，于是某个带 `perfdrive` 字样的第三方 iframe
  成了判定依据。把**服务器发的那份**拿去跑判定：21 个挑战标记**命中 0 个**
- ⚠️ 同一个坑本仓早就写过（见下一节「不要用 `[-1]` 取它」），我改的时候只把
  **落盘**那条路换成了选择器，漏了**交给调用方判定**的这一份 ——
  一个坑两个出口，只堵一个等于没堵
- 判定的那份和落盘的那份现在是**同一份**；`[-1]` 留作兜底（真被挑战时本来就
  该让调用方看到挡板页）
- 📌 **排查方法值得记**：同一台机器、同一 IP、二十分钟内跑三种代码 ——
  旧代码（拦 MathJax、读渲染后 DOM）✅ 无头；今天的 HEAD ❌ 被判拦截；
  HEAD + 本修复 ✅ 无头、367 行与旧代码逐项一致。三次对照才把"IP 信誉"
  这个看似合理的解释排除掉 —— 我一度据此下过结论，是错的

### 原始响应的捕获与选取（`_raw_server_html`）

正文页的响应由 `page.on('response')` **被动**捕获——不发额外请求、不在页面里执行任何东西，
拿到的就是 view-source 所见的 JS 前字节（已用受控实验证实：故意写坏的属性引号与
`<HTML>` 大小写在其中原样保留，而 `page.content()` 会把它们规范化）。

- ⚠️ **不要用 `[-1]` 取它**。监听器会记下**每一个** ok 的 HTML document：doi.org 的重定向跳转、
  挑战页、iframe 文档，最后才是文章。取"最后一个"是假设文章排在末尾，而这不保证——
  一旦猜错，调用方会**静默地**去解析一张挑战页，然后报告「0 个图」而不是报错。
  用 `core/utilities.pick_raw_article_html()`：在带 `citation_*` 或本文 DOI 的候选里
  挑**内容最多**的那一份，一个都没有就在全部候选里挑最长的
- ⚠️ **判据是「体量」，不是「位置」，也不是「第一个带标记的」**。设防的出版商会对
  **同一个 URL** 答两次：过 bot 检查**前**一次、**后**一次。实测 ScienceDirect 的
  `…/pii/S221137972100245X?via=ihub` 就有两个文档响应，只有第二个带元数据 ——
  而**两个都可能带 `citation_*`**，只按标记挑就会拿到过检前的空壳，最后报出一篇
  没有作者、没有图的文章。空壳短、真页面长，体量才是能用的信号
- 📌 早先那版是「最后一个带标记的，否则 `[-1]`」，并承诺「永不比 `[-1]` 差」。
  这个承诺已被**故意**去掉 —— 空壳若恰好排在后面，`[-1]` 正是选错的那一个
- ⚠️ **绝不可把 `page.content()` 塞进这个列表**。CF 旁路路径曾经这么做（"至少有点东西"），
  结果是渲染后 DOM 冒充原始响应：Optica、Cambridge 读 `_raw_server_html` 正是为了拿到
  MathJax 尚未破坏的 TeX，喂给它们渲染后的 DOM 等于**悄悄取消了这项保护**，而且让
  `get_page_html()` 自己的回落机制失效（它本来就会在没有原始响应时调 `page.content()`）。
  什么都不放，反而让来源诚实
- ⚠️ **`fulltext_data` 会绕过你在 `extract_all` 里做的选择**：主流程把它原样传回
  `convert_to_markdown`，所以 handler 即使自己读了原始响应，落到 md 的那一步仍可能
  在解析渲染后 DOM。ScienceDirect 就这样漏了 2 个公式 —— MathJax 3 的 CHTML 不带任何
  annotation，剩下的只有无障碍朗读串，于是摘要里出现
  `$\text{[math: 10 to the 17th power times watts divided by centimeters squared]}$`，
  而**同一份原始响应里就有源 MathML**。SD 现在把原始 HTML 钉在 `self._extraction_html`
  上，`convert_to_markdown` 优先读它；`page.html` 仍存渲染后 DOM，只作诊断用
- 📌 **IOP 已不再读实时 DOM**：`extract_metadata` 与 `extract_all` 都改用
  `self.get_page_html(page)`。实测 13 篇 IOP 产物，仅凭 `page_raw.html` 提取出的图数与
  磁盘落盘图数 **13/13 一致**，正文/参考文献数也与改前逐项相同 —— 所以正文页上只剩
  **导航 + 被动监听**
- ⚠️ 但**离线化不等于不被打分**：ShieldSquare 的 profiler 在页面加载时就已同页运行
  （`perfdrive`/`__uzm` 在抓到的 HTML 里都在），而被动捕获本身也要求页面真的加载过。
  省掉的是「加载之后还在页面里动手」，不是「这次访问有没有被评分」
- ⚠️ **老存档里的 `page_raw.html` 不都是原始响应**。`9149ab4` 之前，CF 旁路路径会把
  `page.content()` 塞进 `_headed_raw_html`，于是渲染后 DOM 会冒充原始响应落盘。
  实测 12 份 IOP 存档里有 2 份带**真实的** `<mjx-container>` 元素（剔除
  `<style>`/`<script>` 后仍在），两份的写入时间都早于该提交。拿老存档做离线回归时
  要先看时间戳。⚠️ 反过来，**光用子串 `mjx-container` 判定是错的** —— MathJax 的
  `<style id="MJX-CHTML-styles">` 里全是同名 CSS 选择器，按子串数会得到「29 处」
  而元素其实只有 1 处；这个误判本仓踩过一次

- ❌ **预载捕获曾只按 mime 判"文档"，不看请求类型**（用户报告 `10.1109/tvcg.2009.28`）：IEEE 的
  REST 正文是 XHR，却以 `text/html` 响应，于是混进文档池。多数文章的正文里没有自己的 DOI，不会被选中；
  这篇正文里出现 2 次，又比落地页大（97,393 vs 55,834），就被当成了文章 —— 找不到页面、没有 articleId、
  没有 PDF，md 只有 22 行。现在 `absorb_cdp` 要求 `type == 'Document'`，其余归 API 捕获，IEEE 正文顺带可复用。
  ✅ 该篇 355 行 / 7 图 / PDF / 补充材料；IEEE ACCESS、SD、APS 各一篇正常
- IEEE 的 `/references` 不带参数只回前 30 条，所以请求 `?start=1&count=1000`；带分页参数的请求不复用捕获（捕获只比路径，页面自己那次可能只有第一页）

### `block_mathjax` 已整个删除

用 `page.route` + `route.abort()` 掐掉 MathJax 脚本，是**页面内干预**——被中止的
子资源请求在页面里看得见。现在全仓**没有任何 `page.route`**。

- 📌 **理由不是"用得少了"，是它已经什么都不保护**。所有 handler 都读捕获的原始响应，
  而原始响应里 MathJax 根本没跑过。对**没有 handler 的出版商**，兜底是主程序把
  `page_raw.html` 落盘、供日后照着写 handler —— 那份也是响应。拦与不拦，我们要看的
  字节完全一样
- ❌ **我一度报告过"它还守着 `10.1007`(Springer) 和未知出版商"，这个说法站不住**。
  `10.1007` 之所以会被拦，只是因为**判定发生在导航之前**、那时只有 DOI 而
  `detect_publisher_from_url` 答 `unknown` —— 可真正接手的是 `springer_book`
  和 `NatureHandler`，两个都读原始响应。那是**判定时机的产物，不是谁的需求**
- `10.1515`（De Gruyter）同理，且目前没有相关文章；日后要抓就写专门的 handler
- ⚠️ **唯一真的变了的地方**：`get_page_html()` 最后那层回落 —— 捕获为空**且**
  view-source 也失败时读 `page.content()`，那份 DOM 现在没有任何东西拦着 MathJax。
  它本来就会打印降级提示，现在提示词改成「公式可能已被 MathJax 替换」
- `RAW_HTML_PUBLISHERS` **保留**，但含义只剩一条：**谁享受 view-source 救援**。
  ⚠️ token 是从 handler 的 `PUBLISHER` 读的，**光写在集合里没用** —— IEEE 和 SPIE
  在集合里却一直没声明 `PUBLISHER`，等于从没拿到过救援，已补上
- `should_block_mathjax()` 和 `DP_RAW_HTML_PUBLISHERS` 一并删除（那个环境变量是为
  逐家 A/B 存在的，八家做完就没有用处了）

### 有头 / 无头必须行为一致

两者只是同一个 Chrome 的两种模式，**流程应当一样**；只有"浏览器本身怎么开"允许按模式分叉
（例如一次性 Chrome 必须跟随本次运行的模式，见 `is_headed_run()`）。

- ⚠️ **主文件里「加载页面」这一段有两套实现**：有头走预载 + 主流程监听器，无头走预检；
  而**无头可直连的出版商在 `:3604` 之后直接 `process_with_handler(...)` 然后 return**，
  连主流程那段都不经过。于是"补在主流程"对它是无效的
- ❌ 实际踩过：`_captured_api` 只有预载 CDP 供货，**无头下 handler 的"复用捕获"是恒假死代码**。
  症状不是报错，而是**静默少拿东西**（APS 会照旧去访问 supplemental 页面，SD 会重发正文请求）
- 现在三条路径都收 API 响应：预载 CDP、主流程 `_headed_on_response`、预检 `_headless_on_response`；
  判据只有一份（`core/utilities.api_harvest_patterns` / `url_wants_api_harvest`），
  `chrome_session` 里的同名私有名字是再导出
- 📌 钉到 handler 上的状态统一走 **`pin_capture_on_handler()`**，两条分支都调它 ——
  这是针对"下次又只落一边"的结构性防护，新增状态改一处即可
- ✅ 实测 `10.1017/hpl.2019.36`（无头直连）：`✓ 预检捕获 API 响应 6 条（最大 268,124 字符）`，
  与关闭捕获的对照组相比 md 913 行、参考文献 390 条完全一致

### 每一次 CDP 加载的响应都要收（`absorb_preload_capture`）

- ⚠️ **不是某一家出版商的事，是主程序的职责**。任何一家只要走到 Fallback，
  以前都等于没捕获，handler 会重发页面刚刚取过的请求
- ❌ 两个漏洞（都已修）：**Fallback 那次 `bypass_cloudflare_cdp` 的
  `result["responses"]` 根本没人接**；第一次预载**只在 `success` 时才吸收**
- 📌 第二条尤其要紧：**SPIE 对没有 referer 的冷启动 tab 大概率拦**，所以"预载失败"
  是常态不是例外 —— 而失败的那次加载里，页面往往**已经把 fulltext 和 supplemental
  都取回来了**，只是 DOI 校验没过。现在两处都在**读取成败之前**就先吸收
- 收下失败加载的响应是安全的：文档由 `pick_raw_article_html` **按体量在带标记的候选里挑**，
  挑战页又短又没有 `citation_*`，只会多一个必输的候选；API 按 requestId/URL 分别存，
  挑战页产生不了 `/article/fulltexthtml` 这种键。两次加载的捕获**累加**
- ✅ 实测 `10.1117/1.APN.4.3.036004`：`预载捕获 API 响应 2 条（最大 138,704 字符）`
  → 正文与补充材料**都复用捕获、零重复请求**，补充材料落为出版商自己的文件名

### 预载期间的响应捕获（`bypass_cloudflare_cdp` → `result["responses"]`）

有头运行时，正文页是**纯 CDP 预载**打开的——在 Playwright 连接**之前**。于是
`page.on('response')` 那个监听器**永远看不到主文档**：它诞生时页面早已加载完毕。
后果曾经是三处彼此看似无关的毛病，其实同一个病根：

| 症状 | 原来的绕法 |
|---|---|
| IOP 每次都打印「未捕获到原始响应，改用 view-source 重取」 | 页面内再 `fetch()` 一次（两次 `page.evaluate`） |
| APS 的 `abstract_html` 被静默跳过 | 退回读实时页面（`aps.py` 注释里有记载） |
| `page_raw.html` 不落盘 | 无 |

现在预载自己把响应记下来，交回 `result["responses"]`，主流程并入 `_headed_raw_html`，
由 `pick_raw_article_html()` 选出正文那一份。**实测 EPL `10.1209/0295-5075/122/14004`：
「未捕获到原始响应」一行消失，`page_raw.html` 正常落盘 217,068 字节**，正文页只剩
导航与被动监听。

- ⚠️ **但这个捕获是有竞态的，会漏掉主文档，别当成必然成立**。tab 是用
  `_create_new_tab(debug_port, url)` **直接开在目标 URL 上**的，Chrome 立刻开始取主
  文档，而我们要等连上 WebSocket、发完 `Network.enable` 之后才收得到事件 —— 主文档
  的 `Network.responseReceived` 如果赶在 enable 之前发生，就再也补不回来。
  实测 ScienceDirect `10.1016/j.rinp.2021.104097`：**收到 110 条响应事件，
  Document 0 份**，于是 `page_raw.html` 没有生成（该篇 body 稳定耗时 14 秒，
  比 EPL 那篇的 6 秒慢，主文档反而更早就到齐了）
- 📌 这对 ScienceDirect 暂时无害 —— 它的正文走 `/sdfe/arp/pii/{pii}/body` API，
  本就不依赖主文档响应。但「同一 URL 会答两次、要挑过检后那一份」这件事，
  在捕获落空时**根本轮不到 `pick_raw_article_html` 去挑**
- 🔧 要根治就得把顺序倒过来：先建空白 tab → 附着并 `Network.enable` → 再
  `Page.navigate` 到目标。⚠️ 注意不能退回「开在 `chrome://newtab` 再用 JS 导航」那
  条老路——本仓记过，WebUI 页面会**静默拒绝**跳转到公网，轮询会一直看到
  `title='New Tab' body=0`

- **事件只能在 `_send` 里收**：它是本模块唯一读 socket 的地方（`if "id" not in resp`
  那一行原本直接丢弃事件），所以捕获挂在那里，35 个调用点一个都不用改
- ⚠️ **用 `contextvars.ContextVar` 而不是模块全局**：正文预载与 PDF 一次性 Chrome 都
  会进 `bypass_cloudflare_cdp`，asyncio 下可能同时在飞。全局会把一个页面的响应混进
  另一个的字典里 —— 那比捕获不到更糟，因为混出来的东西**看着像一份有效捕获**
- ⚠️ **`result["responses"]` 必须在字典构造那一处就种好**。该函数有 5 个成功出口、
  外加超时、最外层 except 和「拿不到 ws_url」的提前返回。只在成功路径上加键，
  其余路径的调用方 `.get("responses")` 会**静默拿到空**
- ⚠️ **`Network.enable` 不再是可有可无的**。它旁边那句注释曾说 `Page.enable`/
  `Network.enable` 是多余的、可以考虑删掉 —— 现在删了就会悄无声息地清空所有捕获
- ⚠️ **取 body 必须在 socket 关闭前**：Chrome 把响应体放在渲染进程的缓冲里并会**驱逐**，
  `async with` 一退出就再也取不到。所以每个出口在 `return` 前都调
  `_harvest_document_bodies()`；超时路径也调 —— 没通过判定的页面照样可能已经
  交付了一份完好的文档
- **Document 全取，XHR/Fetch 只取名单上的**（`_DEFAULT_API_HARVEST`：ScienceDirect
  的 `/sdfe/arp/`、IEEE 的 `/rest/document/`、APS 的 `/fulltext/10.` 与
  `/supplemental/10.`）。图片、CSS、字体也各有 requestId，逐个 `getResponseBody`
  会让每篇论文多出几十次往返，而没有任何东西会读它们
- ⚠️ **APS 那两条带着 DOI 的 `10.`**：裸的 `/fulltext/` 会命中别家出版商的阅读视图，
  每篇白付一次往返。`DP_HARVEST_API=0` 整体关掉，给逗号分隔的列表则整体覆盖
- ⚠️ **复用捕获的一方也必须照常落盘**。APS 复用 fulltext 时若跳过写 `fulltext.json`，
  产出目录就悄悄变得不可离线重建了——落盘文件是交接接口，不是缓存
- 📌 **按 requestId 存，不是按 URL**。设防的出版商对**同一个 URL** 会答两次（过检前、
  过检后），按 URL 存后者会覆盖前者、或前者挡住后者；按 requestId 两份都在，
  再交给 `pick_raw_article_html` 挑体量大的那份
- ✅ **与旧路子逐字比对过**：同一篇文章，CDP 捕获得到 217,068 字节，页面内
  view-source 得到 217,074 字节，**整份文档只差 4 行**，且差异是服务端 JSON 配置的
  **键序**与一个脚本标签；`citation_` 364/364、`math/tex` 134/134、`supplDataLink` 1/1、
  `article-text` 16/16 完全一致。所以它是那个 hack 的**忠实替代**，不是近似品

### 不是 Cloudflare 的验证框

- ⚠️ **判据只认 Cloudflare，别家的框连点击逻辑都进不去**。`_is_challenge_title()` 匹配 CF
  各语言标题，`_CHALLENGE_DOM_JS` 匹配 `#challenge-form` / `[id^="cf-chl"]` /
  `cdn-cgi/challenge-platform` —— **Imperva（SPIE）一条都不沾**，于是 `is_challenge`
  恒为假，`_CHALLENGE_CLICK_TARGET_JS` 一次都没被调用过
- 实测 SPIE 日志里那个框长这样：`📊 title='' cf=✗ iframes=1 body=0`，连续出现 4 次，
  随后才是文章 —— **那几次是用户手动点掉的**，不是程序过的
- 📌 所以加了一条**与厂商无关**的判据：**正文为空、有 iframe、连续两轮**（≈4 秒）。
  ⚠️ 刻意收窄：要求 body **完全为空**而不是"很短"，两轮是为了排除"还在加载"。
  误报的代价是往一个空白页上点一次
- 📌 命中时**把每个 iframe 的 src 打印出来**（`_report_iframe_sources`）。这是写出精确
  判据的唯一途径 —— 只有它能告诉我们那个框是 Imperva 的 `_Incapsula_Resource`、
  还是 hCaptcha / reCAPTCHA。iframe 选择器也补上了这几家
- ⚠️ 这条路径**尚未在真机上被触发验证过**，下次 SPIE 再弹框时看日志里的
  `🤖 空白页 + iframe 持续 2 轮` 和 `🔎 iframe:` 两行

### handler 额外打开的页面（`wildcard.goto_and_capture_document`）

有些 handler 必须开正文页以外的页面：Nature 的行内表格页、Springer 书的章节页。
**导航是允许的，用 `page.content()` 读回来不是** —— 那些页面里同样有公式，MathJax 一样吃掉。

- 统一走 `goto_and_capture_document(page, url, tries=3)`：挂临时监听器 → `goto` → 取
  **原始文档**（最大的那份）→ 摘掉监听器
- **捕获为什么会落空**（这就是重试的理由）：导航抛异常（超时/网络抖动）；响应不是
  200 `text/html`（重定向进验证页、403、意外 content-type）；页面来自 bfcache，
  **根本没有文档响应**。每次重试都是**重新 goto**（不是 reload —— 第一次可能落在别处）
- ⚠️ 三次都拿不到就**跳过这张表**，不回落渲染后 DOM：宁可缺一张表，也不要一张公式
  已被替换的表混进 md
- 表格页**要落盘**（`html/table_<id>.html`）—— md 就是从它构建的，不落盘产出不可溯源
- ⚠️ **`springer_book` 直接构造 `NatureHandler` 并自己导航到章节页**，
  `process_with_handler` 对它不运行，所以主流程会钉的东西都得手动钉：
  原本只钉了 `_force_headed`，现在把章节页的原始响应也钉上
  （否则内层 handler 的 `get_page_html()` 会静默回落到渲染后 DOM）

### 带 referer 的预载（`--json` 的 `referer`）

凭空起一个浏览器、直奔文章页，发出的请求**没有 Referer、`Sec-Fetch-Site: none`** ——
"从天而降"正是 bot manager 要抓的形状。用户实测：**同一个浏览器里点"+"打开同一个网址就不会被拦**，
甚至从被拦的 Cloudflare 页面点"+"重开也不会。

- ⚠️ **但"+"打开同样不带 Referer**，所以起作用的多半是**会话连续性**（这个浏览器已经和该站
  打过交道、拿到了 cookie），而不是 Referer 本身 —— 与 IOP 那次的结论一致
- 📌 "先开来路页、再点击跳转"**两样一起给**：来路页那次加载收下站点 cookie，点击又带上 Referer
- ⚠️ **必须是点击，不能是设头**。`Network.setExtraHTTPHeaders` 或 `Page.navigate` 的
  `referrer` 参数会造出"有 Referer 但**缺** `Sec-Fetch-User`"的组合 —— 真人点击永远不会
  产生这种形状，比不带更可疑。复用下载阶梯那套已验证的 `_REFERER_CLICK_JS` + 受信任点击
- ⚠️ **来路页自己是拦截页就不点**（那样 Referer 是验证码页），点击失败退回直接导航
- ❌ **点击之后必须等页面真的离开来路页**。预载循环有个兜底判据「body > 5000 字且非挑战页」，
  而期刊某期的**目录页轻松满足**。实测：不等的话预载在还站在来路页时就宣布
  `✅ 未触发挑战，直接访问成功`，**把来路页当文章捕获**（155,459 字符、0 条 API），
  产出一篇 **144 行**的 md（正确是 303 行）。表现是"看着成功"，不是报错
- 📌 **来路页本身被拦也照点**（只在预载这一侧）。下载阶梯的 referer 层要的是一个文件，
  从验证码页点过去 Referer 就是验证码页 —— 实测 IOP 连续 3 次死在那里，所以那一层规避。
  **预载要的是会话**：那次加载收下的 cookie 才是关键，这正是"从被拦的页面点 + 也能过"
- ⚠️ 而且**拦截往往看不出来**：实测这次预载的 5 个文档响应里，来路页是 **403**、
  `link.aps.org` 也是 **403**，但 URL 都是正常的文章/目录地址 ——
  `url_looks_like_bot_challenge()` 只按主机名和完整路径段判，**看不到**这种情况。
  所以那道"来路页是拦截页就不点"的护栏在这里几乎不会触发
- 📌 **按 loaderId 划分响应**（`PageCapture.restrict_to_article_load`）：Chrome 每次主框架
  导航都发一个新的 loaderId，这正是 DevTools 导航时清空 Network 面板的依据。只保留
  文章那次加载的 API 响应。⚠️ **文档一份不丢**（文章是谁正是靠在文档间挑出来的，
  先过滤文档会变成循环论证）；**没有 loaderId 的一律保留**（Playwright 监听器拿不到
  这个字段，按"未知就丢"会清空整个无头捕获）
- ⚠️ **但实测里它一条都没丢，因为轮不到它**：5 个文档响应最后只取到 1 份 body ——
  前面几份在导航后就被 Chrome 从渲染进程缓冲里**驱逐**了。所以这层过滤是**备而不用**的
  保险（驱逐时机不保证），不是这次成功的原因
- ✅ 修好后实测 `10.1103/PhysRevX.7.041003` + `referer=https://journals.aps.org/prx/issues/7/4`：
  `📄 已离开来路页 → https://link.aps.org/doi/…` → 预载捕获 API **4 条**、文档 1 份、
  正文与补充材料都复用捕获、303 行、5 图、2 补充材料
- 用法：`--json` 顶层 `referer`（缺省读 `header.referer`），**预载和 Fallback 两条路都用**

### 挑战页点到哪里（`_CHALLENGE_CLICK_TARGET_JS`）

预载循环认出挑战页之后分两条路：`_find_turnstile_iframe_cdp()` 找到 Turnstile
iframe 就点它，找不到才走兜底。

- ⚠️ **「没有 iframe」不等于「没有 widget」**。实测 Wiley 的拦截页
  （`cvId: '3'`、`cType: 'managed'`，`10.1002/lpor.200810005`）：
  `document.querySelectorAll('iframe').length` 是 **0**，而 `body.innerText`
  有 **271 字**的验证界面——widget 渲染出来了，主文档里却没有 iframe
- ❌ 旧的兜底**两处都挡住了自己**：分支条件要求 `iframe_count == 0`（页面上有任何
  无关 iframe 都会把这次尝试否掉），点击目标只有 `#captcha-box, .cf-turnstile`
  ——这两个在 cvId 3 的页面上**都不存在**。于是 `found=False`，**一次点击都没发出**，
  而且**一句话都不打印**，就这么空转到超时。现在两条都改了，且"找不到目标"会明确打印
- 四级目标，证据从强到弱：① CF 用过的容器（`#captcha-box`/`.cf-turnstile`/
  `[id^="cf-chl"]`/`#challenge-stage`/`#challenge-form`/`#turnstile-wrapper`）
  → ② **open shadow root 里的 iframe**（`querySelectorAll` 不穿透 shadow DOM，
  这正是"widget 存在而 iframes=0"的一种成因；closed root 任何脚本都够不到）
  → ③ **形状像 widget 的元素**（约 300×65，纯几何，不依赖语言和类名）
  → ④ 拦截页自己的 `.main-content`
- 点击点固定取 `(left + 32, 垂直居中)`——CF 目前所有尺寸的 widget，复选框都在那里
- ⚠️ 抓到的拦截页 HTML 多半是**服务器响应**，里面**看不到 widget**：widget 由
  bootstrap 脚本 `head.appendChild()` 进来的 `/cdn-cgi/challenge-platform/h/g/orchestrate/chl_page/v1`
  注入。判断手里那份是不是响应：看那个 `<script src=…orchestrate…>` 元素在不在，
  不在就是响应。要看 widget 得在 DevTools Console 里取 `document.documentElement.outerHTML`

### ❌ `_stealth_js` 已整个删除（`DP_STEALTH_JS` 一并去掉）

**起因**：用户在真实的 Cloudflare 拦截页上执行 `console.log(navigator.webdriver)`，
读到 **`undefined`** —— 而真人浏览器只会是 `false`。

**实测（纯 CDP 读，不注入任何补丁）**：我们自己启动的 Chrome **本来就报 `false`**：

```
value=false  type=boolean  实例自有属性=无
Navigator.prototype 上: function get webdriver() { [native code] }
```

- 📌 **不需要任何 flag**。`--disable-blink-features=AutomationControlled` 加不加，
  结果**完全相同** —— `webdriver=true` 只出现在带 `--enable-automation` 启动的
  Chrome 上，那是 **Playwright 自己启动浏览器**时加的；本仓是我们起 Chrome、
  Playwright 只用 CDP 连上来，所以从来就没有过这个问题
- ⚠️ 那个 `undefined` **完全是补丁自己造的**：它把一个正常的 `false` 改成真人不可能
  的取值，还在**实例**上新建 getter（原型上有、实例上也有，且实例那个是访问器）
- ❌ **并且 CLAUDE.md 此前记错了一条**：原文说「伪造 plugins 的分支永不执行，真实
  Chrome 报 5 个」。改完后在**有头 Playwright context** 里实测 **`plugins` 是 0**
  —— 那个分支**一直在执行**，往页面里注入 3 个假 plugin 对象。假 plugin 数组比
  `webdriver` 更好认（对象缺正确原型，一戳就破）。所以删它比原先以为的更值
- ✅ 删除后同一环境实测：`webdriver=false`（boolean、实例无自有属性、原型
  `[native code]`）、`permissions.query.toString()` 恢复成
  `function query() { [native code] }`、`languages=zh-CN,zh`

### profile 生命周期（`chrome_session.prepare_profile_dir`）

- **抓取 profile 永不复用**。每次开浏览器都是「先删再建」，两个实例（正文页的共享实例、
  PDF 的一次性实例）走的是同一个函数。每篇论文结束后
  `retire_headed_browser()` 会关掉浏览器，下一篇重来一遍 ——
  Chrome 对 user-data-dir 是独占锁，不关就替换不掉
- 重建时填什么，只看两个条件：

  | 条件 | 结果 |
  |---|---|
  | `FRESH_PROFILE=0` 且 `CHROME_PROFILE_SOURCE_DIR` 有效 | 从真实 profile 播种（Cookies + Local State + Preferences…），**并剔除反爬 cookie** |
  | `FRESH_PROFILE=1`，或源目录无效 | 空 profile（零登录态） |

  「有效」= 目录存在**且**含 `CHROME_PROFILE` 那个子目录；路径写错当作没有，
  不会静默产出一个没 cookie 的 profile
- ⚠️ **播种会连 bot manager 的案底一起带过去** —— 同一个 `Cookies` 文件里既有机构
  订阅态，也有 ShieldSquare/Radware 自己的信誉状态（`__uzm*`、`__ss*`、
  `.iop.org` 的 `uzmx`/`uzmxj`、以及 `validate.perfdrive.com` 整套）。于是每个
  「全新」的一次性 Chrome 都戴着**刚被标记过的那张身份证**出门。实测：
  `FRESH_PROFILE=1`（完全无 cookie）下 IOP 与 ScienceDirect 的 PDF 直接下得到，
  而播种过的 profile 撞 perfdrive
- 所以 `seed_profile()` 会在**副本**上删掉这些行（`_strip_bot_cookies`），
  留下订阅态、丢掉案底。`DP_SEED_DROP_BOT_COOKIES=0` 恢复旧的全有或全无行为，便于 A/B
- ⚠️ **匹配一定要用 `GLOB`，不能用 `LIKE`**：SQL 的 `LIKE` 里 `_` 是单字符通配符，
  所以 `name LIKE '__ss%'` 会连 `session`、`sessionid`、`passport_csrf_token` 一起扫中 ——
  本机实测会误删 15 条无关 cookie（含用户自己的 claude.ai 会话）。`GLOB` 把 `_` 当字面字符
- ⚠️ 只动副本，**真实 profile 全程只读**。改这段时请连同「剪完后删掉副本的
  `Cookies-journal`」一并保留：journal 若非空，删掉的行会被回滚回来，方案静默失效
- ⚠️ **光复制 Cookies 文件没用，还要能解密**。Linux 上 cookie 的密钥在系统钥匙环里
  （`Local State` 里**没有** `os_crypt.encrypted_key`），Chrome 接不到钥匙环就退回
  basic 密钥，解不开的条目直接丢弃。实测：播种过去的 1712 条只剩 22 条可见，
  247 条出版商 cookie **一条不剩**——有头无头都一样。加上
  `--password-store=gnome-libsecret` 后恢复到 1304 条、其中 184 条是出版商的。
  由 `chrome_password_store_args()` 统一提供：仅 Linux 且有 DBUS 会话时启用
  （否则 Chrome 可能卡在等钥匙环解锁），取值因机器而异（本机 `kwallet5` 无效），
  用 `CHROME_PASSWORD_STORE` 覆盖，置空则不加
- ⚠️ **安全护栏**：目标目录解析成真实 Chrome profile（日常 profile / 播种来源 /
  平台默认路径）时 `prepare_profile_dir` 直接抛 `ValueError`，`launch_chrome` 退回临时目录。
  没有这条，`CHROME_USER_DATA_DIR` 忘了设就会 `rm -rf` 掉用户自己的 Chrome 数据
- ⚠️ **端口上有残留 Chrome 时不能复用** —— 上次运行崩了/被杀，Chrome 还占着调试端口，
  新运行接管它就等于继承了那个被污染的 profile（现象：设了 `FRESH_PROFILE=1`
  却还是被 SPIE 拦）。所以先 `kill_chrome()` 再起
- 启动时 `sweep_stale_profiles()` 扫掉 `/tmp/chrome_fresh_*`、`/tmp/chrome_aux_*`、
  `/tmp/chrome_pdf_*`（旧名，改名前留下的目录仍归我们清）：
  只删**没有活进程持有**的（读 `/proc/*/cmdline` 的 `--user-data-dir=` 判断），
  并行跑的另一个批次不受影响
- SPIE 走 Imperva Incapsula（不是 Cloudflare，那套 Turnstile 点击逻辑对它无效），
  播种进来的 cookie 反而扣分，用 `FRESH_PROFILE=1`；代价是零登录态，
  靠机构订阅的文章别开
- **两个 Chrome 实例、两个端口 + 两个 profile 目录**，都能用环境变量改：

  | | 端口 | profile 目录 |
  |---|---|---|
  | 主实例（正文页） | `CHROME_DEBUG_PORT`（默认 9222） | `$CHROME_PROFILE_ROOT/main_dir` |
  | 辅助（一次性）实例 | `CHROME_AUX_DEBUG_PORT`（默认 9333，被占用自动顺延；旧名 `CHROME_PDF_DEBUG_PORT` 仍读） | `$CHROME_PROFILE_ROOT/aux_dir` |

  只有 `CHROME_PROFILE_ROOT` 一个旋钮，两个目录名固定、都是一次性的。
  默认 `/tmp/dp_profiles_xxxxxx` —— 后缀按启动时间+pid 做种随机生成，每个进程一个，
  所以并发跑多个批次天然隔离。⚠️ 显式指定 root 时，并发的批次要各给各的，
  否则两个 Chrome 抢同一个 profile 锁
- 运行结束时 `cleanup_profile_root()` 收尾（挂在 `_cleanup_chrome_launcher()` 上，
  正常退出/异常/SIGINT 都会走到）：**自动生成的 root 整个删掉**；用户显式指定的
  root 只清 `main_dir`/`aux_dir`（连同旧名 `pdf_dir`），root 本身保留（那是用户选的路径）；
  被活着的 Chrome 占用的目录跳过不动

### APS (`10.1103`, journals.aps.org)

正文页自己会取两个 JSON，**两个都在预载捕获里**，handler 直接读，不再重复请求：

| 端点 | 用途 | 落盘 |
|---|---|---|
| `/{prefix}/fulltext/{doi}` | 正文组件树 | `fulltext.json` |
| `/{prefix}/supplemental/{doi}` | 补充材料清单 | `supplemental.json` |

- ⚠️ **有头运行时 `setup_network_capture()` 那个 Playwright 监听器看不到它们** ——
  它是在 CDP 预载把页面加载完**之后**才连上的。所以 `captured['fulltext_data']`
  一直是空的，handler 每篇都要在页面内再 fetch 一次
- 补充材料的 JSON 很干净：`description`（一段 HTML 散文）+ `components[]`
  （每个文件一条 `id` / `link.url`）。**够用**，所以不再导航到 `/supplemental/{doi}`
  去爬 `a[data-id]` 和 innerText 正则。实测 `10.1103/PhysRevX.7.041003`：
  改用 JSON 后 `paper.md` **逐字节相同**（含那段 467 字符的说明）
- ❌ **捕获里没有不等于没有**（用户要求）。以前把「捕获里没有 supplemental 响应」直接判成「该文章没有补充材料」，
  而页面自己那次 XHR 会因为网络原因漏捕 —— 于是补充材料**静默**丢失。现在捕获里没有（或解析不了）时，
  在文章页里 `fetch('/{prefix}/supplemental/{doi}', Accept: application/json)` 主动问一次（`_fetch_api_json`，
  与 fulltext 共用；页面内失败再退到 context 的 request）。**404 = 没有补充材料**；拿不到答案要打印，不当成「没有」。
  日志写明来源（`补充材料（预载捕获）` / `补充材料（主动请求）`）。是 fetch 不是导航，文章页不动
  ✅ 实测（`DP_HARVEST_API=0` 模拟漏捕）：`10.1103/PhysRevX.7.041003` 主动请求拿到 2 个文件（PDF 0.77 MB + mp4 35.74 MB）、
  md 303 行，与正常捕获那次一致；勘误 `10.1103/physrevstab.3.029901` 答 404 → 没有补充材料，md 39 行
- ⚠️ 两条路都要**照常落盘**（`_cache_json`）。复用捕获时若跳过写文件，产出目录就
  悄悄变得不可离线重建 —— 落盘文件是交接接口，不是缓存
- 落在 `/abstract/{doi}` 的文章**不会 XHR 正文**，那时捕获理应为空，
- ❌ **结构化摘要只留了第一段**：`_extract_abstract_from_abstract_html` 返回第一个够长的 `<p>`，而 PRC 的摘要是
  一段一个部分（Background / Purpose / Methods / Results / Conclusions，`10.1103/PhysRevC.102.064610`），md 里只剩
  Background。现在取全部段落（仍跳过以 "Figure" 开头的）。本机 91 个 APS 页面里只有这 1 篇是多段摘要
  `_fetch_fulltext_json()` 的页面内请求仍然是答案，不能删
- **正文页上已没有 `page.evaluate`**：元数据（`citation_*`、description、
  通讯作者邮箱）和 PDF 按钮都改从 `get_page_html()` 解析 —— 这些全是服务端渲染的
  （实测 `page_raw.html`：`citation_doi` 1、`mailto:` 2、`a.sm-primary-button` 10）。
  `extract_metadata_from_page(page, html)` 不给 html 时仍走原来的 JS，供脱离主流程的调用
- ⚠️ 用 `get_text()` 兜邮箱时**必须先删 `<script>/<style>`**：`innerText` 从来看不到它们，
  而 `get_text()` 看得到，统计脚本里的地址会盖过作者的
- ⚠️ APS 的 `fulltext_data` 是 dict 不是 str，所以主流程**不写 `page.html`**，
  目录里只有 `page_raw.html`

#### ❌ 勘误类短文（没有摘要）会让整篇崩掉：`len(None)`

用户实测 `10.1103/physrevstab.3.029901`（Erratum）：
`TypeError: object of type 'NoneType' has no len()`，`extract_all` 整个失败、
**一篇本来拿得到的文章记成「未产出 Markdown」**。

- 📌 病根是 **`metadata.get('abstract', '')` 的默认值只在「键不存在」时生效**，
  而 `extract_metadata` 自己就把 `'abstract': None` 显式种进了那个 dict。
  勘误、评论这类短文页面上没有 `citation_abstract`、也没有 description，
  于是那个 None 一路留到 `len(old_abstract)`
- ⚠️ 崩的地方**和缺的东西不是一回事**：摘要页其实给出了 58 字符的摘要
  （`html_abstract` 为真才进这个分支），炸掉的只是**和旧值比长度**那一句 ——
  也就是说一个纯日志用途的比较，毁掉了整篇提取
- 📌 修法是本仓既有的写法 `metadata.get('abstract') or ''`。清点过同类：
  `'abstract'` 是**唯一**一个「显式种成 None、随后又被 `len()`」的键
  （`authors` / `references` / `figure_urls` 等全是种成 `[]`，或已经写了 `or []`）
- ✅ 实测同一个 DOI：`✓ 从abstract页面提取更完整的摘要: 58 字符 (原meta: 0 字符)`
  → `paper.md` 39 行。该篇没有 fulltext 视图（APS 只给 PDF），正文来自摘要页

### Cambridge 把表格渲染成图片（`div.table-wrap-ada`）

❌ **实测（用户报告，`10.1017/hpl.2022.24`）**：md 里**没有任何表格**，表格图也没下 ——
而页面上有 `Table 1 Design structures of the coatings.` 和它的 `Note:`。

- 📌 **这篇全文 `<table>` 数量是 0**。Cambridge 把表格渲染成图片：
  `<div class="table-wrap-ada" id="tabN">` 里是 `div.caption`、
  `div.figure-thumb > img`（懒加载）、`div.table-wrap-foot`（Note）
- ❌ **原有的表格图逻辑认 `data-img-name="Table N."`，而这篇所有 `<img>` 该属性都是
  `None`** —— 于是既没进下载表，正文遍历也**静默跳过**：那个 `<section>` 有
  `figure-thumb` 但没有 `fig-ada`，落进插图分支后拿不到 `data-img-name` 就什么都不输出。
  判据改成**认容器**（`div.table-wrap-ada` / `div.table-wrap`）
- ⚠️ **Note 必须一起取**（`div.table-wrap-foot`）：它是符号定义
  （"H i and L i represent the high-n layer and low-n layer…"），丢了表里的数字就读不懂
- ⚠️ **编号接在插图后面**（`tab_8/9/10`），不按 id 的 `tab_1/2/3`：主流程按 key 末尾
  数字给下载文件编号，`tab_1` 会和 `fig_1` 抢同一个槽位。这是沿用原有约定
- ✅ 实测该篇：图片 7 → **10**，三张表格图落盘（51,347 / 11,458 / 6,262 字节，
  `magic` 均 `image/png`），md 里远程链接残留 **0**、Note 2 条
- 📌 **同一个修复在另一篇上多找出一张表**：`10.1017/hpl.2019.36` 从 43 图 / 1,683 行
  变成 44 图 / 1,687 行 —— 多出来的正是它一直没被抓到的
  `**Table 1.** LaserNet US facility capabilities.`（26,589 字节 gif）。
  ⚠️ 行数变了**不等于回归**，要看清多出来的是什么

### Cambridge (`10.1017`, cambridge.org)

- ❌ **正文可以没有 `div.sec`**（用户报告 `10.1017/s0022377825000297`，特刊导言）：13 段 `<p>` 和一张表直接挂在
  `div.body` 下，而提取器只遍历 `div.sec`，md 里只剩致谢。现在 `div.body` 自己作为第一节（只读直接子元素、不取标题）。
  本机 3 份 Cambridge 存档都属此类（另两篇是 2020 年 JPP 的特刊导言），全部补回正文
- ❌ **摘要先读页面渲染的那段，meta 次之**（`ingest_completed_20261127/body-too-short/cambridge` 858 篇离线修复时发现）：
  `citation_abstract` 是纯文本，公式图会丢（1971 年 JPP 勘误只剩"Equation (72) should be as follows:"）；
  而老条目（书评、封面、索引、早年文章）的 `citation_abstract` **是首页扫描图的 URL**，md 把它当摘要印了出来
  （772/858）。现在 URL 不当摘要；这类只有首页扫描图的条目（`/resource/name/firstPage-`）md 里明说正文在 PDF 里
- ❌ 表格图的容器也可能是 `div.table-thumb`；插图的 `<img>` 可能没有 `data-img-name`，此时用图注里的 label
  （"Figure 4."）—— 两者以前都是「图下了/在页面上，md 里没有」
- 📌 离线重渲染：`tools/rerender_cambridge_md.py --root DIR`，只重算 Abstract 与 Article Text 两段
  （其余段落、主流程并入的 Crossref 参考文献原样保留），已下载的图换成本地文件名；不是 Cambridge 的页面跳过
- ❌ **附录的正文可以在嵌套的 `div.sec` 里**（用户报告 `10.1017/s0022377824000345`：`div.app#app1 > div.sec#sec6a > h4 + p`）。
  后置段只把 `div.app` 本身排进节列表，而每节只读直接子元素，于是 md 只剩标题 `### Appendix A. Precession frequency`；
  B/C/D 的小节（B.1、C.1.1…）同样整段丢失。现在后置段的每个节点连同里面的 `div.sec` 一起排进去（同正文）。该篇 669 → 1067 行
- 顺带：显示公式的 `span.tex-math` 也可能是 `\[ … \]`，以前被包成 `$$ \[ … \] $$`，现在剥掉

- ⚠️ **同一个 URL 会答出两份不同的文档，而请求里看不出区别**。实测
  `10.1017/hpl.2019.36`，同样代码、同样 profile、相隔几分钟：
  **813,314 字符（无 `<div class="body">`，0 张图，md 913 行）** 与
  **2,259,335 字符（43 张图，md 1,683 行）**。逐项 diff 两次请求，只差 `referer`、
  `cache-control` 和 session cookie —— **URL、方法、`Accept-Language` 全都一样**
- ❌ **"切到 Français 才有正文"是个假线索**。那个切换按钮是
  `<span role="button" lang="fr">`，点它会**对同一 URL 再发一次 GET**，拿到的
  就是完整那份；实测四种 `Accept-Language`（en/fr/zh/不发）**全部返回完整正文**，
  切法语再切回英文，`div.body` 始终在、正文文本始终是 235,190 字符。
  所以真正起作用的是"**再要一次**"，不是语言
- 📌 **真正起作用的是 `cache-control: max-age=0`**，这也决定了 `_refetch_if_shell()`
  两层的顺序。真机实测同一篇：

  | 做法 | 请求头 `cache-control` |
  |---|---|
  | `goto(同一 URL)` | **无** —— 可能直接吃缓存 |
  | `reload()` | `max-age=0` |
  | 点 Français | `max-age=0` |

  所以 ① 先 `reload()`（与点击**同样的缓存语义**，但不依赖按钮存在）×2，
  ② 再点语言切换（用户在真机上验证过有效的那一个）。都失败就返回空，
  绝不拿壳冒充正文。拿到带 `<div class="body">` 的那份就替换 `_raw_server_html`，
  `page_raw.html` 随之被覆盖成实际用于提取的那一份
- ⚠️ **点击后只等 `networkidle` 会抓到 0 字节**。点击触发的导航是异步的，
  networkidle 可以被"当前这个页面"满足，于是监听器在新文档到达前就被摘掉了。
  必须用 `expect_navigation` 包住点击再补一段固定等待 —— 实测 0 字节 → 2,259,527 字节。
  ⚠️ 同步 emit 的假 page 永远测不出这条，它只在真机上暴露
- 📌 点击后那份文档是 `<html lang="fr">`，但**正文仍是英文原文**（实测作者名
  Danson×49、petawatt×272）。Cambridge 只翻译界面外壳，不翻译论文，
  所以拿它当 raw 不会产出一篇法语 md
- ⚠️ 判据是 `<div class="body">`（完整页恰好 1 个），正是
  `extract_article_text_from_html` 找不到它就返回空正文的那个容器。用词边界匹配，
  `class="bodycopy"` 不算
- **两层的产物都落盘**：壳存 `page_shell.html`（响应头那时已经没了，但壳与完整页的
  diff 仍值得留着，否则它会被好的那份直接覆盖掉），点击那层收到的文档存
  `page_fr.html`（**不论有没有正文都存** —— 它是"这一层到底返回了什么"的唯一证据）。
  实测落盘 2,262,839 字节、`Danson`×49，可与 `page_raw.html` 直接比对
- 📌 有用户在 Windows 上报告英文视图**确定性地**看不到正文、切法语就有 ——
  本机复现不出来（见上），怀疑是**所在节点缓存了那份壳**（法语那次点击带
  `cache-control: max-age=0`，等于强制回源）。要坐实得看那个文档请求的
  `cf-cache-status` / `age` / `x-cache` / `vary`

### IEEE (`10.1109`, ieeexplore.ieee.org)

- 页面是 Angular 客户端渲染，**正文不在 DOM 里**。全部内容走 REST 接口，键是数字
  **articleId**（不是 DOI），从最终 URL `/document/{articleId}/` 或页面里的
  `"articleId":"..."` 取
- 接口（都用页面内 `fetch()` 发，out-of-page 请求会被当作未授权）：
  - `/rest/document/{aid}/?logAccess=true` — 正文 XHTML，公式是
    `<tex-math notation="LaTeX">` 原文，无需 MathJax 还原
  - `/rest/document/{aid}/references`、`/multimedia`、`/footnotes`
- 书目元数据来自 landing page 里的 `xplGlobal.document.metadata` JSON
  （authors + affiliation、abstract、keywords、pdfUrl / pdfPath、supplementGroup）
- 响应会缓存到 `html/`：`rest.html`、`references.json`、`multimedia.json`、
  `footnotes.json`，可离线重跑渲染
- **PDF 走通用取数阶梯，和别的出版商一样**：`get_pdf_url()` 返回
  `https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber={aid}` ——
  查看器自己调的那个接口，直接回 PDF 字节，所以导航到它就能下载
- ❌ **articleId 不一定有 5 位**（用户报告 `10.1109/3.985`，1988 年，落在 `/document/985`）：解析 articleId 的四条正则
  都写成 `\d{5,}`，于是老文章「未能解析 articleId」，REST 正文拿不到，PDF 落回 `pdfPath` —— 打开的是要点「Get PDF」的
  stamp 查看器，下载事件永远不来，整轮重试白烧。改成 `\d+` 后：`articleId = 985` →
  `stampPDF/getPDF.jsp?tp=&arnumber=985` → `paper.pdf` 0.92 MB（不需要用户链接里的 `&ref=`）
- ⚠️ **`pdfPath` / `pdfUrl` 只能兜底，绝不能排在前面**：`pdfPath` 的 `/iel7/...pdf`
  会重定向到 `stamp.jsp`，而 stamp 页只是个查看器，要人手点「open」才触发下载 ——
  浏览器 download 事件永远不会触发，整个重试预算白烧。IEEE 早先之所以需要一条自己的
  PDF 下载路径（`download_pdf_via_page()` 页面内 fetch），根源就是这个返回顺序；
  现在那条路径已删除，把顺序改回去就会把它招回来
- ⚠️ **注意与 entitlement 规则的相互作用**：IEEE 把权限绑在**渲染文章的那个会话**上，
  而有头阶梯的第一层是**一次性 Chrome，完全没有正文页会话**。订阅内容多半要落到第二层
  `tab`（在已打开文章的浏览器里开新标签页，会话相同）才拿得到。整批跑 IEEE 可以直接
  `DP_FETCH_PDF=tab` 跳过第一层，省掉每篇一次的空跑
- `xplGlobal` 里的 `title` / `abstract` / `keywords` **是 HTML 片段不是纯文本**，
  摘要里常有 `<inline-formula><tex-math>`，必须走 `field_md()`（同一套公式管道）
- `supplementGroup` 是**仓库分组的列表**，条目带的是外部 DOI（IEEE DataPort）而不是
  文件路径 —— 对应页面上的 "Code & Datasets"。这些只列进 md 的 `## Code & Datasets`
  段，**不能**塞进 `supplemental_urls`，否则下载器会把 landing page 当数据集存下来。
  带 `filePath` 的条目才当真正的补充材料下载。
  ⚠️ 那个字段虽然叫 `doi`，**但不一定是 DOI** —— 它是托管仓库自己的标识符，别的文章的
  data 链接也可能长得完全不像 DOI。所以 `_supplement_link()` 只在值真的匹配 DOI 格式时
  才拼 `doi.org`，本身就是 URL 的直接用，其余情况不给链接（把标识符原样列出）。
  这段**只输出链接**，不单独打印 DOI 行 —— Crossref 核验不了这类标识符
- 陷阱：正文里 `<p>` **可以嵌套整个 `<ul>`**（见 `_render_paragraph`）；
  `\$` 在公式内部是字面美元符号，只能剥最外层定界符；references 的文本是
  UTF-8 被当 cp1252 的乱码，需 `_fix_mojibake`

### OUP / Silverchair (`10.1093`, academic.oup.com)

- ❌ **公式有两种形态，原来只认 MathML**（用户报告 `10.1093/ptep/pts067` 没有独立公式）。
  改读原始响应之后，PTEP / MNRAS 这类文章**一个 `<math>` 都没有**，是作者的 LaTeX：
  独立公式在 `div.formula-wrap > div.disp-formula > div.tex-math`
  （`\begin{equation}…\end{equation}`，编号在旁边的 `span.label`），行内是
  `span.inline-formula` 里的 `|$\dot M$|`，后面常跟一个 U+2060。旧代码对前者**静默返回空**，
  对后者让 pandoc 转义成 `\|\$\\dot M\$\|`。PNAS Nexus 仍是 MathML，两条路都留着
- 📌 `_tex_source()` 取源码、去 `\label`；`_display_tex()` 剥 `equation`，把 `align`/`eqnarray`
  等换成 `aligned`（它们不能套在 `$$` 里）；`formula-wrap` 取不到公式时现在会打印一行。
  标题含行内公式时走 OUP 自己的转换器（通用那条不认 `|$…$|`）
- ✅ 实测（原始响应里的个数 → md）：`ptep/pts067` 独立 7→7（全带 `\tag`）、行内 33→33；
  `mnras/stz656` 23→23、12→12；`pnasnexus/pgag197`（MathML）6→6；
  残留的 `\$`、裸 `\begin` 各 0
- ❌ **`div.boxed-text` 之前整块被丢掉**。PNAS Nexus 把 **Significance Statement**
  放在这里，而它是 `ArticleFulltext` 的**直接子节点**，`_walk_body` 认不出就落到
  最后那句「其余一律跳过」—— 表现是 md 里**根本没有这一段**，日志里也看不出异常
- 📌 它的标题是 `span.label.title-label` 而**不是 `<h*>`**，所以要在这里提升成标题；
  盒子里的其余内容照常走 `_walk_body`，公式和列表才和正文同一条管道
- ⚠️ **补充材料的正文引用要去掉两样东西**。OUP 每提一次 "SI Appendix" 就发一对：

  ```html
  <span class="link link-data-supplement" data-supplement-target="sup1"></span>
  <span class="content-section supplementary-material">
    <a path-from-xml="sup1" href="https://…silverchair-cdn.com/…?Expires=…&Signature=…">SI Appendix</a>
  </span>
  ```

  pandoc 会把它不认识的属性原样留下，于是 md 里出现
  `[]{supplement-target="sup1"}` 加一条 **700 字符的签名 URL** ——
  实测 `10.1093/pnasnexus/pgag197` **14 处**
- 📌 **链接连缩短都不值得留**：签名会过期，而文件本身已经下进 `supplemental/`。
  所以空的导航 span 直接删，CDN 锚点**只留文字**（句子仍读作 "See SI Appendix …"）。
  `path-from-xml` 属性无论如何都删掉 —— 它是 OUP 的 XML 管道痕迹，不是内容
- ✅ 实测该篇：`### Significance Statement` 就位、`supplement-target` /
  `path-from-xml` / `silverchair-cdn` 在 md 里各 **0 处**、10 处 "SI Appendix" 作为
  文字保留，419 行
- ✅ 回归：另一篇 OUP 存档（`ptep/pts067`）新旧逐行 diff **只有 1 处**，正是那条被
- ❌ **附录的图没下载**（用户报告 `10.1093/mnras/stw250`）：附录正文本来就走正文遍历（图注都在），坏的是下载键 ——
  图的槽位取 id 末尾的数字，附录图 `figa1–figa3` 和正文 Fig. 1–3 撞成同一个 `fig_1/2/3`，被当重复丢掉。现在槽位按**文档顺序**编
  （md 里的标签仍取页面自己的 "Figure A1."）。同一个坑还丢了**无图号的图**（`unf1–3`，`10.1093/gji/ggac306`）：它们没有标签可挂，
  正文遍历留一个 `DPOUPFIGxxxZZ` 占位，`convert_to_markdown` 换成 `![](文件)`，没下到就删掉。
  本机 14 篇 OUP 离线新旧对照：5 篇多出图（附录图或无图号图），其余不变。✅ stw250 端到端 12 → 15 张图，md 609 行
- ❌ **表注在 `div.table-wrap-foot` 里**（MNRAS `10.1093/mnras/stx2680`："Notes. NFW: … a Adopted when …"），
  而 `_table_to_md` 只找 `div.table-footer`，两张表的注全丢。现在两种都认；本机 14 篇 OUP 离线对照只多出表注
  改成纯文字的补充材料链接 —— 其余 87 KB 正文逐字节相同

### ACM (`10.1145`, dl.acm.org)

Atypon 平台，**正文就在原始响应里**（`page_raw.html`），公式是作者的 LaTeX 源码。
开放获取的文章能拿到整篇；仍被登录墙挡住的会议论文只有摘要 —— 那时 md 里**明说**
没有正文，不留一段看着像渲染失败的空白。

- ❌ **旧的 h2 遍历已删除**。它按标题文字黑名单过滤，而 ACM 页面上的 h2 有一半是
  弹窗和侧栏（"Export Citations"、"New Citation Alert added!"…），名单永远补不完。
  现在按 **id** 取：正文是 `section[id^=sec-]`，后置是 `#footnotes` / `#appendix` /
  `#bibliography` / `#supplementary-materials`
- ⚠️ **`div[role=paragraph]` 里可以嵌块级元素**（独立公式、Lemma 块），所以段落要
  **遍历**不能拍平 —— 直接 `get_text()` 或整段丢给 pandoc 会把公式挤进正文
- 公式：`span.core-tex`。行内那份自带 `\( \)` 定界符；块级在
  `div.display-formula`，编号在旁边的 `div.label`
- ⚠️ **只能剥 `equation` / `equation*` 外壳**换成 `$$`。`align`、`array`、`bmatrix`
  原样输出 —— 它们本身就是 display 环境，再套 `$$` 编译不过。实测这一篇就同时用了
  equation / equation* / align / align* / aligned / array / bmatrix 七种
- ⚠️ **编号标签取 `get_text('')` 不能带分隔符**：`(P<sub>ϵ</sub>)` 用 `' '` 连接会变成
  `(P ϵ)`。标签以 `\tag{}` 输出
- ⚠️ **pandoc 会把不认识的属性写成花括号后缀**，实测三处全中：
  `[Lemma 1.]{data-style="small-caps"}`、参考文献链接后的 `{target="_blank"}`、
  以及 `{role="math"}`。转换前先删掉这三个属性
- ⚠️ **摘要和章节标题也要走同一条公式管道**。第一版只改了正文，于是摘要里留下
  `[\$\\(\\sqrt {m},\\)\$]{role="math"}`、标题里留下
  `4.3 Box-constrained \(\ell _\infty\) Regression` —— 这正是「所有元素使用同一套
  公式转换管道」那条核心原则
- **Lemma / Theorem / Proof / Algorithm 都是 `figure.statement`**，`data-type` 说明是哪种，
  页面把它**缩进**显示。md 用**一个** blockquote 承载整块（空行也要 `>`，否则会断成
  几个互不相干的引用）
- ⚠️ **Algorithm 是图片不是文字**（`jds-2025-03-algo1.jpg`），而且**没有
  `<figcaption>`** —— 编号只能从 `id="algorithm1"` 取。图片按**文档顺序**编号
  （正文 + 附录），`data-dp-asset` 在解析前打好，两次遍历读同一个标记
- 补充材料在 `section#supplementary-materials`，链接是 `/doi/suppl/...`。
  ⚠️ 下载项**已经是相对论文目录的路径**（`supplemental/xxx`），再拼一次目录名会得到
  一个不存在的链接；而 ACM 自己的文件名里有 `[1]`，markdown 链接要用尖括号包起来
- PDF 链接固定构造为 `https://dl.acm.org/doi/pdf/{doi}`（下载可能仍 401，走标准 retry/skip）
- **必须有头** — ACM 对 headless Chromium 有 Cloudflare 硬拦截。不要把 `'acm'` 加进 `HEADLESS_ACCESSIBLE_PUBLISHERS`
- ✅ 实测 `10.1145/3728480`：md 943 行、84 个独立公式、2 张算法图
  （823×468 / 825×752 JPEG）、74 条参考文献、1 个补充材料、正文里远程图片链接 0 处

**第二篇样本 `10.1145/3712285.3771783`（SC25 Gordon Bell）暴露的另一套 float 结构：**

- ❌ **`div.figure-wrap` 之前完全没被认出来**。它是个**没有 role、没有标题**的普通
  div（`<header>` 放编号 + `<figure>` 放内容），于是走了行内路径 —— 整张表以
  `<table>` 原样进了 md，一行长达 1,800 字符。⚠️ 教训是：**ACM 的 float 有两种包装**，
  `10.1145/3728480` 里 `figure` 直接躺在 section 下，这一篇全部裹在 `figure-wrap` 里
- 📌 **编号（"Table 1:"、"Figure 6:"）只在 `figure-wrap > header > span.core-label` 里**，
  `<figure>` 内部一个字都没有 —— 所以必须在容器层读出来、传给渲染函数
- **表格** = `figure.table > div.table-wrap > table`，`figcaption` 里装着
  `div.caption`（说明）和 `div.notes`（**表脚注**，如
  `* Numerically unstable; † MI300A is always unified`）。⚠️ **脚注要先摘出来再渲染
  caption**，否则符号定义会黏在说明句子末尾 —— 而表里的 `*` 和 `†` 全靠它才读得懂
- ⚠️ **表格单元格必须先转成 markdown、再用不透明 token 占位交给 pandoc**。把单元格的
  markdown 直接当表格输入喂回 pandoc 会被**二次转义**，实测这一篇：`**FP64**` 变成
  `\*\*FP64\*\*`、`^*^` 变成 `\^\\\*\^`
- ⚠️ **表格用 `gfm` writer 而不是默认的 markdown**：pandoc 的 markdown writer 偏好
  simple/multiline 表格，对齐依赖列宽，单元格一长就散架；pipe 表格什么内容都扛得住。
  单元格 md 同时压成一行 —— pipe 行里有换行就等于表格结束
- ⚠️ **占位符不能写成 `[INLINEFIG_4]`**：pandoc 会转义方括号（`\[INLINEFIG_4\]`），
  转义后的形状再也匹配不上。改用 `DPINLINEFIG4ZZ` 这类不透明 token
- **行内图**（`span.inline-graphic`，这一篇 19 个 `imginl*.svg`）也要走占位符，
  否则 md 里留的是 `dl.acm.org` 的远程链接。行内那种**不给 alt**（`![](file)`）——
  给了 "Figure N" 会读成一个独立插图
- ⚠️ **公式编号对 `align` 也必须给**：`_display_tex` 原来只在剥掉 `equation` 外壳时才
  加 `\tag`，而这一篇 9 个公式里 **7 个是 `align`**，编号全丢。现在 `align` 这类保留
  环境的，把 `\tag{N}` 插在 `\end{...}` 之前
- ⚠️ **脚注引用在原始响应里是空的**：`<a href="#fn5" role="doc-noteref"><sup></sup></a>`
  —— 编号由 JS 填，所以 pandoc 只能渲染出一个没有文字的 `[](#fn5)`。编号从 href 取
- **`div.sr-only` 是给屏幕阅读器的图片描述**（"A rendering of 33 interacting rocket
  thrusters."），与 caption 重复，要删掉，否则变成一句游荡的正文
- **补充材料的说明有两截**：`div.heading`（文件类型 + 论文标题）和紧邻的一个 div
  （**文件到底是什么** —— "Recording of the presentation of … at SC25."）。
  只取 heading 会把后者丢掉，两截用 `—` 连起来
- 这篇的补充材料是 **364 MB 的报告录像**，正是 `DP_SUPPLEMENTAL_MAX_BYTES` 的由来。
  ⚠️ ACM 的补充材料主机**用验证页回答 HEAD**，所以那条上限不做传输前预检

### PNAS (`10.1073`, pnas.org)

PNAS 跑在 **Atypon** 上，和 ACM 是同一套页面骨架（`div.core-container` +
`section[id^=sec-]` + `div.figure-wrap` + `section#supplementary-materials`
+ `section#bibliography`）。`PNASHandler` **继承 `ACMHandler`**。

📌 **凡不是 PNAS 专有的，一律做在 ACM 侧**（`publisher/acm.py`）——
Atypon 把这些形态发给谁取决于配置，不取决于出版商，今天先在 ACM 上遇到、
明天在 PNAS 上遇到纯属偶然。已经这样搬过去的：

- **公式 MathML 与 `span.core-tex` 两种都认**。PNAS 整页没有一行 LaTeX 源
  （样本 152 个 `<math>`）。⚠️ 行内那一步要**跳过 `div.display-formula` 里的
  `<math>`**，否则独立公式会被打印两次
- **表格可以是一张图**：PNAS 的 Table 1 是 JPEG + 一条 note；只认 `<table>`
  会渲染成"一个标题下面什么都没有"。这时**不给 alt** —— 图注已经写着 "Table 1."，
  而下载键里的编号是槽位号，`![Figure 4]` 会和图注打架
- **公式也可以是一张图**：老文章（`10.1073/pnas.0601855103`，2006）整篇 **5 个公式
  全是 JPEG**，`display-formula` 里既没有 `core-tex` 也没有 `<math>`，只有 `<img>`。
  ❌ 以前这些图**下了却从不被引用** —— 它们照样占掉编号槽位，于是 md 里的图号
  跳成 1、2、5、6、8，而公式**整个不见了**。现在独立公式的图照常下载并占位
  （同样**不给 alt**，"Figure 7" 印在一个公式下面是错的）
- ⚠️ **但句子里的公式图不下载**，改为**引用出版商的 URL**（与 SPIE 同一条：符号大小的
  图片单独存下来没有用处，要还原公式得对它 OCR）。⚠️ 引用时要**改写 `<img>` 的 src
  成绝对地址、让 pandoc 自己渲染**，不能把 `![](url)` 当文本塞进 HTML 片段 ——
  那对 pandoc 是字面量，会被转义成 `\![\](https://…)`
- ⚠️ **"行内"不等于"不重要"，判据是「它自己占一段」**（`_is_downloadable_asset`：
  在 `<figure>` 里、在 `div.display-formula` 里、**或者所在段落除它以外没有文字**）。
  ❌ 我第一版把 `span.inline-graphic` 一律当作行内符号，于是 SC25 那篇**把算法示意图
  `img1.svg` 也一起丢了** —— 它和句子里的符号用的是同一种包装、同样不声明尺寸。
  实测那篇：示意图所在段落的文字长度是 **0**，而 18 个行内符号所在段落是 414–873。
  ❌ **绝不能靠文件名判**（`img1` vs `imginl1`）—— 那是 Atypon 的命名习惯，不是契约
- **列表是 div**（`role="list"` / `role="listitem"`），标签在 `div.label`，是出版商
  自己的编号（"*i*)"），**原样保留** —— 正文引用的就是它。⚠️ 但**纯圆点的 label 要丢**，
  否则是 `- • …`。📌 这条同时修好了 ACM：SC25 那篇的 Highlights 以前被当行内文本
  丢给 pandoc，变成 `::: {data-type="bullet"}` 围栏
- **摘要可以有好几个**：`section[role="doc-abstract"]` 全取，按文档顺序，各自的标题
  变成加粗前导。ACM 是 "Highlights"（`#key-points-abstract`，8 段）、PNAS 是
  "Significance"（`#executive-summary-abstract`）。只读 `#abstract` 会**静默丢掉**
  其中一个 —— 而丢掉的恰好是写给外行的那段
- ⚠️ **但要跳过 `data-ai-generated` 的那个**。Atypon 给 AI 摘要的 role 也是
  `doc-abstract`，于是"全取"会把机器摘要连同免责声明和界面文案
  （"Click here to comment on the accuracy…"）一起收进来 —— 实测
  `10.1145/3712285.3771783`。判据用**出版商自己的标记**，不去读正文猜
- **结构性 wrapper 要递归进去**，不能当行内：ACM 的 Highlights 装在
  `div#highlightsAccordion` 里，当行内就在 md 里留下一条字面的
  `::: {#highlightsAccordion}` 围栏。判据是"这个 div 里有块级子节点"
- **表格的 note 在整个 `<figure>` 里找**：ACM 嵌在 `<figcaption>` 内，PNAS 放在它旁边。
  两家都要在渲染 caption **之前**摘出来，否则符号定义黏在说明句尾
- **float 编号两处写法**：`span.core-label`（ACM）或 `header > div.label`（PNAS，"Table 1."）
- ❌ **只遍历 `section[id^=sec-]` 不够**：float 可以停在**两个 section 之间**、和它们平级。
  PNAS 的 Fig. 1 就是 —— 既没被编号也没进 md，而**日志里一个字都不会说**。
  现在遍历的是装着这些 section 的 `div.core-container`
- ⚠️ **脚注标记用锚点自己的字，并加方括号**。拿 href 里的数字去顶替等于**给脚注重新
  编号** —— 那串数字是元素 id：实测 SC25 那篇 `href="#fn6"` 而页面印的是 **1**，
  旧代码输出 `[6]`。空不空是**逐个锚点**的事、不是逐家的事（同一页 `#fn5` 空、`#fn6` 有字）。
  方括号也必要，页面上它是上标，纯文本里会贴着前一个词（`…[[7], [48]].1`）
- ⚠️ **段落开头的 `#`/`>`/`|` 要转义**：PNAS 有个脚注标记就是 `#`，整段变成了一级标题。
  本 handler 的标题**只**来自 `<h*>`，所以段落开头那几个字符一律是字面量

PNAS 自己的部分只剩四件：

- **PDF 是 `/doi/pdf/{doi}?download=true`**。⚠️ 查询串不可省，而 `citation_pdf_url`
  **不带它** —— 不带就打开在线阅读器，download 事件永不触发，整个重试预算白烧
- **后置段的位置**：Data Availability 和 Acknowledgments 在 `section#backmatter`，
  在正文容器之外（`BACK_MATTER_IDS`）。📌 而**编号脚注（`*`、`†`）既不在正文也没有 id**，
  它们在 `section.core-article-notes` —— 页面的"Information & Authors" 标签页里。
  不取的话正文里那些标记指向空气
- 元数据全部取 `citation_*`（PNAS 声明得很完整），不必像 ACM 那样去扒署名区
- 这一段叫 **Supporting Information**，不叫 Supplemental Material（`SUPPLEMENTAL_HEADING`）

✅ 实测 `10.1073/pnas.1522200113`：454 行、10 张图全部本地化、10 个独立公式、
40 条参考文献、1 个补充材料、4 张表（Table 1 是图 + note，S1 的单元格里有公式）。
ACM 回归：`3728480` 正文逐行相同（摘要多出真实的 Highlights 段），
`3712285.3771783` 只剩两处改进。

### University of Chicago Press（`10.1086`、journals.uchicago.edu）

**又一家 Atypon**，和 ACM / PNAS 同一套页面骨架（`div.core-container` +
`section[id^=sec-]` + `div[role=paragraph]` + `div.figure-wrap` +
`div[role=doc-footnote]` + `div.biblioentry`），所以 `UChicagoHandler`
**继承 `ACMHandler`**，和 PNAS 一样只覆写差异。**必须有头**（Cloudflare）。

📌 **正文、表格、表注、图、独立公式、篇末注、补充材料清单全在原始响应里** ——
两篇样本都不需要渲染后 DOM。

📌 **凡不是 UChicago 专有的，一律做在 `publisher/acm.py`**（同 PNAS 那条规矩）。
这次搬过去的五件，ACM 和 PNAS 一并受益：

- **编号的后置段 id**：`BACK_MATTER_IDS` 原来按 `id` 精确匹配，而 Atypon 一旦
  有多个就加序号 —— `10.1086/429523` 是 `appendix-1`…`appendix-4`，精确匹配
  **一个都没命中**：四个附录（其中一个还带自己的参考文献）**静默不进 md**，
  日志里一个字都没有。现在允许 `-N` 后缀，并按**文档顺序**返回
- ⚠️ **参考文献不能取「第一个 `bibliography*`」**：同一篇里
  `bibliography-1` 是「Literature Cited in Appendix B」、嵌在 `section#appendix-2`
  里，`bibliography-2` 才是正文的。取第一个会把附录的 7 条当成整篇的参考文献。
  判据是「**不在 appendix 里**的那个 `bibliography[-N]`」（`_bibliography_section`）
- **后置段里的图也要编号**：`_number_assets` 原来只额外收 `section#appendix`
  （精确 id）。编号槽位是正文遍历和图片扫描之间的唯一约定，附录里的图没有槽位
  就等于**占位符指向空气**。现在直接用 `_back_matter_nodes()`
- ⚠️ **表格可能同时有真 `<table>` 和一张自己的 JPEG**（页面上那个「View table as
  an image」开关）。两份都存会把一个编号槽位花在 md 永远不引用的图上 —— 正是
  PNAS 那条「下了却从不被引用，于是图号开始跳号」。所以**figure 里有 `<table>`
  时不收它的图**；📌 没有 `<table>` 时照收（PNAS 的 Table 1 只有 JPEG）
- **每个 float 里的 UI 要先摘掉**（`core-figure-tools` 的「Download figure /
  Download PowerPoint」、`label.format-toggle` 的那个开关）：它们就在
  `<figcaption>` 里面，不摘就跟着进图注

UChicago 自己的部分只有三件：

- ⚠️ **元数据是 Dublin Core，不是 `citation_*`**。整页只有一个有用的
  `citation_journal_title`，标题/作者/日期/DOI 全在 `dc.*` 里 —— 照着
  `citation_title` 写的 handler 在这里会得到一篇**没有标题**的文章
- ⚠️ **`dc.Identifier` 一个名字装五种标识符**（内部文章号、DOI、stock number、
  PMID、定价串），所以「第一个 `dc.Identifier`」不是 DOI，要按 DOI 的形状挑；
  **`dc.Contributor` 是编辑**（"Editor: Jonathan B. Losos"），不是作者，
  不能并进作者列表；`dc.Creator` 里的姓名用**不换行空格**分隔，
  不归一化的话 `metadata.json` 里搜「Diego San Mauro」搜不到
- 📌 **卷/期/页不在任何 meta 里**（`dc.Coverage` 是 "world"），取自页面自己的
  `div.core-enumeration`（"Volume 165 , Number 5"）和 `div.core-pagination`
  （"Pages : 590 - 599"）—— `metadata.json` 这三栏取的是 handler 的值，
  不取就每篇都空
- **PDF 用页面上的 `a#downloadPdfUrl`**（`/doi/pdf/{doi}?download=true`），
  取不到才按 DOI 拼。⚠️ `?download=true` 是**承重的**：没有它打开的是 Atypon
  的在线阅读器，download 事件永不触发，整个重试预算烧在一个查看器上（同 PNAS）。
  📌 另有 `/doi/pdfplus/{doi}` 版本（Atypon 的「增强」视图，带可点的参考文献）——
  **默认取朴素的 `pdf`**，因为那是页面自己那个按钮给的。这是个**选定的默认值**，
  不是「哪个文件更好」的结论

还有几处是 Atypon 通病，在这两篇上第一次露出来，也修在 acm.py：

- ⚠️ **表注要走遍历，不能直接丢给 pandoc**。UChicago 的表注是**结构化**的
  （一条一个 `div[role=doc-footnote]`，各带自己的 `div.label`："Note."、
  "Source."、"*"），整段交给 pandoc 会在 md 里印出字面的
  `::: {has="label"} Note. ::: {#tb1fn1} …` —— `10.1086/742128` 的**每一张表**
  都中。遍历本来就认识这个形状（`_render_footnote`），而 ACM 那种纯文本表注
  经过它不变
- ⚠️ **公式编号可以在 MathML 里面**。ACM/PNAS 的编号在旁边的 `div.label`，
  而 UChicago 用 `<mlabeledtr>`，第一个 `<mtd>` 就是 `<mtext>(1)</mtext>`。
  留着它转换器会多渲染一列矩阵，而**编号从输出里消失**，正文却还在说
  "see Equation (2)"。`_mathml_label()` 把标签取出来、把 `mlabeledtr` 降成
  `mtr`，再以 `\tag{}` 输出
- ⚠️ **摘要那个小标题要剥掉标点再比**：ACM 原来按字面比
  `('abstract', 'abstract.')`，而 UChicago 的 h2 是 "Abstract:" ——
  于是 md 在 `## Abstract` 底下又印一句 `**Abstract:.**`
- ⚠️ 顺带：**Cloudflare 混淆的邮箱有两种形态，两种都要解**。一种是
  `<span class="__cf_email__" data-cfemail="…">[email protected]</span>`
  （`742128` 的第一条注里是通讯作者邮箱），另一种是**锚文字已经是真地址、
  只有 href 被编码**（`429523` 的注 ∥）。前者不解会留下占位符 + 那串十六进制
  （pandoc 印成花括号后缀）+ 一条指向 cloudflare 的链接；后者会留下一个
  看着正常、点过去是 cloudflare 的链接。解码器本来就在（给署名区用的），
  这是同一套编码出现在正文里

✅ 端到端实测（两篇都是有头，PDF/图/补充材料全程）：

| | `10.1086/429523` | `10.1086/742128` |
|---|---|---|
| md | 366 行 | 602 行 |
| 正文 | 43,049 字符 | 91,677 字符 |
| 图 | 5 个（全部本地化） | 4 个（全部本地化） |
| 表 | 2（103 行 pipe） | 5（144 行 pipe，每张都带 Note./Source.） |
| 篇末注 | 5 条 | **25 条** |
| 参考文献 | 47 条 | 60 条 |
| 补充材料 | 4 个 PDF | 1 个 PDF |
| 独立公式 | 0 | 2（都带 `\tag`） |
| 卷/期/页 | 165 / 5 / 590-599 | 79 / 3 / 581-616 |

md 里 `:::` 围栏、`{has="label"}`、`download=`、`{#if…}`、`cdn-cgi`、
"Download figure"、"View table as an image" 残留**各 0 处**。

✅ **PNAS 回归**：同一份 `page_raw.html`，改前改后 `extract_article_text_from_html`
的输出**逐字节相同**（diff 0 行）；端到端 10 图、10 个独立公式、40 条参考文献、
1 个补充材料，与记录一致。⚠️ 行数是 458 而本文档早先记的是 454 ——
那是两次运行之间页面本身的差别，不是这次改动造成的（逐字节的 A/B 才是判据）

### World Scientific（`10.1142`、worldscientific.com）

**又一家 Atypon，但是另一套皮肤** —— 不是 ACM / PNAS / UChicago 那套
`div.core-container` + `section[id^=sec-]`，而是 Literatum 的**旧皮肤**：

| 形状 | 是什么 |
|---|---|
| `div.article__body` | 整篇；`div.hlFld-Abstract` 摘要、`div.hlFld-Fulltext` 正文 |
| `h2/h3/h4.article-section__title` | 标题 —— 正文是**一串平铺的兄弟节点，没有 section 嵌套**，所以只能按标题走 |
| `div.math-formula` | 独立公式；编号在**兄弟** `span.formulaLabel`（"(1)"） |
| `span.inline-formula` | 行内 MathML（后面跟一个**空的** `formulaLabel`） |
| `section.article-section-inline-figure` | 图 |
| `div.article-table-content` | 表，图注在 `<caption>` 里 |
| **`table.listgroup`** | **列表**，不是表格（见下） |
| `span.NLM_fn` | 一条尾注，平铺在 "Notes" 那个 h2 后面 |
| `div.article__references` | 参考文献 |

📌 所以 `WorldScientificHandler` **仍然继承 `ACMHandler`**，但继承的是「与皮肤无关
的那部分」：行内公式的 MathML→LaTeX 暂存、pandoc 需要的属性清理、Cloudflare 邮箱
解码、Dublin Core 元数据读取、图片编号契约 —— 而这套皮肤自己的元素通过新加的
`_walk_extra()` 钩子接进遍历。⚠️ **刻意不复制一份遍历**：另一条路是把三百行
「如何让 LaTeX 活着穿过 pandoc」再抄一遍。

acm.py 为此多了三个**扩展点**（都是常量/钩子，不是 if-else 堆）：
`DISPLAY_FORMULA_CLASS`（独立公式容器的类名 —— 遍历、行内暂存、图片判定**三处必须
一致**，所以是一个名字不是三个字面量）、`HIRES_IMG_ATTRS`（新皮肤 `data-viewer-src`
／旧皮肤 `data-lg-src`）、`_walk_extra()`（返回 None 表示「不是我的」，与「是我的但
空」不同）。另把 Dublin Core 那几个读取器从 uchicago.py 搬进 acm.py —— WS 的元数据
**同样只有 `dc.*`**（整页唯一有用的 `citation_` 是刊名），那是 Atypon 的特征而不是
UChicago 的。

这套皮肤自己的坑，一个比一个不像 bug：

- ❌ **`<p>` 在这里是块级**。ACM 那套皮肤**一个 `<p>` 都没有**（段落是
  `div[role=paragraph]`），所以基类遍历把 `<p>` 当行内 —— 不改的话**整节的段落会被
  连成一段**。`_BLOCK_TAGS` 在子类里加上 `p`
- ⚠️ **独立公式在段落中间**（"…expansion of the following form : ⟨EQ⟩ where…"），
  所以 `<p>` 要**走遍历不能拍平** —— 和 ACM 走 `div[role=paragraph]` 同一个理由
- ❌ **`table.listgroup` 是一个穿着表格外衣的列表**（NLM→HTML 的老习惯）：一个
  `<tr class="liN">` 一条，第一个 `<td>` 是出版商印的记号（"(1)"、"•"），第二个
  （`td.paragraph`）才是内容。按表格渲染会得到一个两列网格、左列全是记号 ——
  那就是「(1) Is there a rigorous proof…」看着像数据的样子。记号**有信息时保留**
  （正文引用的就是它），纯圆点**丢掉**（否则是 `- • …`，同 PNAS 那条）；
  `liN` 给出层级，缩进照它来
- ⚠️ **列表项里也会有独立公式**（本篇的 hidden-region scaling 就是 (9a)/(9b) 挂在
  一个圆点下面），所以单元格也要**走遍历**：第一版对单元格调 `_inline_md`，
  pandoc 就在 md 里印出字面的 `::: {#…EMQ009}`
- ❌ **`<disp-formula-group>` 是个自定义标签**，包着一组编号公式（(9a)+(9b)）。
  未知标签走行内路径，于是 pandoc 把里面的公式 div 印成 `:::` 围栏 ——
  本篇 **32 个独立公式里有 10 个**在这种组里
- ❌ **`div.anchor-spacer` 每个标题前都有一个**（空的滚动锚点）。它是普通 div、
  走行内路径，pandoc 给每一节印一条 `::: {#acS0217751X25300133SEC001}`。
  这类页面家具现在**从树上摘掉**（在 `_body_container` 里），不是在遍历时跳过 ——
  否则它们照样会混进 `_walk` 攒起来的行内串里
- ⚠️ **公式编号只能在「独立公式」那一处读**：`span.formulaLabel` 这个类**每个行内
  公式后面也有一个，而且是空的**，无条件读会给一堆公式配上空标签
- ⚠️ **参考文献条目末尾那排 linkout 按钮不是同一种形状**：Crossref / ADS / ISI 走
  `/servlet/linkout`，而 **Google Scholar 是直连 scholar.google.com** —— 只摘前者
  的话，**87 条参考文献每一条**都拖着一个三百字符的搜索 URL（实测）。
  两种都要按 host／路径摘掉，顺带把按钮留下的逗号收干净
- ⚠️ **ORCID 那个图标和正文里真正的行内插图在标记上分不开**：logo 和本篇三张行内图
  （`figi1-3.png`）都是 `span.NLM_inline-graphic` 包一个 **alt 和 title 都为空**的
  `<img>`，逐个属性相同。唯一的真实差别是**位置**，所以就按位置摘（ORCID 标题到下一个
  标题之间）。📌 这一节本身保留 —— 「Yao Ma → orcid.org/0000-…」是真的出处信息，
  只有 logo 是装饰，留着就是 md 里一个指向出版商的 `![](…oid.png)`
- 📌 **行内插图照旧引用出版商的 URL、不下载**（`figi1-3.png`）：符号大小的图片单独
  存下来没有用处 —— 与 SPIE / PNAS 同一条
- ⚠️ 交叉引用锚点**同时有 href 和 id**，pandoc 把 id 印成 `{#…FIGF3R}` 后缀；
  尾注引用用的是 `a.ref.fn` 而**不是** `role="doc-noteref"`，不认就会被写成
  `[^a^](#…FN001)` —— 在 md 里那是**pandoc 脚注引用**的语法，指向一个不存在的定义
- 📌 **PDF 按你说的构造**：`/doi/pdf/{doi}?download=true`。`?download=true` 是
  承重的（同 PNAS/UChicago）
- 📌 **暂时没有带补充材料的样本**，所以 `extract_supplemental_from_html` 只找
  Atypon 通用的 `/doi/suppl/` 链接形状，没有就报 0 —— 不去猜一个没见过的形状
- ⚠️ **一个已知的旧行为，不是这次引入的**：`cleanup_markdown` 有一条全仓通用规则把
  `[N](#…)` 收成 `[N]`（为 Nature 的 `#ref-CR5` 式引文而设），于是**公式交叉引用
  `([10])` 也丢了链接**，而 `([9a])` 这种非纯数字的保留。动它会改变每一家的产出，
  所以只记在这里

✅ 实测 `10.1142/S0217751X25300133`：正文 79,154 字符、558 行、6 个一级章节 +
10 个二级 + 4 个三级、**32 个独立公式（31 个带 `\tag`）**、17 张图、2 张表、
7 个 listgroup 列表（含 "(1)/(2)" 编号那两条）、6 条尾注、87 条参考文献；
md 里 `:::`、`{#…}`、`[^`、`formulaLabel`、`captionLabel`、裸 `<table>`、
`<math>`、"Google Scholar" 残留**各 0 处**。

✅ **PNAS 回归**：同一份 `page_raw.html`，加完三个扩展点前后正文**逐字节相同**。

### ❌ 预载的「等 body 稳定」会永久卡住：`_send` 没有超时

用户报告 `10.1051/0004-6361/201424528` 停在

```
✅ DOI […] 见于捕获的响应，挑战通过（页面 60999 字）
⏳ 等待页面内容渲染完成（body 稳定检测，最多 60s）...
```

**再也不动** —— 而那行自己写着"最多 60s"。

- 📌 病根**不在那个循环，在它每一轮都要调的 `_send`**：`ws.recv()` 不接受超时，
  渲染进程一旦不再回应 `Runtime.evaluate`，这一个 await 就永远挂着。
  本仓那张「没有 `timeout=` 的调用」清单里漏掉的恰恰是**每一条 CDP 命令都要经过
  的那一个**
- ⚠️ **而「最多 60s」也是假的**：预算是靠 `waited += 2` 数 `asyncio.sleep` 累加的，
  循环体进不去就不计时。现在预算按**单调时钟**算，并给每次 evaluate 一个
  不超过剩余预算的上限
- 📌 `_send` 现在有 `CDP_CMD_TIMEOUT`（`DP_CDP_CMD_TIMEOUT`，默认 30s）。
  ⚠️ 这是**死锁断路器，不是性能旋钮**：CDP 命令正常是毫秒级返回，它只在对方
  彻底不答时才触发。超时**安全**的理由在 `_send` 自己的循环里：id 不匹配的回复
  会被丢掉，所以一条被放弃的命令的迟到答复不可能被当成下一条命令的结果
- 📌 **渲染进程不答就结束等待，不算失败**：走到这一步时服务器发的那份文档
  **早已捕获并落盘**，所以诚实的做法是说一句然后接着干
  （`⚠️ 渲染进程不再响应 Runtime.evaluate —— 不再等了，用已经捕获到的 N 字继续`）
- 📌 顺带把**四份几乎一样的拷贝**（三个 60s 的 + 一个 10s 的）合成一个
  `_wait_for_stable_body()` —— 正是这种重复让同一个缺陷同时存在于四处
- ✅ 用一个「只收不答」的假 socket 实测：`_send` 3s 超时并报出
  `CDP Runtime.evaluate 在 3s 内没有响应`；`_wait_for_stable_body` 在**12s**
  收手（2s 轮询 + 10s 命令上限）而不是永远；「body 一直在长、永不稳定」的
  假页面在 6s 预算处按时返回
- ⚠️ **我没有复现那次卡死本身**：同一个 DOI 我这边 6s 就稳定并跑完全程
  （md 509 行、12 图、24 个独立公式）。所以这条修的是
  **「卡住时不再无界」**这个机制，不是"那一页有什么毛病"

#### ❌ 页面脚本占满主线程：三个缺陷叠在一起，把一篇拿得到的文章报成失败

用户报告：日志写 `⚠️ 轮询出错: CDP Runtime.evaluate 在 30s 内没有响应` 紧接
`⏰ Cloudflare 挑战未在 20s 内通过`，**而 Chrome 页面其实已经成功打开了**；
随后补充说明「这个页面里的内容太多了，chrome 打开后卡住了」。实测
`10.1016/j.bbamem.2016.02.003`（ScienceDirect）**完整复现**，而且是三层：

**① 卡住的只有渲染进程，判定和取数却全压在它身上。** 探针（`CHROME_DEBUG_PORT=9411`）
在同一条 socket 上逐项问：

| 问什么 | 卡住期间 |
|---|---|
| `Page.getNavigationHistory` / `Network.getAllCookies` | **秒答**（浏览器进程） |
| `/json` 里那个 tab 的标题/URL | **一直正确**（已是文章标题）|
| `Runtime.evaluate` / `DOM.getDocument` | **一次都不答**（要渲染进程）|
| `Network.getResponseBody` | **也不答** —— 所以「问捕获」那条兜底在这里同样救不了 |

而 ⚠️ **它不会自己恢复**：实测 1.0s 时 evaluate 还答得出 `body=128,857`
（正文早就在了），**2.2s 起连续 150s 一次都不答**。所以「把预算调大接着等」
是错的方向。

**② 正解是 `Runtime.terminateExecution`** —— 它走 V8 的中断机制，
**不需要主线程空闲**。实测：发一次，**下一轮立刻答出 `body=128,857`**，
紧接着 `connect_over_cdp` **0.3s** 连上（此前它两次各超时 **180s**，整次运行
就是死在那里，不是死在挑战判定上）。现在轮询里 evaluate 超时就发这一条，
并**只补一次**完整预算 —— 刚才那段是卡顿，不该算在挑战预算头上。

**③ ❌ 而真正让一切不可收拾的，是 CDP 消息 id：`id(object()) % 1000000`
每次返回同一个数。** 实测连续六次全是 `534960` —— 临时对象当场释放，CPython
把同一个地址给了下一个。它一直能用，只因为**每条回复都在下一条发出前被取走**，
id 随即空出。⚠️ **而一条命令一旦被放弃（超时），它的 id 就永远挂在飞行中**，
后面每条命令都复用它，Chrome 一律答 `-32600 Duplicate `id` in protocol request`
并**一条都不执行**：实测 1 次沉默之后 **11 次连续**协议错误，整个浏览器看着
就像死了。已改成单调计数器 `itertools.count(1)`。
📌 **一个「只在超时之后才发作」的 bug**：超时上限是上一节刚加的，于是那一节
同时激活了这一条 —— 装断路器的时候要问一句「断开之后会发生什么」。

**④ ⚠️ 顺带：`_harvest_document_bodies` 没有总预算。** `getResponseBody` 由
渲染进程供货，所以渲染进程一卡它就无界 —— 实测 **96 条响应、花掉 360 秒、
取回 0 份**（每条默认 30s 上限），而这个函数是 `bypass_cloudflare_cdp`
**每个出口都要调**的。现在总预算 20s + 单条 6s，放弃时打印已取到几份。

**⑤ 命令上限必须收进剩余预算**：`CDP_CMD_TIMEOUT` 默认 30s 而那次运行的
`DP_CLOUDFLARE_TIMEOUT` 是 20s —— 一次不答的 evaluate 吃满 30s 回来时预算早已
耗尽，循环**一轮都没跑完**。日志里那两行并排出现正是这个形状：
**命令上限 > 挑战预算时，失败是注定的**，与那一页的状态无关。

⚠️ 另外「渲染进程不答」和「卡在挑战页」是两个答案，超时那句分开打印 ——
报成挑战未通过会把人引去查反爬。

- ✅ 实测同一条 DOI（仍用用户那个 `DP_CLOUDFLARE_TIMEOUT=20`）：
  `🧯 已发 Runtime.terminateExecution` → `⏳ 预算重新计时 20s` →
  `✅ DOI 见于捕获的响应` → `✅ 预载成功`。产出 `paper.md` **792 行**、
  正文 91,093 字符（SD 的 body API）、**7 张图**全部本地化、
  `paper.pdf` 1.53 MB / 16 页、补充材料 `…-mmc1.pdf` **4.72 MB**（PDF 1.7）、
  173 条参考文献
- ✅ 回归：AIP `10.1063/5.0326077` 仍 🟢 无头直连、**367 行 / 12 图**（与记录一致）；
  Optica `10.1364/OE.444043` `paper.md` md5 仍是 **`3ff76933`**、244 行 / 10 图 /
  1 补充材料。两篇都没有出现 `🧯`
- ⚠️ **这个卡死不是每次都发生**，所以探针不能「一答话就收手」：我有一版在
  `0.0s` 就「成功」，那时 tab 还停在 `about:blank`（答话的是旧文档），
  另一版在文章页 1.0s 答话后 break，于是**整个卡顿窗口都没撞上**。
  判据必须是「在**目标 URL** 上、**连续**答话」

#### ❌ 超过 10 MB 的文章页：响应体被 Chrome 驱逐，捕获为空，于是整页重载三遍

用户报告 AIP `10.1063/1.2227036`（J. Phys. Chem. Ref. Data，Kr 的谱线表）：页面一开始就完整加载了，随后电脑近乎死机，
日志是 `取响应体中止…已取到 0 份` → 预载页面检查超时 → Fallback **再载一次** → Playwright `goto` **第三次** →
两次 view-source 各 90 秒超时 → 空正文。

- 📌 **病根不是渲染进程卡死，是缓冲上限**：文章 HTML 有 **20.6 MB**（14 万个 `<td>`、5.7 万个 `<math>`），而 Chrome 给
  `getResponseBody` 留的缓冲默认**每个响应 10 MB**。实测渲染进程还在答话时 `getResponseBody` 就报
  `Request content was evicted from inspector cache`。Playwright 的 `response.text()` 是同一条命令，无头那侧同样拿不到 ——
  而且那个异常被静默吞掉，于是一份 8,577 字符的 iframe 文档被当成文章，产出 `AIP Article` 空壳
- 📌 修法两层：① `Network.enable` 带 `maxResourceBufferSize` 64 MB / `maxTotalBufferSize` 256 MB（实测之后
  `getResponseBody` 拿到 20,547,353 字符）；② 取不到文档响应体（驱逐**或**渲染进程不答）时，用
  **`Network.loadNetworkResource` + `IO.read` 由浏览器进程重取**那份文档 —— 它不经渲染进程，实测页面卡死期间
  3–4 秒拿回全部 20,645,207 字节。只重取**最大的那份 200 文档**、每份只试一次（是一次额外 GET，不是每个 iframe 一次）。
  CDP 预载侧在 `_harvest_document_bodies`（`_refetch_document_via_browser`），Playwright 侧在 `PageCapture.attach`
  （`core.utilities.refetch_document_via_cdp`，只管主框架）
- ⚠️ **websocket 的 `max_size` 也要放开**：预载那几条连接原来是 10 MB，一条 20 MB 的 `getResponseBody` 回复会直接把连接关掉
  （`sent 1009 (message too big)`），连带后面的重取一起失败
- 📌 捕获里有文章之后，主流程本来就「离线继续、不校验实时页面」，所以重载那一串自然消失
- ✅ 实测有头：预载首轮就 `✅ DOI 见于捕获的响应` → `✓ 捕获里已有文章原始响应，离线继续` —— 没有 Fallback、没有第二、三次加载
- ⚠️ **剩下的是这篇本身的体量，没修**：AIPHandler 处理这份 HTML 要十几分钟（183 张表逐张重解析 + pandoc，profile 显示
  120 秒做完 40 张），是线性推进而不是卡死；完整跑一次时整机内存吃紧、进程被系统回收，没能跑到产出 md。
  不为这一篇重写表格管道

#### ❌ 顺带查出来的：那篇的 12 张图是"名字写着 PNG 的 PostScript"

跑这篇时发现产出目录里 **12 个 `figure_N.png`，`magic` 全部答
`application/postscript`**。两个独立的毛病叠在一起：

- ❌ **EDP 的"原图"不一定是图**。A&A 收矢量图：`202346508`（2025）的原图是
  `.tif`，而 `201424528`（2015）**每一张原图都是 `.ps`**（另有文章是 `.pdf`）。
  旧的排序一律"原图优先"，于是 md 里是 `![Figure 1](figure_1.png)` 指向一份
  PostScript —— 和本仓那条「200 但内容是 HTML 的 `.jpg`」同一类缺陷。
  现在排序是 **栅格原图 → 页面自己显示的那张栅格（~1200px）→ 缩略图 →
  非栅格原图**：矢量文件只在"一张图都没有"时才用。
  ⚠️ 分辨率仍然优先（2025 那篇照旧取 `.tif`），变的只是"读者打不开的文件"
  从首选降成了最后手段
- ❌ **而文件名是程序自己编的**：`original_image_filename()` 在 URL 后缀不在
  `IMAGE_EXTENSIONS` 里时**直接拼上 `.png`**。现在只在后缀确实是图形格式
  （`FIGURE_FILE_EXTENSIONS` = 图片 + `.pdf/.ps/.eps/.svgz`）时沿用它，
  其余仍回落默认 —— ⚠️ 这条**不是 EDP 专有的**，任何出版商的图片 URL 以非图片
  后缀结尾时都受影响。顺带把 `application/postscript` / eps 补进 `MIME_TO_EXT`，
  这样嗅探器至少认得它
- ✅ 实测：`aa-fig1.ps → figure_1.ps`、`aa-fig13.pdf → figure_1.pdf`、
  `aa-fig1.jpg → aa-fig1.jpg`（不变）、`g.cgi?id=3` 与无文件名的 URL
  仍回落 `figure_1.png`；2015 那篇的 fig_1 现在取
  `-fig1.jpg`（1200px 栅格）、回退位是缩略图，2025 那篇仍取 `.tif`

### EDP Sciences（`10.1051`、aanda.org / epj* / edpsciences.org）

**一个平台、很多刊域名**（A&A 在 aanda.org，EPJ 系列各有自己的域名），所以前缀和
域名都路由到 `edp`，而 handler 要用的每一个 URL 都从页面自己的
`citation_fulltext_html_url` 推出来，不写死主机名。

❌ **此前 `10.1051` 被映射到 `nature`**（注释写着"routes through NatureHandler
fallbacks"）。实测 `10.1051/0004-6361/202346508`：产出是一篇
**标题 N/A、作者 0 位、0 张图、没有 PDF** 的空壳，`✅ Title: N/A` 之后一句异常都没有
—— NatureHandler 的选择器在这里一个都匹配不上。

📌 **正文、公式和作者的 LaTeX 都在原始响应里**，而且是最好的那种形态：每个公式都带

```html
<span class="img-equation … ressouce-equation-block"
      data-latex="$$ \begin{aligned} \nabla \cdot \mathbf u&= 0, \end{aligned} $$">
```

旁边还各有一份 MathML 和一张 GIF。**三份渲染里只有这个属性是作者自己的源码**，所以
直接读属性，不去从 MathML 反推。

⚠️ **正文是平铺的**：`div#contenu` 里 `h2.sec` / `h3.sec2` / `h4.sec3` 和 `<p>`、
浮动体**全是兄弟节点，没有 section 嵌套** —— 所以按标题走（同 World Scientific 的
Atypon 旧皮肤）。**层级只能取自标签名**：A&A 的附录是 `h2.sec`，文字写着
"Appendix A"，而 `10.1051/0004-6361/202243956` 的**三个附录共用 `id="app"`** ——
按 id 也不行；另有几个 `h4.sec3` 是完全没有编号的 run-in 小标题
（"Nightside cloud coverage"），它们**仍然是标题**。

#### ❌ `doi.org/{doi}` 落在**摘要页**，不是正文页

实测 `10.1051/epjap/2023220290`：落地 URL 是
`…/epjap/abs/2023/01/ap220290/ap220290.html`，而正文在 `…/full_html/…`。
**摘要页上本文的每一个选择器都什么也找不到**，而且不会报错。

- 📌 **判据是正文容器本身，不是 URL 形状**：摘要页**根本没有 `div#contenu`**
  （`h2.sec` 计数 0、`div.inset` 计数 0）。EDP 一个刊一个域名、路径各不相同，
  按 URL 猜迟早错
- 📌 **去哪儿也是页面自己说的**：摘要页上就有 `citation_fulltext_html_url`
  （绝对地址，优先用），另有"Article contents"那块 `ul.article_doc` 里的
  "Full HTML" 条目作备用
- 📌 取回的那份文档**替换 `_raw_server_html`**（同 Cambridge 的重取），这样
  元数据、PDF、图、正文读的是同一份字节；它落盘成 **`full_html.html`**，
  而主流程的 `page_raw.html` 仍是它真正导航到的摘要页 —— 目录里两跳都在
- ⚠️ **不是每篇 EDP 都有 full html**。`10.1051/epjconf/202634803001`
  （EPJ Web of Conferences）只有 PDF：既没有 `citation_fulltext_html_url`，
  "Article contents"里也没有"Full HTML"条目。那时**什么都不跳**，摘要、元数据、
  PDF 照常，而 md 里**明说**"没有 full html 版本" —— 一段空白看着像提取失败
- 📌 **参考文献读出版商自己的 References 页**（"Article contents"里的
  `/ref/…` 链接），同样落盘成 `ref.html`。它和正文页里那份是**同一套
  `ol.references` 标记**，所以一个提取器两处通用；而摘要页**根本没有**那个列表 ——
  `10.1051/epjconf/202634803001` 的 **49 条参考文献只存在于 `/ref/` 页上**。
  正文页那份留作回落：取回为空（或没有这个链接）时，有正文的文章不会因此少东西。
  实测：`/ref/` 页上 epjconf 49 条、A&A `202346508` 39 条（与正文页内那份同数）
- ❌ **顺带发现：只有摘要的那篇，参考文献一条都没进 md** —— 而日志里明写着
  `✓ 从Crossref获取49条参考文献`。病根是**两个不同的键**：主流程把 Crossref 那份
  放进 `metadata['_crossref_references']`（给 BibTeX 用），而 md 读的是
  `metadata['references']`（页面上那份）。摘要页上**没有** `ol.references`
  （EDP 把列表放在单独的 `/ref/` 页），于是 49 条参考文献就躺在 metadata 里
  没人读。现在页面那份为空时回落到 Crossref 那份（`unstructured` 优先，
  否则 `generate_reference_text_from_crossref`，同 OUP）

#### ❌ 老存档站（Journal de Physique，`jphys.journaldephysique.org`）：路由与摘要都不认

用户报告 `10.1051/jphys:0198100420120161100`（1981）没有摘要。两层：

- ❌ **路由落到兜底 handler**：落地 URL 不含 DOI，页面的 `citation_publisher` 写的是
  "Société Française de Physique" 而不是 EDP，于是 URL 与页面两道判据都答不出 → UNKNOWNHandler。
  现在第三道回落读 **Crossref 的 `publisher`**（"EDP Sciences"），用的是同一张 `PUBLISHER_NAME_TOKENS`
  （`orchestrator.detect_publisher_from_name()`），有头/无头两条分支都加了，只在前两道都答不出时才问
- ❌ **摘要是手写 HTML**：没有 `div#head`，只有 `div#article` 里每种语言一段
  `<P><STRONG> Abstract </STRONG><BR>…</P>`（这篇是英文 Abstract + 法文 Résumé）。
  `_legacy_abstracts()` 按标签名（abstract/résumé/summary/zusammenfassung…）取，**两段都算摘要**，
  多于一段时各带 `**Abstract.**` / `**Résumé.**` 前导
- 📌 这篇的 References 页（`/ref/…`）对浏览器回 **403**，参考文献回落 Crossref（11 条，其中 3 条 Crossref 只有年份，印出来是空的）
- ✅ 实测（`--pdf=False`）：`↪ URL 和页面都认不出出版商，按 Crossref 的 publisher 判为 EDP`，md 里两段摘要齐全

#### olm 那一页有两种内容，只能看标记区分

| 样本 | 形状 |
|---|---|
| `10.1051/0004-6361/202346508`（A&A）| `div.movie` 播放器 + "Download Video: Formats:" 一行 |
| `10.1051/epjap/2023220290`（EPJAP）| 一句话加一个 `(Access here)` 链接，**没有播放器** |

- 两种都读（先找 `div.movie`，没有再找 `div#contenu-min` 里**不指向另一个 HTML 页**
  的链接），md 的小标题取**那一页自己的 `h2.sec`**（"Movies" / "Supplementary
  Material"），不去猜拿到的是哪一种
- ⚠️ 说明取**整段减去锚文字**："(Access here)" 本身什么都没说，旁边那句
  "results obtained with the LDA approximation" 才是这个文件是什么的唯一说明

#### ❌ 文章页上没有表格内容，也没有高清图

这是 EDP 和本仓其它出版商最不一样的地方：

| 文章页上的 | 实际是什么 |
|---|---|
| `div.inset#T1` | **只有表题**，加一个指向 `T1.html` 的链接 |
| `div.inset#F1` | 一张 `*_small.jpg` **缩略图**，加一个指向 `F1.html` 的链接 |

真正的表格标记在 `T<N>.html`（`div#annex` 里的 `table.fm`），原图在 `F<N>.html` 上
声明为 `a.btn2.original`（一个 `.tif`），旁边还有 1200px 的 JPEG。"Movies"是第三类
页面（`…/olm/…`）。**这些页面全部取回、落盘进 `html/`（`F1.html` / `T1.html` /
`olm.html`），再对着本地文件解析** —— 只读文章页的 handler 会产出一篇
"表格是一行空标题、插图是缩略图"的论文。
⚠️ 取这些页面必须排在**渲染正文之前**；文章本身不受影响，`_raw_server_html`
在任何导航之前就钉住了。

⚠️ **`<p>` 没有闭合，必须用 lxml 解析**（`wildcard.parse_article_html`）。每个浮动体
前面都有一个空 `<p>`，`html.parser` 会把 `div.inset#T1` 留在那个 `<p>` **里面**，
于是遍历根本不把它当浮动体 —— 实测每一张表和每一张图都变成 md 里一条字面的
`::: {#T1}` 围栏。浏览器会关掉那个 `<p>`，lxml 也会。同一个毛病还出现在 olm 页的
影片说明上（播放器落在说明的 `<p>` 里面），所以那里两种形状都处理。

#### 其余几个坑

- ❌ **`data-latex` 不是每篇都有，没有时必须走 MathML**。用户报告
  `10.1051/epjap/2023220290` "没有 display formula" —— 实测这篇
  **一个 `data-latex` 都没有**，30 个公式（5 个独立 + 25 个行内）**全是 MathML**。
  旧代码于是对每一个都返回 `''`，md 里**一个公式都没有、日志里一个字都没有**。
  现在的顺序是 **属性（作者自己的源码）→ MathML（走仓里共用的
  `mathml_to_latex_pandoc`，同 PNAS/Optica）→ 最后退到 EDP 自己那张公式图**
  （引用远端，不下载 —— 同 SPIE/PNAS：符号大小的图片单独存没有用）。
  ✅ 实测该篇正文 28,891 → 31,198 字符、5 个独立公式全部带 `\tag`；
  而两篇带 `data-latex` 的 A&A 文章正文**逐字节相同**（属性那条路没动）
- ⚠️ **`\tag` 的位置有两条规则，用一条就会丢编号**。EDP 把每个公式包在
  `aligned` 里（`202243956` 的 33 个独立公式**全部**如此），那是个**子环境**，
  `\tag` 要放在它的 `\end` **之后**、`$$` 之内；而 `align`/`gather`/`multline`
  自己给行编号，`\tag` 必须放在 `\end` **之前**（ACM 那条规则）。
- ⚠️ **标题要交内容、不要交元素**：把整个 `<h2 class="sec" id="S1">` 丢给 pandoc，
  它会在我们的 `##` 里再印一个自己的 —— `## ## 1. Introduction {#S1}`。
  脚注定义 `div#FN2` 同理（`::: {#FN2}` 围栏）。
- ⚠️ **脚注的 id 比它的编号大 1**：第 **1** 条脚注在 `div#FN2` 里，正文里的引用
  写作 `href="…#FN2"` 而印出来的字是 "1"。按 id 编号等于把全篇脚注重编一遍，
  所以标记取 `<sup>` 自己的字；而且**要连 `<sup>` 一起换掉**，否则 pandoc 会把结果
  再包一层成 `^[1]^`。
- ⚠️ **"All Tables" / "All Figures" 两节必须停住**：它们是**对已经出现过的浮动体的
  重列**（`202243956` 是 4 张表 + 24 张图），走进去等于把每条图注印第二遍。
  同理，扫浮动体时要求 `div.inset` **带 id** —— 那两节里的副本没有 id。
- ⚠️ **正文里的交叉引用是整条绝对 URL 加片段**
  （`…/aa43956-22.html#R116`），所以 `cleanup_markdown` 那条 `[N](#…)` → `[N]`
  收不到它，不处理就是每条文内引用都拖着一个 90 字符的链接。站内链接一律**只留文字**。
- ⚠️ **参考文献条目末尾那排按钮**（`[NASA ADS]`、`[CrossRef]`、`[Google Scholar]`
  —— 后者是约 300 字符的搜索 URL）按**锚文字是方括号包起来的**这个形状摘掉，
  不维护主机名列表。
- ⚠️ **摘要读渲染出来的那一节，不读 `citation_abstract`**：meta 是**纯文本**，而
  A&A 的摘要有结构（`<i>Methods.</i>`）也有上下标（`10<sup>6</sup>`）——
  读 meta 会把 10⁶ 压成 106。这正是 MDPI 弄反过的那个优先级。
- 📌 **列表保留出版商自己的记号**："(1)"、"(a)" 是 `<li>` 里的裸文本
  （`list-style-type: none`），正文会引用它们；`ul.dash` 没有记号，给普通圆点。
  ⚠️ **嵌套列表是 `<li>` 的子节点**，渲染本项时要先摘掉它，否则每个子项会被打印两次
  （一次拍平进父项）。
- 📌 **Movies 选"Original …"那一个**：每个 `div.movie` 下面的
  "Download Video: Formats:" 一行列出 mp4 / webm / ogg / Original X，前三个是出版商的
  网页转码版，**Original 才是作者交上来的文件**。它通常是最后一个，但判据是**名字**
  不是位置。说明取播放器**上面**那句（"Movie 1 associated with Fig. 1"）——
  只有那里写了影片编号和它属于哪张图。

✅ 另两篇实测：`10.1051/epjap/2023220290`（摘要落地 → 跳 full html）
md **420 行**、6 张图（**这篇的 `F<N>.html` 上没有 `a.btn2.original`，于是按设计
回落到 1200px JPEG** —— 那条回落第一次被真实触发）、5 张表、补充材料
`ap220290-1-olm.pdf` 1 个、`paper.pdf` 19 MB；`10.1051/epjconf/202634803001`
（没有 full html）md **28 行**：标题/作者/卷期页/摘要 983 字符 + PDF 1.3 MB +
49 条 Crossref 参考文献，并明说没有 full html 版本。

#### 📌 不维护域名清单：按 DOI 前缀 + 页面自己声明的出版商识别

EDP **一个刊一个域名，而且有几十个** —— aanda.org、epjap.org、
epj-conferences.org、**edp-open.org**（`10.1051/epjam/2023004`）、
**e3s-conferences.org**（`10.1051/e3sconf/201912803002`）… 先加进来的那两个
（epjap / epjconf）就不覆盖后面这两个。任何清单到下一个刊上线那天就是错的。

- 📌 **导航前**：`10.1051` 前缀就是真正的标识（Crossref 把这个前缀发给 EDP
  Sciences），足够决定 handler 和有头/无头
- ❌ **导航后只有落地 URL，而 EDP 的文章 URL 里没有 DOI**
  （`/articles/epjam/2023/01/ea220038/ea220038.html`）—— 于是
  `detect_publisher_from_url` 答 `unknown`，主流程会把这篇**改派给兜底
  handler**。这正是当初那张域名清单的由来
- 📌 **正解是问页面自己**：新增 `orchestrator.detect_publisher_from_html()`，
  读 `<meta name="citation_publisher">`（或 `dc.publisher`），按**出版商名字**
  查一张小表（`PUBLISHER_NAME_TOKENS`，目前只有 `edp sciences` 一条）。
  ⚠️ **只在 URL 答不出来时才问**，所以现有任何一家的路由都不可能被它改掉；
  有头、无头两条分支都加了同一道回落，并且日志会说清是哪条判据生效
- ✅ 实测：四份 EDP 存档（aanda / epjap 摘要页 / epjap 正文页 / epjconf）
  html 判定全部为 `edp`，PNAS 存档为 `''`（不误判）
- ✅ 端到端两个**新域名**（两个都没有写进代码）：

  | | `10.1051/epjam/2023004` | `10.1051/e3sconf/201912803002` |
  |---|---|---|
  | 落地 | `epjam.edp-open.org/.../full_html/…`（**子域名**）| `www.e3s-conferences.org/.../abs/…` |
  | 判据 | `↪ URL 认不出出版商，按页面自己声明的 citation_publisher 判为 EDP` | 同上 |
  | full html | 直接落在正文页 | **没有**，明说后只产出摘要 + PDF |
  | md | 210 行、3 图、2 个独立公式 | 64 行 |
  | 参考文献 | 46 条（`ref.html`）| 16 条，**取自 `ref.html`**（正文页上 0 条）|

- 📌 **e3s-conferences.org 这次没有被 DataDome 拦**（预载直接拿到 48,617 字符），
  所以那句"请打开一次该域名"的提示没有出场。这不构成"cookie 不按域名隔离"的证据
  —— 只说明这个域名当时放行了

⚠️ **必须有头，而且真实 Chrome profile 得访问过这个站一次 —— 每个域名各一次。** EDP 前面是
**DataDome** 而不是 Cloudflare：空 profile 收到的是 403 加一张
`geo.captcha-delivery.com` 的 interstitial，而本仓的 Turnstile 点击机器在那上面
**没有任何可点的东西**（实测：全新空 profile 的 Chrome 在 5 个不同 URL 上都停在
`body=0`、60 秒不动）。用户在自己的 Chrome 里打开过一次之后，播种过来的
`datadome` cookie 让**同一份代码 2 秒就拿到文章**。所以**那个 cookie 就是全部机制**
—— 这也是这里不去尝试解 interstitial 的原因。

- ⚠️ **cookie 按域名隔离，而 EDP 一个刊一个域名**：用户实测，在真实浏览器里
  播种了 `epj-conferences.org` **并不能**让脚本访问 `e3s-conferences.org`。
  所以每个新域名都要人手开一次
- 📌 因此拿到拦截页时**要明说是哪个域名要开**（`_warn_if_challenged`）：
  这里唯一有用的输出就是那句话，否则整次运行看着像提取代码坏了。
  顺带把 `captcha-delivery.com` 加进 `core.utilities` 的挑战标记表 ——
  DataDome 的那张 772 字节的页以前只靠「短页面 + 含 'captcha'」那条弱分支命中。
  ✅ 实测 97 份存档 HTML：新增这个标记后被判为拦截页的仍然只有 1 份，
  而那一份**改之前就已经**命中 3 个 Cloudflare 标记（它真的是挑战页）

✅ 端到端实测：

| | `10.1051/0004-6361/202346508` | `10.1051/0004-6361/202243956` |
|---|---|---|
| md | 248 行 | **1,044 行** |
| 取回并落盘的侧页 | 4（F1-3 + T1）+ olm | **28**（F1-24 + T1-4）|
| 图 | 3 张 `.tif` 原图（2.55 / 0.80 / 0.37 MB）| **24 张 `.tif`**（共约 100 MB）|
| 表 | 1（来自 `T1.html`）| **4**（51 行 pipe）|
| 独立公式 | 6（全部带 `\tag`）| **33** |
| 脚注 | 3 条 | 4 条 |
| 参考文献 | 39 条 | 149 条 |
| 嵌套列表 | 无 | 3 层嵌套的 Conclusions 分类（16 个子项）|
| Movies | 3 个 Original mp4（13.5 / 12.4 / 9.3 MB）| 无 |
| PDF | 2.09 MB | 正常 |

⚠️ **代价要说清：图片每一张都要起一次一次性 Chrome。** `.tif` 对裸请求回
**403**（`request` 层直接失败），而 `tab` 层在 Playwright 里抛
`Page.goto: Download is starting` —— 于是每张图都落到 `fresh` 层，约 20 秒一张。
`202243956` 那 24 张图因此占掉整次运行的大部分墙钟时间。📌 换成 `F<N>.html` 上
那张 1200px JPEG 并不能省：403 来自 DataDome 对非浏览器请求的判定，与文件格式无关。

md 里 `:::` 围栏、`{#…}`、`[^`、裸 `<table>`、`_small`、"Google Scholar"、
"protected from spambots" 残留**各 0 处**。

### MDPI 的新版页面（`div.html-body` 不再存在）

❌ **正文整段拿不到，而且不报错。** 用户报告 MDPI 抓不到正文，实测
`10.3390/sym17111873` 的那份响应：`html-body` **0 个**，而 `html-p` 71、
`html-fig-wrap` 12、`html-table_show` 2 全都在 —— handler 只认
`div.html-body`，于是返回空正文，md 只剩 152 行的摘要壳子。

- 📌 **新版是个 Nuxt 应用，而且一份响应里有三个 `<html>` 文档**：外壳
  （`div#__nuxt` + `__NUXT_DATA__`）之后**追加**了带全文的第二份文档，在那份里
  每个章节各自装在 `<div id="Introduction">` / `#Results` / `#Discussion` … 里，
  **整份文档没有任何 html-body 包装**
- 📌 **两版共享的是章节本身**：`<section id="secN-<刊>-<id>">`（如
  `sec2dot1-symmetry-17-01873`）里是 `<h2>` + `div.html-p`。所以兜底直接遍历
  这些 section（只取最外层的，嵌套的交给 walker 自己递归）—— 判据是**结构**，
  不是某个开关
- ⚠️ **参考文献也一起坏了**：新版的条目是
  `<li class="html-x" data-content="1.">`，**没有 `id="B{N}-…"`**，而提取器正是按
  那个 id 匹配的 —— 实测 59 条一条都没取到。兜底改为直接取
  `section#html-references_list` 里的 `<li>`
- ⚠️ **引用标记从 `<a class="html-bibr">` 变成了 `<span class="html-reference">`**，
  还带 `reference-link` / `aria-label` / `role` / `tabindex`。pandoc 会把不认识的属性
  原样印成花括号后缀，于是正文里到处是
  `[56]{aria-label="Reference 56" reference-link="#B56-…" role="link" tabindex="0"}`
- 📌 顺带修掉一处**两版共有**的老毛病：只带 `style` 的布局 div（表脚注、
  `clear:both` 占位）被 pandoc 渲染成 `::: {style="text-indent:0em;"}` 围栏。
  ⚠️ 要**unwrap 整个元素**，不能只删属性 —— 删掉属性后 pandoc 会改印一个字面的
  `<div>` 标签，两种都会进 md
- ❌ **附录整段丢失**（用户报告 `10.3390/technologies9020034`）：新版兜底原来按 section id `secN-` 取正文，后置段按
  `html-notes`/`html-ack` 类取，而附录是 `section#appN-…` —— 两边都不认，Appendix A/B 连同 Figure A1（图已下载）
  **静默不进 md**。现在新版页面**按 `<h2>` 遍历**（`_sections_by_heading`）：每个 h2 所在的 section 按文档顺序一次取齐
  正文、后置段、附录；跳过摘要、`_is_back_skip`（参考文献等）、不含 `html-p`/`html-fig-wrap`/`html-table-wrap` 的（站点
  界面，如 "Article Metrics"），按 id（没有就按标题文字）去重。旧版（有 `div.html-body`）路径不变。
  ✅ 本机 10 份 MDPI 存档离线新旧对照：只增不减 —— 3 篇补回附录（含 A.1–A.4 小节）、3 篇补回 Supplementary Materials 说明段；
  顺带把 `target`/`rel` 加进要删的属性（`{target="_blank"}` 残留）。端到端该篇 md 232 行，`![Figure A1](…g0A1.png)` 就位
- ⚠️ **新旧两版是同一个 URL 交替供给的**（同一篇文章，用户那次拿到新版，我这次
  重跑拿到旧版），所以两条路都得留着，不能按"日期/刊物"去猜
- ✅ 实测同一篇 `10.3390/sym17111873` 两版对照：新版（用户那份响应，
  705,066 字节、`<html>`×3）正文 48,433 字符 / 59 条参考文献 / 6 图；
  旧版（我重跑拿到的，583,904 字节、`<html>`×1）正文 50,297 字符 / 59 条 / 6 图。
  端到端产出 474 行、13 个独立公式、5 张表、6 张图全部本地化，
  `:::` 与属性残留各 **0** 处
- ⚠️ 旧版的三篇对照（`s26144433` / `ijerph23070890` / `healthcare14142050`）
  正文长度与改前逐字节一致（84,444 / 45,263 / 84,563 → 去掉 `:::` 围栏后
  84,390 / 45,182 / 84,509），**没有回归**
- 📌 新版那份原始响应留在
  `<scratchpad>/mdpi_newlayout_fixture.html`，可离线回归
- ❌ **摘要的公式也丢了，病根在取值顺序**：`extract_metadata` 原来是
  `meta.get('abstract')` 优先、取不到才读渲染出来的摘要段。而 `citation_abstract`
  是**纯文本** meta —— 实测新版那篇：meta 给 1,353 字符、`$…$` **0 处**，
  而摘要段渲染出来是 1,434 字符、**8 处**公式。现在**先读摘要段**（走和正文同一条
  MathJax→LaTeX 管道），取不到才回落 meta
- 📌 **旧版之所以看不出这个毛病**：它的响应里根本没有 `citation_abstract`，
  于是一直走的是摘要段那条路。这也是为什么我重跑（拿到旧版）的产物里公式是对的 ——
  只有新版会同时提供 meta，于是命中那个错误的优先级
- 📌 顺手核过别家：IOP 走 `extract_abstract_with_fallbacks` + 公式管道、APS 用
  `abstract_html` 覆盖 meta、Cambridge / Science 读渲染后的摘要、Optica 只在没有
  摘要时才用 meta —— **只有 MDPI 是反的**，所以这次只改 MDPI

### UFN / Physics-Uspekhi（`10.3367`、ufn.ru）

**只抓摘要 + PDF**：站点不提供 HTML 正文。

⚠️ **每篇文章有俄、英两版，各有自己的 DOI，而两个 DOI 之间没有任何可推导的关系**：

```
10.3367/UFNr.2023.03.039335      10.3367/UFNe.2023.03.039335
10.3367/ufnr.0072.196010a.0161   10.1070/PU1961v003n05ABEH003322
```

要求是**给任一版的 DOI，产出都一样**：俄文版是记录（目录名、title、doi），
英文版挂在 `additional_doi` / `additional_title` / `additional_author` 上。

- ❌ **别用「把 URL 里的 `/ru/` 换成 `/en/`」找另一版**。新文章确实同路径
  （`/ru/articles/2023/5/b/` ↔ `/en/articles/2023/5/b/`），但**老文章不是**：
  `10.3367/ufnr.0072.196010a.0161` 是 `/ru/articles/1960/10/a/`，它的英文版是
  `/en/articles/1961/5/d/` —— 年、期、序号**全不一样**（译文晚一年发表）。
  按替换去取会拿回**另一篇文章或 404**，还当成是同一篇
- 📌 **正解是页面自己的语言切换链接**：俄文页上写着 "English"、英文页上写着
  "Русский"，那条链接就是出版商对「哪一篇是译文」的声明。四个样本全部命中，
  包括那对路径不对应的 1960/1961。⚠️ 判据用 **href 形状 + 语种不同于本页**，
  不用锚文字（文字最容易改；而同语种的邻篇链接因此天然排除）
- ⚠️ **DOI 必须锚定在那句 `<span class="gray">DOI:</span>` 后面的 `<a>`**。
  页面上有好几个 `doi.org` 链接，俄文页在印出自己的 DOI **之前**先推销了两次
  英文版（"English fulltext is available at DOI: …" 和译文的建议引用格式），
  所以取「第一个 doi.org 链接」会得到**另一版的 DOI** —— 实测俄文页报出了
  `UFNe…`。这些页面**没有 `citation_doi`**，那段标记是唯一的声明
- **PDF 只有俄文页声明**（`citation_pdf_url`），英文页没有 —— 所以 PDF 一律从俄文页取，
  否则用英文 DOI 跑的每一篇都拿不到 PDF
- 摘要在 `<p itemprop="articleBody" class="mathjax">`，两种语言都要；`mathjax` 这个类
  说明出版商预期里面有公式，所以走片段转换而不是 `get_text()`
- 其余书目字段来自 `citation_*`（标题、作者可重复、刊名、卷、期、起止页、日期）
- ⚠️ **路由只按域名**：英文版的 DOI 可能是 **IOP 的 `10.1070/PU…`**（英文版由 IOP 出版），
  而那个前缀还属于别的 IOP 刊 —— 不能按它路由。`10.3367` 是 UFN 自己的前缀，
  可以用作导航前的猜测
- 📌 `metadata.json` 的 `doi` 走新增的 `_canonical_doi`：正常情况下那一栏是**输入的
  DOI**，而这里必须是俄文版的。用一个显式键，免得别家出版商的 `metadata.json`
  被顺带改掉
- ⚠️ **新刊的 PDF 拿不到，而且它不是 404 而是「跳回文章页」**。实测
  `https://ufn.ru/ufn2023/ufn2023_5/Russian/r235b.pdf`：HEAD **200**、
  `Content-Type: text/html`、最终 URL 变成 `https://ufn.ru/ru/articles/2023/5/b/`
  —— 6,740 字节的落地页。也就是说 `citation_pdf_url` 对未开放的期号是**装作存在**的，
  于是下载阶梯每一层都在跟一个 HTML 页面较劲（一次性 Chrome 那层日志里
  `title='Динамика и излучение…' body=2799` 就是它）。老文章则正常：
  `https://ufn.ru/ufn60/ufn60_10/Russian/r6010a.pdf` HEAD 200 +
  `application/pdf`
- 📌 **俄文 PDF 下不来时回退到英文版 PDF**（用户报告 `10.3367/UFNr.2022.12.039297`）：英文页没有
  `citation_pdf_url`，但有页面自己的下载按钮 `a.file-link.pdf`（`/ufn2023/ufn2023_3/ufn233b.pdf`），
  handler 把它放进 `links['pdf_fallback_urls']`。主流程是通用的：主 PDF 整轮重试失败后按顺序试备选，
  成功的那个写进 `metadata.json` 的 `pdf_link`。⚠️ 代价是先烧完俄文那一轮重试预算才轮到英文版
- 📌 这解释了为什么 2023 那篇会把整轮重试预算烧在 PDF 上。**判据看字节不看状态码**
  这条核心原则在这里正是要点；要省掉这笔开销，可以在 handler 里对 `citation_pdf_url`
  先做一次 HEAD（和 iphy 的补充材料同一手法），`text/html` 就当没有 PDF ——
  尚未实现，先记在这里
- ⚠️ **`metadata.json` 的 `link` 也要钉住**，否则它会记下「这次恰好访问了哪一版」，
  两种输入就产生两种结果。handler 把记录版（俄文）的 URL 写进 `metadata['_landing_url']`，
  而主流程那行改成 `setdefault` —— **不覆盖 handler 已经选好的值**
- ✅ **等价性实测**（1960/1961 那一对，两个 DOI 各跑一遍）：
  `paper.md` **逐字节相同**、`paper.pdf` **md5 相同**（3.60 MB）、目录名相同、
  `metadata.json` **只差 `extracted_at`**。`doi` = 俄文版、
  `additional_doi/title/author` = 英文版三位作者。
  ⚠️ `crossref.json` 必然不同（它是按输入的那个 DOI 查的），这一条改不了也不该改
- 📌 产出目录里会同时有 `page_raw.html`（主流程落的那份，内容是本次实际访问的那一版）
  和 `page_ru.html` / `page_en.html`（handler 落的两版）。**落地那一版因此存了两遍** ——
  主流程对每家都落 `page_raw.html`，这里不为它破例
- ✅ **无头可用**（已加进 `HEADLESS_ACCESSIBLE_PUBLISHERS`）：站点是裸 Apache、
  没有 bot manager，四次探针（2023 俄/英、1961 英、1960 俄）全部在 headless Chrome
  里正常加载。实测 `🟢 无头直连路径` 与有头那次对比：`paper.md` 逐字节相同、
  `paper.pdf` md5 相同、`metadata.json` 只差 `extracted_at`
- 📌 **`10.1070` 那个英文 DOI 也能走无头**，但需要下面那条判据修好之后才行

### ❌ 无头启动只读 `os.environ['CHROME_PATH']`（三处，已修）

把 UFN 加进无头名单后第一次跑，失败在这里：

```
BrowserType.launch_persistent_context: Executable doesn't exist at
…/.cache/ms-playwright/chromium_headless_shell-1234/chrome-headless-shell
```

- 📌 **和出版商无关**：无头浏览器的启动只读**环境变量** `CHROME_PATH`，而
  `config.py` 自己探测出的那个（启动横幅里印的 `/opt/google/chrome/chrome`）它不看。
  没导出这个变量时 Playwright 回落到自带 Chromium，而本机**没有**
  `~/.cache/ms-playwright`（从没跑过 `playwright install`）
- ⚠️ **报出来的样子像「这家出版商不支持无头」**，而真相是启动参数缺了一个。
  凡是不经 `examples/launch.sh` 直接跑的运行，iphy、AIP、Cambridge 等同样会中招
- 三处都改成 `os.environ.get('CHROME_PATH') or config.CHROME_PATH`：
  `BrowserSession.ensure_headless_context`、Phase 0 预检那处、以及
  `wildcard.init_extract_all_page` 里 handler 自建的那个无头浏览器
  （后者原来是裸的 `chromium.launch(headless=True)`，连环境变量都不看）

### 无头判据：多个候选 URL 要逐个看，不能只看第一个

❌ 原来是「取 `link` 与 `resource_url` 里第一个非空的」。UFN 英文版的 DOI
`10.1070/PU1961v003n05ABEH003322` 的 `link[0]` 是
`stacks.iop.org/0038-5670/3/i=5/a=R04/pdf`（检测器答 **unknown**），而它的
`resource.primary.URL` 明写着 `ufn.ru` —— 停在第一个候选就把唯一知道答案的那个丢了。
现在**逐个候选**看，遇到 unknown 继续往下；第一个认出**已知**出版商的候选拍板
（在名单里→无头，不在→None，仍然不回退看名字）。

✅ 六种输入实测：ufn 俄文 DOI → `ufn`；ufn 英文 DOI（IOP 的 link）→ `ufn`；
Optica → None；Elsevier → None；Nature → `nature`；iphy → `iphy`


### Taylor & Francis (`10.1080`, tandfonline.com)

**完整正文**（用户要求从 abstract-only 升级）。整篇在原始响应的 `div.hlFld-Fulltext` 里，
服务端渲染，所以全部离线解析 `page_raw.html`；唯一要回页面的是表格 CSV。

| 东西 | 在哪 |
|---|---|
| 元数据 | `<script type="application/ld+json">`（嵌套在 `@graph` 里，要拍平）。⚠️ 卷号挂在 `PublicationIssue.isPartOf`（`["PublicationVolume","Periodical"]`）上，不是顶层节点 |
| 摘要 | 渲染出来的 `div.hlFld-Abstract#abstractId1`，走公式管道；ld+json 那份是纯文本，只作兜底 |
| Graphical Abstract | 带 `h2#graphical-abstract` 的那个 `hlFld-Abstract` → `key_image`；图注和 "detailed figure description" 与正文图**走同一个 `_render_figure`**（只是占位符换成 `[KEY_IMAGE]`、不占 `FIGURE_N` 编号）|
| 正文 | `div.NLM_sec`（`NLM_sec_level_N`）+ `h2/h3/h4.section-heading-N` + 普通 `<p>` |
| 图 | `div.figureView` |
| 表 | `div.tableView`（**只有表题和按钮**）|
| 参考文献 | `ul.references > li`（`ul.getFTR[data-target]` 是该条的 DOI）|

- ⚠️ **每个公式出现两遍**：`span.NLM_disp-formula-image`（GIF，地址在
  `data-formula-source` 的 JSON 里）+ `span.NLM_disp-formula`（MathML）。用 MathML；
  **没有 MathML 孪生的才退到 GIF**，引用远端不下载（同 SPIE/PNAS）。实测 2018 年的
  `10.1080/14685248.2018.1462496` **全是 GIF**（416 个 `data-formula-source`、0 个
  `<math>`），2020 年的 `10.1080/00268976.2020.1802525` 130 对全有 MathML
- ⚠️ **独立公式写在 `<p>` 里面**，编号在 `span.mathjaxLabel`（"(1) "）→ `\tag{1}`。
  T&F 把每个独立公式都包成 `mtable`，pandoc 会印成 `\begin{matrix}{…}`：1×1 的直接拆掉，
  多行且 `columnalign` 是 right/left 交替的改成 `aligned`
- ⚠️ **`span.hidden` 是被交叉引用的那个公式的完整副本**（每处 "Equation (1)" 都带一份），
  不删就会把公式在正文里多印一遍；`span.off-screen`（"Citation"/"Equation" 读屏词）同理
- ⚠️ **页面上的 `<img>` 是 500 px 预览，而且原图的 asset id 不一样**（实测 Fig. 1：
  页面 `20c2ef26-…/…_f0001_oc.jpg`，原图 `0261a6bb-…/…_f0001_oc.jpg`）。原图只在
  **`tandf.tfviewerdata`** 这个内联 JSON 里（"Display full size" 查看器的数据，就在原始响应里）。
  三个坑：
  1. 查看器条目里**第一个 `<img>` 不是图**——图注里的公式是 `<img src="//:0">` 占位，排在前面。
     取 `id="fig-…"` 且 src 真实的那个
  2. **id 大小写不一致**：老文章查看器里写 `f0004`、页面按钮写 `F0004`，按原样匹配就落回预览 GIF。
     一律小写比
  3. **图的 id 要从它自己的控件读**（`a.thumbnail` / `button.show-full-size`）：图注里引用了表格时，
     第一个 `[data-id]` 是那张表的（实测 2018 那篇 Fig. 4 先给出 `t0001`）
- **表格走页面自己的 "Download CSV"**（用户要求）：每张表落盘成 `html/table_T000N.csv`，
  再转成 pipe 表格进 md。
  - ❌ **`fetch()` 和裸请求都是 403**（带 cookie 也一样，5 张表全中）；**真点击按钮**和
    **新标签页打开 CSV 地址**都拿得到 —— 这个端点只认导航，不认程序化请求。所以顺序是
    ① `page.expect_download` + 点击文章页上的按钮 → ② 新标签页 `goto`（捕获打断导航的下载）
  - CSV 的跨列表头用**空格子**表示（`"","Cyclohexane",,"Dichloromethane",,…`），照原样进表格。
    ⚠️ **CSV 会丢上下标**：表格 HTML 里是 `S<sub>0</sub>`，CSV 里是 `S0`。这是选 CSV 的代价
  - 只在第一列有字、其余全空的首尾行才当表题/表注提出来；⚠️ 不能用"只有一个非空格子"判 ——
    跨列表头 `"","Energy",,,` 也只有一个
  - **兜底是 `tfviewerdata` 里的表格 HTML**（CSV 拿不到，或 `settings.hasCsvFormat=false` ——
    2018 那篇两张表都是 false、页面上也没有 CSV 按钮）。它带 colspan 和上下标，走 pandoc gfm
- **补充材料先问 figshare**（按 `resource_doi` 检索并核验，复用 AIP 那套）：页面上的
  `div.figshare_widget` 是 JS 填的，原始响应里没有。figshare 公开给文件、而且是**出版商自己的文件名**
  （`S1_Virial Formula.pdf`、`S2_Virial Data.docx`）。页面上的 `/action/downloadSupplement`
  链接随后补充，**按文件名去重**
  - ⚠️ **页面上的 `.zip` 是 figshare 那几个文件的打包**：实测 `tmph_a_1802525_sm0135.zip`
    里正好是那两个文件、字节数一致。所以 figshare 有答案时跳过页面上的压缩包（日志会说）
- ❌ **"Additional information"（Funding 等）在正文容器外面**：`div#infos-holder` 是
  `div.hlFld-Fulltext` 的**兄弟**，只遍历容器就静默丢掉它（用户报告，三篇存档都有这一块）。
  现在接在正文后面一起遍历。正文自带一节 "Supplemental Material"（一句指向 DOI 的话），
  所以文件清单那节此时改叫 **Supplemental Files**，不印两个同名标题
- 引文是数字（含 `1–20`、`36-47` 这种范围）就编号 `[N]`，否则（作者-年份制）列成圆点
- 出版商自己的 typo 修一处：`href="https://doi.org/https://doi.org/10.1080/…"`
- ⚠️ **`isAccessibleForFree` 不要转成 `access: False`**（它说的是"免不免费"，不是"我们能不能读"）
- 📌 **主流程顺带补了一条 Crossref 合并**：`volume` / `issue` / `pages` 只在 handler 没给时填。
  T&F 的 ld+json 没有页码，以前 `metadata.json` 里这几栏空着，而 Crossref 有（`119` / `e1802525`）
- ✅ 实测：

  | | `10.1080/00268976.2020.1802525` | `10.1080/00268976.2026.2756513` | `10.1080/14685248.2018.1462496` |
  |---|---|---|---|
  | md | 291 行 | 332 行 | 438 行 |
  | 公式 | MathML，12 个独立公式全带 `\tag` | 无 | **全 GIF**（远端引用）|
  | 图 | 8 张原图 + GA | 5 张原图 + GA | 16 张原图 |
  | 表 | 无 | **5 张 CSV**（477–612 B，点击按钮取得）| 2 张（无 CSV，用内嵌 HTML）|
  | 参考文献 | 26 条 | 80 条 | 47 条 |
  | 补充材料 | figshare 2 个（zip 跳过）| figshare 1 个（页面同名 docx 去重）| — |

### iphy（中科院物理所平台，`10.7498`、`*.iphy.ac.cn`）

物理学报（Acta Physica Sinica）等刊。`doi.org` 落到
`https://wulixb.iphy.ac.cn/article/doi/{doi}`。**按域名路由**（一个平台好几个刊），
`10.7498` 前缀只用于导航前的猜测。

- 落地页的**原始响应里书目信息有两份**，按语言分：`div.info-cn` / `div.info-en`
  各有 `h2.article-tit` 和 `.article-author`；摘要是
  `div.article-abstract.abstract-cn` / `.abstract-en`。**两种语言都留** ——
  目录名用中文标题（`_dir_title`），`metadata.json` 里中英都写，两种文字都能搜到
  （与 J-STAGE、RCSI 同一套约定）
- ⚠️ **正文不在页面里**，是页面加载时自己 POST 的一条 XHR：

  ```
  POST https://wulixb.iphy.ac.cn/data/article/articleFulltextData
  id=<articleId>&language=cn        (application/x-www-form-urlencoded)
  ```

  所以先从**捕获**里拿（`/article/articlefulltextdata` 已加进 `DEFAULT_API_HARVEST`），
  捕获落空才自己 POST 一次，并打印是哪条路。实测该篇：`✓ 复用捕获的正文响应
  （75,066 字符）`，零重复请求
- 📌 **`articleId` 是 UUID，页面只在 PDF 按钮的 onclick 里印过一次**：
  `previewPdf(this.href, '058edf31-…')`。没有任何 data 属性带它
- 📌 这个响应比 HTML 好伺候得多：`data.secList` 是章节树，每节的 `paraContents`
  按 `sortNum` 给出段落 / 独立公式 / 图 / 表，**公式全是 LaTeX**
  （`<tex-math>$…$</tex-math>`）—— 没有 MathML、没有公式图、也没有 MathJax 能吃掉的东西。
  不是每篇都有正文，空答案也是答案
- **图片下载链接要用段落的 UUID 构造**：`/article/exportImg?id=<para id>&type=para`。
  ⚠️ 条目里的 `paraImgSrc`（`15-20260331-1.jpg`）只是个裸文件名、没有路径，拼不出 URL
- **表格直接转**（`paraContent` 就是 `<table>`）。⚠️ **注在表格自己的 `<tfoot>` 里**
  （"注: SE采用Intel Xeon…"）：留在原处会渲染成最后一行跨列数据，看着像数据不像脚注，
  所以摘出来放表格下面
- ⚠️ **图注/表注自己也带公式和 `<i>`**，必须走同一条公式管道，`get_text()` 会把
  `<tex-math>` 原样印出来
- ⚠️ **pandoc 的智能标点要关掉**（`convert_html_to_markdown(..., smart=False)`）：
  作者用 **en dash 当负号**，而 pandoc 默认把它写成 `--` —— 实测表格里
  `–5674.984` 变成 `--5674.984`，一个数字看着多长了一个符号。
  ⚠️ 默认仍是 True，只有 iphy 传 False：既有语料全是按智能标点产出的，改默认会让
  新旧产物无法比对
- ⚠️ **`{ref-type="…"}` 要清掉**：正文交叉引用带这个属性，pandoc 认不得就原样留成花括号后缀
### iphy 的真身：`article_meta_data`（base64）

📌 **平台把整条文章记录塞在页面的一个 base64 变量里**：
`allData.article = JSON.parse(Base64.decode(article_meta_data))`。解出来有
文章 UUID、中英标题、中英摘要（HTML，含公式）、关键词对、中英作者、卷期年页、
参考文献，以及**补充材料清单**。而且它**在原始响应里**，所以这条路完全可离线。

- ❌ **找那个补充材料 id 花了很久，因为它在 base64 里**：CPL 的
  `exportSupplementary?id=302d912f-…` 这个 id **在任何响应正文里都搜不到** ——
  被动 CDP 收了 **106 条响应**、route 级拦截、页面内 hook 掉 XHR/fetch、
  文档与所有脚本全搜过，**零命中**，而渲染后的 DOM 里它就在那儿。
  谜底是 `article_meta_data`：网线上它只以 base64 形式存在
- **补充材料 = `supplements[]`，下载端点是
  `/article/exportSupplementary?id=<该条的 uuid>&pageType=<en|cn>`**。
  ⚠️ 那个 id **不是文章的**：CPL `10.1088/0256-307X/41/11/111201` 文章是
  `6df20af1-…`，附件是 `302d912f-…`
- ⚠️ **`fileType` 要写进说明里**：附件不都是学术意义上的补充材料 ——
  `firstFig` 是站点在 "Other Related Supplements" 下展示的**封面缩略图**
  （CPL 那篇 37KB JPEG），`file` 才是真补充材料（wulixb 那篇 102KB PDF）。
  一个都不丢，但 md 里要能看出哪个是哪个
- ⚠️ **文件名要自己给**（`link` 用 dict 带 `filename`）：URL 的 basename 是端点名，
  否则每篇每个附件都叫 `supplemental--exportSupplementary`、**连扩展名都没有**
- ⚠️ **`MIME_TO_EXT` 原来没有图片类型**，所以那个 JPEG 落盘时一个后缀都没有。
  已补 jpg/png/gif/tif/bmp/webp/svg —— 这是全局的表，别家有图片附件时同样受益
- ⚠️ **作者要按 `authorRoleType` 过滤，不能按 `authorType`**：CPL 把每位作者记成
  `authorType: "org"`，wulixb 记成 `"author"` —— 用后者过滤会让**其中一刊的作者
  全部消失**（实测 CPL 变成 0 位）
- **`pageType` / fulltext 的 `language` 要跟页面语种一致**：平台同时提供
  `/en/article/id/…` 和 `/article/doi/…` 两套界面，CPL 的正文 POST 是 `language=en`
- ❌ 旧的 `/supplement/download/{doi}` 只留作**兜底**（blob 缺失时）。它对 wulixb 能用，
  但 ⚠️ **没有补充材料的文章回 200 + 空 body**（实测另外 4 个 10.7498 的 DOI：
  `Content-Length: 0`、连 `Content-Type` 都没有），所以那条路要先 **HEAD** 看声明长度，
  不然每篇都要白走完整条下载阶梯（5 次尝试、每次间隔 90 秒）
- ✅ 实测 CPL `10.1088/0256-307X/41/11/111201`（`--json` 指定 link 绕开 IOP 路由）：
  md 339 行、15 张图、4 张表、69,334 字符正文、补充材料 1 个（封面缩略图）；
  这篇**没有独立公式**（`paraType=formula` 计数为 0，全是行内公式），不是丢了
- ✅ 实测 `10.7498/aps.75.20260331`：md 351 行、13 张图（`figure_N.png`）、
  16 个独立公式、5 张表（含 2 处表注）、补充材料 105,176 字节 PDF、中英标题/作者/摘要齐全

### 无头判据的第二个来源：`resource.primary.URL`

❌ **只看 `message.link` 不够：很多记录根本没有它**。iphy 的 10.7498 记录
`link` 是 `null`，于是判据掉到 publisher 名那条路 —— 而那个名字是
"Acta Physica Sinica, Chinese Physical Society and Institute of Physics,
Chinese Academy of Sciences"，任何 token 都匹配不上，结果一篇本可无头的文章
每次都起有头浏览器。

📌 现在的顺序是 **`link[0]` → `resource.primary.URL` → publisher 名**。
第二项是 Crossref 的**规范落地页**，几乎每条记录都有，而且和 `link` 一样指向
**文章真正住在哪**。日志里那句也跟着改成 `URL 域名 '…'`。

- ✅ 六种输入实测：iphy(无 link、有 resource) → `iphy`；Optica(resource) → None（正确，
  它要有头）；J-STAGE(link) → `jstage`；无 link 无 resource 只有名字 → `oup`；
  Elsevier(resource) → None；Nature(link) → `nature`
- ⚠️ 「URL 认出了一个已知但不在无头名单里的出版商 → 直接返回 None」这条规则照旧
  适用于新来源：那是一个**答案**（该用有头），不是回退去看更模糊的名字的理由

### RCSI（journals.rcsi.science）

- 俄罗斯科学院各刊的 OJS 平台。**按域名路由**，不按 DOI 前缀 —— 它和 J-STAGE 一样
  托管几十种刊、前缀各不相同（示例是 `10.31857`）
- 页面**没有正文**，只有元数据和 PDF，所以 handler 只做这两件事
- 元数据**不从落地页取，取 JATS XML**：把落地 URL 里的 `view` 换成 `xml`
  （`/article/view/247372` → `/article/xml/247372`）。这份 XML 双语齐全 ——
  `<article-title xml:lang="en">` 配文章级 `<trans-title>`（俄文）、
  `<abstract>` 配 `<trans-abstract>`、每位作者都有
  `<name xml:lang="en">` 和 `<name xml:lang="ru">`，一次请求就够
- ⚠️ **`trans-title` 必须限定在 `article-meta` 里**：期刊名本身也是一个
  `<trans-title>`（Журнал экспериментальной и теоретической физики）且排在更前面，
  全文档找「第一个 trans-title」拿到的是**刊名**
- ⚠️ **这份 XML 走 `request` 层，不是默认的 `tab`**：它以 `application/xml` 响应，
  用浏览器标签页打开拿回来的是 **Chrome 自己的 XML viewer DOM**（`<html>` 外壳里嵌着
  源码）。实测那样落盘的 `article.xml` 是 **81,217 字符**而出版商只发了 **14,143** ——
  凑巧还能解析出来，所以这是个**静默**的问题。`fetch_html_via_ladder(default=...)`
  就是为此开的口子
- ⚠️ **PDF 链接只能读落地页的 `citation_pdf_url`**：下载路径里有**第二个 id**
  （文件的，不是文章的 —— `/article/download/247372/225467`），view URL 和 XML 里
  **都没有**它。`view`→`download` 只能拼出文章级路径，所以那是兜底不是正道
- **俄文是记录**（用户要求）：`title`/`authors`/目录名/md 标题都用俄文，英文挂在 `additional_title` / `additional_author`（同 UFN）；md 里 Аннотация 在前、英文 Abstract 在后。没有俄文时才用英文。⚠️ `--json` 给 `pdf_link` 的直连模式只读 Crossref，而 Crossref 只有英文/音译标题，目录名会是音译（`INTENSIVNAYa…`）
  两种文字搜索都能命中；目录名优先用俄文标题（用户要求），没有才用英文
- 📌 **新版页面（2026-12，顶部有 "Return to the old design"）只是换了前端皮肤**：URL 还是 `/article/view/<id>`，
  generator 仍是 `Scientific Journals Platform 2.4.9.7`，`citation_*` 和 `/article/xml/` 都在 —— handler 不读页面 DOM，
  所以元数据这条路不用改。用户说的"新版"在本机抓到的原始响应里就是它（`page_raw.html` 里有 "Return to the old" 字样）
- 📌 新版带来的一个新信息：**一篇可以有俄、英两个 PDF**（`10.31857/S0044451024010036` 声明了两个 `citation_pdf_url`）。
  meta 不说哪个是哪个，侧栏 `div.article-sidebar__file-grid` 里每个 galley 是 `<a href=".../view/<文章>/<文件>">RUS|ENG</a>`，
  按它把俄文排第一，其余放进 `links['pdf_fallback_urls']`（同 UFN：俄文整轮重试失败才用英文）。没有侧栏（老版）时保持 meta 顺序。
  ✅ 英文那份实测是真 PDF（7 页、1.75 MB，英文版 JETP）
- ❌ 标题/摘要里的上下标曾被拆开：`get_text(' ')` 在标签边界插空格，`C<sub>180</sub>` 成了 "C 180"（目录名也是）。改用 `_flat_text()`
- ⚠️ **依赖 lxml**：`BeautifulSoup(xml, 'xml')` 只有装了 lxml 才有，缺它报 `FeatureNotFound: … features you requested: xml`（另一台机器实测）。已写进 requirements.txt
- ✅ 实测 `10.31857/S0044451023120210` **无头**通过：XML 14,143 字符、4 位作者×2 语、
  摘要 ru 1609 / en 1815、参考文献 44 条、`paper.pdf` 1.16 MB、md 126 行

## 参考

详细文档见 `docs/CLAUDE.md`，工作流说明见 `docs/README.md`，IOP 提取逻辑见 `publisher/iop.md`。
