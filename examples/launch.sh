#!/usr/bin/env bash
# ============================================================================
# launch.sh — Download_paper 完整环境变量清单 + 启动示例
# ============================================================================
#
# 用法：
#   1) 直接跑（用文件里的设置）：
#        bash examples/launch.sh
#
#   2) 传参覆盖默认输入：
#        bash examples/launch.sh --doi 10.1063/5.0256231
#        bash examples/launch.sh --json examples/spie.json --force-headed
#
#   3) 只改一次某个变量，不动文件：
#        DP_PAGE_LOAD_TIMEOUT=240 bash examples/launch.sh
#
# 每个 export 都可以注释掉；程序读不到就用硬编码默认值。注释里的「默认 N」
# 就是那个默认值。
# ============================================================================

set -euo pipefail

# 定位到项目根目录（不管从哪里调用）
cd "$(dirname "$0")/.."

# ---------------------------------------------------------------------------
# 1. Chrome —— 程序会用到【两个】Chrome 实例，各占一个端口
# ---------------------------------------------------------------------------
#
#   主实例      CHROME_DEBUG_PORT      打开论文页面、提取正文；每篇结束后关闭重开
#   辅助实例    CHROME_AUX_DEBUG_PORT  取数阶梯的最底层：PDF、图片、补充材料、
#                                      API 页面；用 aux_dir，每次重建，用完即删，
#                                      从不被 Playwright 接管
#                                      （旧名 CHROME_PDF_DEBUG_PORT 仍可用）
#
# 为什么要两个：主实例自打开正文页起就被 Playwright 接管，带上了自动化指纹；
# 而且正文域名过掉的 Cloudflare 对 PDF 域名（如 pdf.sciencedirectassets.com）
# 并不算数 —— clearance cookie 绑定在签发它的主机上。
#
# 下载顺序取决于有头还是无头：
#   有头 → 先一次性实例，失败再回退主实例导航
#   无头 → 先主实例，失败了才起一次性实例
#          （能无头进去的出版商本来就没拦我们，每篇弹个窗口就白跑无头了）

# Chrome 可执行文件。留空 → config.py 按平台自动探测
# (Linux: /opt/google/chrome/chrome、/usr/bin/google-chrome …)
# export CHROME_PATH=/opt/google/chrome/chrome

export CHROME_DEBUG_PORT=9222            # 主实例 CDP 端口。默认 9222
export CHROME_AUX_DEBUG_PORT=9333        # 辅助实例 CDP 端口。默认 9333
                                         # 两个端口必须不同；被占用会自动顺延
                                         # (9333 → 9334 → …)，并发跑不会互抢

# export DP_PDF_FRESH_CHROME=0           # 设 0 彻底禁用一次性实例（两种模式都禁）
                                         # 换句话说：摘掉取数阶梯的 fresh 层，
                                         # referer 层也会连带失效（见第 2b 节）

# ★ 抓取 profile 的根目录。程序在它下面建两个一次性目录：
#     main_dir  正文页的共享实例
#     aux_dir   辅助（一次性）实例：PDF、图片、补充材料、API 页面
# 两个都是每次开浏览器「先删再建」，绝不复用被自动化污染过的 profile，
# 所以不需要指向你日常上网那个 profile（那个只作为播种来源，程序只读不写）。
# 不设 → 默认 /tmp/dp_profiles_xxxxxx，后缀按启动时间做种随机生成，
#        所以并发跑多个批次天然互不干扰（每个进程一个 root）。
# ⚠️ 显式指定时，并发的批次要各给各的 —— 两个 Chrome 抢同一个 profile 锁会打架。
export CHROME_PROFILE_ROOT="${CHROME_PROFILE_ROOT:-/tmp/dp_profiles}"

# export CHROME_PROFILE=Default          # profile 名。默认 Default
# export CHROME_DOWNLOAD_DIR="${HOME}/Downloads"   # Chrome 默认下载目录
# ❌ USE_CHROME_MODE / HEADLESS 已删除：没有任何代码读它们。有头还是无头由
#    Phase 0 按出版商和预检结果自己判（HEADLESS_ACCESSIBLE_PUBLISHERS /
#    --force-headed）；profile 也从不复用，每篇先删再建。

