"""K12 年级/学科门控单测：直接测 RAGFlow 源码里的 _build_subject_grade_gate。

为什么不用 import
  `api.db.services` 会连带导入 peewee / werkzeug / Quart 等一整套后端依赖，
  为了测一个纯 dict 构造函数而拉起整套环境不划算。

做法
  用 ast 从 `api/db/services/dialog_service.py` 中**提取该函数的真实源码**，
  在隔离命名空间里 exec 后调用。测的仍是仓库里的真实实现，改了源码这测试会跟着变。

覆盖场景：
  1. 传 grade + subject        -> 生成 manual filter，两个条件都在
  2. 什么都不传                -> 返回 None（通用不过滤）
  3. 只传 grade                -> 只带 grade 一个条件
  4. 只传 default_grade        -> 三级回退生效
  5. grade 与 default_grade 并存 -> grade 优先

运行：python test_gate.py
"""
from __future__ import annotations

import ast
from pathlib import Path

SRC_PATH = Path("api/db/services/dialog_service.py")
FUNC_NAME = "_build_subject_grade_gate"

passed, failed = 0, 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


def load_gate_fn():
    """从源码中提取 _build_subject_grade_gate 并 exec 到隔离命名空间。"""
    src = SRC_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src)
    node = next(
        (n for n in tree.body
         if isinstance(n, ast.FunctionDef) and n.name == FUNC_NAME),
        None,
    )
    if node is None:
        raise SystemExit(f"在 {SRC_PATH} 中找不到 {FUNC_NAME}")
    code = ast.get_source_segment(src, node)
    ns: dict = {}
    exec(compile(code, str(SRC_PATH), "exec"), ns)
    return ns[FUNC_NAME], code


def main() -> int:
    fn, code = load_gate_fn()
    print("=" * 64)
    print(f"已从 {SRC_PATH} 提取 {FUNC_NAME}（{len(code.splitlines())} 行源码）")
    print("=" * 64)

    # 场景 1
    gate = fn({"grade": "八年级", "subject": "物理"})
    print("\n场景1：grade + subject")
    print("  ->", gate)
    check("生成了门控", gate is not None)
    check("method=manual", gate and gate["method"] == "manual")
    check("logic=and", gate and gate["logic"] == "and")
    check("含 grade 条件",
          gate and {"op": "=", "key": "grade", "value": "八年级"} in gate["manual"])
    check("含 subject 条件",
          gate and {"op": "=", "key": "subject", "value": "物理"} in gate["manual"])

    # 场景 2
    gate = fn({})
    print("\n场景2：什么都不传")
    print("  ->", gate)
    check("返回 None（通用不过滤）", gate is None)

    # 场景 3
    gate = fn({"grade": "高三"})
    print("\n场景3：只传 grade")
    print("  ->", gate)
    check("生成了门控", gate is not None)
    check("只有 1 个条件", gate is not None and len(gate["manual"]) == 1)
    check("条件值是高三",
          gate and gate["manual"][0]["value"] == "高三")

    # 场景 4
    gate = fn({"default_grade": "八年级"})
    print("\n场景4：只传 default_grade")
    print("  ->", gate)
    check("三级回退到 default_grade",
          gate is not None and gate["manual"][0]["value"] == "八年级")

    # 场景 5
    gate = fn({"grade": "九年级", "default_grade": "八年级"})
    print("\n场景5：grade 与 default_grade 并存")
    print("  ->", gate)
    check("grade 优先于 default_grade",
          gate is not None and gate["manual"][0]["value"] == "九年级")

    # 边界：空白字符
    gate = fn({"grade": "  "})
    print("\n场景6：grade 为空白")
    print("  ->", gate)
    check("空白 grade 视为未设置", gate is None)

    print("\n" + "=" * 64)
    print(f"结果：{passed} 通过 / {failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
