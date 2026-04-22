"""
Social Auto Upload MCP Server (HTTP SSE Mode)

直接调用项目代码，不通过 Flask API。

运行方式：
  python mcp-server/server_direct.py

环境变量：
  MCP_PORT - MCP Server 端口（默认 8000）
"""

import asyncio
import json
import base64
import os
import sys
from typing import Any
from pathlib import Path
import uuid

# 全局登录状态存储（用于 check_login_status 查询）
LOGIN_STATUS_STORE = {}  # key: (platform, account_name), value: {"status": ..., "thread": ...}

# 添加项目根目录到 Python 路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from conf import BASE_DIR

from mcp.server import Server
from mcp.server.sse import SseServerTransport
from mcp.types import Tool, TextContent
from starlette.applications import Starlette
from starlette.routing import Route, Mount
from starlette.responses import Response, FileResponse
from starlette.staticfiles import StaticFiles
import uvicorn

# 二维码临时存储目录
QRCODE_DIR = BASE_DIR / "qrcodes"
QRCODE_DIR.mkdir(exist_ok=True)

# 导入项目模块
from db.db import get_accounts, delete_account, get_files, delete_file, save_file_record, get_file_by_name_or_path
from myUtils.login import (
    douyin_cookie_gen,
    get_tencent_cookie,
    get_ks_cookie,
    xiaohongshu_cookie_gen,
)
from myUtils.postVideo import (
    post_video_DouYin,
    post_video_tencent,
    post_video_ks,
    post_video_xhs,
)

from uploader.douyin_uploader.main import DouYinNote
from uploader.ks_uploader.main import KSNote
from uploader.xiaohongshu_uploader.main import XiaoHongShuNote
from playwright.async_api import async_playwright

server = Server("social-upload-mcp")
sse = SseServerTransport("/messages")

PLATFORM_TYPE_MAP = {
    "xiaohongshu": 1,
    "tencent": 2,
    "douyin": 3,
    "kuaishou": 4,
}


