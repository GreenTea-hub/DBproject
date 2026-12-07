"""数据入库。负责人：P2。

流程：建约束索引 -> 导入 Faction -> Chapter -> Person -> RELATED_TO
      -> Event / Place / PARTICIPATED_IN / OCCURRED_AT / IN_CHAPTER -> APPEARS_IN
      -> 与 CSV 行数逐项对账。

用法：
    python scripts/import_graph.py              # 全量导入（可重复执行，MERGE 保证幂等）
    python scripts/import_graph.py --schema     # 只建约束与索引
    python scripts/import_graph.py --check      # 只做入库后的数量核对

数据来源：data/factions.csv、persons.csv、relations.csv、events.csv
          （列定义见 data/README.md，格式由 P1 与 P2 在第 9 周共同定死）
必需来源：data/build/chapters.csv（120 回回目与标题）、data/build/mentions.csv（每回每人次数），
          由 P1 的 scripts/split_chapters.py 与 scripts/extract_mentions.py 生成。
          两者缺失时直接失败：只靠 events.csv 反推 Chapter 会漏掉没有事件的回目，
          标题也只能是空串（120 回只剩几十回、title 全空）。
          生成方式：python scripts/split_chapters.py && python scripts/extract_mentions.py

退出码：0 正常；1 数据缺失、数据不一致或 CSV 与库对账未通过（便于 CI / build_graph.py 判断）
"""

import argparse
import csv
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from neo4j import GraphDatabase

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # 让脚本在任意目录执行时都能 import utils
    sys.path.insert(0, str(ROOT))

from utils.validators import RELATION_TYPES  # noqa: E402

DATA = ROOT / "data"
BUILD = DATA / "build"
SCHEMA = ROOT / "graph" / "schema.cypher"

BATCH = 500
EXPECT_CHAPTERS = 120


# ---------------------------------------------------------------- 工具

def read_csv(name):
    path = DATA / name
    if not path.exists():
        sys.exit(f"[错误] 缺少数据文件：{path}")
    return _read_rows(path)


def read_build_csv(name):
    """读取 data/build 下的中间产物；缺失即失败，不允许静默导入残缺图。

    这两个文件不入仓库（见 .gitignore），克隆后必须先用 P1 的脚本从 data/raw 生成。
    早期实现缺失时只打印一行就继续，导致 120 回只剩事件涉及的几十回、标题全为空，
    而退出码仍是 0，部署时完全看不出问题。
    """
    path = BUILD / name
    if not path.exists():
        sys.exit(
            f"[错误] 缺少 {path.relative_to(ROOT)}，无法导入完整的 120 回。\n"
            "  该文件由 P1 的脚本从 data/raw 生成，请按顺序执行：\n"
            "    python scripts/split_chapters.py       # 产出 data/build/chapters.csv\n"
            "    python scripts/extract_mentions.py     # 产出 data/build/mentions.csv\n"
            "  data/raw 不在仓库里，需要先从群共享目录取得原文 sanguo_full.txt。"
        )
    return _read_rows(path)


def _read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [{(k or "").strip(): (v or "").strip() for k, v in row.items()}
                for row in csv.DictReader(f)]


def to_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def to_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def split_list(value):
    return [v for v in (value or "").replace("，", "|").split("|") if v]


def batched(rows, size=BATCH):
    for i in range(0, len(rows), size):
        yield rows[i:i + size]


def driver_from_env():
    load_dotenv()
    uri = os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687")
    user = os.getenv("NEO4J_USER", "neo4j")
    password = os.getenv("NEO4J_PASSWORD", "")
    if not password:
        sys.exit("[错误] 未配置 NEO4J_PASSWORD，请先复制 .env.example 为 .env")
    return GraphDatabase.driver(uri, auth=(user, password))


# ---------------------------------------------------------------- 建库结构

