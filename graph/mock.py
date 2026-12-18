"""占位数据（Mock）。负责人：P3。

作用：Neo4j 还没入库时，P3/P4/P5 都能先按 7.2/7.4 的契约把接口和页面写完。
用法：.env 里 MOCK_DATA=1 即走这里；数据入库后改成 0，接口无缝切换。
禁止把这里的样例数据当作最终数据——真实数据由 P1 产出、P2 导入。
"""

from collections import deque

from graph.algo_fallback import widest_path
from utils.serialize import graph_payload, node_to_dict

PERSONS = [
    {"name": "刘备", "aliases": ["玄德", "刘皇叔", "先主"], "faction": "蜀", "role": "君主", "gender": "男", "birth_year": 161, "death_year": 223},
    {"name": "关羽", "aliases": ["云长", "关公", "美髯公"], "faction": "蜀", "role": "武将", "gender": "男", "birth_year": 160, "death_year": 220},
    {"name": "张飞", "aliases": ["翼德", "张翼德"], "faction": "蜀", "role": "武将", "gender": "男", "birth_year": 167, "death_year": 221},
    {"name": "诸葛亮", "aliases": ["孔明", "卧龙", "武侯"], "faction": "蜀", "role": "谋士", "gender": "男", "birth_year": 181, "death_year": 234},
    {"name": "曹操", "aliases": ["孟德", "曹孟德", "魏武帝"], "faction": "魏", "role": "君主", "gender": "男", "birth_year": 155, "death_year": 220},
    {"name": "孙权", "aliases": ["仲谋", "吴大帝"], "faction": "吴", "role": "君主", "gender": "男", "birth_year": 182, "death_year": 252},
    {"name": "吕布", "aliases": ["奉先", "吕奉先"], "faction": "群雄", "role": "武将", "gender": "男", "birth_year": 161, "death_year": 199},
    {"name": "貂蝉", "aliases": ["闭月"], "faction": "群雄", "role": "女子", "gender": "女", "birth_year": None, "death_year": None},
]

RELATIONS = [
    {"source": "刘备", "target": "关羽", "type": "兄弟", "weight": 95, "evidence": "第一回 宴桃园豪杰三结义", "confidence": 0.98},
    {"source": "刘备", "target": "张飞", "type": "兄弟", "weight": 93, "evidence": "第一回 宴桃园豪杰三结义", "confidence": 0.98},
    {"source": "关羽", "target": "张飞", "type": "兄弟", "weight": 90, "evidence": "第一回 宴桃园豪杰三结义", "confidence": 0.95},
    {"source": "刘备", "target": "诸葛亮", "type": "君臣", "weight": 92, "evidence": "第三十八回 定三分隆中决策", "confidence": 0.96},
    {"source": "刘备", "target": "曹操", "type": "敌对", "weight": 88, "evidence": "第二十一回 曹操煮酒论英雄", "confidence": 0.9},
    {"source": "曹操", "target": "吕布", "type": "敌对", "weight": 84, "evidence": "第十九回 白门楼吕布殒命", "confidence": 0.92},
    {"source": "吕布", "target": "貂蝉", "type": "亲族", "weight": 70, "evidence": "第八回 王司徒巧使连环计", "confidence": 0.8},
    {"source": "刘备", "target": "孙权", "type": "敌对", "weight": 60, "evidence": "第八十四回 陆逊营烧七百里", "confidence": 0.75},
    {"source": "孙权", "target": "曹操", "type": "敌对", "weight": 78, "evidence": "第四十八回 宴长江曹操赋诗", "confidence": 0.85},
]

EVENTS = [
    {"name": "桃园结义", "year": 184, "chapter": 1, "result": "刘关张结为兄弟", "place": "涿郡", "participants": ["刘备", "关羽", "张飞"]},
    {"name": "煮酒论英雄", "year": 199, "chapter": 21, "result": "刘备借雷掩饰，得以脱身", "place": "许都", "participants": ["曹操", "刘备"]},
    {"name": "白门楼", "year": 199, "chapter": 19, "result": "吕布被曹操所杀", "place": "下邳", "participants": ["曹操", "刘备", "吕布"]},
    {"name": "隆中对", "year": 207, "chapter": 38, "result": "诸葛亮出山辅佐刘备", "place": "隆中", "participants": ["刘备", "诸葛亮"]},
]


