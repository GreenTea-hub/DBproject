# 干净虚拟机部署实测记录（负责人：P1，2026-12-07）

第 15 周要求"在一台干净虚拟机上从零部署一次，写踩坑笔记"。这是那次记录，不改 `deploy/README.md`（P5 维护），
只记录**实测与手册不一致的地方**，供下次部署和答辩回答使用。

## 一、这台机器

| 项 | 实际 |
|---|---|
| 系统 | Ubuntu 24.04.4 LTS（手册假设 22.04） |
| 内核 | 6.8.0-149-generic |
| 规格 | **2 vCPU / 1.9 GiB 内存 / 9.8 G 磁盘（可用 3.7 G）**（手册假设 4 核 8 GB） |
| 账号 | `greentea`，可 sudo |

规格只有手册的四分之一，所以这次是"降级部署"——能跑通，说明系统本身不挑机器。

## 二、结果

| 项 | 结果 |
|---|---|
| Neo4j | 5.26.34（apt 安装），heap 512m / pagecache 256m |
| Web | gunicorn 4 worker + systemd（`sanguo.service`），监听 5000 |
| 建库 | Person 179 / Chapter 120 / RELATED_TO 333 / APPEARS_IN 2552 / Event 83，对账全一致（当次为 v0.4 数据版；v0.7.1 为 191 / 373 / 89 / 2,625） |
| 冒烟 | **15/15** |
| 宿主机访问 | `http://192.168.98.129:5000/` 首页 200，`q=玄德` 正确命中刘备 |
| 并发 | 40 个请求（含 depth=3 子图）全部 200，总耗时 0.58 s，最慢 0.51 s |
| 内存占用 | Neo4j 约 840 MB + gunicorn 约 450 MB，稳定在 1.6 G / 1.9 G |

页面能开、接口能查、数据是自己在这台机器上重新生成的——不是把宿主机的结果拷过来。

## 三、踩坑记录（按遇到顺序）

### 1. `archive.ubuntu.com` 直接 403，`apt update` 用不了

- **现象**：`curl https://archive.ubuntu.com` 返回 403，apt 更新报错。
- **原因**：和 GitHub 一样属于网络侧限制。
- **解法**：换清华镜像，改 `/etc/apt/sources.list.d/ubuntu.sources`（24.04 是 deb822 格式，不是老的 sources.list）：

```bash
sudo cp /etc/apt/sources.list.d/ubuntu.sources{,.bak}
sudo sed -i 's|http://archive.ubuntu.com/ubuntu/|https://mirrors.tuna.tsinghua.edu.cn/ubuntu/|g;
             s|http://security.ubuntu.com/ubuntu/|https://mirrors.tuna.tsinghua.edu.cn/ubuntu/|g' \
     /etc/apt/sources.list.d/ubuntu.sources
sudo apt update
```

### 2. Neo4j 官方下载站 403，手册第 2 节的 `wget dist.neo4j.org/...` 走不通

- **现象**：`dist.neo4j.org` 返回 403（按地区拦截），手册里的 tar 包步骤直接失败。
- **可用替代**：**官方 apt 源 `debian.neo4j.com` 是通的**，而且版本更新（5.26.34）：

```bash
curl -fsSL https://debian.neo4j.com/neotechnology.gpg.key | sudo gpg --batch --dearmor -o /usr/share/keyrings/neo4j.gpg
echo "deb [signed-by=/usr/share/keyrings/neo4j.gpg] https://debian.neo4j.com stable 5" \
  | sudo tee /etc/apt/sources.list.d/neo4j.list
sudo apt update && sudo apt install -y neo4j
```

配置文件在 `/etc/neo4j/neo4j.conf`（不是 `/opt/neo4j/conf/`），日志在 `/var/log/neo4j/`。

> 写 repo 文件时踩了个低级错误：用 `sudo tee <<< 密码` 把密码写进了文件第一行，
> apt 报 `Malformed line 1 ... (type)`。密码和文件内容别共用一个 stdin。