def apply_schema(session):
    if not SCHEMA.exists():
        sys.exit(f"[错误] 找不到建库脚本：{SCHEMA}")
    statements = []
    for raw in SCHEMA.read_text(encoding="utf-8").split(";"):
        stmt = "\n".join(line for line in raw.splitlines() if not line.strip().startswith("//")).strip()
        if stmt and not stmt.upper().startswith("SHOW"):
            statements.append(stmt)
    for stmt in statements:
        session.run(stmt).consume()
    print(f"[schema] 已应用 {len(statements)} 条约束/索引语句")


# ---------------------------------------------------------------- 各类节点

def load_factions(session, rows):
    bad_color = [r["name"] for r in rows if not (r.get("color") or "").startswith("#")]
    if bad_color:
        print(f"[警告] 阵营缺少合法颜色（#RRGGBB）：{'、'.join(bad_color)}")
    session.run(
        """
        UNWIND $rows AS row
        MERGE (f:Faction {name: row.name})
        SET f.color = row.color
        """,
        rows=rows,
    ).consume()
    print(f"[faction] {len(rows)} 个阵营")
    return len(rows)


def load_persons(session, rows, known_factions=None):
    empty_name = sum(1 for r in rows if not r.get("name"))
    if empty_name:
        print(f"[警告] persons.csv 有 {empty_name} 行缺少 name，已跳过")

    names = [r["name"] for r in rows if r.get("name")]
    duplicated = sorted({n for n in names if names.count(n) > 1})
    if duplicated:
        print(f"[警告] persons.csv 有重复人物名：{'、'.join(duplicated)}（MERGE 会合并为一人）")

    if known_factions:
        unknown = sorted({(r.get("faction") or "群雄") for r in rows} - set(known_factions))
        if unknown:
            print(f"[警告] 人物阵营未在 factions.csv 定义：{'、'.join(unknown)}"
                  "（仍会建 Faction 节点，但前端没有配色）")

    payload = [{
        "name": r["name"],
        "aliases": split_list(r.get("aliases")),
        "faction": r.get("faction") or "群雄",
        "role": r.get("role") or "",
        "gender": r.get("gender") or "",
        "birth_year": to_int(r.get("birth_year")),
        "death_year": to_int(r.get("death_year")),
    } for r in rows if r.get("name")]

    for chunk in batched(payload):
        session.run(
            """
            UNWIND $rows AS row
            MERGE (p:Person {name: row.name})
            SET p.aliases = row.aliases,
                p.faction = row.faction,
                p.role = row.role,
                p.gender = row.gender,
                p.birth_year = row.birth_year,
                p.death_year = row.death_year
            WITH p, row
            MERGE (f:Faction {name: row.faction})
            MERGE (p)-[:BELONGS_TO]->(f)
            """,
            rows=chunk,
        ).consume()
    print(f"[person] {len(payload)} 人")
    return len(payload)


def normalize_pair(source, target):
    """按 Unicode 顺序归一化方向，与 data/README 的 source < target 约定一致。"""
    return (source, target) if source <= target else (target, source)


