#!/usr/bin/env bash
# 一键部署脚本 —— 从空白 Ubuntu 到系统可访问（负责人：P5）
#
# 用法（在服务器上，用有 sudo 权限的普通用户执行）：
#   bash deploy/install.sh --password '你的Neo4j密码'
#
# 可选参数：
#   --password <pwd>     Neo4j 初始密码（必填）
#   --repo <url>         仓库地址，默认用本脚本所在仓库的 origin
#   --tarball <path>     离线包（.tgz），内网虚拟机上 git 连不上 GitHub 时用
#   --dir <path>         安装目录，默认 /opt/sanguo-graph
#   --neo4j-method <m>   apt（默认）| tar。apt 走 debian.neo4j.com，tar 走 dist.neo4j.org
#   --mirror <url>       Ubuntu 源镜像，默认清华；接 --mirror none 表示不改源
#   --pip-index <url>    pip 镜像，默认官方；内网可给阿里云
#   --skip-neo4j         跳过 Neo4j 安装（已装过时用）
#   --skip-gds           跳过 GDS 插件（算法会自动降级为 Cypher 近似实现）
#   --skip-data          跳过建库导入（只装服务）
#
# 脚本可重复执行：已完成的步骤自动跳过，不会覆盖已有数据库。
#
# 实测过的环境（2026-12-07，见 docs/deploy-log.md）：
#   Ubuntu 24.04.4 / 2 vCPU / 1.9 GiB / Neo4j 5.26 apt 安装 —— 建库对账一致、冒烟 15/15
#   内存、Python 版本、apt 源格式均按实际环境自适应，22.04 与 24.04 都能跑。

set -euo pipefail

APP_DIR="/opt/sanguo-graph"
NEO4J_METHOD="apt"
NEO4J_TAR_VER="5.23.0"
GDS_VER="2.13.2"
NEO4J_PASSWORD=""
REPO_URL=""
TARBALL=""
APT_MIRROR="https://mirrors.tuna.tsinghua.edu.cn/ubuntu/"
PIP_INDEX=""
SKIP_NEO4J=0
SKIP_GDS=0
SKIP_DATA=0
APP_USER="sanguo"
SERVICE_NAME="sanguo"

log()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[警告] %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m[失败] %s\033[0m\n' "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --password)     NEO4J_PASSWORD="${2:-}"; shift 2 ;;
    --repo)         REPO_URL="${2:-}"; shift 2 ;;
    --tarball)      TARBALL="${2:-}"; shift 2 ;;
    --dir)          APP_DIR="${2:-}"; shift 2 ;;
    --neo4j-method) NEO4J_METHOD="${2:-}"; shift 2 ;;
    --mirror)       APT_MIRROR="${2:-}"; shift 2 ;;
    --pip-index)    PIP_INDEX="${2:-}"; shift 2 ;;
    --skip-neo4j)   SKIP_NEO4J=1; shift ;;
    --skip-gds)     SKIP_GDS=1; shift ;;
    --skip-data)    SKIP_DATA=1; shift ;;
    -h|--help)      sed -n '2,23p' "$0"; exit 0 ;;
    *)              die "未知参数：$1（--help 查看用法）" ;;
  esac
done

[[ -n "$NEO4J_PASSWORD" ]] || die "必须用 --password 指定 Neo4j 密码"
[[ $EUID -ne 0 ]] || warn "建议用普通用户执行（脚本内部自行 sudo），当前是 root"
case "$NEO4J_METHOD" in apt|tar) ;; *) die "--neo4j-method 只能是 apt 或 tar" ;; esac
[[ "$APT_MIRROR" == "none" ]] && APT_MIRROR=""

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/.." && pwd)"
if [[ -z "$REPO_URL" && -d "$REPO_ROOT/.git" ]]; then
  REPO_URL="$(git -C "$REPO_ROOT" remote get-url origin || true)"
fi

# Neo4j 的配置文件与数据目录随安装方式而变：apt 装在系统路径，tar 包在 /opt
if [[ "$NEO4J_METHOD" == "apt" ]]; then
  NEO4J_CONF="/etc/neo4j/neo4j.conf"
  NEO4J_DATA="/var/lib/neo4j"
  NEO4J_PLUGINS="/var/lib/neo4j/plugins"