# ★ 反检测补丁 _stealth_js 与 DP_STEALTH_JS：❌ 已整个删除。
# 实测（纯 CDP 读，不注入任何补丁）我们自己启动的 Chrome 本来就报
#   navigator.webdriver === false，boolean，实例无自有属性，
#   Navigator.prototype 上是 [native code] getter —— 与真人逐项一致。
# webdriver=true 只出现在带 --enable-automation 启动的 Chrome（Playwright 自己
# 启动浏览器时才加），本仓是自己起 Chrome、Playwright 只 CDP 连上来。
# 补丁反而把这个正常的 false 改成真人不可能的 undefined，并（实测 plugins=0，
# 所以那个分支一直在跑）注入 3 个假 plugin 对象。
# 加 --disable-blink-features=AutomationControlled 也没有任何区别，实测两者输出完全相同。

# ---------------------------------------------------------------------------
# 2. 抓取 profile 的来源
# ---------------------------------------------------------------------------
# CDP 驱动的 profile 会逐篇累积自动化指纹（以及 Cloudflare 给它打的标记），
# 抓到一定篇数后挑战就过不去了。所以抓取 profile **永不复用**：每次开浏览器
# 都是「删掉旧的 → 重建」，每篇论文结束后浏览器也会关掉，下一篇重来一遍。
#
# 重建时拿什么填：
#   FRESH_PROFILE=0（默认）且下面的源目录有效 → 从真实 profile 播种 cookie
#   FRESH_PROFILE=1 或源目录无效              → 空 profile（零登录态，
#                                              指纹最干净，但没有机构订阅）
# export FRESH_PROFILE=1

# ★ 播种时剔除 bot manager 的 cookie（`__uzm*` / `__ss*` / perfdrive 整套），
# 只保留订阅态。同一份 Cookies 里两者都有：不剔除的话，每个「全新」的一次性
# Chrome 都戴着刚被标记过的那张身份证出门 —— 实测 FRESH_PROFILE=1（完全无 cookie）
# 能直接下到 IOP / ScienceDirect 的 PDF，而播种过的 profile 撞 perfdrive。
# 这正是「既要订阅态、又不要案底」的折中。设 0 恢复整份照抄，便于 A/B。
# export DP_SEED_DROP_BOT_COOKIES=1

# ★ cookie 解密用的密钥存放方式。Linux 上 Chrome 的 cookie 密钥在系统钥匙环里，
# 接不到就只能解开极少数条目（实测 1712 条只剩 22 条、出版商 cookie 一条不剩）。
# 程序在 Linux + 有 DBUS 会话时自动加 --password-store=gnome-libsecret；
# 取值因机器而异（kwallet5 在某些机器上无效），置空则完全不加。
# export CHROME_PASSWORD_STORE=gnome-libsecret

# 播种来源（干净的、人类在用的 profile）。不设则按平台自动探测：
#   Linux ~/.config/google-chrome
#   macOS ~/Library/Application Support/Google/Chrome
#   Windows %LOCALAPPDATA%\Google\Chrome\User Data
# export CHROME_PROFILE_SOURCE_DIR="${HOME}/.config/google-chrome"
#
# 安全护栏：重建是 rm -rf，所以目标目录一旦解析成【真实 Chrome profile】
# （日常 profile、播种来源、或平台默认路径），程序直接拒绝，改用临时目录。
# 你自己的 Chrome 数据不会被碰。
#
# 只复制这些：Cookies、Cookies-journal、Login Data、Preferences、
#            Secure Preferences、Web Data、Local State
# ⚠️  Local State 必须跟 Cookies 一起复制 —— 它是 cookie 的加密密钥，
#     只复制其一的话所有 cookie 都解不开。
# 不复制 History / Cache / 扩展 / Sessions —— 甩掉累积状态正是重建的目的。