def load_relations(session, rows, valid_persons):
    """导入关系：方向归一化 + 一对人物只保留一条边（取 weight 较大的那条）。

    不做归一化会出现 A→B 与 B→A 两条边，子图与最短路都会被重复边污染；
    data/README 已约定按 source < target 书写，脚本不能只依赖人工遵守。
    """
    seen = {}
    missing = set()
    skipped_missing = skipped_type = skipped_empty = duplicates = out_of_range = 0

    for r in rows:
        source = (r.get("source") or "").strip()
        target = (r.get("target") or "").strip()
        if not source or not target:
            skipped_empty += 1
            continue
        if source not in valid_persons or target not in valid_persons:
            missing.update(n for n in (source, target) if n not in valid_persons)
            skipped_missing += 1
            continue

        rel_type = (r.get("type") or "").strip()
        if rel_type not in RELATION_TYPES:
            skipped_type += 1
            continue

        weight = to_int(r.get("weight"), 50)
        if not 1 <= weight <= 100:
            weight = max(1, min(weight, 100))
            out_of_range += 1
        confidence = to_float(r.get("confidence"), 0.5)
        if not 0 <= confidence <= 1:
            confidence = max(0.0, min(confidence, 1.0))
            out_of_range += 1

        a, b = normalize_pair(source, target)
        record = {
            "source": a,
            "target": b,
            "type": rel_type,
            "weight": weight,
            "evidence": r.get("evidence") or "",
            "confidence": confidence,
        }
        previous = seen.get((a, b))
        if previous is None:
            seen[(a, b)] = record
        else:
            duplicates += 1
            if record["weight"] > previous["weight"]:
                seen[(a, b)] = record

    payload = list(seen.values())
    if missing:
        print(f"[警告] 关系引用了 persons.csv 中不存在的人物：{'、'.join(sorted(missing))}")
    if skipped_type:
        print(f"[警告] 跳过 {skipped_type} 行：type 不在 {' / '.join(RELATION_TYPES)} 内")
    if out_of_range:
        print(f"[警告] {out_of_range} 个 weight / confidence 越界，已截断到合法区间")

    for chunk in batched(payload):
        session.run(
            """
            UNWIND $rows AS row
            MATCH (a:Person {name: row.source})
            MATCH (b:Person {name: row.target})
            MERGE (a)-[r:RELATED_TO]-(b)
            SET r.type = row.type, r.weight = row.weight,
                r.evidence = row.evidence, r.confidence = row.confidence
            """,
            rows=chunk,
        ).consume()
    print(f"[relation] 输入 {len(rows)} 行 → 去重后 {len(payload)} 条"
          f"（重复 {duplicates}，缺人物 {skipped_missing}，非法类型 {skipped_type}，空行 {skipped_empty}）")
    return len(payload)


def prepare_chapters(rows):
    """校验 chapters.csv 并整理成可写入的 payload；不合格直接退出。

    与写库分开：任何 build 数据有问题时，库里不该出现“导了一半”的状态。
    """
    payload = []
    seen = set()
    duplicated = []
    empty_title = []
    out_of_range = []
    for r in rows:
        no = to_int(r.get("no"))
        if no is None or not 1 <= no <= EXPECT_CHAPTERS:
            out_of_range.append(r.get("no"))
            continue
        if no in seen:
            duplicated.append(no)
            continue
        seen.add(no)
        title = (r.get("title") or "").strip()
        if not title:
            empty_title.append(no)
        payload.append({
            "no": no,
            "title": title,
            "chars": to_int(r.get("chars"), 0),
            "paragraphs": to_int(r.get("paragraphs"), 0),
        })

    problems = []
    if duplicated:
        problems.append(f"重复回目号：{sorted(duplicated)}")
    if out_of_range:
        problems.append(f"回目号不在 1—{EXPECT_CHAPTERS}：{out_of_range}")
    if empty_title:
        problems.append(f"标题为空：{sorted(empty_title)}（检查 split_chapters.py 的回目正则）")
    if len(payload) != EXPECT_CHAPTERS:
        problems.append(f"有效回目 {len(payload)} 条，应为 {EXPECT_CHAPTERS} 条")
    missing = sorted(set(range(1, EXPECT_CHAPTERS + 1)) - seen)
    if missing:
        problems.append(f"缺回目：{missing}")
    if problems:
        sys.exit("[错误] data/build/chapters.csv 不合格：\n  " + "\n  ".join(problems))
    return payload


def load_chapters(session, payload):
    """Chapter 全量导入：data/build/chapters.csv → 120 个节点，带回目标题。

    必须在 load_events 之前执行。事件只覆盖有事件的回目（本项目约 70 回），
    靠事件反推会漏掉其余回目，且 ON CREATE 只能写空标题。
    """
    for chunk in batched(payload):
        session.run(
            """
            UNWIND $rows AS row
            MERGE (c:Chapter {no: row.no})
            SET c.title = row.title, c.chars = row.chars, c.paragraphs = row.paragraphs
            """,
            rows=chunk,
        ).consume()
    print(f"[chapter] {len(payload)} 回，标题齐全")
    return len(payload)


