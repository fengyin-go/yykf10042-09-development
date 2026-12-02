"""电源状态领域服务：受理电源核查时留存当时采用的装机依据。

换装交接把结论回写到本模块的待办字段；核查只采用「在役」装机的当前读数，
换装前的迟到历史读数不参与当前判定。完整回执未到时核查若已能凭现场装机联
受理，就当场受理；查不到依据则记成同一申请待依据，依据补齐后再接续。
"""
from __future__ import annotations

from typing import Any

from app.services import handover
from app.services.base import BaseModuleService
from app.store import store


class PowerService(BaseModuleService):
    MODULE = "power"
    ENTITY = "电源状态"
    OPERATION_TERM = "确认电源"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "航标编号", "电池电压", "太阳能板功率", "检测日期",
        "当前电池", "采用装机状态", "核查状态",
        "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["航标编号", "电池电压", "太阳能板功率"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "确认电源": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "电源核查": "已确认",
        "接续电源核查": "已确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def decorate(self, row: dict[str, Any]) -> dict[str, Any]:
        beacon = str(row.get("航标编号", ""))
        install = handover.current_install(beacon)
        if install is not None:
            row["当前电池"] = install.get("电池编号", "")
            row["采用装机状态"] = install.get("status", "")
            row["最近交接"] = handover.receipt(install)
        elif row.get("当前电池") or row.get("采用装机状态"):
            # 没有在役装机：采用状态如实显示最近一段，但不据此判定。
            latest = handover.latest_install(beacon)
            row["最近交接"] = handover.receipt(latest)
        check = row.get("核查依据")
        if isinstance(check, dict):
            reading_id = check.get("读数记录")
            reading = store.find("reading", reading_id) if reading_id else None
            if reading is not None:
                row["核查采用读数"] = (
                    f"{reading.get('电池电压')} @ {reading.get('采样时间')}"
                    f"（记录 {reading.get('id')}）"
                )
                row["核查采用装机状态"] = check.get("装机状态", "")
        return row

    def _run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action in ("电源核查", "接续电源核查", "确认电源"):
            power, message = handover.perform_check(
                entry, values or {}, resume=action == "接续电源核查")
            return power, message
        return super()._run_action(entry_id, action, values)

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        snapshot["pending_checks"] = sum(
            1 for row in rows if row.get("核查状态") == "待依据")
        snapshot["accepted_checks"] = sum(
            1 for row in rows
            if isinstance(row.get("核查依据"), dict) and row.get("核查依据"))
        return snapshot
