"""创建或提升最高管理员（本地 CLI）。

用法：
  python mvp/create_admin.py <用户名> <密码>
  python mvp/create_admin.py <用户名>          # 交互式输入密码

说明：
- 这是唯一可以绕过权限校验的入口——因为创建「第一个」超管时还没有操作者。
- 仅供本地执行，不在任何界面暴露，避免被用于提权。
- 若用户名已存在，会把它提升为超管并重置密码。
"""
from __future__ import annotations

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auth  # noqa: E402


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: python mvp/create_admin.py <用户名> [密码]")
        return 1

    username = sys.argv[1].strip()
    if len(sys.argv) >= 3:
        password = sys.argv[2]
    else:
        password = getpass.getpass("密码: ")
        if password != getpass.getpass("再次输入确认: "):
            print("两次输入不一致，已取消。")
            return 1

    try:
        uid = auth.bootstrap_super_admin(username, password)
    except auth.AuthError as exc:
        print(f"失败：{exc}")
        return 1

    print(f"已就绪：最高管理员「{username}」 (id={uid})")
    print("现在可以用该账号登录 http://localhost:8501 ，侧边栏会出现「用户管理」视图。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