# ---------------------------------------------------------------------------
# 2b. 取数阶梯（4 层回退）—— PDF / 图片 / 补充材料 / API 页面共用同一套顺序
# ---------------------------------------------------------------------------
#
#   request   裸 HTTP，带上正文页会话的 cookies（按目标 host 作用域过滤）
#   tab       在已打开论文的那个浏览器里开新标签页 —— 会话、指纹都与正文页相同
#   fresh     全新播种 profile 的一次性 Chrome（辅助实例 aux_dir，用完即删）
#   referer   一次性 Chrome 先打开【来路页】，再从它「点击」跳到目标（仅下载类）
#
# 某一层失败会自动往下回退，全部注释掉也能正常跑 —— 默认顺序就是对的。
#
# ⚠️ 取值是「从哪一层开始」，而且是【截断】语义 —— 指定那层连同其后所有层：
#       DP_FETCH_PDF=fresh    →  ('fresh', 'referer')      不是「只有 fresh」
#       DP_FETCH_PDF=referer  →  ('referer',)              要只跑一层就指定最后那层
#       DP_FETCH_PDF=request  →  ('request','tab','fresh','referer')
#
# 写成【逗号列表】则是精确语义 —— 只用列出的这几层，最后一层失败就算失败：
#       DP_FETCH_FIGURE=request,fresh  →  ('request', 'fresh')
#       DP_FETCH_FIGURE=fresh,         →  ('fresh',)         带逗号 = 只有这一层
#    执行顺序固定为 request→tab→fresh→referer，与书写顺序无关。
#
# 不设的时候走的是【调用方给的完整顺序】：
#       PDF（有头无头一样）   ('tab', 'fresh', 'referer')
#       图片 / 补充材料       ('request', 'tab', 'fresh')
#       API / 页面            ('tab', 'fresh')
#
# 写错值不会中断下载：不认识的层名被忽略并警告一次，全都不认识就用默认顺序。

# export DP_FETCH_ORDER=tab              # 全局：四类资源统一从这一层开始
# export DP_FETCH_PDF=tab                # 单类覆盖，优先级高于 DP_FETCH_ORDER
# export DP_FETCH_FIGURE=request         # 图片默认就是 request 开头，无需设置
# export DP_FETCH_SUPPLEMENT=request     # 补充材料同上
#   ⚠️ DP_FETCH_SUPPLEMENT=fresh 对「浏览器会播放而不是下载」的内容（视频/音频/
#   图片）曾经拿不到文件：一次性 Chrome 等不到 download 事件，而播放器只按需取
#   range，捕获里只有第一块。现在这一层最后会用 Network.loadNetworkResource
#   把整个资源取回来（纯 CDP，页面里不跑脚本），实测 IOP 那个 mp4 完整拿到
#   1,140,156 字节（此前只有 26,044）
# export DP_FETCH_API=tab                # IOP 的 /data 这类页面

# 第 4 层的「来路页」从哪来：
#   普通流程 → 主流程钉住的 metadata['_landing_url']，零配置，白拿这一层
#   --json   → 顶层 "referer" 键；没有则找 "header" 里的 referer（不分大小写）
#   两者都没有 → 直接跳过这一层（不拿 "link" 顶替：pdf-only 模式下 link 不一定给，
#               给了也不一定是本文的文章页）
#
# ⚠️ 这一层必须靠【点击】而不是设 HTTP 头。实测（本地服务器抓真实请求头）：直接启动
#    到 PDF 链接会发出「无 Referer + Sec-Fetch-Site: none」，形同凭空直达；而用 CDP 的
#    Network.setExtraHTTPHeaders 补一个 Referer，又会造出「有 Referer 却缺
#    Sec-Fetch-User」的组合，比不带更可疑。只有受信任的点击能同时给出 Referer、
#    same-origin 和 Sec-Fetch-User: ?1，与真人点击逐字段一致。
#
# 还有两个老开关是同一套阶梯的另一种表达，它们各自在别处定义（别在这里重复设）：
#   DP_PDF_FRESH_CHROME=0  = 摘掉 fresh 层（连带 referer 也没得用）—— 见第 1 节
#   DP_HTTP_FIRST=0        = 摘掉 request 层 —— 见第 3 节

