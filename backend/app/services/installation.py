"""装机记录领域服务：一段装机期对应一枚在役电池，读数按采样时刻归属到这里。

同一航标同一时刻只允许一条生效装机。维修员的换装交接在电池日志发起，
这里保留同构入口，便于按航标直接查装机期和回执。
"""
from __future__ import annotations

from typing import Any

from app.services import handover
from app.services.base import BaseModuleService
from app.store import store


class InstallationService(BaseModuleService):
    MODULE = "installation"
    ENTITY = "装机记录"
    OPERATION_TERM = "核验现场装机联"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "航标编号", "电池编号", "换下电池", "装机时间", "换下时间",
        "现场装机联", "旧电池回库点验", "交接状态", "交接编号",
        "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["航标编号", "电池编号", "装机时间"]
    STATUS_ORDER = handover.INSTALL_STATUSES
    ACTION_RULES = {
        "核验现场装机联": "在役",
        "补办旧电池回库点验": "已归档",
        "换装交接": "在役",
    }

    def decorate(self, row: dict[str, Any]) -> dict[str, Any]:
        row["交接状态"] = handover.handover_state(row)
        row["读数可采用"] = bool(row.get("读数可采用"))
        return row

    def _run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        if action == "换装交接":
            install, message = handover.receive_handover(values)
            return install, message
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "核验现场装机联":
            install, message = handover.verify_slip(entry, values)
        elif action == "补办旧电池回库点验":
            install, message = handover.verify_return(entry, values)
        else:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        install["受理"] = {
            "accepted": True,
            "state": handover.handover_state(install),
            "handover": handover.receipt(install),
        }
        return install, message
