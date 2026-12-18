"""Shared safeguards for destructive batch operations."""
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StrictBool

from app.clients.downloader import downloader
from app.config import settings


class BatchDelete(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    ids: list[PositiveInt] = Field(min_length=1)
    delete_files: StrictBool = False


class TaskBatch(BatchDelete):
    action: Literal["pause", "resume", "retry", "delete"]


def remove_tasks(torrents, delete_files):
    for torrent in torrents:
        if torrent.info_hash:
            try:
                downloader.delete(torrent.info_hash, delete_files=delete_files)
            except Exception as exc:
                raise HTTPException(502, "下载器未确认移除，已保留库记录，请稍后重试") from exc


def remove_local(relative_path):
    try:
        root = settings.download_root_local.resolve(strict=True)
        target = root / relative_path
        if not target.resolve().is_relative_to(root):
            raise HTTPException(409, "文件不在下载目录内")
        target.unlink(missing_ok=True)
    except OSError as exc:
        raise HTTPException(409, "文件删除失败，已保留库记录") from exc