# ---------------------------------------------------------------------------
# 2c. Sci-Hub（--scihub）—— 第三条取 PDF 的路
# ---------------------------------------------------------------------------
# 先问镜像 {mirror}/{doi} 要出 PDF 地址，再交给 pdf_link 那条已有的直连路。
# ⚠️ --scihub 隐含 --pdf-only（启动时会打印出来）：镜像上只有一个装着别人 PDF 的
#    查看器，没有可提取的论文页面。元数据全部来自 Crossref，标题缺失时才用镜像页
#    上的 citation_title 补全（目录名缺标题会退化成 0000--paper）。
#    拿不到地址就报失败，【不回落到出版商页面】—— 这是一条明确的指令。

# 镜像列表（逗号分隔，scheme 可省）。不设 → sci-hub.st, sci-hub.se, sci-hub.ru
# 按顺序问，前一个答不出来才问下一个；镜像之间不共享同一份库，所以
# 「这个镜像上没有这篇」也要接着问下一个。
# ⚠️ .st 排第一：用户实测这里访问不到 .se —— 一个连不上的镜像照样要付
#    一次 Chrome 启动 + 整个挑战预算，才能报出「什么都没有」。
# export DP_SCIHUB_MIRRORS=https://sci-hub.st,https://sci-hub.se

# 取镜像页用无头（默认有头）。⚠️ 默认有头是有理由的：镜像前面是 DDoS-Guard，
# 而且连着问几次之后它会先给一页「Are you a robot?」—— 那页上只有一个
# <div class="answer" onclick="check()">No</div>，点下去启动 Altcha 的工作量
# 证明（页面内算 SHA-256，成功后自动重载）。程序自己会点那个 No，不需要人解题；
# 但这页上【没有 Turnstile 框】，本仓的挑战点击逻辑对它无效，所以它由
# scihub.py 单独认、单独点。
# export DP_SCIHUB_HEADLESS=1

# ---------------------------------------------------------------------------
# 3. 等待时间（秒）—— 由 _env_seconds() 读取
#    空串 / 非数字 / 负数 / 0 都回退默认值
# ---------------------------------------------------------------------------

# 页面加载：page.goto、wait_for_load_state('networkidle')、API 请求都用这个
export DP_PAGE_LOAD_TIMEOUT=120          # 默认 120

# Cloudflare 挑战自动点击的总预算。派生的 initial-poll = max(2, total/7.5)，
# 保证没挑战的页面能快速返回
export DP_CLOUDFLARE_TIMEOUT=60          # 默认 60。注意它同时决定「等 widget 出现」
                                         # 的窗口（本值/7.5，此处 8s）——没有挑战的
                                         # 页面要等满这个窗口才能断定无挑战，所以别
                                         # 随手调大

# PDF 快路径探测：一次性 Chrome 启动后、附着 CDP 点验证框之前，先等这么久
# 看 PDF 会不会自己落盘。必须短 —— 会弹验证框的出版商永远不会在这个窗口里
# 落盘，等待只是在推迟点框（ScienceDirect 实测：3 秒下首次点框在 +11 秒）。
export DP_PDF_FASTPATH_WAIT=5            # 默认 5。等 Chrome 启动导航自己出结果：
                                         # 文件落盘就完全不附着 CDP；若先出现页面
                                         # （挑战/付费墙）则立即转 CDP，不白等

# PDF「下载已开始」判据：download 事件多久没来就算没开始
export DP_PDF_DOWNLOAD_TIMEOUT=30        # 默认 30

# PDF「下载已完成」判据：已开始后允许它慢慢下多久（慢网速调大这个）
export DP_PDF_DOWNLOAD_COMPLETE_TIMEOUT=600       # 默认 60；慢网/超大 PDF 再调大

