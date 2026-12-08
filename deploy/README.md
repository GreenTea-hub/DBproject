# 部署手册（负责人：P5；从空白虚拟机到系统可访问）

> 目标环境：Ubuntu 22.04 / 24.04 LTS，Neo4j 5.x 社区版 + Flask + Gunicorn。
> 推荐 4 核 / 8 GB；**实测 2 核 / 1.9 GB 也能跑通**（见 `docs/deploy-log.md`，冒烟 15/15）。
> 对外只开放 **5000**；7474 与 7687 不对外开放，只允许本机访问。

## 快速路径：一键脚本（推荐）

全新虚拟机上一条命令走完下面第 1—8 节（换源、装 JDK、Neo4j、GDS、venv、依赖、建库、systemd、防火墙、自检）：

```bash
git clone <仓库地址> DBproject && cd DBproject
bash deploy/install.sh --password '你的Neo4j密码'
```

脚本会自动适配这些差异，不用手工判断：

| 环境差异 | 脚本怎么处理 |
|---|---|
| Ubuntu 22.04（`sources.list`）vs 24.04（`ubuntu.sources`，deb822） | 两种格式都认，自动换清华源 |
| Python 3.10（22.04）vs 3.12（24.04） | 用发行版自带的 `python3`，不硬编码版本号 |
| 内存 8 GB vs 1.9 GB | 堆按实机给：≥7.5 GB→2g/1g，≥3.5 GB→1g/512m，否则 512m/256m |
| 能连 GitHub vs 内网不通 | 通就 `git clone`；不通就 `--tarball` 传离线包 |

常用变体：

```bash
bash deploy/install.sh --password 'pwd' --tarball /tmp/dbproj.tgz   # 内网虚拟机
bash deploy/install.sh --password 'pwd' --neo4j-method tar         # 坚持用 tar 包（可能 403）
bash deploy/install.sh --password 'pwd' --mirror none              # 不动 apt 源
bash deploy/install.sh --password 'pwd' --pip-index https://mirrors.aliyun.com/pypi/simple/
```

脚本可重复执行，已完成的步骤自动跳过；装完会打印访问地址与后续操作。
装完请在浏览器打开 `http://<服务器IP>:5000/`，并跑一次 `./venv/bin/python scripts/smoke.py`。

日常更新（合并后由轮值负责人在服务器上执行）：

```bash
bash deploy/update.sh                 # 拉 main、补依赖、重启、跑冒烟
bash deploy/update.sh --ref v1.0      # 切到某个 tag；冒烟失败时用它回滚
```

> 脚本只是把这套手工步骤写成可执行版本，**第一次部署仍建议照着下面 1—8 节手工走一遍**，
> 知道每一步在做什么，答辩被问到时才讲得清。手工步骤与脚本的对应关系见文末附录 B。

## 手工路径

## 0. 前置检查与换源

```bash
lsb_release -a            # 22.04 或 24.04 都可以
free -h                   # 8 GB 更稳；1.9 GB 能跑但要限堆（见第 2 节）
nproc                     # 决定 gunicorn worker 数
python3 -V                # 22.04 是 3.10，24.04 是 3.12，项目要求 3.10+
ip addr                   # 记下本机 IP，虚拟机用桥接模式，Windows 宿主机要能 ping 通
```

**先换 apt 源**。实测环境里 `archive.ubuntu.com` 直接返回 403，`apt update` 根本用不了：

```bash
# 24.04（deb822 格式）
sudo cp /etc/apt/sources.list.d/ubuntu.sources{,.bak}
sudo sed -i 's|http://archive.ubuntu.com/ubuntu/|https://mirrors.tuna.tsinghua.edu.cn/ubuntu/|g;
             s|http://security.ubuntu.com/ubuntu/|https://mirrors.tuna.tsinghua.edu.cn/ubuntu/|g' \
     /etc/apt/sources.list.d/ubuntu.sources
sudo apt update

# 22.04（老格式，文件是 /etc/apt/sources.list，其余命令相同）
```

## 1. 安装 JDK 17（Neo4j 运行依赖）

```bash
sudo apt install -y openjdk-17-jre-headless
java -version
```

## 2. 安装 Neo4j 5.x（**apt 源，推荐**）

实测 `dist.neo4j.org` 会按地区返回 **403**，手册原来那条 `wget` tar 包的命令在校园网/机房里走不通。
官方 apt 源 `debian.neo4j.com` 是通的，而且版本更新（装到 5.26.x）：

```bash
curl -fsSL https://debian.neo4j.com/neotechnology.gpg.key \
  | sudo gpg --batch --dearmor -o /usr/share/keyrings/neo4j.gpg
echo "deb [signed-by=/usr/share/keyrings/neo4j.gpg] https://debian.neo4j.com stable 5" \
  | sudo tee /etc/apt/sources.list.d/neo4j.list
sudo apt update && sudo apt install -y neo4j
```

