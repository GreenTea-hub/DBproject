# Gunicorn 配置。负责人：P5。
# 启动：gunicorn -c deploy/gunicorn.conf.py "app:create_app()"
#
# worker 数按实机算，不写死：
#   - 小内存机器（实测 1.9 GiB / 2 核）开 2 个；写死 4 个会把内存顶到 1.6 GiB 上限；
#   - 常规 8 GB 机器用官方公式 2×CPU+1，封顶 4（本项目并发场景用不到更多）。

import os


def _mem_mb():
    """读 /proc/meminfo；非 Linux 环境返回 0，退回按 CPU 算。"""
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return 0


_cpu = os.cpu_count() or 1
_mem = _mem_mb()

bind = "0.0.0.0:5000"
workers = 2 if 0 < _mem < 2500 else min(2 * _cpu + 1, 4)
worker_class = "sync"
timeout = 60
graceful_timeout = 30
accesslog = "-"
errorlog = "-"
loglevel = "info"
