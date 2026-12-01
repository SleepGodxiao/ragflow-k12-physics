# -*- coding: utf-8 -*-
"""教材解析试跑 · 第 2 步：正文质量抽查（只读）。

重点看三件事：
  1. 段落是否完整（有没有被拦腰截断）
  2. 公式是否完整（分式、根号、上下标）
  3. 例题 / 实验 / 公式段 能否用关键词识别
"""
from __future__ import annotations

import re
from pathlib import Path

import pymupdf

PDF = Path(r"E:\物理教材pdf\【人教版】八年级下册物理电子课本.pdf")
OFFSET = 5  # 印刷页 + 5 = PDF 页（索引从 0 开始时要再 -1）

# 抽查：第2节 液体的压强（印刷页 45-51）
TARGET_PRINT_PAGES = range(45, 52)


def main() -> None:
    doc = pymupdf.open(str(PDF))

    print("=" * 70)
    print("① 正文原文抽查：§9.2 液体的压强（印刷页 45-51）")
    print("=" * 70)
    full_text = []
    for p in TARGET_PRINT_PAGES:
        idx = p + OFFSET - 1
        if idx >= len(doc):
            continue
        t = doc[idx].get_text()
        full_text.append(t)
        print(f"\n--- PDF 第 {idx+1} 页（印刷页 {p}）---")
        # 去掉页脚页眉后再展示
        print(t[:900])

    joined = "\n".join(full_text)

    print("\n" + "=" * 70)
    print("② 内容结构识别")
    print("=" * 70)
    checks = {
        "例题": len(re.findall(r"例题|【例】|例\s*\d", joined)),
        "解/解答": len(re.findall(r"^\s*解\s", joined, re.M)),
        "实验/探究": len(re.findall(r"实验|探究", joined)),
        "公式行(含=)": len(re.findall(r"[=＝]", joined)),
        "小标题(数字编号)": len(re.findall(r"^\s*\d+\s*[\.．]\s*\S", joined, re.M)),
        "思考与讨论": len(re.findall(r"思考|讨论|想想", joined)),
        "科学世界/拓展": len(re.findall(r"科学世界|拓展|STS", joined)),
    }
    for k, v in checks.items():
        print(f"  {k}: {v}")

    print("\n" + "=" * 70)
    print("③ 公式完整性抽查（找可疑的截断）")
    print("=" * 70)
    suspicious = []
    for line in joined.split("\n"):
        s = line.strip()
        if not s or "=" not in s and "＝" not in s:
            continue
        # 可疑：等号右边只有一个字母（通常是分式被截断）
        if re.search(r"[=＝]\s*[A-Za-zρμη]\s*$", s):
            suspicious.append(s)
        # 可疑：以"可得"结尾，后面没了
        if re.search(r"可得\s*$", s):
            suspicious.append(s)

    if suspicious:
        print(f"  可疑行 {len(suspicious)} 条：")
        for s in suspicious[:12]:
            print(f"    {s[:70]}")
    else:
        print("  未发现明显截断")

    print("\n" + "=" * 70)
    print("④ 分式/根号符号检测")
    print("=" * 70)
    # PDF 提取时分式通常表现为：两行数字/字母，或者缺失 /
    has_frac_bar = len(re.findall(r"[—–－]{2,}", joined))
    has_sqrt = "√" in joined
    has_rho = "ρ" in joined
    has_eta = "η" in joined
    print(f"  含横线（可能是分式分数线）: {has_frac_bar}")
    print(f"  含根号 √: {has_sqrt}")
    print(f"  含希腊字母 ρ: {has_rho}")
    print(f"  含希腊字母 η: {has_eta}")

    # 页面中公式区域的文本密度（分式通常是图片或矢量）
    print("\n" + "=" * 70)
    print("⑤ 页面元素统计（判断公式是文本还是图片）")
    print("=" * 70)
    for p in [45, 46, 47]:
        idx = p + OFFSET - 1
        page = doc[idx]
        print(f"  印刷页 {p}（PDF 第 {idx+1} 页）: "
              f"文本块={len(page.get_text('blocks'))}, "
              f"图片={len(page.get_images())}, "
              f"矢量绘图={len(page.get_drawings())}")

    doc.close()


if __name__ == "__main__":
    main()
