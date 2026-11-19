# -*- coding: utf-8 -*-
"""用 Playwright + 系统 Chrome 截取移动端（375px）视图，检查排版问题。"""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "http://localhost:8501"
OUT = Path("screenshots")
OUT.mkdir(exist_ok=True)

MOBILE = {"width": 375, "height": 812}  # iPhone X 逻辑分辨率


def main() -> int:
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", headless=True)
        except Exception as exc:
            print(f"启动 Chrome 失败：{exc}")
            return 1

        page = browser.new_page(viewport=MOBILE, device_scale_factor=2)
        page.goto(URL, wait_until="load", timeout=60000)
        page.wait_for_timeout(4000)

        page.screenshot(path=str(OUT / "01-login-375.png"), full_page=False)
        print("已截图：登录页")

        # 探测输入框
        inputs = page.locator("input").all()
        print(f"页面 input 数量：{len(inputs)}")
        for i, el in enumerate(inputs[:6]):
            try:
                print(f"  [{i}] aria-label={el.get_attribute('aria-label')!r} type={el.get_attribute('type')!r}")
            except Exception:
                pass

        # 尝试登录
        try:
            page.get_by_label("用户名").first.fill("admin")
            page.get_by_label("密码").first.fill("admin12345")
            page.get_by_role("button", name="登录").first.click()
            page.wait_for_timeout(6000)
            page.screenshot(path=str(OUT / "02-chat-375.png"), full_page=False)
            print("已截图：登录后聊天页")

            overflow = page.evaluate(
                "() => ({sw: document.documentElement.scrollWidth,"
                " cw: document.documentElement.clientWidth})"
            )
            print(f"横向尺寸：scrollWidth={overflow['sw']} clientWidth={overflow['cw']}")
            print("是否横向溢出：", overflow["sw"] > overflow["cw"])

            # 查找输入框位置（应在底部）
            chat_input = page.locator('[data-testid="stChatInput"]')
            if chat_input.count():
                box = chat_input.first.bounding_box()
                print(f"聊天输入框位置：y={box['y']:.0f}, height={box['height']:.0f}, 视口高={MOBILE['height']}")
                print("是否贴近底部：", box["y"] + box["height"] > MOBILE["height"] - 120)
            else:
                print("未找到 stChatInput")
        except Exception as exc:
            print(f"登录或交互失败：{exc}")
            page.screenshot(path=str(OUT / "02-error-375.png"), full_page=False)

        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