def load_events(session, rows, valid_persons):
    """事件同时挂 Chapter（IN_CHAPTER）与 Place（OCCURRED_AT），并挂参与者。

    参与者只 MATCH 已存在的人物，绝不用 MERGE 现场造节点：
    否则一个错别字就会生成没有阵营、没有别名的“影子人物”，污染全库。
    """
    events = []
    missing = set()
    bad_chapter = 0

    for r in rows:
        chapter_no = to_int(r.get("chapter"))
        if chapter_no is not None and not 1 <= chapter_no <= 120:
            bad_chapter += 1
        participants = []
        for item in split_list(r.get("participants")):
            person, _, role = item.partition(":")
            person = person.strip()
            if not person:
                continue
            if person not in valid_persons:
                missing.add(person)
                continue
            participants.append({"name": person, "role": role.strip() or "参与"})
        events.append({
            "name": r["name"],
            "year": to_int(r.get("year")),
            "chapter": to_int(r.get("chapter")),
            "result": r.get("result") or "",
            "place": r.get("place") or "",
            "participants": participants,
        })
    if missing:
        sys.exit("[错误] events.csv 的参与者不在词典中（先跑 extract_mentions.py --validate）：\n  "
                 + "\n  ".join(sorted(missing)[:10]))

    if bad_chapter:
        print(f"[警告] {bad_chapter} 个事件的回目号不在 1—120 内，请核对 events.csv")

    for chunk in batched(events):
        session.run(
            """
            UNWIND $rows AS row
            MERGE (e:Event {name: row.name})
            SET e.year = row.year, e.chapter = row.chapter, e.result = row.result
            WITH e, row
            FOREACH (_ IN CASE WHEN row.chapter IS NULL THEN [] ELSE [1] END |
                MERGE (c:Chapter {no: row.chapter})
                MERGE (e)-[:IN_CHAPTER]->(c)
            )
            FOREACH (_ IN CASE WHEN row.place = '' THEN [] ELSE [1] END |
                MERGE (pl:Place {name: row.place})
                MERGE (e)-[:OCCURRED_AT]->(pl)
            )
            WITH e, row
            UNWIND (CASE WHEN size(row.participants) = 0 THEN [null] ELSE row.participants END) AS part
            OPTIONAL MATCH (p:Person {name: part.name})
            FOREACH (_ IN CASE WHEN p IS NULL THEN [] ELSE [1] END |
                MERGE (p)-[pr:PARTICIPATED_IN]->(e)
                SET pr.role = part.role
            )
            """,
            rows=chunk,
        ).consume()
    print(f"[event] {len(events)} 个事件")
    return len(events)


def prepare_appears_in(rows, valid_persons):
    """校验 mentions.csv 并整理成 payload；不合格直接退出，不写库。"""
    payload = []
    seen = set()
    unknown = set()
    bad_chapter = 0
    duplicates = 0
    negative = 0

    for r in rows:
        chapter = to_int(r.get("chapter"))
        person = (r.get("person") or "").strip()
        if not person:
            continue
        if chapter is None or not 1 <= chapter <= EXPECT_CHAPTERS:
            bad_chapter += 1
            continue
        if person not in valid_persons:
            unknown.add(person)
            continue
        if (chapter, person) in seen:
            duplicates += 1
            continue
        seen.add((chapter, person))
        count = to_int(r.get("count"), 0)
        if count < 0:
            count, negative = 0, negative + 1
        payload.append({"chapter": chapter, "person": person, "count": count})

    if unknown:
        sys.exit("[错误] mentions.csv 引用了 persons.csv 中不存在的人物：\n  "
                 + "、".join(sorted(unknown)))
    if bad_chapter:
        print(f"[警告] {bad_chapter} 行 mentions.csv 的回目号不在 1—{EXPECT_CHAPTERS} 内，已跳过")
    if duplicates:
        print(f"[警告] {duplicates} 行 mentions.csv 重复（同一回同一人），已合并")
    if negative:
        print(f"[警告] {negative} 行 count 为负，已按 0 处理")
    if not payload:
        sys.exit("[错误] mentions.csv 没有有效数据行，APPEARS_IN 会全部缺失")
    return payload