apt 装的路径与 tar 包**不一样**，别照着旧笔记找文件：

| 项 | apt 安装 | tar 包 |
|---|---|---|
| 配置 | `/etc/neo4j/neo4j.conf` | `/opt/neo4j/conf/neo4j.conf` |
| 数据 | `/var/lib/neo4j` | `/opt/neo4j/data` |
| 插件 | `/var/lib/neo4j/plugins` | `/opt/neo4j/plugins` |
| 日志 | `/var/log/neo4j/` | `/opt/neo4j/logs/` |

**密码必须在第一次启动之前设**，顺序反了会无效（只能重装或手工改库），
日志里会明确写 `this change will only take effect if performed before the database is started for the first time`：

```bash
sudo systemctl stop neo4j 2>/dev/null || true
sudo -u neo4j neo4j-admin dbms set-initial-password '换成你的密码'
```

编辑 `/etc/neo4j/neo4j.conf`。**堆大小按机器给**：1.9 GB 的机器照 8 GB 手册写 2g+1g 会 OOM；
8 GB 及以上仍用 2g/1g。

```properties
server.default_listen_address=127.0.0.1
server.memory.heap.initial_size=512m      # 8 GB 机器改成 2g
server.memory.heap.max_size=512m          # 8 GB 机器改成 2g
server.memory.pagecache.size=256m         # 8 GB 机器改成 1g
```

```bash
sudo systemctl enable --now neo4j
sudo -u neo4j cypher-shell -u neo4j -p '换成你的密码' "RETURN 1;"
```

> 监听地址设为 127.0.0.1 后，Browser（7474）也只能在服务器上用 SSH 隧道访问，这是刻意为之。
> 坚持用 tar 包的话：`bash deploy/install.sh --neo4j-method tar`，脚本会处理路径差异并给出 403 的提示。

## 3. GDS 插件（P4 需要，装不上可降级）

```bash
sudo curl -fsSL -o /var/lib/neo4j/plugins/neo4j-graph-data-science-2.13.2.jar \
  https://github.com/neo4j/graph-data-science/releases/download/2.13.2/neo4j-graph-data-science-2.13.2.jar
sudo chown neo4j:neo4j /var/lib/neo4j/plugins/*.jar
```

在 `neo4j.conf` 加一行后重启（`install.sh` 已自动写入）：

```properties
dbms.security.procedures.unrestricted=gds.*
```

内网虚拟机连不上 GitHub 时下载会失败，这时走降级方案：P4 的算法会自动退回度数排名 / Cypher 近似实现，
报告里如实说明环境限制（见分工方案风险表）。降级不影响系统启动与其余功能。

## 4. 部署应用

```bash
sudo apt install -y python3-venv python3-dev git
sudo mkdir -p /opt/sanguo-graph && sudo chown "$USER" /opt/sanguo-graph
git clone <仓库地址> /opt/sanguo-graph      # 内网连不上 GitHub 见第 9 节
cd /opt/sanguo-graph
python3 -m venv venv                       # 用自带 python3，不要写 python3.11
./venv/bin/pip install -r requirements.txt
cp .env.example .env && vi .env            # 填 NEO4J_PASSWORD，MOCK_DATA 先留 1，联调后改 0
```

> **venv 建好后不要整体 `mv`**：venv 里的脚本和 `pyvenv.cfg` 记的是绝对路径，
> 搬目录后 gunicorn 会报 `bad interpreter`，只能在目标目录重建。

## 5. 建库并导入数据

仓库自带 `data/raw/sanguo_full.txt` 与 `data/build/{chapters,mentions}.csv`，clone 下来可直接建库：

```bash
./venv/bin/python scripts/build_graph.py      # 建约束 + 导入 + 数量核对
./venv/bin/python scripts/build_graph.py --check
```

只有在**改了原文或语料没跟着仓库来时**才需要先重新生成中间产物（顺序不能反）：

```bash
./venv/bin/python scripts/split_chapters.py      # → data/build/chapters.csv（120 回）
./venv/bin/python scripts/extract_mentions.py    # → mentions.csv 与共现表（2,625 条出现）
```

> 漏跑这两步的典型症状是 `Chapter 70`、回目标题全是空串——数据不全但不报错。
> 现在 `import_graph.py` 缺文件会直接非零退出，`install.sh` 也会自动补跑。

## 6. 启动服务