else
  NEO4J_CONF="/opt/neo4j/conf/neo4j.conf"
  NEO4J_DATA="/opt/neo4j/data"
  NEO4J_PLUGINS="/opt/neo4j/plugins"
fi

# ---------------------------------------------------------------- 0. 环境探测
log "检查系统环境"
. /etc/os-release 2>/dev/null || die "读不到 /etc/os-release，非 Ubuntu 系统不建议用本脚本"
OS_ID="${ID:-unknown}"
OS_VER="${VERSION_ID:-unknown}"
if [[ "$OS_ID" != "ubuntu" ]]; then
  warn "当前系统 $OS_ID $OS_VER，脚本按 Ubuntu 编写，可能失败"
fi

MEM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
CPU_N=$(nproc 2>/dev/null || echo 2)
PY_BIN="$(command -v python3 || true)"
[[ -n "$PY_BIN" ]] || die "找不到 python3，请先安装 python3"
PY_VER="$("$PY_BIN" -c 'import sys;print("%d.%d"%sys.version_info[:2])')"
PY_MAJOR="${PY_VER%%.*}"; PY_MINOR="${PY_VER##*.}"
if (( PY_MAJOR < 3 || (PY_MAJOR == 3 && PY_MINOR < 10) )); then
  die "Python $PY_VER 太旧，项目要求 3.10+（Ubuntu 22.04 是 3.10，24.04 是 3.12）"
fi

printf '    系统 %s %s · 内存 %s MB · CPU %s 核 · Python %s\n' "$OS_ID" "$OS_VER" "$MEM_MB" "$CPU_N" "$PY_VER"
if [[ $MEM_MB -lt 2500 ]]; then
  warn "内存仅 ${MEM_MB} MB：Neo4j 堆会被压到 512m，gunicorn 只开 2 个 worker（实测 1.9 GB 可跑）"
elif [[ $MEM_MB -lt 7500 ]]; then
  warn "内存 ${MEM_MB} MB，低于手册建议的 8 GB，Neo4j 堆按中等规格配置"
fi

# ---------------------------------------------------------------- 0.1 apt 源
fix_apt_source() {
  [[ -n "$APT_MIRROR" ]] || { log "按 --mirror none 跳过换源"; return; }
  log "换用镜像源：$APT_MIRROR（Ubuntu 24.04 起是 deb822 格式）"
  local deb822="/etc/apt/sources.list.d/ubuntu.sources"
  local legacy="/etc/apt/sources.list"
  if [[ -f "$deb822" ]]; then
    sudo cp -n "$deb822" "$deb822.bak" || true
    sudo sed -i -E "s@https?://(archive|security)\.ubuntu\.com/ubuntu/?@${APT_MIRROR%/}@g; \
                    s@https?://[a-z0-9.]*\.ubuntu\.com/ubuntu/?@${APT_MIRROR%/}@g" "$deb822"
  elif [[ -f "$legacy" ]]; then
    sudo cp -n "$legacy" "$legacy.bak" || true
    sudo sed -i -E "s@https?://(archive|security)\.ubuntu\.com/ubuntu/?@${APT_MIRROR%/}@g" "$legacy"
  else
    warn "没找到 apt 源文件，跳过换源"
  fi
}
fix_apt_source

log "安装系统依赖（JDK 17 / Python venv / git / curl / ufw）"
sudo apt-get update -qq || die "apt update 失败：源不通可试 --mirror 换源，或先手动改 /etc/apt/sources.list"
# 注意：python 版本要用发行版自带的，Ubuntu 24.04 没有 python3.11 包
sudo apt-get install -y -qq openjdk-17-jre-headless python3-venv python3-dev \
  git curl ufw ca-certificates gnupg >/dev/null
java -version 2>&1 | head -1

# ---------------------------------------------------------------- 1. Neo4j
neo4j_ready() { (exec 3<>/dev/tcp/127.0.0.1/7687) 2>/dev/null && { exec 3<&- 3>&-; return 0; }; return 1; }

