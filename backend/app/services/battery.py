"""在役电池换装交接：维修员在这里接收换装、核验现场装机联并补办旧电池回库点验。"""
from __future__ import annotations

from typing import Any

from app.services import handover
from app.services.base import BaseModuleService
from app.store import store


class BatteryService(BaseModuleService):
    MODULE = "battery"
    ENTITY = "电池日志"
    OPERATION_TERM = "确认电池"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "电池编号", "安装日期", "预期寿命", "更换时间",
        "现场装机联", "旧电池回库点验", "交接状态",
        "登记编号", "负责人", "附注",
    ]
    REQUIRED_FIELDS = ["电池编号", "安装日期", "预期寿命"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "确认电池": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "换装交接": "待确认",
        "核验现场装机联": "待确认",
        "补办旧电池回库点验": "已确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ------------------------------------------------------------ 展示

    def decorate(self, row: dict[str, Any]) -> dict[str, Any]:
        battery = str(row.get("电池编号", ""))
        related = [
            item for item in store.rows("installation")
            if item.get("电池编号") == battery
        ]
        install = None
        if related:
            active = [item for item in related if item.get("status") == "在役"]
            install = max(
                active or related,
                key=lambda item: (str(item.get("装机时间", "")), int(item.get("id", 0))),
            )
        if install is not None:
            row["交接编号"] = install.get("交接编号", "")
            row["装机记录"] = install.get("id")
            row["换下电池"] = install.get("换下电池", "")
            row["现场装机联"] = install.get("现场装机联", "")
            row["旧电池回库点验"] = install.get("旧电池回库点验", "")
            row["交接状态"] = handover.handover_state(install)
            row["读数可采用"] = bool(install.get("读数可采用"))
            row["装机状态"] = install.get("status", "")
        else:
            row.setdefault("现场装机联", "")
            row.setdefault("旧电池回库点验", "")
            row["交接状态"] = row.get("交接状态") or "未办理换装交接"
        return row

    # ------------------------------------------------------------ 动作

    def _run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "换装交接":
            return self._receive(entry, values)
        if action == "核验现场装机联":
            return self._verify_slip(entry, values)
        if action == "补办旧电池回库点验":
            return self._verify_return(entry, values)
        return super()._run_action(entry_id, action, values)

    def _receive(
        self,
        entry: dict[str, Any],
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        merged = {
            "航标编号": values.get("航标编号", ""),
            "电池编号": values.get("电池编号") or entry.get("电池编号"),
            "换下电池": values.get("换下电池", ""),
            "装机时间": values.get("装机时间") or values.get("换装时间"),
            "交接编号": values.get("交接编号", ""),
            "现场装机联": values.get("现场装机联", ""),
            "现场装机联核验": values.get("现场装机联核验", ""),
            "负责人": values.get("负责人") or entry.get("负责人", ""),
            "附注": values.get("附注", ""),
        }
        install, message = handover.receive_handover(merged)
        if install is None:
            return None, message

        battery = str(install.get("电池编号", ""))
        new_log = handover.battery_log(battery)
        if new_log is None:
            rows = store.rows(self.MODULE)
            new_log = {
                "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                "status": "待确认",
                "pending": True,
                "abnormal": False,
                "电池编号": battery,
                "安装日期": str(install.get("装机时间", ""))[:10],
                "预期寿命": "待登记",
                "更换时间": str(install.get("装机时间", ""))[:10],
                "负责人": install.get("负责人", ""),
                "附注": "由换装交接补登",
            }
            rows.append(new_log)
        new_log["安装日期"] = str(install.get("装机时间", ""))[:10]
        new_log["更换时间"] = str(install.get("装机时间", ""))[:10]
        new_log["交接编号"] = install.get("交接编号", "")
        new_log["装机记录"] = install.get("id")
        new_log["交接状态"] = handover.handover_state(install)
        new_log["现场装机联"] = install.get("现场装机联", "")
        new_log["旧电池回库点验"] = install.get("旧电池回库点验", "")
        new_log["读数可采用"] = bool(install.get("读数可采用"))
        new_log["status"] = "待确认"
        new_log["pending"] = True

        old_battery = str(install.get("换下电池", "") or "")
        if old_battery:
            old_log = handover.battery_log(old_battery)
            if old_log is not None:
                old_log["更换时间"] = str(install.get("装机时间", ""))[:10]
                old_log["交接编号"] = install.get("交接编号", "")
                old_log["交接状态"] = "已换下，旧电池待回库点验"
                old_log["旧电池回库点验"] = install.get("旧电池回库点验", "")
                old_log["读数可采用"] = False

        entry["交接编号"] = install.get("交接编号", "")
        entry["装机记录"] = install.get("id")
        entry["交接状态"] = handover.handover_state(install)
        entry["现场装机联"] = install.get("现场装机联", "")
        entry["旧电池回库点验"] = install.get("旧电池回库点验", "")
        entry["读数可采用"] = bool(install.get("读数可采用"))
        entry["受理"] = {
            "accepted": True,
            "state": handover.handover_state(install),
            "handover": handover.receipt(install),
        }
        return self.decorate(entry), message

    def _find_install(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> dict[str, Any] | None:
        install = handover.install_by_id(
            values.get("装机记录") or entry.get("装机记录", ""))
        if install is not None:
            return install
        handover_id = str(
            values.get("交接编号", "") or entry.get("交接编号", "") or "")
        if handover_id:
            found = handover.find_handover(handover_id)
            if found is not None:
                return found
        battery = str(entry.get("电池编号", ""))
        related = [
            item for item in store.rows("installation")
            if item.get("电池编号") == battery
        ]
        if not related:
            return None
        return max(
            related,
            key=lambda item: (str(item.get("装机时间", "")), int(item.get("id", 0))),
        )

    def _verify_slip(
        self,
        entry: dict[str, Any],
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        install = self._find_install(entry, values)
        if install is None:
            return None, "未找到可核验的装机记录"
        install, message = handover.verify_slip(install, values)
        entry["交接编号"] = install.get("交接编号", "")
        entry["装机记录"] = install.get("id")
        entry["交接状态"] = handover.handover_state(install)
        entry["现场装机联"] = install.get("现场装机联", "")
        entry["旧电池回库点验"] = install.get("旧电池回库点验", "")
        entry["读数可采用"] = bool(install.get("读数可采用"))
        entry["status"] = "待确认" if install.get("pending") else "已确认"
        entry["pending"] = bool(install.get("pending"))
        entry["受理"] = {
            "accepted": True,
            "state": handover.handover_state(install),
            "handover": handover.receipt(install),
        }
        return self.decorate(entry), message

    def _verify_return(
        self,
        entry: dict[str, Any],
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        battery = str(entry.get("电池编号", ""))
        target = self._find_install(entry, values)
        if target is not None and target.get("status") == "在役":
            # 在新装机行上补办旧电池回库：找到待回库的上一段装机。
            previous = handover.return_previous_for(target)
            expected = str(values.get("换下电池", "") or "")
            if previous is not None and (
                not expected or previous.get("电池编号") == expected
            ):
                target = previous
        if target is None:
            return None, "未找到待回库点验的装机记录"
        target, message = handover.verify_return(target, values)
        entry["交接编号"] = target.get("交接编号", "")
        entry["装机记录"] = target.get("id")
        entry["交接状态"] = handover.handover_state(target)
        entry["旧电池回库点验"] = target.get("旧电池回库点验", "")
        entry["读数可采用"] = bool(target.get("读数可采用"))
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["受理"] = {
            "accepted": True,
            "state": handover.handover_state(target),
            "handover": handover.receipt(target),
        }
        return self.decorate(entry), message
