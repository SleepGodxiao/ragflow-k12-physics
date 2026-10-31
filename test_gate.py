"""K12 年级/学科门控本地验证脚本（独立运行，不修改任何业务代码）。

覆盖场景：
  1. 传入 grade="八年级"                     -> 生成 manual filter，并打印折算出的 doc_ids
  2. 不传 grade                               -> 门控返回 None（走通用不过滤）
  3. 传入知识库中不存在的 grade="高三"        -> 折算为空结果 ["-999"]
  4. 附加：未传 grade 但配置 default_grade    -> 三级回退生效

运行方式（在项目根目录，使用项目虚拟环境）：
  Windows:   .\\.venv\\Scripts\\python.exe test_gate.py
  通用:      export PYTHONPATH=$(pwd) && python test_gate.py
  uv:        uv run python test_gate.py

说明：
  - 脚本把 kb_ids 传空列表，触发 apply_meta_data_filter 的 in-memory 元数据回退，
    因此无需连接 MySQL/ES/Infinity 即可验证「元数据 -> doc_ids」的折算逻辑。
  - FAKE_METAS 的结构与 DocMetadataService.get_flatted_meta_by_kbs 的返回值一致。
"""

import asyncio

from api.db.services.dialog_service import _build_subject_grade_gate
from common.metadata_utils import apply_meta_data_filter

# 模拟知识库中已入库的文档元数据：{field: {value: [doc_ids]}}
FAKE_METAS = {
    "grade": {
        "八年级": ["doc_phy_g8_01", "doc_phy_g8_02"],
        "九年级": ["doc_phy_g9_01"],
    },
    "subject": {
        "物理": ["doc_phy_g8_01", "doc_phy_g8_02", "doc_phy_g9_01"],
    },
}

EMPTY_SENTINEL = ["-999"]


async def _resolve_doc_ids(gate):
    """把 gate 用 in-memory 元数据折算成 doc_ids（kb_ids=[] 走内存回退，无需 DB/ES）。"""
    return await apply_meta_data_filter(
        gate,
        FAKE_METAS,
        "",       # question
        None,     # chat_mdl
        None,     # base_doc_ids
        kb_ids=[],
        metas_loader=lambda: FAKE_METAS,
    )


def scenario_1():
    print("=" * 64)
    print("场景1：传入 grade='八年级'、subject='物理'")
    gate = _build_subject_grade_gate({"grade": "八年级", "subject": "物理"})
    print("  _build_subject_grade_gate ->", gate)
    assert gate is not None, "应生成门控 filter"
    assert gate["method"] == "manual" and gate["logic"] == "and"
    assert {"op": "=", "key": "grade", "value": "八年级"} in gate["manual"]
    assert {"op": "=", "key": "subject", "value": "物理"} in gate["manual"]
    doc_ids = asyncio.run(_resolve_doc_ids(gate))
    print("  折算出的 doc_ids          ->", doc_ids)
    assert set(doc_ids) == {"doc_phy_g8_01", "doc_phy_g8_02"}, doc_ids
    print("  PASS")


def scenario_2():
    print("=" * 64)
    print("场景2：不传 grade（通用问题）")
    gate = _build_subject_grade_gate({})
    print("  _build_subject_grade_gate ->", gate)
    assert gate is None, "无年级时应返回 None，走通用不过滤"
    print("  PASS（门控关闭，检索使用通用逻辑）")


def scenario_3():
    print("=" * 64)
    print("场景3：传入 grade='高三'（知识库中不存在）")
    gate = _build_subject_grade_gate({"grade": "高三"})
    print("  _build_subject_grade_gate ->", gate)
    assert gate is not None, "有年级就应生成门控"
    doc_ids = asyncio.run(_resolve_doc_ids(gate))
    print("  折算出的 doc_ids          ->", doc_ids)
    assert doc_ids == EMPTY_SENTINEL, doc_ids
    print("  PASS（空结果哨兵，检索将命中 0 条）")


def scenario_4():
    print("=" * 64)
    print("场景4（附加）：未传 grade，但配置 default_grade='八年级'")
    gate = _build_subject_grade_gate({"default_grade": "八年级"})
    print("  _build_subject_grade_gate ->", gate)
    assert gate is not None and gate["manual"][0]["value"] == "八年级"
    doc_ids = asyncio.run(_resolve_doc_ids(gate))
    print("  折算出的 doc_ids          ->", doc_ids)
    assert set(doc_ids) == {"doc_phy_g8_01", "doc_phy_g8_02"}, doc_ids
    print("  PASS（三级回退：grade > default_grade > 不过滤）")


if __name__ == "__main__":
    scenario_1()
    scenario_2()
    scenario_3()
    scenario_4()
    print("=" * 64)
    print("全部场景通过")