def load_appears_in(session, payload):
    """APPEARS_IN：人物在各回出现次数。

    mentions.csv 与 chapters.csv 都属于必需输入：缺失时直接失败，
    不再“跳过并返回 0”，否则人物出场回目数会全部变成 0，页面与算法都静默失真。
    """
    for chunk in batched(payload):
        session.run(
            """
            UNWIND $rows AS row
            MATCH (p:Person {name: row.person})
            MERGE (c:Chapter {no: row.chapter})
            MERGE (p)-[a:APPEARS_IN]->(c)
            SET a.count = row.count
            """,
            rows=chunk,
        ).consume()
    print(f"[appears_in] {len(payload)} 条出现记录")
    return len(payload)


# ---------------------------------------------------------------- 核对

CHECK_QUERY = """
MATCH (p:Person)
WITH count(p) AS persons
OPTIONAL MATCH (f:Faction)
WITH persons, count(f) AS factions
OPTIONAL MATCH (e:Event)
WITH persons, factions, count(e) AS events
OPTIONAL MATCH (c:Chapter)
WITH persons, factions, events, count(c) AS chapters
OPTIONAL MATCH ()-[r:RELATED_TO]->()
WITH persons, factions, events, chapters, count(r) AS relations
OPTIONAL MATCH (orphan:Person)
WHERE NOT (orphan)-[:RELATED_TO]-()
WITH persons, factions, events, chapters, relations, count(orphan) AS isolated
OPTIONAL MATCH (a:Person)-[:RELATED_TO]->(b:Person)
WHERE a.name > b.name
WITH persons, factions, events, chapters, relations, isolated, count(a) AS reversed
OPTIONAL MATCH (np:Person)
WHERE np.faction IS NULL OR np.faction = ''
WITH persons, factions, events, chapters, relations, isolated, reversed, count(np) AS no_faction
OPTIONAL MATCH (ee:Event)
WHERE NOT (ee)<-[:PARTICIPATED_IN]-()
WITH persons, factions, events, chapters, relations, isolated, reversed, no_faction,
     count(ee) AS empty_events
OPTIONAL MATCH (ct:Chapter)
WHERE ct.title IS NULL OR trim(ct.title) = ''
WITH persons, factions, events, chapters, relations, isolated, reversed, no_faction,
     empty_events, count(ct) AS chapters_without_title
OPTIONAL MATCH ()-[ai:APPEARS_IN]->()
RETURN persons, factions, events, chapters, relations, isolated,
       reversed, no_faction, empty_events, chapters_without_title,
       count(ai) AS appears_in
"""


def check(session):
    row = session.run(CHECK_QUERY).single()
    if row is None:
        print("[check] 数据库为空")
        return None
    if row["persons"] == 0:
        print("[check] 数据库为空（0 个 Person）")
        return dict(row)

    print("\n[check] 入库核对")
    print(f"  Person           {row['persons']}")
    print(f"  Faction          {row['factions']}")
    print(f"  Event            {row['events']}")
    print(f"  Chapter          {row['chapters']}")
    print(f"  RELATED_TO       {row['relations']}")
    print(f"  孤立人物         {row['isolated']}")
    print(f"  反向关系边       {row['reversed']}（应为 0，非 0 说明数据绕过了导入脚本）")
    print(f"  缺阵营人物       {row['no_faction']}")
    print(f"  无参与者事件     {row['empty_events']}")
    print(f"  APPEARS_IN       {row['appears_in']}")
    print(f"  空标题章节       {row['chapters_without_title']}（应为 0，非 0 说明没导入 chapters.csv）")
    return dict(row)