install_neo4j_apt() {
  if dpkg -s neo4j >/dev/null 2>&1; then
    log "Neo4j 已由 apt 安装，跳过"
  else
    log "从 debian.neo4j.com 安装 Neo4j 5（比 tar 包可靠：dist.neo4j.org 有地区 403）"
    sudo install -d -m 0755 /usr/share/keyrings
    curl -fsSL https://debian.neo4j.com/neotechnology.gpg.key \
      | sudo gpg --batch --yes --dearmor -o /usr/share/keyrings/neo4j.gpg
    echo "deb [signed-by=/usr/share/keyrings/neo4j.gpg] https://debian.neo4j.com stable 5" \
      | sudo tee /etc/apt/sources.list.d/neo4j.list >/dev/null
    sudo apt-get update -qq
    sudo apt-get install -y -qq neo4j >/dev/null || die "apt 安装 Neo4j 失败"
  fi
}

install_neo4j_tar() {
  local home="/opt/neo4j"
  if [[ -x "$home/bin/neo4j" ]]; then log "Neo4j（tar）已安装，跳过"; return; fi
  log "下载 Neo4j ${NEO4J_TAR_VER}（tar 包；若返回 403 请改用 --neo4j-method apt）"
  local pkg="/tmp/neo4j-community-${NEO4J_TAR_VER}-unix.tar.gz"
  sudo curl -fsSL -o "$pkg" \
    "https://dist.neo4j.org/neo4j-community-${NEO4J_TAR_VER}-unix.tar.gz" \
    || die "下载失败（常见原因：地区限制返回 403）→ 改用 --neo4j-method apt"
  sudo tar -xzf "$pkg" -C /opt
  sudo mv "/opt/neo4j-community-${NEO4J_TAR_VER}" "$home"
  id neo4j >/dev/null 2>&1 || sudo useradd -r -s /bin/false neo4j
  sudo chown -R neo4j:neo4j "$home"
}

# 堆大小按实机内存给：1.9 GB 的机器照 8 GB 手册配 2g+1g 会 OOM
neo4j_heap() {
  if   (( MEM_MB >= 7500 )); then echo "2g 1g"
  elif (( MEM_MB >= 3500 )); then echo "1g 512m"
  else                           echo "512m 256m"
  fi
}

configure_neo4j() {
  local heap_cache; heap_cache="$(neo4j_heap)"
  local heap="${heap_cache% *}" cache="${heap_cache#* }"
  log "写入 Neo4j 配置（只监听本机；堆 ${heap} / 页缓存 ${cache}）"
  sudo test -f "$NEO4J_CONF" || die "找不到 $NEO4J_CONF，Neo4j 可能没装成功"
  sudo sed -i -E '/^(server\.default_listen_address|server\.memory\.heap\.initial_size|server\.memory\.heap\.max_size|server\.memory\.pagecache\.size|dbms\.security\.procedures\.unrestricted)=/d' "$NEO4J_CONF"
  sudo tee -a "$NEO4J_CONF" >/dev/null <<CONF

# ---- 由 deploy/install.sh 写入（内存 ${MEM_MB} MB）----
server.default_listen_address=127.0.0.1
server.memory.heap.initial_size=${heap}
server.memory.heap.max_size=${heap}
server.memory.pagecache.size=${cache}
dbms.security.procedures.unrestricted=gds.*
CONF
  sudo chown neo4j:neo4j "$NEO4J_CONF" 2>/dev/null || true
}

init_neo4j_password() {
  log "初始化 Neo4j 密码"
  # 密码必须在第一次启动之前设，否则只能重装或手工改库
  if sudo test -d "$NEO4J_DATA/data/dbms" || sudo test -d "$NEO4J_DATA/dbms"; then
    warn "已有账号数据，跳过密码初始化（忘记密码见 deploy/README.md 附录 A）"
    return
  fi
  sudo systemctl stop neo4j >/dev/null 2>&1 || true
  if [[ "$NEO4J_METHOD" == "apt" ]]; then
    sudo -u neo4j /usr/bin/neo4j-admin dbms set-initial-password "$NEO4J_PASSWORD"
  else
    sudo -u neo4j /opt/neo4j/bin/neo4j-admin dbms set-initial-password "$NEO4J_PASSWORD"
  fi
}

