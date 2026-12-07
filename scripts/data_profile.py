"""生成数据画像页面：docs/data-profile.html

读 data/ 下三张表，输出一张自包含的 HTML（图表用仓库自带的 static/vendor/echarts.min.js），
用于答辩 PPT 配图或文档附录。改完数据重跑一次即可：

    python scripts/data_profile.py

依赖：无（只用标准库 + ECharts 前端渲染）。
"""
import csv
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "docs" / "data-profile.html"

FACTIONS = ["蜀", "魏", "吴", "群雄"]
TYPE_ORDER = ["君臣", "同僚", "敌对", "亲族", "兄弟", "师徒"]


def load(name):
    with (DATA / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main():
    persons = load("persons.csv")
    relations = load("relations.csv")
    events = load("events.csv")

    faction_of = {p["name"]: p["faction"] for p in persons}
    names = [p["name"] for p in persons]

    # 阵营间边数矩阵
    matrix = []
    for i, a in enumerate(FACTIONS):
        for j, b in enumerate(FACTIONS):
            n = sum(1 for r in relations
                    if faction_of.get(r["source"]) == a and faction_of.get(r["target"]) == b)
            matrix.append([j, i, n])

    type_count = Counter(r["type"] for r in relations)
    degree = Counter()
    for r in relations:
        degree[r["source"]] += 1
        degree[r["target"]] += 1
    top = degree.most_common(12)

    decades = Counter((int(e["year"]) // 20) * 20 for e in events)
    decades_sorted = sorted(decades.items())

    cross = sum(1 for r in relations if faction_of.get(r["source"]) != faction_of.get(r["target"]))
    manual = sum(1 for r in relations if "推定" not in r["evidence"] and "同阵营共现" not in r["evidence"])
    alias_total = sum(len([a for a in p["aliases"].split("|") if a]) for p in persons)
    avg_deg = 2 * len(relations) / max(len(persons), 1)

    kpi = [
        ("人物", len(persons), f"{alias_total} 条别名"),
        ("关系边", len(relations), f"平均度 {avg_deg:.2f}"),
        ("跨阵营边", cross, f"占 {cross * 100 // max(len(relations), 1)}%"),
        ("事件", len(events), f"{len({e['place'] for e in events})} 个地点"),
        ("人工标注边", manual, f"占 {manual * 100 // max(len(relations), 1)}%"),
    ]

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>数据画像 · 三国演义人物关系图谱</title>
<script src="../static/vendor/echarts.min.js"></script>
<style>
  :root {{ --ink:#1b1f24; --muted:#6b7280; --line:#e5e7eb; --bg:#f6f7f9; --card:#fff; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; padding:28px 32px 40px; background:var(--bg); color:var(--ink);
         font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif; }}
  h1 {{ font-size:22px; margin:0 0 4px; }}
  .sub {{ color:var(--muted); font-size:13px; margin-bottom:22px; }}
  .kpis {{ display:flex; gap:14px; flex-wrap:wrap; margin-bottom:20px; }}
  .kpi {{ background:var(--card); border:1px solid var(--line); border-radius:10px;
          padding:14px 18px; min-width:150px; }}
  .kpi b {{ display:block; font-size:24px; line-height:1.2; }}
  .kpi span {{ color:var(--muted); font-size:12px; }}
  .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:12px 8px 4px; }}
  .card h2 {{ font-size:14px; font-weight:600; margin:4px 12px 0; }}
  .chart {{ height:300px; }}
  footer {{ margin-top:18px; color:var(--muted); font-size:12px; }}
  @media (max-width: 900px) {{ .grid {{ grid-template-columns:1fr; }} }}
</style>
</head>
<body>
<h1>数据画像</h1>
<div class="sub">三国演义人物关系图谱 · 由 scripts/data_profile.py 从 data/*.csv 生成，改数据后重跑即可</div>

<div class="kpis">
  {"".join(f'<div class="kpi"><b>{v}</b><span>{k} · {note}</span></div>' for k, v, note in kpi)}
</div>

<div class="grid">
  <div class="card"><h2>阵营间关系边数（对称矩阵）</h2><div id="matrix" class="chart"></div></div>
  <div class="card"><h2>关系类型分布</h2><div id="type" class="chart"></div></div>
  <div class="card"><h2>关系数 Top 12</h2><div id="degree" class="chart"></div></div>
  <div class="card"><h2>事件按年代分布（20 年一段）</h2><div id="year" class="chart"></div></div>
</div>

<footer>数据来源：罗贯中《三国演义》一百二十回整理本；人物 {len(persons)} 人、关系 {len(relations)} 条、事件 {len(events)} 条。</footer>

<script>
const FACTIONS = {json.dumps(FACTIONS, ensure_ascii=False)};
const MATRIX = {json.dumps(matrix)};
const TYPES = {json.dumps(TYPE_ORDER, ensure_ascii=False)};
const TYPE_COUNT = {json.dumps([type_count.get(t, 0) for t in TYPE_ORDER])};
const DEGREE = {json.dumps([[n, d] for n, d in top], ensure_ascii=False)};
const YEARS = {json.dumps(decades_sorted)};

const base = {{ textStyle: {{ fontFamily: '"Microsoft YaHei", sans-serif' }} }};

const c1 = echarts.init(document.getElementById('matrix'));
c1.setOption(Object.assign({{}}, base, {{
  tooltip: {{ formatter: p => `${{FACTIONS[p.value[1]]}} — ${{FACTIONS[p.value[0]]}}：${{p.value[2]}} 条` }},
  grid: {{ left: 56, right: 24, top: 16, bottom: 56 }},
  xAxis: {{ type: 'category', data: FACTIONS, splitArea: {{ show: true }} }},
  yAxis: {{ type: 'category', data: FACTIONS, splitArea: {{ show: true }} }},
  visualMap: {{ min: 0, max: Math.max.apply(null, MATRIX.map(m => m[2])), calculable: true,
                orient: 'horizontal', left: 'center', bottom: 4, inRange: {{ color: ['#eef4ff', '#1f6fd0'] }} }},
  series: [{{ type: 'heatmap', data: MATRIX,
              label: {{ show: true, fontSize: 12 }},
              emphasis: {{ itemStyle: {{ shadowBlur: 8, shadowColor: 'rgba(0,0,0,.2)' }} }} }}]
}}));

const c2 = echarts.init(document.getElementById('type'));
c2.setOption(Object.assign({{}}, base, {{
  tooltip: {{ trigger: 'item' }},
  legend: {{ bottom: 0, itemWidth: 10, itemHeight: 10 }},
  series: [{{ type: 'pie', radius: ['42%', '68%'], center: ['50%', '46%'],
              label: {{ formatter: '{{b}} {{c}}' }},
              data: TYPES.map((t, i) => ({{ name: t, value: TYPE_COUNT[i] }})) }}]
}}));

const c3 = echarts.init(document.getElementById('degree'));
c3.setOption(Object.assign({{}}, base, {{
  tooltip: {{ trigger: 'axis', axisPointer: {{ type: 'shadow' }} }},
  grid: {{ left: 72, right: 30, top: 12, bottom: 20 }},
  xAxis: {{ type: 'value' }},
  yAxis: {{ type: 'category', data: DEGREE.map(d => d[0]).reverse() }},
  series: [{{ type: 'bar', barWidth: 14,
              data: DEGREE.map(d => d[1]).reverse(),
              itemStyle: {{ borderRadius: [0, 4, 4, 0] }} }}]
}}));

const c4 = echarts.init(document.getElementById('year'));
c4.setOption(Object.assign({{}}, base, {{
  tooltip: {{ trigger: 'axis' }},
  grid: {{ left: 48, right: 24, top: 16, bottom: 30 }},
  xAxis: {{ type: 'category', data: YEARS.map(y => y[0] + 's') }},
  yAxis: {{ type: 'value' }},
  series: [{{ type: 'bar', barWidth: '52%', data: YEARS.map(y => y[1]),
              itemStyle: {{ borderRadius: [4, 4, 0, 0], color: '#c0392b' }} }}]
}}));

window.addEventListener('resize', () => [c1, c2, c3, c4].forEach(c => c.resize()));
</script>
</body>
</html>
"""
    OUT.write_text(html, encoding="utf-8")
    print(f"已生成 {OUT.relative_to(ROOT)}")
    print(f"  人物 {len(persons)} / 关系 {len(relations)} / 事件 {len(events)} / 跨阵营 {cross}")


if __name__ == "__main__":
    main()