def _find(name):
    """按姓名精确查找。

    别名只用于搜索（q 参数），详情、关系、管理写操作都按姓名定位：
    真实库的 MATCH 也是 name 精确匹配，mock 必须保持一致，否则会出现
    “mock 能查别名、接库查不到”的契约裂缝；管理接口更不能按别名命中，
    否则新增“玄德”会误改成刘备。
    """
    for p in PERSONS:
        if p["name"] == name:
            return p
    return None


def search(q="", faction="", page=1, size=20):
    rows = sorted(PERSONS, key=lambda p: p["name"])
    if faction:
        rows = [p for p in rows if p["faction"] == faction]
    if q:
        rows = [
            p for p in rows
            if q in p["name"] or any(q in a for a in p["aliases"])
        ]
    total = len(rows)
    start = (page - 1) * size
    return rows[start:start + size], total


def detail(name):
    return _find(name)


def chapter_count(name):
    """占位模式下可解释的“出场回目数”：统计 mock 事件覆盖的不同回目。

    真实库用 APPEARS_IN 边计数；这里没有 120 回全文，只保证字段口径一致，
    不能拿它和真实数据比较大小。
    """
    return len({e["chapter"] for e in EVENTS if name in e["participants"]})


def relations(name):
    """人物的一跳关系。人物不存在返回 None，由接口层转成 404。

    字段与真实接口保持一致（label / value），否则占位模式与接库模式的
    返回结构不同，前端和冒烟脚本会被骗过。
    """
    person = _find(name)
    if person is None:
        return None
    rows = [
        {
            "source": r["source"],
            "target": r["target"],
            "label": r["type"],
            "value": r["weight"],
            "evidence": r.get("evidence", ""),
            "confidence": r.get("confidence", 1.0),
        }
        for r in RELATIONS
        if person["name"] in (r["source"], r["target"])
    ]
    # 与真库 list_relations 的 ORDER BY coalesce(r.weight,0) DESC 保持一致；
    # 前端关系表依赖这个顺序。
    return sorted(rows, key=lambda row: row["value"], reverse=True)


def subgraph(name, depth=1, types=None):
    """最多三层的子图（depth 1—3）：直接用内存数据做广度扩展，仅用于占位。"""
    center = _find(name)
    if center is None:
        return None

    keep_types = set(types or [])
    nodes = {center["name"]: node_to_dict(_Node(center))}
    links = []
    seen_links = set()
    frontier = [center["name"]]

    for _ in range(max(1, min(int(depth or 1), 3))):
        next_frontier = []
        for current in frontier:
            for rel in relations(current) or []:
                if keep_types and rel["label"] not in keep_types:
                    continue
                other_name = rel["target"] if rel["source"] == current else rel["source"]
                other = _find(other_name)
                if other is None:
                    continue
                if other_name not in nodes:
                    nodes[other_name] = node_to_dict(_Node(other))
                    next_frontier.append(other_name)
                # 同一条边会在不同层被重复遍历（刘备-关羽在第 1、2 层都会出现），
                # 用无向端点 + 关系类型去重，避免前端画出多条重叠边。
                key = (rel["source"], rel["target"], rel["label"])
                if key in seen_links:
                    continue
                seen_links.add(key)
                links.append({
                    "source": rel["source"],
                    "target": rel["target"],
                    "label": rel["label"],
                    "value": rel["value"],
                })
        frontier = next_frontier
        if not frontier:
            break

    return graph_payload(list(nodes.values()), links)


class _Node(dict):
    """把 dict 包装成 serialize.node_to_dict 能吃的形状（模拟 Neo4j Node 的属性访问）。

    value 不在这里写死：graph_payload 会按子图内的实际度数补全，
    否则 mock 与真实库的节点大小会不一致。
    """

    def __init__(self, data):
        super().__init__(data)


def pagerank(limit=10):
    rows = sorted(PERSONS, key=lambda p: len(relations(p["name"])), reverse=True)
    return [{"name": p["name"], "score": round(len(relations(p["name"])) / 10, 3)} for p in rows[:limit]]


def communities():
    groups = {}
    for p in PERSONS:
        groups.setdefault(p["faction"], []).append(p["name"])
    return [{"community": i, "members": members} for i, members in enumerate(groups.values(), 1)]


def _resolve_name(label):
    """按主名精确查找，找不到再按别名解析；歧义返回名单。"""
    person = _find(label)
    if person is not None:
        return person["name"]
    names = sorted({p["name"] for p in PERSONS if label in (p.get("aliases") or [])})
    if not names:
        return None
    return names[0] if len(names) == 1 else names