install_gds() {
  [[ $SKIP_GDS -eq 0 ]] || { log "按参数跳过 GDS"; return; }
  local jar="${NEO4J_PLUGINS}/neo4j-graph-data-science-${GDS_VER}.jar"
  if sudo test -f "$jar"; then log "GDS 插件已存在，跳过"; return; fi
  log "安装 GDS 插件 ${GDS_VER}"
  sudo install -d -o neo4j -g neo4j "$NEO4J_PLUGINS" 2>/dev/null || true
  if sudo curl -fsSL -o "$jar" \
      "https://github.com/neo4j/graph-data-science/releases/download/${GDS_VER}/neo4j-graph-data-science-${GDS_VER}.jar"; then
    sudo chown neo4j:neo4j "$jar" 2>/dev/null || true
  else
    warn "GDS 下载失败（GitHub 在内网常不通）：算法会降级为度数排名/Cypher 近似实现，不影响系统启动"
  fi
}

start_neo4j() {
  log "启动 Neo4j"
  if [[ "$NEO4J_METHOD" == "apt" ]]; then
    sudo systemctl enable neo4j >/dev/null 2>&1 || true
    sudo systemctl restart neo4j
  else
    sudo -u neo4j /opt/neo4j/bin/neo4j restart 2>/dev/null || sudo -u neo4j /opt/neo4j/bin/neo4j start
  fi

  log "等待 Bolt 7687 就绪（最多 120 秒）"
  for _ in $(seq 1 60); do
    neo4j_ready && { log "Neo4j 已就绪"; return; }
    sleep 2
  done
  die "Neo4j 120 秒内未就绪。看日志：sudo journalctl -u neo4j -n 50  或 $NEO4J_DATA/logs/neo4j.log"
}

if [[ $SKIP_NEO4J -eq 0 ]]; then
  if [[ "$NEO4J_METHOD" == "apt" ]]; then install_neo4j_apt; else install_neo4j_tar; fi
  configure_neo4j
  init_neo4j_password
  install_gds
  start_neo4j
fi

# ---------------------------------------------------------------- 2. 应用代码
log "部署应用到 $APP_DIR"
id "$APP_USER" >/dev/null 2>&1 || sudo useradd -r -m -s /bin/bash "$APP_USER"
sudo mkdir -p "$APP_DIR"

if [[ -n "$TARBALL" ]]; then
  [[ -f "$TARBALL" ]] || die "离线包不存在：$TARBALL"
  log "用离线包展开：$TARBALL"
  sudo tar -xzf "$TARBALL" -C "$APP_DIR"
  sudo chown -R "$APP_USER:$APP_USER" "$APP_DIR"
elif [[ -d "$APP_DIR/.git" ]]; then
  log "目录已存在仓库，执行 git pull"
  sudo -u "$APP_USER" git -C "$APP_DIR" pull --ff-only \
    || warn "git pull 失败（内网常连不上 GitHub）：可用 --tarball 传包，或见 deploy/update.sh"
else
  [[ -n "$REPO_URL" ]] || die "无法确定仓库地址，请用 --repo 或 --tarball 指定"
  log "克隆 $REPO_URL"
  sudo rm -rf "$APP_DIR"
  if ! sudo git clone "$REPO_URL" "$APP_DIR"; then
    die "git clone 失败：内网虚拟机连不上 GitHub 时，请在宿主机打包后 scp 上来，用 --tarball 重跑"
  fi
  sudo chown -R "$APP_USER:$APP_USER" "$APP_DIR"
fi

log "创建虚拟环境并安装依赖（Python $PY_VER）"
# venv 里记录的是绝对路径，不能建好后整体 mv
sudo -u "$APP_USER" "$PY_BIN" -m venv "$APP_DIR/venv"
sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install -q --upgrade pip
if [[ -n "$PIP_INDEX" ]]; then
  sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install -q -i "$PIP_INDEX" -r "$APP_DIR/requirements.txt"