def reconcile(actual, expected):
    """CSV 预期行数与库内实际数量逐项对账；任何一项不符都让导入失败。

    只打印统计数字不够：旧的 main() 无论对账结果如何都返回 0，
    build_graph.py 与 CI 因此无法发现“少导了 50 回”这类问题。
    """
    print("\n[对账] CSV → Neo4j")
    items = [
        ("Person", "persons"),
        ("Faction", "factions"),
        ("Chapter", "chapters"),
        ("Event", "events"),
        ("RELATED_TO", "relations"),
        ("APPEARS_IN", "appears_in"),
    ]
    ok = True
    for label, key in items:
        exp = expected.get(key, 0)
        got = actual.get(key, 0)
        flag = "✓" if exp == got else "✗"
        if exp != got:
            ok = False
        print(f"  {flag} {label:<12} CSV {exp:>5} / 库 {got:>5}")

    if actual.get("chapters_without_title"):
        ok = False
        print(f"  ✗ 空标题章节   {actual['chapters_without_title']}（应为 0）")
    if actual.get("reversed"):
        print(f"  ! 反向关系边   {actual['reversed']}（应重建库，增量导入不会改方向）")
    if actual.get("no_faction"):
        print(f"  ! 缺阵营人物   {actual['no_faction']}")
    if actual.get("empty_events"):
        print(f"  ! 无参与者事件 {actual['empty_events']}")

    if ok:
        print("[对账] 通过")
    else:
        print("[对账] 未通过：库内数量与 CSV 不一致，退出码 1")
    return ok


# ---------------------------------------------------------------- 主流程

def main():
    parser = argparse.ArgumentParser(description="导入三国图数据到 Neo4j")
    parser.add_argument("--schema", action="store_true", help="只建约束与索引")
    parser.add_argument("--check", action="store_true", help="只做数量核对")
    args = parser.parse_args()

    driver = driver_from_env()
    try:
        with driver.session() as session:
            session.run("RETURN 1").consume()
            print("[连接] Neo4j OK")

            if args.check:
                result = check(session)
                if not result or not result["persons"]:
                    print("[check] 未通过：库为空或未导入，退出码 1")
                    return 1
                if result["chapters"] != EXPECT_CHAPTERS:
                    print(f"[check] 未通过：Chapter {result['chapters']} 回，应为 {EXPECT_CHAPTERS} 回"
                          "（重新执行 build_graph.py 导入 chapters.csv），退出码 1")
                    return 1
                if result["chapters_without_title"]:
                    print("[check] 未通过：存在空标题章节，请重新导入 chapters.csv，退出码 1")
                    return 1
                if not result["appears_in"]:
                    print("[check] 未通过：APPEARS_IN 为 0，请检查 data/build/mentions.csv，退出码 1")
                    return 1
                return 0

            if args.schema:
                apply_schema(session)
                return 0

            factions = read_csv("factions.csv")
            persons = read_csv("persons.csv")
            valid_persons = {r["name"] for r in persons if r.get("name")}
            faction_names = {f["name"] for f in factions if f.get("name")}

            # 先把全部输入读完并校验，再动库：
            # 缺文件或数据不合格时，库里不该出现“导了一半”的状态
            relation_rows = read_csv("relations.csv")
            event_rows = read_csv("events.csv")
            chapter_payload = prepare_chapters(read_build_csv("chapters.csv"))
            mention_payload = prepare_appears_in(read_build_csv("mentions.csv"), valid_persons)

            apply_schema(session)
            load_factions(session, factions)
            n_persons = load_persons(session, persons, faction_names)
            n_relations = load_relations(session, relation_rows, valid_persons)
            n_chapters = load_chapters(session, chapter_payload)
            n_events = load_events(session, event_rows, valid_persons)
            n_appears = load_appears_in(session, mention_payload)

            result = check(session)
            if not result:
                return 1

            expected = {
                "persons": n_persons,
                "factions": len(faction_names | {p.get("faction") or "群雄" for p in persons}),
                "chapters": n_chapters,
                "events": n_events,
                "relations": n_relations,
                "appears_in": n_appears,
            }
            return 0 if reconcile(result, expected) else 1
    finally:
        driver.close()


if __name__ == "__main__":
    sys.exit(main())
