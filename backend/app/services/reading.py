"""电压记录领域服务：读数按实际装机归属入账，区分当前读数与迟到历史读数。

08:59 与 09:00 换装后同窗口提交时，采样时刻决定归属：08:59 落在旧电池装机期，
成为迟到历史读数；09:00 落在换装后的新装机期，成为当前读数候选。
"""
from __future__ import annotations

from typing import Any

from app.services import handover
from app.services.base import BaseModuleService
from app.store import store


class ReadingService(BaseModuleService):
    MODULE = "reading"
    ENTITY = "电压记录"
    OPERATION_TERM = "归入装机"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "航标编号", "电池编号", "电池电压", "采样时间",
        "读数类型", "归属装机", "归属装机状态", "采用状态",
        "接收时间", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["航标编号", "电池编号", "电池电压", "采样时间"]
    STATUS_ORDER = handover.READING_STATUSES
    ACTION_RULES = {
        "归入装机": "已入账",
        "重新归入装机": "已入账",
        "归档记录": "已归档",
    }

    def decorate(self, row: dict[str, Any]) -> dict[str, Any]:
        install = handover.install_by_id(row.get("归属装机", ""))
        if install is not None:
            row["归属装机状态"] = install.get("status", "")
        return row

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        row, message = handover.record_reading(values)
        if row is None:
            return None, [message]
        row["受理"] = {
            "accepted": True,
            "state": row["读数类型"],
            "reading": {
                "id": row["id"],
                "电池编号": row.get("电池编号"),
                "电池电压": row.get("电池电压"),
                "采样时间": row.get("采样时间"),
                "读数类型": row.get("读数类型"),
                "采用状态": row.get("采用状态"),
                "归属装机": row.get("归属装机"),
            },
        }
        return row, []

    def _run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "归档记录":
            entry["status"] = "已归档"
            entry["pending"] = False
            return entry, "电压记录已归档"
        if action in ("归入装机", "重新归入装机"):
            install = handover.install_for_sample(
                str(entry.get("航标编号", "")), str(entry.get("采样时间", "")))
            if install is None:
                return None, "该采样时刻查不到装机期，无法归入装机"
            entry["归属装机"] = str(install.get("id"))
            entry["归属装机状态"] = str(install.get("status", ""))
            entry["读数类型"] = (
                "迟到历史读数"
                if install.get("换下时间")
                else "当前读数"
            )
            entry["status"] = "已入账"
            return entry, (
                f"读数已归入装机 {install.get('id')}（{install.get('电池编号')}）"
                f"作为{entry['读数类型']}"
            )
        return super()._run_action(entry_id, action, values)