else
  sudo -u "$APP_USER" "$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
fi

log "生成 .env（生产模式：MOCK_DATA=0、DEBUG=0）"
sudo -u "$APP_USER" tee "$APP_DIR/.env" >/dev/null <<ENV
# 由 deploy/install.sh 生成，含密码，不要提交
FLASK_PORT=5000
FLASK_DEBUG=0
NEO4J_URI=bolt://127.0.0.1:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=${NEO4J_PASSWORD}
MOCK_DATA=0
ENV
sudo chmod 600 "$APP_DIR/.env"

# ---------------------------------------------------------------- 3. 数据 + 建库
ensure_data() {
  # 仓库自带 data/raw 与 data/build；此处只为"语料重新生成过"或"只传了代码"的情况兜底。
  # 漏了这两步不会报错、只是少 50 回，所以脚本主动补。
  if [[ -s "$APP_DIR/data/build/chapters.csv" && -s "$APP_DIR/data/build/mentions.csv" ]]; then
    log "数据中间产物已就位（chapters.csv / mentions.csv），跳过重新生成"
    return
  fi
  [[ -s "$APP_DIR/data/raw/sanguo_full.txt" ]] \
    || die "缺 data/raw/sanguo_full.txt：语料不在仓库历史里时，需从群共享取来放到该路径"
  log "重新生成数据中间产物（切回 → 共现）"
  ( cd "$APP_DIR" && sudo -u "$APP_USER" ./venv/bin/python scripts/split_chapters.py )
  ( cd "$APP_DIR" && sudo -u "$APP_USER" ./venv/bin/python scripts/extract_mentions.py )
}

if [[ $SKIP_NEO4J -eq 0 && $SKIP_DATA -eq 0 ]]; then
  ensure_data
  log "建库并导入数据（幂等，不删已有数据）"
  ( cd "$APP_DIR" && sudo -u "$APP_USER" ./venv/bin/python scripts/build_graph.py ) \
    || die "建库失败：看上面的报错；单独重试 ./venv/bin/python scripts/build_graph.py"
fi

# ---------------------------------------------------------------- 4. systemd
log "注册 systemd 服务"
sudo cp "$APP_DIR/deploy/sanguo.service" "/etc/systemd/system/${SERVICE_NAME}.service"
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || true
sudo systemctl restart "$SERVICE_NAME"

# ---------------------------------------------------------------- 5. 防火墙
log "配置防火墙：只放行 22 / 5000"
sudo ufw allow 22/tcp   >/dev/null 2>&1 || true
sudo ufw allow 5000/tcp >/dev/null 2>&1 || true
sudo ufw deny  7474/tcp >/dev/null 2>&1 || true
sudo ufw deny  7687/tcp >/dev/null 2>&1 || true
sudo ufw --force enable >/dev/null 2>&1 || warn "ufw 启用失败，请手动执行 deploy/README.md 第 7 节"

# ---------------------------------------------------------------- 6. 验收
log "等待服务监听 5000 端口"
for _ in $(seq 1 30); do
  if curl -fsS -o /dev/null --max-time 2 http://127.0.0.1:5000/api/health; then break; fi
  sleep 1
done

echo
curl -s http://127.0.0.1:5000/api/health || warn "健康检查无响应，看 sudo journalctl -u ${SERVICE_NAME} -n 50"
echo
SERVER_IP=$(hostname -I 2>/dev/null | awk '{print $1}')
cat <<DONE

部署完成。浏览器访问：http://${SERVER_IP:-<服务器IP>}:5000/

后续操作：
  跑冒烟     cd ${APP_DIR} && ./venv/bin/python scripts/smoke.py
  查建库对账 cd ${APP_DIR} && ./venv/bin/python scripts/build_graph.py --check
  看日志     sudo journalctl -u ${SERVICE_NAME} -f
  更新版本   bash ${APP_DIR}/deploy/update.sh
  换数据库密码 参见 deploy/README.md 附录 A

DONE