def _path_relations(path):
    """取路径相邻两人之间权重最高的一条关系，供前端画边。"""
    best = {}
    for rel in RELATIONS:
        key = tuple(sorted((rel["source"], rel["target"])))
        current = best.get(key)
        if current is None or rel.get("weight", 0) > current.get("weight", 0):
            best[key] = rel
    relations = []
    for left, right in zip(path, path[1:]):
        rel = best.get(tuple(sorted((left, right))))
        if rel is None:
            continue
        relations.append({
            "source": left,
            "target": right,
            "type": rel.get("type") or "",
            "weight": int(rel.get("weight", 1)),
        })
    return relations


def _path_payload(source, target, mode, path, cost, algorithm):
    """与真库 /api/path 保持同一套字段，mock 联调不需要前端分支。"""
    factions = {p["name"]: p["faction"] for p in PERSONS}
    relations = _path_relations(path)
    nodes = [
        {"id": name, "label": name, "category": factions.get(name, "群雄"), "value": 1}
        for name in path
    ]
    links = [
        {"source": rel["source"], "target": rel["target"],
         "label": rel["type"], "value": rel["weight"]}
        for rel in relations
    ]
    return {
        "from": source,
        "to": target,
        "nodes": path,
        "length": max(len(path) - 1, 0),
        "mode": mode,
        "cost": cost,
        "relations": relations,
        "algorithm": algorithm,
        "graph": graph_payload(nodes, links),
    }


def shortest_path(source, target, mode="shortest"):
    """占位图上的路径。跳数用 BFS，加权用和正式接口相同的最弱环节。

    别名解析与真库一致：先主名，再别名；歧义返回 ambiguous，接口层转 400。
    BFS 支持多跳，刘备到吕布会走 刘备—曹操—吕布；只有图上确实不连通才返回 404。
    """
    resolved_source = _resolve_name(source)
    resolved_target = _resolve_name(target)
    if isinstance(resolved_source, list) or isinstance(resolved_target, list):
        return {"nodes": [], "length": -1, "mode": mode, "ambiguous": True}
    if resolved_source is None or resolved_target is None:
        return {"nodes": [], "length": -1, "mode": mode, "missing": True}
    source, target = resolved_source, resolved_target

    if source == target:
        return _path_payload(source, target, mode, [source], 0, "identity")

    edges = [(rel["source"], rel["target"], rel.get("weight", 50)) for rel in RELATIONS]
    names = [person["name"] for person in PERSONS]
    if mode == "weighted":
        path, bottleneck = widest_path(names, edges, source, target)
        if not path:
            return {"nodes": [], "length": -1, "mode": mode}
        strength = float(bottleneck)
        cost = int(strength) if strength.is_integer() else round(strength, 4)
        return _path_payload(source, target, mode, path, cost, "mock-widest-path")

    path = _bfs_path(source, target)
    if not path:
        return {"nodes": [], "length": -1, "mode": mode}
    return _path_payload(source, target, mode, path, len(path) - 1, "mock-bfs")


def _bfs_path(source, target):
    adjacent = {}
    for rel in RELATIONS:
        adjacent.setdefault(rel["source"], set()).add(rel["target"])
        adjacent.setdefault(rel["target"], set()).add(rel["source"])
    previous = {source: None}
    queue = deque([source])
    while queue:
        current = queue.popleft()
        if current == target:
            break
        for other in adjacent.get(current, ()):
            if other in previous:
                continue
            previous[other] = current
            queue.append(other)
    if target not in previous:
        return None
    path = []
    cursor = target
    while cursor is not None:
        path.append(cursor)
        cursor = previous[cursor]
    path.reverse()
    return path


# ---------------------------------------------------------------- 写操作（仅占位用）
# 目的：让管理页与冒烟脚本在未接数据库时也能走通"写入 -> 查询 -> 删除"。

def create_person(name, aliases=None, faction="群雄", role="", gender="", birth_year=None, death_year=None):
    existing = _find(name)
    if existing is not None:
        existing.update({"aliases": aliases or [], "faction": faction, "role": role,
                         "gender": gender, "birth_year": birth_year, "death_year": death_year})
        return {"name": existing["name"], "updated": True, "mock": True}
    PERSONS.append({
        "name": name, "aliases": aliases or [], "faction": faction, "role": role,
        "gender": gender, "birth_year": birth_year, "death_year": death_year,
    })
    return {"name": name, "created": True, "mock": True}


def update_person(name, fields):
    person = _find(name)
    if person is None:
        return {"updated": 0, "mock": True}
    allowed = {"aliases", "faction", "role", "gender", "birth_year", "death_year"}
    for key, value in fields.items():
        if key in allowed:
            person[key] = value
    return {"name": person["name"], "updated": len(fields), "mock": True}


