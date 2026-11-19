# -*- coding: utf-8 -*-
"""探测 Streamlit 工具栏的真实 testid，并截取一次完整问答（验证公式在窄屏是否溢出）。"""
from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "http://localhost:8501"
OUT = Path("screenshots")
OUT.mkdir(exist_ok=True)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 375, "height": 812}, device_scale_factor=2)
        page.goto(URL, wait_until="load", timeout=60000)
        page.wait_for_timeout(3500)

        page.get_by_label("用户名").first.fill("admin")
        page.get_by_label("密码").first.fill("admin12345")
        page.get_by_role("button", name="登录").first.click()
        page.wait_for_timeout(6000)

        # 列出所有含 testid 的元素（只看顶部区域）
        ids = page.evaluate(
            """() => {
                const out = [];
                document.querySelectorAll('[data-testid]').forEach(el => {
                    const r = el.getBoundingClientRect();
                    if (r.top < 120) out.push({id: el.getAttribute('data-testid'), top: Math.round(r.top)});
                });
                return out;
            }"""
        )
        print("顶部区域 data-testid：")
        for item in ids:
            print(f"  {item['id']}  (top={item['top']})")

        # 发一条消息
        chat = page.locator('[data-testid="stChatInput"] textarea')
        if chat.count() == 0:
            chat = page.locator("textarea").last
        chat.fill("一个物体以 10 m/s 的速度匀速运动 3 秒，求它通过的路程。")
        chat.press("Enter")
        print("已发送题目，等待回答…")
        page.wait_for_timeout(28000)

        page.screenshot(path=str(OUT / "03-answer-375.png"), full_page=True)
        print("已截图：回答页（整页）")

        # 检查公式是否横向溢出
        overflow = page.evaluate(
            """() => {
                const bad = [];
                document.querySelectorAll('.katex-display, .katex').forEach(el => {
                    if (el.scrollWidth > el.clientWidth + 2) {
                        bad.push({text: el.innerText.slice(0, 40), sw: el.scrollWidth, cw: el.clientWidth});
                    }
                });
                return {page_sw: document.documentElement.scrollWidth,
                        page_cw: document.documentElement.clientWidth,
                        bad: bad.slice(0, 5)};
            }"""
        )
        print(f"页面宽度：scroll={overflow['page_sw']} client={overflow['page_cw']}")
        print("横向溢出：", overflow["page_sw"] > overflow["page_cw"])
        print("公式溢出条目：", overflow["bad"] if overflow["bad"] else "无")

        browser.close()


if __name__ == "__main__":
    main()