# 补充材料：补充材料是大文件所在（实测一个 37 MB 的视频、六个 7–10 MB 的视频，
# 还见过 200+ MB 的），两个等待都放宽到 600。
#   ⚠️ 两个要一起放宽：只放宽前一个，大视频会在「传输正在进行」时被后一个砍掉
export DP_SUPPLEMENTAL_TIMEOUT=600                # 默认 300：goto + 等 download 事件
export DP_SUPPLEMENTAL_DOWNLOAD_COMPLETE_TIMEOUT=600  # 默认 300：已开始后等它写完

# 图片 / 补充材料：先直接 HTTP 请求（UA + Referer），拿不到网页以外的真文件才回退浏览器。
# export DP_HTTP_FIRST=0                 # 设 0 = 跳过直接请求，全部走浏览器。默认 1
                                         # 即：摘掉取数阶梯的 request 层（见第 2b 节）
# export DP_HTTP_USER_AGENT="Mozilla/5.0 ..."   # 直接请求用的 UA。默认一个 Linux Chrome UA

# 图片 CDN 的 goto / 重取
export DP_FIGURE_TIMEOUT=60              # 默认 60

# ---------------------------------------------------------------------------
# 4. 重试
# ---------------------------------------------------------------------------

export DP_MAX_RETRIES=5                  # 通用下载（含 PDF）的**尝试次数**。0 或 1 = 只试一次不重试。默认 5
export DP_IMG_MAX_RETRIES=3              # 图片（含 key image）。高清、低清回退各这么多次。默认 3
export DP_SUPP_MAX_RETRIES=5             # 补充材料。默认 5
export DP_RETRY_DELAY=90                 # PDF / 补充材料：每次重试前固定等这么久（不递增），0 = 不等。默认 90
export DP_IMG_RETRY_DELAY=10             # 图片（含 key image）单独的间隔。默认 10

# ---------------------------------------------------------------------------
# 5. 批处理间隔（秒）—— 相邻两篇论文之间的随机 sleep
# ---------------------------------------------------------------------------

export BATCH_SLEEP_MIN=30                # 默认 30
export BATCH_SLEEP_MAX=60                # 默认 60

# ---------------------------------------------------------------------------
# 6. 输出目录
# ---------------------------------------------------------------------------

# export CAPTURED_DATA_DIR=captured_data                    # 子目录名
# export OUTPUT_DIR_DEFAULT="${PWD}/captured_data"          # 完整输出路径

# ---------------------------------------------------------------------------
# 7. 无头登录态缓存
# ---------------------------------------------------------------------------
# ❌ DOWNLOAD_PAPER_HEADLESS_AUTH_STATE / --refresh-headless-auth 已删除：
#    无头和有头的 profile 都由 prepare_profile_dir 从真实 Chrome profile 播种
#    （整份 Cookies 库，剔除反爬条目），另存一份导出的 storage_state 没有增加
#    任何东西，却要为此连一次用户自己的 Chrome。

# ---------------------------------------------------------------------------
# 8. 启用 venv（可选）
# ---------------------------------------------------------------------------

if [ -f "/home/zhiping/research-env/bin/activate" ]; then
    # shellcheck disable=SC1091
    source /home/zhiping/research-env/bin/activate
fi

# ---------------------------------------------------------------------------
# 9. 打印生效的环境变量
# ---------------------------------------------------------------------------