```bash
# 前台试跑
./venv/bin/python app.py
# 生产：Gunicorn（worker 数由 deploy/gunicorn.conf.py 按 CPU/内存自动算）
./venv/bin/gunicorn -c deploy/gunicorn.conf.py "app:create_app()"
# 或注册为 systemd 服务
sudo cp deploy/sanguo.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now sanguo
```

## 7. 防火墙

```bash
sudo ufw allow 22/tcp
sudo ufw allow 5000/tcp
sudo ufw deny 7474/tcp
sudo ufw deny 7687/tcp
sudo ufw enable && sudo ufw status
```

## 8. 验收

```bash
curl http://127.0.0.1:5000/api/health
# Windows 宿主机浏览器访问 http://<服务器IP>:5000/
SMOKE_BASE_URL=http://127.0.0.1:5000 ./venv/bin/python scripts/smoke.py
```

冒烟全绿、Windows 端能打开首页、关系图能渲染，即部署完成。把这一步的踩坑记到 `docs/deploy-log.md`。

## 9. 内网虚拟机：代码怎么上去

实测虚拟机里 `git clone github.com` 超时（pypi / maven / debian.neo4j.com 都通）。在宿主机打包再传（本项目约 3 MB）：

```bash
tar czf /tmp/dbproj.tgz --exclude venv --exclude .git --exclude __pycache__ .
scp /tmp/dbproj.tgz user@<VM_IP>:/tmp/ && ssh user@<VM_IP> 'mkdir -p ~/DBproject && tar xzf /tmp/dbproj.tgz -C ~/DBproject'
bash deploy/install.sh --password 'pwd' --tarball /tmp/dbproj.tgz
```

代价：`deploy/update.sh` 里"拉 main"这一步在纯内网不可用，更新要走同样的传包方式，或给 VM 配一条宿主机代理。

## 附录 A：常见运维操作

### 修改 Neo4j 密码（同时改 .env，否则接口 401）

```bash
sudo -u neo4j cypher-shell -u neo4j -p '旧密码' \
  "ALTER CURRENT USER SET PASSWORD FROM '旧密码' TO '新密码';"
sudo -u sanguo sed -i 's/^NEO4J_PASSWORD=.*/NEO4J_PASSWORD=新密码/' /opt/sanguo-graph/.env
sudo systemctl restart sanguo
```

### 忘记 Neo4j 密码（只影响演示环境）

停库后删除账号数据会把图数据一起清空，必须重新执行 `scripts/build_graph.py`：

```bash
sudo systemctl stop neo4j
sudo rm -rf /var/lib/neo4j/data/dbms        # tar 包安装是 /opt/neo4j/data/dbms
sudo -u neo4j neo4j-admin dbms set-initial-password '新密码'
sudo systemctl start neo4j
sudo -u sanguo /opt/sanguo-graph/venv/bin/python /opt/sanguo-graph/scripts/build_graph.py
```

### 回滚到上一个可用版本

```bash
cd /opt/sanguo-graph && git log --oneline -5          # 找到上一个 tag 或 commit
bash deploy/update.sh --ref v0.5                       # 切回去并重跑冒烟
```

### 常用排查命令

```bash
sudo systemctl status sanguo -l               # 应用服务状态
sudo journalctl -u sanguo -n 100 --no-pager   # 应用日志
sudo systemctl status neo4j                   # 数据库状态（apt 安装）
sudo tail -f /var/log/neo4j/neo4j.log         # 数据库日志（tar 包在 /opt/neo4j/logs/）
curl -s http://127.0.0.1:5000/api/health      # 自检：db 为 true 才算真连上
sudo ufw status numbered                      # 确认 7474/7687 是 DENY
```

## 附录 B：脚本与手工步骤对应关系

| `deploy/install.sh` 步骤 | 对应章节 |
|---|---|
| 探测系统版本 / 内存 / CPU / Python，按需换源 | 第 0 节 |
| 安装 openjdk-17、python3-venv/-dev、git、curl、ufw、gnupg | 第 1、4 节 |
| Neo4j：默认 apt 源，可选 tar；写 `neo4j.conf`、按内存定堆、启动前设密码 | 第 2 节 |
| 下载 GDS jar 并放开 `gds.*` 过程（失败仅告警，走降级） | 第 3 节 |
| `git clone` 或 `--tarball` 展开、建 venv、pip install、生成 .env | 第 4、9 节 |
| 缺中间产物时先跑 `split_chapters.py` + `extract_mentions.py`，再 `build_graph.py` | 第 5 节 |
| 注册 systemd 服务并重启 | 第 6 节 |
| ufw 放行 22/5000、拒绝 7474/7687 | 第 7 节 |
| 轮询 `/api/health` 并打印访问地址 | 第 8 节 |

`deploy/update.sh` 只做三件事：`git pull` → `pip install -r` → 重启并跑冒烟，失败即提示回滚命令。
