"""
Social Auto Upload MCP Server (stdio mode)

直接测试用，通过标准输入输出通信。

运行方式：
  python mcp-server/server_stdio.py
"""

import asyncio
import json
import base64
import os
import sys
import queue
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from conf import BASE_DIR
from mcp.server import Server
from mcp.types import Tool, TextContent, ImageContent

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

server = Server("social-upload-mcp")

PLATFORM_TYPE_MAP = {
    "xiaohongshu": 1,
    "tencent": 2,
    "douyin": 3,
    "kuaishou": 4,
}


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="social_login",
            description="登录社交媒体平台账号。返回二维码供用户扫码登录。",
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
            name="social_upload_file",
            description="上传视频或图片文件。",
            inputSchema={
                "type": "object",
                "properties": {"file_path": {"type": "string"}},
                "required": ["file_path"]
            }
        ),
        Tool(
            name="social_list_files",
            description="获取已上传文件列表。",
            inputSchema={"type": "object", "properties": {}}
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
                    "tags": {"type": "array", "items": {"type": "string"}}
                },
                "required": ["platform", "account_names", "file_list", "title"]
            }
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[Any]:
    if name == "social_login":
        platform = arguments["platform"]
        account_name = arguments["account_name"]
        type_code = PLATFORM_TYPE_MAP[platform]
        return await handle_login_direct(type_code, account_name)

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

    if name == "social_list_files":
        files = get_files()
        return [TextContent(type="text", text=json.dumps(files, indent=2))]

    if name == "social_upload_file":
        import pathlib
        import uuid
        import shutil
        file_path = arguments["file_path"]
        file_path_obj = pathlib.Path(file_path)
        if not file_path_obj.exists():
            return [TextContent(type="text", text=f"文件不存在: {file_path}")]

        uuid_v1 = uuid.uuid1()
        saved_filename = f"{uuid_v1}_{file_path_obj.name}"
        dest_path = pathlib.Path(BASE_DIR / "videoFile" / saved_filename)
        shutil.copy2(file_path_obj, dest_path)
        filesize = round(dest_path.stat().st_size / (1024 * 1024), 2)
        save_file_record(file_path_obj.name, saved_filename, filesize)
        return [TextContent(type="text", text=json.dumps({"success": True, "filepath": saved_filename}))]

    if name == "social_post_video":
        platform = arguments["platform"]
        account_names = arguments["account_names"]
        file_list = arguments["file_list"]
        title = arguments["title"]
        tags = arguments.get("tags", [])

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

        # 验证并修正文件路径
        validated_files = []
        for file_path in file_list:
            actual_path = get_file_by_name_or_path(file_path)
            if actual_path:
                validated_files.append(actual_path)
            else:
                return [TextContent(type="text", text=json.dumps({
                    "success": False,
                    "error": f"文件不存在: {file_path}",
                    "available_files": [f[4] for f in get_files()]
                }, ensure_ascii=False))]

        post_funcs = {
            1: post_video_xhs,
            2: post_video_tencent,
            3: post_video_DouYin,
            4: post_video_ks,
        }

        post_func = post_funcs.get(type_code)
        try:
            await asyncio.to_thread(post_func, title, validated_files, ",".join(tags), account_files)
            return [TextContent(type="text", text=json.dumps({"success": True, "msg": "发布成功"}))]
        except Exception as e:
            return [TextContent(type="text", text=json.dumps({"success": False, "error": str(e)}))]

    return [TextContent(type="text", text=f"未知 tool: {name}")]


async def handle_login_direct(type_code: int, account_name: str) -> list[Any]:
    status_queue = queue.Queue()
    qrcode_url = None
    login_status = None

    login_funcs = {
        1: xiaohongshu_cookie_gen,
        2: get_tencent_cookie,
        3: douyin_cookie_gen,
        4: get_ks_cookie,
    }

    login_func = login_funcs.get(type_code)
    if not login_func:
        return [TextContent(type="text", text=f"不支持的平台类型: {type_code}")]

    login_task = asyncio.create_task(login_func(account_name, status_queue))

    try:
        while True:
            try:
                msg = status_queue.get(timeout=30)
                if msg.startswith("http") or msg.startswith("data:image"):
                    qrcode_url = msg
                    break
                elif msg == "200":
                    login_status = "success"
                    break
                elif msg == "500":
                    login_status = "failed"
                    break
            except queue.Empty:
                login_status = "timeout"
                break

        if qrcode_url and not login_status:
            while True:
                try:
                    msg = status_queue.get(timeout=200)
                    if msg == "200":
                        login_status = "success"
                        break
                    elif msg == "500":
                        login_status = "failed"
                        break
                except queue.Empty:
                    login_status = "timeout"
                    break
    except Exception as e:
        login_status = f"error: {str(e)}"

    try:
        await asyncio.wait_for(login_task, timeout=1)
    except asyncio.TimeoutError:
        login_task.cancel()

    platform_name = {1: "xiaohongshu", 2: "tencent", 3: "douyin", 4: "kuaishou"}.get(type_code)
    result = {
        "status": login_status,
        "qrcode_url": qrcode_url,
        "account_name": account_name,
        "platform": platform_name
    }

    if qrcode_url and qrcode_url.startswith("data:image"):
        try:
            header, encoded = qrcode_url.split(",", 1)
            image_data = base64.b64decode(encoded)
            return [
                TextContent(type="text", text=json.dumps(result)),
                ImageContent(type="image", data=image_data, mimeType="image/png")
            ]
        except Exception:
            pass

    return [TextContent(type="text", text=json.dumps(result))]


async def main():
    from mcp.server.stdio import stdio_server
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    asyncio.run(main())