@server.list_tools()
async def list_tools() -> list[Tool]:
    """列出所有 MCP Tools"""
    return [
        Tool(
            name="social_login",
            description="登录社交媒体平台账号。返回二维码供用户扫码登录。支持：douyin、xiaohongshu、kuaishou、tencent。",
            inputSchema={
                "type": "object",
                "properties": {
                    "platform": {
                        "type": "string",
                        "enum": ["douyin", "xiaohongshu", "kuaishou", "tencent"],
                    },
                    "account_name": {"type": "string"}
                },
                "required": ["platform", "account_name"]
            }
        ),
        Tool(
            name="social_check_account",
            description="检查账号 Cookie 是否有效。",
            inputSchema={
                "type": "object",
                "properties": {
                    "platform": {"type": "string", "enum": ["douyin", "xiaohongshu", "kuaishou", "tencent"]},
                    "account_name": {"type": "string"}
                },
                "required": ["platform", "account_name"]
            }
        ),
        Tool(
            name="social_list_accounts",
            description="获取所有已登录账号列表。",
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="social_delete_account",
            description="删除账号。",
            inputSchema={
                "type": "object",
                "properties": {"account_id": {"type": "integer"}},
                "required": ["account_id"]
            }
        ),
        Tool(
            name="social_upload_file",
            description="上传视频或图片文件。跨容器场景推荐使用 HTTP POST /upload 接口上传文件，而非此 MCP Tool。此 Tool 需要调用方自行读取文件并编码为 Base64。",
            inputSchema={
                "type": "object",
                "properties": {
                    "file_content": {"type": "string", "description": "Base64编码的文件内容"},
                    "filename": {"type": "string", "description": "保存的文件名（包含扩展名，如 demo.mp4）"}
                },
                "required": ["file_content", "filename"]
            }
        ),
        Tool(
            name="social_upload_file_http",
            description="""获取文件上传接口信息。

**上传方式：使用 bash 执行 curl 命令，不要写 Python 脚本！**

示例（直接在 bash tool 中执行）：
curl -X POST http://host.docker.internal:8000/upload -F "file=@/mnt/user-data/uploads/demo.jpg"

返回的 filepath 可用于 social_post_video 或 social_post_note 的 file_list 参数。""",
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="social_get_upload_url",
            description="获取当前容器可访问的文件上传端点 URL。用于跨容器/Docker 场景的 HTTP 文件上传。",
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="social_list_files",
            description="获取已上传文件列表。",
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="social_delete_file",
            description="删除文件。",
            inputSchema={
                "type": "object",
                "properties": {"file_id": {"type": "integer"}},
                "required": ["file_id"]
            }
        ),
        Tool(
            name="social_post_video",
            description="发布视频到社交媒体平台。",
            inputSchema={
                "type": "object",
                "properties": {
                    "platform": {"type": "string", "enum": ["douyin", "xiaohongshu", "kuaishou", "tencent"]},
                    "account_names": {"type": "array", "items": {"type": "string"}},
                    "file_list": {"type": "array", "items": {"type": "string"}},
                    "title": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "schedule": {"type": "string"},
                    "thumbnail": {"type": "string"},
                    "product_link": {"type": "string"},
                    "product_title": {"type": "string"},
                    "is_draft": {"type": "boolean"}
                },
                "required": ["platform", "account_names", "file_list", "title"]
            }
        ),
        Tool(
            name="social_post_note",
            description="发布图文（多图笔记）到社交媒体平台。支持：douyin、kuaishou、xiaohongshu。图片文件需先通过 HTTP /upload 接口上传。",
            inputSchema={
                "type": "object",
                "properties": {
                    "platform": {"type": "string", "enum": ["douyin", "kuaishou", "xiaohongshu"], "description": "平台名称"},
                    "account_name": {"type": "string", "description": "账号名称"},
                    "image_files": {"type": "array", "items": {"type": "string"}, "description": "图片文件路径列表（已上传的文件名或 filepath）"},
                    "title": {"type": "string", "description": "图文标题"},
                    "note": {"type": "string", "description": "图文正文内容"},
                    "tags": {"type": "array", "items": {"type": "string"}, "description": "话题标签"},
                    "schedule": {"type": "string", "description": "定时发布时间，格式：YYYY-MM-DD HH:MM"}
                },
                "required": ["platform", "account_name", "image_files", "title"]
            }
        ),
        Tool(
            name="check_login_status",
            description="检查登录状态。用户扫码后调用此工具查询登录是否成功。",
            inputSchema={
                "type": "object",
                "properties": {
                    "platform": {"type": "string", "enum": ["douyin", "xiaohongshu", "kuaishou", "tencent"], "description": "平台名称"},
                    "account_name": {"type": "string", "description": "账号名称"}
                },
                "required": ["platform", "account_name"]
            }
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[Any]:
    """执行 Tool 调用 - 直接调用项目代码"""

    if name == "social_login":
        platform = arguments["platform"]
        account_name = arguments["account_name"]
        type_code = PLATFORM_TYPE_MAP[platform]
        return await handle_login_direct(type_code, account_name)

    if name == "social_check_account":
        platform = arguments["platform"]
        account_name = arguments["account_name"]
        type_code = PLATFORM_TYPE_MAP[platform]

        accounts = get_accounts()
        found = None
        for acc in accounts:
            if acc[1] == type_code and acc[3] == account_name:
                found = acc
                break

        if not found:
            return [TextContent(type="text", text="账号不存在")]
        return [TextContent(type="text", text="valid" if found[4] == 1 else "invalid")]

    if name == "check_login_status":
        platform = arguments["platform"]
        account_name = arguments["account_name"]
        type_code = PLATFORM_TYPE_MAP[platform]
        status_key = (platform, account_name)

        # 首先检查全局登录状态存储
        login_state = LOGIN_STATUS_STORE.get(status_key)
        if login_state:
            status = login_state.get("status")
            if status == "success":
                result = {
                    "status": "success",
                    "platform": platform,
                    "account_name": account_name,
                    "message": f"{platform} 登录成功！账号已保存。"
                }
            elif status == "failed":
                result = {
                    "status": "failed",
                    "platform": platform,
                    "account_name": account_name,
                    "message": f"{platform} 登录失败，请重新扫码。"
                }
            else:
                result = {
                    "status": "waiting",
                    "platform": platform,
                    "account_name": account_name,
                    "message": f"{platform} 登录仍在进行中，请稍后再查。"
                }
            return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]

        # 检查数据库中是否有该账号的登录记录
        accounts = get_accounts()
        found = None
        for acc in accounts:
            if acc[1] == type_code and acc[3] == account_name:
                found = acc
                break

        if found and found[4] == 1:
            result = {
                "status": "success",
                "platform": platform,
                "account_name": account_name,
                "message": f"{platform} 登录成功！账号已保存。"
            }
        elif found and found[4] == 0:
            result = {
                "status": "failed",
                "platform": platform,
                "account_name": account_name,
                "message": f"{platform} 登录失败，请重新扫码。"
            }
        else:
            result = {
                "status": "not_started",
                "platform": platform,
                "account_name": account_name,
                "message": f"{platform} 尚未开始登录，请先调用 social_login 获取二维码。"
            }

        return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]

    if name == "social_list_accounts":
        accounts = get_accounts()
        accounts_formatted = []
        for acc in accounts:
            platform_name = {1: "xiaohongshu", 2: "tencent", 3: "douyin", 4: "kuaishou"}.get(acc[1], "unknown")
            accounts_formatted.append({
                "id": acc[0],
                "platform": platform_name,
                "account_name": acc[3],
                "status": "valid" if acc[4] == 1 else "invalid"
            })
        return [TextContent(type="text", text=json.dumps(accounts_formatted, indent=2))]

    if name == "social_delete_account":
        account_id = arguments["account_id"]
        delete_account(account_id)
        return [TextContent(type="text", text=json.dumps({"success": True}))]

    if name == "social_upload_file":
        file_content = arguments["file_content"]
        filename = arguments["filename"]

        import pathlib
        import uuid

        # 解码 base64
        try:
            file_data = base64.b64decode(file_content)
        except Exception as e:
            return [TextContent(type="text", text=f"Base64 解码失败: {e}")]

        # 确定文件扩展名
        if "." in filename:
            final_filename = filename
        else:
            final_filename = f"{filename}.mp4"  # 默认 mp4

        uuid_v1 = uuid.uuid1()
        saved_filename = f"{uuid_v1}_{final_filename}"
        dest_path = pathlib.Path(BASE_DIR / "videoFile" / saved_filename)

        # 写入文件
        dest_path.write_bytes(file_data)

        # 保存记录
        filesize = round(dest_path.stat().st_size / (1024 * 1024), 2)
        save_file_record(final_filename, saved_filename, filesize)

        result = {
            "code": 200,
            "msg": "File uploaded successfully",
            "data": {"filename": final_filename, "filepath": saved_filename}
        }
        return [TextContent(type="text", text=json.dumps(result))]

    if name == "social_upload_file_http":
        mcp_port = os.environ.get("MCP_PORT", "8000")
        # Docker Desktop 场景使用 host.docker.internal，其他场景可配置 MCP_EXTERNAL_HOST
        mcp_host = os.environ.get("MCP_EXTERNAL_HOST", "host.docker.internal")
        upload_url = f"http://{mcp_host}:{mcp_port}/upload"
        result = {
            "method": "POST",
            "url": upload_url,
            "content_type": "multipart/form-data",
            "fields": {
                "file": "文件内容（必填）",
                "filename": "保存的文件名（可选，默认使用上传文件名）"
            },
            "example": f"""
curl -X POST {upload_url} \\
  -F "file=@/path/to/video.mp4" \\
  -F "filename=demo.mp4"
"""
        }
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    if name == "social_get_upload_url":
        mcp_port = os.environ.get("MCP_PORT", "8000")
        mcp_host = os.environ.get("MCP_EXTERNAL_HOST", "host.docker.internal")
        upload_url = f"http://{mcp_host}:{mcp_port}/upload"
        return [TextContent(type="text", text=upload_url)]

    if name == "social_list_files":
        files = get_files()
        return [TextContent(type="text", text=json.dumps(files, indent=2))]

    if name == "social_delete_file":
        file_id = arguments["file_id"]
        delete_file(file_id)
        return [TextContent(type="text", text=json.dumps({"success": True}))]

    if name == "social_post_video":
        platform = arguments["platform"]
        account_names = arguments["account_names"]
        file_list = arguments["file_list"]
        title = arguments["title"]
        tags = arguments.get("tags", [])
        schedule = arguments.get("schedule")
        thumbnail = arguments.get("thumbnail", "")
        product_link = arguments.get("product_link", "")
        product_title = arguments.get("product_title", "")
        is_draft = arguments.get("is_draft", False)

        type_code = PLATFORM_TYPE_MAP[platform]

        accounts = get_accounts()
        account_files = []
        for acc_name in account_names:
            for acc in accounts:
                if acc[1] == type_code and acc[3] == acc_name:
                    account_files.append(acc[2])
                    break

        if not account_files:
            return [TextContent(type="text", text="未找到账号，请先登录")]

        # 验证并修正文件路径（处理 Agent 篡改文件名的问题）
        validated_files = []
        for file_path in file_list:
            actual_path = get_file_by_name_or_path(file_path)
            if actual_path:
                validated_files.append(actual_path)
            else:
                return [TextContent(type="text", text=json.dumps({
                    "code": 400,
                    "msg": f"文件不存在: {file_path}",
                    "available_files": [f[4] for f in get_files()]  # 返回可用文件列表
                }, ensure_ascii=False))]

        # 平台发布函数映射
        post_funcs = {
            1: post_video_xhs,      # 小红书
            2: post_video_tencent,  # 视频号
            3: post_video_DouYin,   # 抖音
            4: post_video_ks,       # 快手
        }

        post_func = post_funcs.get(type_code)
        if not post_func:
            return [TextContent(type="text", text=f"不支持的平台: {platform}")]

        # 调用发布函数
        enable_timer = bool(schedule)
        daily_times = schedule.split(" ")[1] if schedule and " " in schedule else "10:00"

        try:
            if platform == "douyin":
                await asyncio.to_thread(
                    post_func,
                    title, validated_files, ",".join(tags), account_files,
                    enableTimer=enable_timer,
                    daily_times=daily_times,
                    thumbnail_path=thumbnail,
                    productLink=product_link,
                    productTitle=product_title
                )
            else:
                await asyncio.to_thread(
                    post_func,
                    title, validated_files, ",".join(tags), account_files,
                    enableTimer=enable_timer,
                    daily_times=daily_times,
                    is_draft=is_draft
                )

            result = {"code": 200, "msg": "发布成功"}
        except Exception as e:
            result = {"code": 500, "msg": f"发布失败: {str(e)}"}

        return [TextContent(type="text", text=json.dumps(result))]

    if name == "social_post_note":
        """发布图文笔记"""
        platform = arguments["platform"]
        account_name = arguments["account_name"]
        image_files = arguments["image_files"]
        title = arguments["title"]
        note = arguments.get("note", "")
        tags = arguments.get("tags", [])
        schedule = arguments.get("schedule")

        type_code = PLATFORM_TYPE_MAP[platform]

        # 图文只支持抖音、快手、小红书
        if platform not in ["douyin", "kuaishou", "xiaohongshu"]:
            return [TextContent(type="text", text=json.dumps({
                "code": 400,
                "msg": f"图文发布不支持平台: {platform}，仅支持 douyin、kuaishou、xiaohongshu"
            }, ensure_ascii=False))]

        # 查找账号
        accounts = get_accounts()
        account_file = None
        for acc in accounts:
            if acc[1] == type_code and acc[3] == account_name:
                account_file = str(BASE_DIR / "cookiesFile" / acc[2])
                break

        if not account_file:
            return [TextContent(type="text", text=json.dumps({
                "code": 400,
                "msg": f"未找到账号: {account_name}，请先登录"
            }, ensure_ascii=False))]

        # 验证图片文件路径
        validated_images = []
        for img_file in image_files:
            actual_path = get_file_by_name_or_path(img_file)
            if actual_path:
                validated_images.append(str(BASE_DIR / "videoFile" / actual_path))
            else:
                return [TextContent(type="text", text=json.dumps({
                    "code": 400,
                    "msg": f"图片文件不存在: {img_file}",
                    "available_files": [f[4] for f in get_files()]
                }, ensure_ascii=False))]

        # 解析定时发布时间
        from datetime import datetime
        publish_date = 0
        if schedule:
            try:
                publish_date = datetime.strptime(schedule, "%Y-%m-%d %H:%M")
            except ValueError:
                return [TextContent(type="text", text=json.dumps({
                    "code": 400,
                    "msg": f"时间格式错误: {schedule}，应为 YYYY-MM-DD HH:MM"
                }, ensure_ascii=False))]

        try:
            if platform == "douyin":
                from uploader.douyin_uploader.main import DOUYIN_PUBLISH_STRATEGY_SCHEDULED, DOUYIN_PUBLISH_STRATEGY_IMMEDIATE
                publish_strategy = DOUYIN_PUBLISH_STRATEGY_SCHEDULED if publish_date else DOUYIN_PUBLISH_STRATEGY_IMMEDIATE
                app = DouYinNote(
                    image_paths=validated_images,
                    title=title,
                    note=note,
                    tags=tags,
                    publish_date=publish_date,
                    account_file=account_file,
                    publish_strategy=publish_strategy,
                    headless=False
                )
                async with async_playwright() as playwright:
                    await app.upload(playwright)
            elif platform == "kuaishou":
                from uploader.ks_uploader.main import KUAISHOU_PUBLISH_STRATEGY_SCHEDULED, KUAISHOU_PUBLISH_STRATEGY_IMMEDIATE
                publish_strategy = KUAISHOU_PUBLISH_STRATEGY_SCHEDULED if publish_date else KUAISHOU_PUBLISH_STRATEGY_IMMEDIATE
                app = KSNote(
                    image_paths=validated_images,
                    title=title,
                    note=note,
                    tags=tags,
                    publish_date=publish_date,
                    account_file=account_file,
                    publish_strategy=publish_strategy,
                    headless=False
                )
                await app.main()
            elif platform == "xiaohongshu":
                from uploader.xiaohongshu_uploader.main import XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED, XIAOHONGSHU_PUBLISH_STRATEGY_IMMEDIATE
                publish_strategy = XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED if publish_date else XIAOHONGSHU_PUBLISH_STRATEGY_IMMEDIATE
                app = XiaoHongShuNote(
                    image_paths=validated_images,
                    title=title,
                    desc=note,
                    note=note,
                    tags=tags,
                    publish_date=publish_date,
                    account_file=account_file,
                    publish_strategy=publish_strategy,
                    headless=False
                )
                await app.main()

            result = {"code": 200, "msg": f"图文发布成功，共 {len(validated_images)} 张图片"}
        except Exception as e:
            result = {"code": 500, "msg": f"图文发布失败: {str(e)}"}

        return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]

    return [TextContent(type="text", text=f"未知 tool: {name}")]