### 3. 内存小，Neo4j 必须显式限堆

- **现象**：1.9 G 内存，Neo4j 默认按机器内存自动分配，容易把机器压死。
- **解法**：`/etc/neo4j/neo4j.conf` 里显式设三行，然后重启：

```properties
server.default_listen_address=127.0.0.1
server.memory.heap.initial_size=512m
server.memory.heap.max_size=512m
server.memory.pagecache.size=256m
```

### 4. 初始密码必须在"第一次启动之前"设

```bash
sudo -u neo4j neo4j-admin dbms set-initial-password <密码>
sudo systemctl enable --now neo4j
```

顺序反了（先启动再设）会无效，只能重装或手动改库。日志里会明确写这句
`IMPORTANT: this change will only take effect if performed before the database is started for the first time`。

### 5. venv 不能整目录搬迁

- **现象**：先在 `~/DBproject` 建了 venv，再整体 `mv` 到 `/opt/sanguo-graph`，gunicorn 报
  `bad interpreter: /home/greentea/DBproject/venv/bin/python`。
- **原因**：venv 里的脚本和 `pyvenv.cfg` 写的是**绝对路径**。
- **解法**：在目标目录重建（依赖走阿里云镜像，半分钟内装完）：

```bash
cd /opt/sanguo-graph && python3 -m venv venv \
  && ./venv/bin/pip install -i https://mirrors.aliyun.com/pypi/simple/ -r requirements.txt
```

### 6. 虚拟机上 `git clone` 同样连不上 GitHub

- **现象**：VM 里 `curl https://github.com` 超时（000），而 pypi / maven / debian.neo4j.com 都通。
- **解法**：在宿主机打包再传（本项目 2.9 MB）：

```bash
tar czf /tmp/dbproj.tgz --exclude venv --exclude .git --exclude __pycache__ .
scp /tmp/dbproj.tgz greentea@<VM_IP>:/tmp/ && ssh greentea@<VM_IP> 'tar xzf /tmp/dbproj.tgz -C ~/DBproject'
```

代价：`deploy/update.sh` 里"拉 main"这一步在纯内网虚拟机不可用，更新要走同样的传包方式，
或给 VM 配一条宿主机代理。

### 7. `data/build` 不在仓库里，得先自己生成

- **现象**：项目传上去直接跑 `import_graph.py`，日志显示 `[appears_in] 跳过（未找到 mentions.csv）`，
  `Chapter 70`。
- **原因**：`data/build/*` 与 `data/raw/*` 都在 `.gitignore` 里（语料走群共享）。
- **解法**：把 `data/raw`（含 `sanguo_full.txt`，约 3.7 MB）先传上去，再按顺序跑：

```bash
python scripts/split_chapters.py      # → data/build/chapters.csv（120 回）
python scripts/extract_mentions.py    # → cooccurrence.csv、mentions.csv（v0.7.1 为 2,625 条）
python scripts/import_graph.py        # → 建库 + 对账
```

**注意**：中间漏了这两步不会报错，只会少 50 回，`Chapter 70` 这个数字很容易被当成正常。

## 四、与手册的差异汇总（建议 P5 吸收进 install.sh）

| 手册写的 | 实测需要改成 |
|---|---|
| Ubuntu 22.04 | 24.04 也可，但 apt 源是 deb822 格式（`ubuntu.sources`），sed 写法不同 |
| 4 核 8 GB | 2 核 1.9 GB 能跑，但必须显式限 Neo4j 堆；gunicorn 建议 `workers=2` 而不是 4 |
| `wget dist.neo4j.org/*.tar.gz` | 改 **apt 源** `debian.neo4j.com`（403 地区拦截，tar 包下不来） |
| 配置文件 `/opt/neo4j/conf/neo4j.conf` | apt 装在 `/etc/neo4j/neo4j.conf`，日志 `/var/log/neo4j/` |
| `git clone` 拉代码 | 内网虚拟机连不上 GitHub，要传包或配代理 |
| — | 装完必须先跑 `split_chapters.py` + `extract_mentions.py` | **已过时**：两个 CSV 已于 12-07 入库，clone 后可直接 `build_graph.py` |