def delete_person(name):
    person = _find(name)
    if person is None:
        return {"deleted": 0, "mock": True}
    # 原地修改，避免 global 重新绑定导致其他模块持有的 PERSONS 引用失效。
    PERSONS[:] = [p for p in PERSONS if p is not person]
    RELATIONS[:] = [r for r in RELATIONS
                    if r["source"] != person["name"] and r["target"] != person["name"]]
    return {"name": person["name"], "deleted": 1, "mock": True}


def create_relation(source, target, rel_type, weight=50, evidence="", confidence=0.5):
    if _find(source) is None or _find(target) is None:
        return {"source": source, "target": target, "created": False, "mock": True}
    # 与真实库的无向 MERGE 保持一致：同一对人物、同一类型只保留一条边。
    for rel in RELATIONS:
        if {rel["source"], rel["target"]} == {source, target} and rel["type"] == rel_type:
            # 只更新属性，保留已有边的存储方向，和 Neo4j 的无向 MERGE 一致。
            rel.update({"weight": weight, "evidence": evidence, "confidence": confidence})
            return {"source": source, "target": target, "created": True, "mock": True}
    RELATIONS.append({"source": source, "target": target, "type": rel_type,
                      "weight": weight, "evidence": evidence, "confidence": confidence})
    return {"source": source, "target": target, "created": True, "mock": True}


def delete_relation(source, target, rel_type=None):
    before = len(RELATIONS)
    RELATIONS[:] = [r for r in RELATIONS if not (
        {r["source"], r["target"]} == {source, target}
        and (rel_type is None or r["type"] == rel_type)
    )]
    return {"deleted": before - len(RELATIONS), "mock": True}


def merge_persons(keep, drop):
    """把 drop 合并进 keep：别名并入、关系迁移、删除 drop。

    不能先把 drop 的名字写进 keep.aliases 再调 delete_person()：
    只要 delete_person 按别名匹配，就会把保留者删掉。这里按对象身份
    删除 drop，并自己完成关系迁移，不依赖 delete_person。
    """
    keep_person = _find(keep)
    drop_person = _find(drop)
    if keep_person is None or drop_person is None:
        return {"keep": keep, "drop": drop, "deleted": 0,
                "merged": False, "mock": True}
    keep_name = keep_person["name"]
    drop_name = drop_person["name"]
    if keep_person is drop_person:
        return {"keep": keep_name, "drop": drop_name, "merged": False, "mock": True}

    # 先保留不涉及 drop 的关系，并把它们作为去重基线。
    migrated = []
    seen = set()
    for rel in RELATIONS:
        if drop_name in (rel["source"], rel["target"]):
            continue
        migrated.append(rel)
        seen.add((rel["source"], rel["target"], rel["type"]))

    # 再迁移 drop 的关系：drop-keep 合并后是自环，直接丢弃；
    # 与 keep 已有关系重复的（端点 + 类型相同）也跳过，避免 mock 出现重边。
    for rel in RELATIONS:
        if drop_name not in (rel["source"], rel["target"]):
            continue
        source = keep_name if rel["source"] == drop_name else rel["source"]
        target = keep_name if rel["target"] == drop_name else rel["target"]
        if source == target:
            continue
        key = (source, target, rel["type"])
        if key in seen:
            continue
        seen.add(key)
        migrated.append({**rel, "source": source, "target": target})
    RELATIONS[:] = migrated
    # 事件参与关系也要迁移：DETACH 在真实库里会删掉 PARTICIPATED_IN，
    # mock 里对应的是 EVENTS.participants 列表。
    for event in EVENTS:
        if drop_name in event.get("participants", []):
            event["participants"] = list(dict.fromkeys(
                keep_name if name == drop_name else name
                for name in event["participants"]
            ))
    keep_person["aliases"] = list(dict.fromkeys(
        keep_person["aliases"] + [drop_name] + drop_person["aliases"]
    ))
    PERSONS[:] = [p for p in PERSONS if p is not drop_person]
    return {"keep": keep_name, "drop": drop_name, "merged": True, "mock": True}


__all__ = [
    "EVENTS", "PERSONS", "RELATIONS", "chapter_count", "communities",
    "create_person", "create_relation", "delete_person", "delete_relation",
    "detail", "merge_persons", "pagerank", "relations", "search",
    "shortest_path", "subgraph", "update_person",
]