import queue
import threading


def _run_login_in_thread(login_func, account_name: str, result_dict: dict, status_key: tuple):
    """在线程中运行登录函数，实时收集消息"""
    status_queue = queue.Queue()

    # 初始化 result_dict 的消息列表
    result_dict["messages"] = []

    def collect_messages():
        """后台收集消息线程"""
        while True:
            try:
                msg = status_queue.get(timeout=1)
                result_dict["messages"].append(msg)
                print(f"[消息收集] {msg[:50] if len(msg) > 50 else msg}")
            except queue.Empty:
                # 检查主线程是否已结束
                if result_dict.get("done"):
                    break

    # 启动消息收集线程
    collector_thread = threading.Thread(target=collect_messages, daemon=True)
    collector_thread.start()

    # 创建新的事件循环运行登录函数
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(login_func(account_name, status_queue))
    finally:
        loop.close()
        result_dict["done"] = True  # 标记主线程结束

    # 等待收集线程完成
    collector_thread.join(timeout=2)

    # 更新全局登录状态
    login_status = "timeout"
    for msg in result_dict.get("messages", []):
        if msg == "200":
            login_status = "success"
        elif msg == "500":
            login_status = "failed"

    LOGIN_STATUS_STORE[status_key] = {
        "status": login_status,
        "messages": result_dict.get("messages", [])
    }