## 五、遗留项处置（2026-12-07 全部关闭）

本节最初记的是"部署时暴露、但属于别人文件所以没当场改"的三条。当天下午全部闭环，处置如下，
保留原始描述便于追溯：

| # | 当时的问题 | 处置 | 状态 |
|---|---|---|---|
| 1 | **120 回标题全为空**：`import_graph.py` 合并时丢了 `load_chapters`，时间线只能显示"第 X 回" | P2 在 PR #12 补回 `load_chapters`，并把回数、空标题、`APPEARS_IN` 三项校验加进 `--check`；实测第 1 回标题已归位 | 已解决 |
| 2 | **`data/build` 不入库**，新人 clone 必须自己生成，且漏跑不报错（见坑 7） | `chapters.csv`、`mentions.csv` 已入库（提交 `ce4e73a`）；`import_graph.py` 缺文件改为直接 `sys.exit` 非 0 退出 | 已解决 |
| 3 | `gunicorn.conf.py` 的 `workers = 4` 是按 8 GB 写的，2 GB 机器上偏重 | P5 的 `install.sh` 改为按内存与 CPU 自适应（`min(2*CPU+1, 4)`） | 已解决 |

**结论**：这台 2 核 1.9 GB 的机器现在从 clone 到冒烟只差"装依赖 + 起 Neo4j"两步，不需要人工补数据。
部署手册中与实测不符的六处（见第四节）已由 P5 吸收进 `install.sh`，后续按手册执行即可。

## 六、复现命令（照抄可用）

```bash
# 1. 换源 + 装依赖
sudo sed -i 's|http://archive.ubuntu.com/ubuntu/|https://mirrors.tuna.tsinghua.edu.cn/ubuntu/|g' /etc/apt/sources.list.d/ubuntu.sources
sudo apt update && sudo apt install -y openjdk-17-jre-headless python3-venv python3-pip

# 2. Neo4j（apt 源）
curl -fsSL https://debian.neo4j.com/neotechnology.gpg.key | sudo gpg --batch --dearmor -o /usr/share/keyrings/neo4j.gpg
echo "deb [signed-by=/usr/share/keyrings/neo4j.gpg] https://debian.neo4j.com stable 5" | sudo tee /etc/apt/sources.list.d/neo4j.list
sudo apt update && sudo apt install -y neo4j
sudo -u neo4j neo4j-admin dbms set-initial-password '<密码>'
sudo sed -i 's|^#server.default_listen_address=.*|server.default_listen_address=127.0.0.1|;
             s|^#server.memory.heap.max_size=.*|server.memory.heap.max_size=512m|;
             s|^#server.memory.pagecache.size=.*|server.memory.pagecache.size=256m|' /etc/neo4j/neo4j.conf
sudo systemctl enable --now neo4j

# 3. 项目
sudo useradd -r -m -s /bin/bash sanguo
sudo mkdir -p /opt/sanguo-graph && sudo rsync -a ~/DBproject/ /opt/sanguo-graph/
sudo chown -R sanguo:sanguo /opt/sanguo-graph
sudo -u sanguo bash -c 'cd /opt/sanguo-graph && python3 -m venv venv && ./venv/bin/pip install -i https://mirrors.aliyun.com/pypi/simple/ -r requirements.txt'

# 4. 数据 + 服务
cd /opt/sanguo-graph && ./venv/bin/python scripts/split_chapters.py && ./venv/bin/python scripts/extract_mentions.py
./venv/bin/python scripts/import_graph.py
sudo cp deploy/sanguo.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now sanguo

# 5. 验收
SMOKE_BASE_URL=http://127.0.0.1:5000 ./venv/bin/python scripts/smoke.py
```