echo "──────────────────────────────────────────────────────"
echo " Download_paper env vars in effect"
echo "──────────────────────────────────────────────────────"
for v in CHROME_PATH CHROME_DEBUG_PORT CHROME_AUX_DEBUG_PORT \
         CHROME_PROFILE_ROOT CHROME_PROFILE \
         DP_PDF_FRESH_CHROME CHROME_DOWNLOAD_DIR \
         FRESH_PROFILE CHROME_PROFILE_SOURCE_DIR CHROME_PASSWORD_STORE \
         DP_FETCH_ORDER DP_FETCH_PDF DP_FETCH_FIGURE \
         DP_FETCH_SUPPLEMENT DP_FETCH_API \
         DP_HTTP_FIRST DP_HTTP_USER_AGENT \
         DP_PAGE_LOAD_TIMEOUT DP_CLOUDFLARE_TIMEOUT DP_PDF_FASTPATH_WAIT \
         DP_PDF_DOWNLOAD_TIMEOUT DP_PDF_DOWNLOAD_COMPLETE_TIMEOUT \
         DP_SUPPLEMENTAL_TIMEOUT DP_SUPPLEMENTAL_DOWNLOAD_COMPLETE_TIMEOUT \
         DP_FIGURE_TIMEOUT \
         DP_MAX_RETRIES DP_IMG_MAX_RETRIES DP_SUPP_MAX_RETRIES DP_RETRY_DELAY DP_IMG_RETRY_DELAY \
         BATCH_SLEEP_MIN BATCH_SLEEP_MAX \
         DP_SCIHUB_MIRRORS DP_SCIHUB_HEADLESS \
         CAPTURED_DATA_DIR OUTPUT_DIR_DEFAULT; do
    printf "  %-42s = %s\n" "$v" "${!v:-<default>}"
done
echo "──────────────────────────────────────────────────────"

# ---------------------------------------------------------------------------
# 10. 运行提取
# ---------------------------------------------------------------------------
# 输入三选一（互斥）：
#   --doi   单篇 DOI
#   --file  纯 DOI 列表（每行一个）
#   --json  批量输入，每篇必须有 "doi"，可选 "link"（跳过 doi.org 直接开这个
#           地址）、"pdf_link"（直接给 PDF 地址，连论文页面都不访问）和
#           "header"（合并进请求头，例如 Referer）
#
# 其它开关：
#   --output PATH             覆盖输出目录
#   --force-headed            跳过无头预检，直接开有头 Chrome
#   --pdf-only                只下 PDF：跳过图片/补充材料下载和 Markdown 生成，
#                             metadata.json / crossref.json 照常写
#   --supplemental=False      跳过补充材料下载（书籍尤其有用）
#   --pdf=False               不下 PDF（链接仍写进 metadata.json）
#   --scihub                  从 Sci-Hub 取 PDF（隐含 --pdf-only，元数据走
#                             Crossref）；也可在 --json 里逐篇写 "scihub": true
#
# 无头 / 有头是自动判断的：Phase 0 先用无头访问，出版商在
# HEADLESS_ACCESSIBLE_PUBLISHERS 里就全程无头（ACS、Nature、AIP、Cambridge、
# OUP、Springer 等）；否则转有头。加 --force-headed 可跳过这个判断。
# ---------------------------------------------------------------------------

if [ $# -gt 0 ]; then
    python complete_paper_extraction.py "$@"
else
    python complete_paper_extraction.py --json examples/examples.json --force-headed
fi

# 其它示例：
# python complete_paper_extraction.py --doi 10.1021/acs.nanolett.8b05070   # ACS，全程无头
# python complete_paper_extraction.py --doi 10.3788/PI.2023.R05            # researching.cn
# python complete_paper_extraction.py --json examples/spie.json            # 用 link 指定 SPIE 版
# python complete_paper_extraction.py --file doi_list.txt --force-headed
# python complete_paper_extraction.py --json examples/examples.json --output ~/Downloads
# python complete_paper_extraction.py --file doi_list.txt --pdf-only        # 只要 PDF
# python complete_paper_extraction.py --json pdf_links.json                 # 给了 pdf_link
#   → pdf_links.json: {"article":[{"doi":"10.1364/...","pdf_link":"https://.../x.pdf"}]}
#     给了 pdf_link 就自动进入 pdf-only，跳过预检和 doi.org，元数据走 Crossref
# python complete_paper_extraction.py --doi 10.1103/PhysRev.47.777 --scihub   # Sci-Hub
# DP_SCIHUB_MIRRORS=https://sci-hub.st \
#   python complete_paper_extraction.py --file doi_list.txt --scihub          # 指定镜像
# python complete_paper_extraction.py --json scihub.json
#   → scihub.json: {"article":[{"doi":"10.1016/...","scihub":true}]}
#     逐篇指定；与命令行 --scihub 等效，两者取其一即可
