"""重新生成 K12 物理知识点文档（含真实正文）。

背景：v1 的 prepare_physics_kb.py 用 kp["summary"] 作正文，但该数据集的 summary
字段 100% 为空，导致 1059 个 .md 全部只有标题、没有正文 —— 检索只能匹配标题，
LLM 拿不到任何公式，必然拒答。

本脚本改用数据集中真正有内容的字段：
  canonical_name / title  知识点名称
  aliases                 别名与公式表达式（如 "T=2π√(LC)"）
  annotations.learningObjectives / prerequisites / misconceptions
  textbooks[].chapter_path 教材出处

年级推断优先级：
  grades[0] -> textbooks[0].grade -> volume 含"选择性必修" 视为高三

输出：kb_physics_v2/{grade}_{name}.md + 同名 .meta.json
"""
from __future__ import annotations

import collections
import json
import os
import re

INPUT_FILES = [
    ("data/physics.json", "初中"),
    ("data/physics_high.json", "高中"),
]
OUTPUT_DIR = "kb_physics_v2"
SUBJECT = "物理"

# Windows 文件名非法字符
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _as_list(value) -> list[str]:
    """aliases 在数据集里是 JSON 字符串，也可能是普通字符串。"""
    if not value:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if v]
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return [str(v) for v in parsed if v]
            except json.JSONDecodeError:
                pass
        return [text]
    return []


def _annotation_values(annotations) -> dict[str, list[str]]:
    """把 annotations 里的 {field: {value: ...}} 摊平成 {field: [str, ...]}。"""
    if isinstance(annotations, str):
        try:
            annotations = json.loads(annotations)
        except json.JSONDecodeError:
            return {}
    if not isinstance(annotations, dict):
        return {}
    out: dict[str, list[str]] = {}
    for key, wrapped in annotations.items():
        value = wrapped.get("value") if isinstance(wrapped, dict) else wrapped
        if isinstance(value, str) and value:
            out[key] = [value]
        elif isinstance(value, list):
            items = [str(v) for v in value if v]
            if items:
                out[key] = items
    return out


def infer_grade(kp: dict) -> str:
    """按 grades -> textbooks[].grade -> volume 推断年级。"""
    for grade in _as_list(kp.get("grades")):
        if grade:
            return grade
    for tb in kp.get("textbooks") or []:
        if tb.get("grade"):
            return str(tb["grade"])
    for tb in kp.get("textbooks") or []:
        volume = str(tb.get("volume") or "")
        if "选择性必修" in volume:
            # 人教版高中物理选择性必修第一/二/三册对应高三
            return "高三"
        if "必修" in volume:
            return "高一"
    return ""


def build_body(kp: dict) -> str:
    """组装带实质内容的知识点正文。"""
    name = kp.get("canonical_name") or kp.get("title") or "未命名知识点"
    parts: list[str] = [f"# {name}"]

    aliases = _as_list(kp.get("aliases"))
    if aliases:
        parts.append("**别名 / 表达式**：" + "、".join(aliases))

    annotations = _annotation_values(kp.get("annotations"))
    objectives = annotations.get("learningObjectives")
    if objectives:
        parts.append("**学习目标**：\n" + "\n".join(f"- {v}" for v in objectives))

    prerequisites = annotations.get("prerequisites")
    if prerequisites:
        parts.append("**先修知识**：" + "、".join(prerequisites))

    misconceptions = annotations.get("misconceptions")
    if misconceptions:
        parts.append("**常见误区**：\n" + "\n".join(f"- {v}" for v in misconceptions))

    textbooks = kp.get("textbooks") or []
    if textbooks and textbooks[0].get("chapter_path"):
        tb = textbooks[0]
        source = " > ".join([str(tb.get("textbook_title") or "")] + [str(c) for c in tb["chapter_path"]])
        parts.append("**教材出处**：" + source.strip(" >"))

    return "\n\n".join(parts)


def safe_filename(text: str) -> str:
    cleaned = _ILLEGAL.sub("_", text).strip().rstrip(".")
    return cleaned[:120] or "未命名"


def main() -> None:
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    counter: collections.Counter[str] = collections.Counter()
    skipped: list[str] = []
    used_names: set[str] = set()
    written = 0

    for path, band in INPUT_FILES:
        if not os.path.exists(path):
            print(f"⚠️ 找不到 {path}，跳过")
            continue
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        points = data.get("knowledge_points") or []
        print(f"[{band}] {path} 读取 {len(points)} 条")

        for kp in points:
            grade = infer_grade(kp)
            if not grade:
                skipped.append(kp.get("canonical_name") or kp.get("title") or "<无名>")
                continue

            body = build_body(kp)
            base = f"{grade}_{safe_filename(kp.get('canonical_name') or kp.get('title') or '未命名')}"

            # 同名去重：追加 _2 / _3 ...
            final, seq = base, 1
            while final in used_names:
                seq += 1
                final = f"{base}_{seq}"
            used_names.add(final)

            with open(os.path.join(OUTPUT_DIR, f"{final}.md"), "w", encoding="utf-8") as fh:
                fh.write(body)
            with open(os.path.join(OUTPUT_DIR, f"{final}.meta.json"), "w", encoding="utf-8") as fh:
                json.dump({"grade": grade, "subject": SUBJECT}, fh, ensure_ascii=False)

            counter[grade] += 1
            written += 1

    print(f"\n✅ 生成 {written} 个文档 -> {os.path.abspath(OUTPUT_DIR)}")
    print("年级分布:")
    for grade, count in sorted(counter.items()):
        print(f"  {grade:<5} {count:>5}")
    if skipped:
        print(f"\n⚠️ 无法推断年级、已跳过 {len(skipped)} 条：{skipped[:5]}")

    # 抽查正文长度，确保不再是空壳
    lengths = []
    for name in os.listdir(OUTPUT_DIR):
        if name.endswith(".md"):
            lengths.append(os.path.getsize(os.path.join(OUTPUT_DIR, name)))
    if lengths:
        print(f"\n正文体积：最小 {min(lengths)}B / 中位 {sorted(lengths)[len(lengths)//2]}B / 最大 {max(lengths)}B")


if __name__ == "__main__":
    main()