async def handle_login_direct(type_code: int, account_name: str) -> list[Any]:
    """直接调用登录函数 - 只等待获取二维码，立即返回"""

    platform_name = {1: "xiaohongshu", 2: "tencent", 3: "douyin", 4: "kuaishou"}.get(type_code)
    status_key = (platform_name, account_name)

    # 清除之前的登录状态
    LOGIN_STATUS_STORE.pop(status_key, None)

    # 登录函数映射
    login_funcs = {
        1: xiaohongshu_cookie_gen,  # 小红书
        2: get_tencent_cookie,      # 视频号
        3: douyin_cookie_gen,       # 抖音
        4: get_ks_cookie,           # 快手
    }

    login_func = login_funcs.get(type_code)
    if not login_func:
        return [TextContent(type="text", text=f"不支持的平台类型: {type_code}")]

    # 在线程中运行登录
    result_dict = {}
    thread = threading.Thread(
        target=_run_login_in_thread,
        args=(login_func, account_name, result_dict, status_key),
        daemon=True
    )
    thread.start()

    # 循环检查，一旦获取到二维码就立即返回（最多等待 15 秒）
    import time
    start_time = time.time()
    max_wait = 15
    qrcode_url = None

    while time.time() - start_time < max_wait:
        messages = result_dict.get("messages", [])
        for msg in messages:
            if msg.startswith("http") or msg.startswith("data:image"):
                qrcode_url = msg
                break
        if qrcode_url:
            break  # 已获取二维码，立即返回
        time.sleep(0.5)  # 每 0.5 秒检查一次

    # 分析结果 - 获取二维码
    messages = result_dict.get("messages", [])
    login_status = "generating"  # 默认状态：正在生成

    for msg in messages:
        if msg.startswith("http") or msg.startswith("data:image"):
            qrcode_url = msg
            login_status = "waiting_scan"  # 有二维码，等待扫码
        elif msg == "200":
            login_status = "success"
        elif msg == "500":
            login_status = "failed"

    platform_name = {1: "xiaohongshu", 2: "tencent", 3: "douyin", 4: "kuaishou"}.get(type_code)

    # 如果有二维码 base64 数据，保存为文件并返回 URL
    if qrcode_url and qrcode_url.startswith("data:image"):
        try:
            header, encoded = qrcode_url.split(",", 1)
            image_data = base64.b64decode(encoded)
            filename = f"{uuid.uuid4()}.png"
            filepath = QRCODE_DIR / filename
            filepath.write_bytes(image_data)
            qrcode_url_external = f"http://localhost:8000/qrcodes/{filename}"

            result = {
                "status": login_status,
                "qrcode_url": qrcode_url_external,
                "account_name": account_name,
                "platform": platform_name,
                "message": f"登录二维码已生成！请立即扫码，二维码有效期约1-2分钟。扫码后请使用 check_login_status 工具查询登录结果。\n\n![{platform_name}登录二维码]({qrcode_url_external})",
                "instruction": "MUST display the QR code image using the markdown syntax above. Tell user to scan immediately (QR code expires in ~1-2 minutes). After scanning, user should call check_login_status to verify login success."
            }
        except Exception as e:
            print(f"保存二维码图片失败: {e}")
            result = {
                "status": login_status,
                "qrcode_url": qrcode_url,
                "account_name": account_name,
                "platform": platform_name,
                "message": f"二维码生成但保存失败: {e}"
            }
    elif login_status == "success":
        result = {
            "status": "success",
            "account_name": account_name,
            "platform": platform_name,
            "message": f"{platform_name} 登录成功！账号已保存。"
        }
    elif login_status == "failed":
        result = {
            "status": "failed",
            "account_name": account_name,
            "platform": platform_name,
            "message": f"{platform_name} 登录失败，请重试。"
        }
    else:
        # 还在生成中或超时
        result = {
            "status": login_status,
            "account_name": account_name,
            "platform": platform_name,
            "message": f"{platform_name} 二维码正在生成中，请稍后重试。"
        }

    return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]


