"""
数据库操作模块

提供账号、文件的 CRUD 操作，供 Flask API 和 MCP Server 共用。
"""

import sqlite3
from pathlib import Path

from conf import BASE_DIR

# 数据库存放在 data 目录，与 db 模块目录分离
DB_PATH = Path(BASE_DIR / "data" / "database.db")


def get_accounts() -> list[list]:
    """获取所有账号列表。

    Returns:
        账号列表，每条记录为 [id, type, filePath, userName, status]
    """
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM user_info")
        rows = cursor.fetchall()
        return [list(row) for row in rows]


def get_account_by_name(platform_type: int, account_name: str) -> list | None:
    """根据平台类型和账号名查找账号。

    Args:
        platform_type: 平台类型 (1=xiaohongshu, 2=tencent, 3=douyin, 4=kuaishou)
        account_name: 账号名

    Returns:
        账号记录或 None
    """
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM user_info WHERE type = ? AND userName = ?",
            (platform_type, account_name)
        )
        row = cursor.fetchone()
        return list(row) if row else None


def save_account(platform_type: int, file_path: str, account_name: str, status: int = 1) -> int:
    """保存账号记录。

    Args:
        platform_type: 平台类型
        file_path: Cookie 文件路径
        account_name: 账号名
        status: 状态 (1=valid, 0=invalid)

    Returns:
        插入的记录 ID
    """
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO user_info (type, filePath, userName, status) VALUES (?, ?, ?, ?)",
            (platform_type, file_path, account_name, status)
        )
        conn.commit()
        return cursor.lastrowid


def update_account_status(account_id: int, status: int) -> None:
    """更新账号状态。

    Args:
        account_id: 账号 ID
        status: 新状态
    """
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE user_info SET status = ? WHERE id = ?",
            (status, account_id)
        )
        conn.commit()


def delete_account(account_id: int) -> bool:
    """删除账号。

    Args:
        account_id: 账号 ID

    Returns:
        是否删除成功
    """
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # 查询账号信息
        cursor.execute("SELECT * FROM user_info WHERE id = ?", (account_id,))
        record = cursor.fetchone()

        if not record:
            return False

        # 删除 Cookie 文件
        cookie_file = Path(BASE_DIR / "cookiesFile" / record["filePath"])
        if cookie_file.exists():
            cookie_file.unlink()

        # 删除数据库记录
        cursor.execute("DELETE FROM user_info WHERE id = ?", (account_id,))
        conn.commit()
        return True


def get_files() -> list[list]:
    """获取所有文件列表。

    Returns:
        文件列表，每条记录为 [id, filename, filesize, upload_time, file_path]
    """
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM file_records")
        rows = cursor.fetchall()
        return [list(row) for row in rows]


def save_file_record(filename: str, file_path: str, filesize: float) -> int:
    """保存文件记录。

    Args:
        filename: 原始文件名
        file_path: 存储路径（带 UUID）
        filesize: 文件大小（MB）

    Returns:
        插入的记录 ID
    """
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO file_records (filename, filesize, file_path) VALUES (?, ?, ?)",
            (filename, filesize, file_path)
        )
        conn.commit()
        return cursor.lastrowid


def get_file_by_name_or_path(name_or_path: str) -> str | None:
    """根据文件名或路径查找实际存储路径。

    Args:
        name_or_path: 原始文件名或带 UUID 的路径

    Returns:
        实际存储路径（带 UUID），或 None
    """
    video_dir = BASE_DIR / "videoFile"

    # 1. 直接检查文件是否存在
    direct_path = video_dir / name_or_path
    if direct_path.exists():
        return name_or_path

    # 2. 从数据库查找
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        # 尝试匹配 file_path（带 UUID）或 filename（原始名）
        cursor.execute(
            "SELECT file_path FROM file_records WHERE file_path = ? OR filename = ?",
            (name_or_path, name_or_path)
        )
        row = cursor.fetchone()
        if row:
            return row["file_path"]

    # 3. 模糊匹配（处理空格等问题）
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT file_path, filename FROM file_records")
        for row in cursor.fetchall():
            # 移除空格后比较
            normalized_input = name_or_path.replace(" ", "")
            normalized_path = row["file_path"].replace(" ", "")
            normalized_filename = row["filename"].replace(" ", "")
            if normalized_input == normalized_path or normalized_input == normalized_filename:
                return row["file_path"]

    return None


def delete_file(file_id: int) -> bool:
    """删除文件。

    Args:
        file_id: 文件 ID

    Returns:
        是否删除成功
    """
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # 查询文件信息
        cursor.execute("SELECT * FROM file_records WHERE id = ?", (file_id,))
        record = cursor.fetchone()

        if not record:
            return False

        # 删除物理文件
        video_file = Path(BASE_DIR / "videoFile" / record["file_path"])
        if video_file.exists():
            video_file.unlink()

        # 删除数据库记录
        cursor.execute("DELETE FROM file_records WHERE id = ?", (file_id,))
        conn.commit()
        return True