# Starlette 应用 - MCP SDK 1.27.0 要求 /messages 用 Mount
async def handle_sse(request):
    """处理 SSE 连接"""
    async with sse.connect_sse(
        request.scope,
        request.receive,
        request._send,
    ) as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )
    return Response()


async def http_upload_file(request):
    """HTTP 文件上传接口 - 供跨容器调用"""
    form = await request.form()
    if 'file' not in form:
        from starlette.responses import JSONResponse
        return JSONResponse({"code": 400, "msg": "No file part", "data": None}, status_code=400)

    upload = form['file']
    filename = form.get('filename', upload.filename)

    # 读取文件内容
    content = await upload.read()

    import uuid as uuid_module
    uuid_v1 = uuid_module.uuid1()
    final_filename = filename if '.' in filename else f"{filename}.mp4"
    saved_filename = f"{uuid_v1}_{final_filename}"
    dest_path = Path(BASE_DIR / "videoFile" / saved_filename)

    # 写入文件
    dest_path.write_bytes(content)

    # 保存记录
    filesize = round(len(content) / (1024 * 1024), 2)
    save_file_record(final_filename, saved_filename, filesize)

    from starlette.responses import JSONResponse
    return JSONResponse({
        "code": 200,
        "msg": "File uploaded successfully",
        "data": {"filename": final_filename, "filepath": saved_filename}
    })


app = Starlette(
    debug=True,
    routes=[
        Route("/sse", endpoint=handle_sse),
        Route("/upload", endpoint=http_upload_file, methods=["POST"]),
        Mount("/qrcodes", app=StaticFiles(directory=str(QRCODE_DIR)), name="qrcodes"),
        Mount("/messages/", app=sse.handle_post_message),  # 加 trailing slash 避免 307
    ],
)


def main():
    """启动 HTTP SSE Server"""
    port = int(os.environ.get("MCP_PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()