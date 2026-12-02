"""在役电池换装交接：装机期、读数归属、电源核查依据。

这里集中放跨模块的领域规则，电池日志、装机记录、电压记录和电源状态
四个模块的服务都调用同一套函数，避免各入口各算一套时间窗。
"""
from __future__ import annotations

from datetime import date, datetime
import re
from typing import Any

from app.store import store

# 只有处于「在役」的装机记录，读数才可作为当前判定采用。
# 电源状态通过交接结果把可采用的装机从旧电池切到新电池。
ADOPTABLE_STATUSES = {"在役"}

INSTALL_STATUSES = ["待核验", "在役", "待回库", "已归档"]
READING_STATUSES = ["已入账", "已归档"]

FIELD_SLIP_UNVERIFIED = ("", "未核验", "待核验", "否", "false", "False", "0", "无")


def public(value: Any) -> Any:
    """去掉服务端内部字段（下划线开头）再对外输出。"""
    if isinstance(value, dict):
        return {
            key: public(item)
            for key, item in value.items()
            if not str(key).startswith("_")
        }
    if isinstance(value, list):
        return [public(item) for item in value]
    return value


def now_text() -> str:
    return datetime.now().replace(microsecond=0).strftime("%Y-%m-%d %H:%M:%S")


def normalize_time(value: Any, default_date: str | None = None) -> str:
    """把日期、时分和 ISO 时间统一成 ``YYYY-MM-DD HH:MM:SS``，便于按时间窗比较。"""
    if value is None or str(value).strip() == "":
        return now_text()
    text = str(value).strip().replace("T", " ")
    if re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", text):
        anchor = default_date or date.today().isoformat()
        text = f"{anchor} {text}"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        text = f"{text} 00:00:00"
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", text):
        text = f"{text}:00"
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+", text):
        text = text.split(".")[0]
    try:
        datetime.fromisoformat(text)
    except ValueError as error:
        raise ValueError(f"时间格式无法识别：{value}") from error
    return text


def _pick(values: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in values and values[key] not in (None, ""):
            return values[key]
    return default


def is_signed_slip(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip() not in FIELD_SLIP_UNVERIFIED


def installs(beacon: str) -> list[dict[str, Any]]:
    rows = [row for row in store.rows("installation") if row.get("航标编号") == beacon]
    return sorted(rows, key=lambda row: (str(row.get("装机时间", "")), int(row.get("id", 0))))


def _start(row: dict[str, Any]) -> str:
    return str(row.get("装机时间", ""))


def _end(row: dict[str, Any]) -> str:
    return str(row.get("换下时间", "") or "")


def current_install(beacon: str) -> dict[str, Any] | None:
    """航标当前生效的装机；正常情况下最多一条。

    「待核验」的换装已接收，但现场装机联未核验前还不能作为电源核查依据，
    这里仍返回它，由调用方按装机状态决定可否采用。
    """
    active = [
        row for row in installs(beacon)
        if row.get("status") in ("在役", "待核验")
    ]
    if not active:
        return None
    return max(active, key=lambda row: (_start(row), int(row.get("id", 0))))


def latest_install(beacon: str) -> dict[str, Any] | None:
    rows = installs(beacon)
    return rows[-1] if rows else None


def install_by_id(install_id: int | str) -> dict[str, Any] | None:
    try:
        return store.find("installation", int(install_id))
    except (TypeError, ValueError):
        return None


def install_for_sample(beacon: str, sample_time: str) -> dict[str, Any] | None:
    """采样时刻落在哪一段装机期：左闭右开，09:00 属于换装后的新装机。"""
    candidates = []
    for row in installs(beacon):
        start = _start(row)
        end = _end(row)
        if start and start <= sample_time and (not end or sample_time < end):
            candidates.append(row)
    if not candidates:
        return None
    return max(candidates, key=lambda row: (_start(row), int(row.get("id", 0))))


def battery_log(battery: str) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows("battery") if row.get("电池编号") == battery),
        None,
    )


def _next_id(module: str) -> int:
    return max((int(row.get("id", 0)) for row in store.rows(module)), default=0) + 1


def make_install(
    *,
    beacon: str,
    battery: str,
    old_battery: str,
    installed_at: str,
    status: str,
    handover_id: str,
    field_slip: str,
    return_state: str,
    previous_id: int | None,
    operator: str,
    note: str,
    accepted_at: str,
) -> dict[str, Any]:
    rows = store.rows("installation")
    row = {
        "id": _next_id("installation"),
        "status": status,
        "pending": status in ("待核验", "待回库"),
        "abnormal": False,
        "航标编号": beacon,
        "电池编号": battery,
        "换下电池": old_battery,
        "装机时间": installed_at,
        "换下时间": "",
        "现场装机联": field_slip,
        "旧电池回库点验": return_state,
        "交接编号": handover_id,
        "读数可采用": status in ADOPTABLE_STATUSES,
        "原装机": str(previous_id) if previous_id else "",
        "受理时间": accepted_at,
        "负责人": operator,
        "附注": note,
    }
    rows.append(row)
    return row


def ensure_previous_install(
    *,
    beacon: str,
    old_battery: str,
    handover_time: str,
    handover_id: str,
    operator: str,
) -> tuple[dict[str, Any] | None, bool]:
    """找到换下的旧装机；没有历史记录时按电池日志安装日期补一条已结束装机。"""
    if not old_battery:
        return None, False
    active = current_install(beacon)
    if active and active.get("电池编号") == old_battery:
        return active, False
    history = [
        row for row in installs(beacon)
        if row.get("电池编号") == old_battery and row.get("status") != "已归档"
    ]
    if history:
        return max(history, key=lambda row: (_start(row), int(row.get("id", 0)))), False

    log = battery_log(old_battery)
    start = ""
    if log:
        installed = str(log.get("安装日期", "") or "").strip()
        if installed:
            try:
                start = normalize_time(installed, default_date=handover_time[:10])
            except ValueError:
                start = ""
    if not start or start >= handover_time:
        start = f"{handover_time[:10]} 00:00:00"
    row = make_install(
        beacon=beacon,
        battery=old_battery,
        old_battery="",
        installed_at=start,
        status="待回库",
        handover_id=f"{handover_id}-OLD",
        field_slip="已核验",
        return_state="待点验",
        previous_id=None,
        operator=operator,
        note="由换装交接按电池日志补登的原装机",
        accepted_at=handover_time,
    )
    row["换下时间"] = handover_time
    row["读数可采用"] = False
    row["pending"] = True
    return row, True


def close_install(row: dict[str, Any], at: str, return_state: str = "待点验") -> None:
    row["换下时间"] = at
    row["读数可采用"] = False
    if row.get("换下电池") or return_state == "待点验":
        row["旧电池回库点验"] = return_state
    status = "待回库" if row.get("旧电池回库点验") == "待点验" else "已归档"
    row["status"] = status
    row["pending"] = status == "待回库"


def handover_state(row: dict[str, Any] | None) -> str:
    if row is None:
        return "无装机记录"
    status = row.get("status")
    if status == "待核验":
        return "已接收，现场装机联待核验"
    if status == "在役":
        old = [
            item for item in installs(str(row.get("航标编号", "")))
            if item.get("id") != row.get("id") and item.get("status") == "待回库"
        ]
        if old:
            return "现场装机联已核验，旧电池待回库"
        if return_complete(row):
            return "交接完成"
        return "现场装机联已核验，交接办理中"
    if status == "待回库":
        return "已换下，旧电池待回库"
    return "交接完成"


def return_complete(row: dict[str, Any]) -> bool:
    state = str(row.get("旧电池回库点验", "") or "")
    return state in ("已点验", "无需点验")


def receipt_full(row: dict[str, Any]) -> bool:
    """完整换装回执 = 现场装机联已核验 + 旧电池已回库（或无旧电池）。"""
    if row.get("status") == "待核验":
        return False
    return return_complete(row)


def receipt(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "交接编号": row.get("交接编号", ""),
        "航标编号": row.get("航标编号", ""),
        "电池编号": row.get("电池编号", ""),
        "换下电池": row.get("换下电池", ""),
        "换装时间": row.get("装机时间", ""),
        "换下时间": row.get("换下时间", ""),
        "装机记录": row.get("id"),
        "装机状态": row.get("status", ""),
        "现场装机联": row.get("现场装机联", ""),
        "旧电池回库点验": row.get("旧电池回库点验", ""),
        "交接状态": handover_state(row),
        "读数可采用": bool(row.get("读数可采用")),
        "回执完整": receipt_full(row),
        "受理时间": row.get("受理时间", ""),
    }


def install_chain(beacon: str) -> list[dict[str, Any]]:
    """按装机期顺序返回该航标的全部装机回执。"""
    return [receipt(row) for row in installs(beacon)]


def find_handover(handover_id: str) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows("installation")
         if row.get("交接编号") == handover_id),
        None,
    )


# ---------------------------------------------------------------- 电源待办


def power_for(beacon: str, *, create: bool = False, operator: str = "") -> dict[str, Any] | None:
    candidates = [row for row in store.rows("power") if row.get("航标编号") == beacon]
    if candidates:
        return max(candidates, key=lambda row: int(row.get("id", 0)))
    if not create:
        return None
    rows = store.rows("power")
    row = {
        "id": _next_id("power"),
        "status": "待确认",
        "pending": True,
        "abnormal": False,
        "航标编号": beacon,
        "电池电压": "",
        "太阳能板功率": "—",
        "检测日期": "",
        "当前电池": "",
        "采用装机状态": "",
        "核查状态": "",
        "待办状态": "待办",
        "待办类型": "",
        "换装结论": "",
        "登记编号": f"POW-{beacon}",
        "负责人": operator,
        "附注": "",
        "_current_reading": "",
        "_check_basis": None,
        "_check_attempts": 0,
    }
    rows.append(row)
    return row


def refresh_power_from_install(beacon: str) -> None:
    power = power_for(beacon, create=True)
    if power is None:
        return
    current = current_install(beacon)
    latest = latest_install(beacon)
    shown = current or latest
    if shown is not None:
        power["当前电池"] = shown.get("电池编号", "")
        power["采用装机状态"] = shown.get("status", "")
    else:
        power["当前电池"] = ""
        power["采用装机状态"] = ""


def clear_adopted(beacon: str) -> None:
    """换装发生后，旧装机期采用的读数全部退为被取代。"""
    for row in store.rows("reading"):
        if row.get("航标编号") == beacon and row.get("采用状态") == "已采用":
            row["采用状态"] = "被取代"
    power = power_for(beacon)
    if power is not None:
        power["_current_reading"] = ""
        power["电池电压"] = ""
        power["检测日期"] = ""


# ---------------------------------------------------------------- 读数归属


def record_reading(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    beacon = str(_pick(values, "航标编号", "beacon", "beacon_code", default="") or "").strip()
    battery = str(_pick(values, "电池编号", "battery", default="") or "").strip()
    voltage = str(_pick(values, "电池电压", "voltage", "reading", default="") or "").strip()
    if not beacon:
        return None, "缺少航标编号"
    if not battery:
        return None, "缺少电池编号"
    if not voltage:
        return None, "缺少电池电压"
    try:
        sample = normalize_time(_pick(values, "采样时间", "sample_time", "at"))
        received = normalize_time(
            _pick(values, "接收时间", "received_at"), default_date=sample[:10])
    except ValueError as error:
        return None, str(error)
    operator = str(_pick(values, "负责人", "operator", default="") or "")
    note = str(_pick(values, "附注", "note", default="") or "")

    install = install_for_sample(beacon, sample)
    current = current_install(beacon)
    if install is None:
        reading_type = "待归属"
        adopt_state = "未采用"
    elif _end(install):
        reading_type = "迟到历史读数"
        adopt_state = "未采用"
    else:
        reading_type = "当前读数"
        if (install.get("status") in ADOPTABLE_STATUSES and current is not None
                and current.get("id") == install.get("id")):
            adopt_state = "已采用"
        else:
            adopt_state = "待采用"

    rows = store.rows("reading")
    row = {
        "id": _next_id("reading"),
        "status": "已入账",
        "pending": adopt_state == "待采用",
        "abnormal": install is None,
        "航标编号": beacon,
        "电池编号": battery,
        "电池电压": voltage,
        "采样时间": sample,
        "接收时间": received,
        "读数类型": reading_type,
        "归属装机": str(install.get("id")) if install else "",
        "归属装机状态": str(install.get("status", "")) if install else "",
        "采用状态": adopt_state,
        "负责人": operator,
        "附注": note,
    }
    rows.append(row)

    power = power_for(beacon, create=True, operator=operator)
    if power is not None:
        refresh_power_from_install(beacon)
        if adopt_state == "已采用":
            for other in rows:
                if (other is not row and other.get("航标编号") == beacon
                        and other.get("采用状态") == "已采用"):
                    other["采用状态"] = "被取代"
            power["电池电压"] = voltage
            power["检测日期"] = sample
            power["_current_reading"] = row["id"]
            power["采用装机状态"] = str(install.get("status", "")) if install else ""
        elif reading_type == "当前读数":
            # 新装机尚未生效：读数先录取，等交接结果再决定是否可作当前判定。
            power["_pending_reading"] = row["id"]

    message = f"电压记录已入账（{reading_type}"
    if install is not None:
        message += f"，归属装机 {install.get('id')} / {install.get('电池编号')}"
    message += "）"
    if reading_type == "迟到历史读数":
        message += "；换装前采集，不参与新电池当前判定"
    elif adopt_state == "待采用":
        message += "；新装机尚待核验，先录取待采用"
    return row, message


def adopt_pending_for_install(install: dict[str, Any]) -> dict[str, Any] | None:
    """现场装机联核验后，把该装机期先录取的当前读数补采用。"""
    beacon = str(install.get("航标编号", ""))
    rows = [
        row for row in store.rows("reading")
        if row.get("航标编号") == beacon
        and str(row.get("归属装机", "")) == str(install.get("id"))
        and row.get("读数类型") == "当前读数"
    ]
    if not rows:
        return None
    chosen = max(rows, key=lambda row: (str(row.get("采样时间", "")), int(row.get("id", 0))))
    for row in store.rows("reading"):
        if (row.get("航标编号") == beacon and row.get("采用状态") == "已采用"
                and row is not chosen):
            row["采用状态"] = "被取代"
    chosen["采用状态"] = "已采用"
    chosen["pending"] = False
    power = power_for(beacon, create=True)
    if power is not None:
        power["电池电压"] = chosen.get("电池电压", "")
        power["检测日期"] = chosen.get("采样时间", "")
        power["_current_reading"] = chosen["id"]
        power["采用装机状态"] = install.get("status", "")
    return chosen


# ---------------------------------------------------------------- 电源核查


def _check_basis(
    install: dict[str, Any],
    reading: dict[str, Any],
) -> dict[str, Any]:
    return {
        "装机记录": install.get("id"),
        "交接编号": install.get("交接编号", ""),
        "航标编号": install.get("航标编号", ""),
        "电池编号": install.get("电池编号", ""),
        "装机状态": install.get("status", ""),
        "装机时间": install.get("装机时间", ""),
        "现场装机联": install.get("现场装机联", ""),
        "旧电池回库点验": install.get("旧电池回库点验", ""),
        "交接状态": handover_state(install),
        "读数记录": reading.get("id"),
        "电池电压": reading.get("电池电压", ""),
        "采样时间": reading.get("采样时间", ""),
        "读数类型": reading.get("读数类型", ""),
    }


def _basis_text(basis: dict[str, Any]) -> str:
    return (
        f"{basis['装机记录']}号装机（{basis['航标编号']} / {basis['电池编号']}"
        f" / {basis['装机状态']} / 现场装机联：{basis['现场装机联']}"
        f" / 旧电池回库点验：{basis['旧电池回库点验']}）"
        f"，采用 {basis['电池电压']} @ {basis['采样时间']}"
    )


def perform_check(
    power: dict[str, Any],
    values: dict[str, Any],
    *,
    resume: bool = False,
) -> tuple[dict[str, Any], str]:
    """提交或接续电源核查；同一电源待办只有一条申请，不重复开单。"""
    beacon = str(power.get("航标编号", ""))
    operator = str(_pick(values, "负责人", "operator", default=power.get("负责人", "")) or "")
    started = str(power.get("核查发起时间", "") or "") or now_text()
    power["核查发起时间"] = started
    power["_check_attempts"] = int(power.get("_check_attempts", 0) or 0) + 1

    reading: dict[str, Any] | None = None
    sample_value = _pick(values, "采样时间", "sample_time")
    battery_value = _pick(values, "电池编号", "battery")
    voltage_value = _pick(values, "电池电压", "voltage")

    if voltage_value not in (None, ""):
        # 只复用完全相同的读数；不同电压必须作为新读数入账，不能并入旧记录。
        matches = [
            row for row in store.rows("reading")
            if row.get("航标编号") == beacon
            and str(row.get("电池电压", "")) == str(voltage_value)
            and (not battery_value or row.get("电池编号") == battery_value)
            and (not sample_value
                 or row.get("采样时间") == normalize_time(sample_value))
        ]
        if matches:
            reading = max(
                matches,
                key=lambda row: (str(row.get("采样时间", "")), int(row.get("id", 0))),
            )
        else:
            recorded, message = record_reading({
                "航标编号": beacon,
                "电池编号": battery_value or "",
                "电池电压": voltage_value,
                "采样时间": sample_value,
                "负责人": operator,
                "附注": "电源核查随附读数",
            })
            if recorded is None:
                power["核查状态"] = "待依据"
                power["待办状态"] = "待办"
                power["待办类型"] = "电源核查"
                power["上次待依据原因"] = message
                return power, f"电源核查未受理：{message}"
            reading = recorded
    else:
        target_battery = str(battery_value or "")
        target_sample = normalize_time(sample_value) if sample_value else ""
        candidates = [
            row for row in store.rows("reading")
            if row.get("航标编号") == beacon
            and (not target_battery or row.get("电池编号") == target_battery)
            and (not target_sample or row.get("采样时间") == target_sample)
        ]
        if candidates:
            reading = max(
                candidates,
                key=lambda row: (str(row.get("采样时间", "")), int(row.get("id", 0))),
            )
        else:
            adopted = [
                row for row in store.rows("reading")
                if row.get("航标编号") == beacon and row.get("采用状态") == "已采用"
            ]
            if adopted:
                reading = max(
                    adopted,
                    key=lambda row: (str(row.get("采样时间", "")), int(row.get("id", 0))),
                )

    reason = ""
    install: dict[str, Any] | None = None
    if reading is None:
        reason = "未找到可采用的电压读数"
    else:
        install = install_for_sample(beacon, str(reading.get("采样时间", "")))
        if install is None:
            reason = "未找到该读数对应的装机依据"
        elif reading.get("读数类型") != "当前读数":
            reason = "该读数为换装前采集的迟到历史读数，不能作为新装机的当前判定"
        elif install.get("status") not in ADOPTABLE_STATUSES:
            reason = (
                f"装机记录 {install.get('id')} 状态为{install.get('status')}，"
                "尚不能作为当前装机依据"
            )
        else:
            current = current_install(beacon)
            if current is None or current.get("id") != install.get("id"):
                reason = "该读数不属于当前在役装机，不能作为当前判定"

    if reason:
        power["核查状态"] = "待依据"
        power["待办状态"] = "待办"
        power["待办类型"] = "电源核查"
        power["上次待依据原因"] = reason
        power["核查结论"] = f"电源核查待装机依据：{reason}"
        power.pop("受理", None)
        power["受理"] = {
            "accepted": False,
            "state": "待装机依据",
            "reason": reason,
            "application": power.get("id"),
            "started_at": started,
            "resumable": True,
        }
        return power, f"电源核查待装机依据：{reason}（同一申请已记录，可接续）"

    assert install is not None and reading is not None
    basis = _check_basis(install, reading)
    resumed = bool(int(power.get("_check_attempts", 1)) > 1 or resume or power.get("核查状态") == "待依据")
    power["核查状态"] = "已受理"
    power["核查受理时间"] = now_text()
    power["受理时机"] = "依据补齐后受理" if resumed else "提交时受理"
    power["受理时交接状态"] = basis["交接状态"]
    power["核查依据"] = basis
    power["核查采用装机状态"] = basis["装机状态"]
    power["核查采用读数"] = f"{basis['电池电压']} @ {basis['采样时间']}（记录 {basis['读数记录']}）"
    power["核查结论"] = f"电源核查已受理，采用{basis['电池编号']}装机依据：{_basis_text(basis)}"
    power["待办状态"] = "已办结"
    power["上次待依据原因"] = ""
    power["电池电压"] = basis["电池电压"]
    power["检测日期"] = basis["采样时间"]
    power["当前电池"] = basis["电池编号"]
    power["采用装机状态"] = basis["装机状态"]
    power["_current_reading"] = reading["id"]
    # 核查只留存依据，不改写待办里的换装结论；电源状态按在役交接结果切换采用装机。
    power["status"] = "已确认"
    power["pending"] = False
    for other in store.rows("reading"):
        if (other.get("航标编号") == beacon and other.get("采用状态") == "已采用"
                and other is not reading):
            other["采用状态"] = "被取代"
    reading["采用状态"] = "已采用"
    reading["pending"] = False
    if operator:
        power["负责人"] = operator
    power["受理"] = {
        "accepted": True,
        "state": "已受理",
        "application": power.get("id"),
        "started_at": started,
        "accepted_at": power["核查受理时间"],
        "timing": power["受理时机"],
        "basis": basis,
        "resumable": False,
    }
    return power, (
        f"电源核查已受理（{power['受理时机']}），采用 {basis['电池编号']} "
        f"{basis['电池电压']} @ {basis['采样时间']}，装机依据 {basis['装机记录']} "
        f"状态 {basis['装机状态']}，当时交接状态：{basis['交接状态']}"
    )


def latest_reading(beacon: str, battery: str = "") -> dict[str, Any] | None:
    rows = [
        row for row in store.rows("reading")
        if row.get("航标编号") == beacon and (not battery or row.get("电池编号") == battery)
    ]
    if not rows:
        return None
    return max(rows, key=lambda row: (str(row.get("采样时间", "")), int(row.get("id", 0))))


def beacon_summary(beacon: str) -> dict[str, Any]:
    """给「另一班从服务端确认能否继续下一步」的只读汇总。"""
    current = current_install(beacon)
    power = power_for(beacon)
    return {
        "航标编号": beacon,
        "当前装机": receipt(current),
        "装机记录": [receipt(row) for row in installs(beacon)],
        "电压记录": [
            {
                "id": row.get("id"),
                "电池编号": row.get("电池编号"),
                "电池电压": row.get("电池电压"),
                "采样时间": row.get("采样时间"),
                "读数类型": row.get("读数类型"),
                "采用状态": row.get("采用状态"),
                "归属装机": row.get("归属装机"),
            }
            for row in store.rows("reading") if row.get("航标编号") == beacon
        ],
        "电源状态": public(power) if power is not None else None,
        "可否继续电源核查": bool(current and current.get("status") in ADOPTABLE_STATUSES),
    }


# ---------------------------------------------------------------- 换装交接动作


def _handover_id(beacon: str, battery: str, installed_at: str) -> str:
    stamp = installed_at[:16].replace("-", "").replace(" ", "T").replace(":", "")
    return f"H-{beacon}-{battery}-{stamp}"


def reattribute_readings(beacon: str) -> None:
    """换装或核验后，按采样时刻重算每条读数的装机期归属。"""
    current = current_install(beacon)
    for row in store.rows("reading"):
        if row.get("航标编号") != beacon:
            continue
        install = install_for_sample(beacon, str(row.get("采样时间", "")))
        if install is None:
            row["归属装机"] = ""
            row["归属装机状态"] = ""
            row["读数类型"] = "待归属"
            if row.get("采用状态") == "已采用":
                row["采用状态"] = "未采用"
            continue
        row["归属装机"] = str(install.get("id"))
        row["归属装机状态"] = str(install.get("status", ""))
        if _end(install):
            row["读数类型"] = "迟到历史读数"
            if row.get("采用状态") == "已采用":
                row["采用状态"] = "被取代"
            continue
        row["读数类型"] = "当前读数"
        adoptable = (
            install.get("status") in ADOPTABLE_STATUSES
            and current is not None
            and current.get("id") == install.get("id")
        )
        if not adoptable and row.get("采用状态") == "已采用":
            row["采用状态"] = "被取代"
        elif adoptable and row.get("采用状态") in ("未采用", ""):
            row["采用状态"] = "待采用"


def _slip_verified(value: Any) -> bool:
    text = str(value or "").strip()
    return text in ("已核验", "核验通过", "已签收", "已核对")


def receive_handover(
    values: dict[str, Any],
    *,
    operator: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """接收在役电池换装交接：锁定航标当前装机，登记新装机并回写电源待办。"""
    beacon = str(_pick(values, "航标编号", "beacon", "beacon_code", default="") or "").strip()
    battery = str(_pick(values, "电池编号", "battery", "new_battery", default="") or "").strip()
    old_battery = str(_pick(values, "换下电池", "old_battery", default="") or "").strip()
    operator = str(_pick(values, "负责人", "operator", default=operator) or "")
    note = str(_pick(values, "附注", "note", default="") or "")
    if not beacon:
        return None, "换装交接缺少航标编号"
    if not battery:
        return None, "换装交接缺少新装电池编号"
    try:
        installed_at = normalize_time(
            _pick(values, "装机时间", "换装时间", "installed_at"))
    except ValueError as error:
        return None, str(error)
    handover_id = str(_pick(values, "交接编号", "handover_id", default="") or "").strip()
    if not handover_id:
        handover_id = _handover_id(beacon, battery, installed_at)
    field_slip = str(_pick(values, "现场装机联", "field_slip", default="") or "").strip()
    slip_verified = is_signed_slip(_pick(values, "现场装机联核验", "slip_verified", default=False))
    if _slip_verified(field_slip):
        slip_verified = True
    if not field_slip:
        field_slip = "已签收" if slip_verified else "未核验"

    existing = find_handover(handover_id)
    if existing is not None:
        # 应答丢失后重连：同一交接编号只回放原回执，不重复建装机。
        refresh_power_from_install(beacon)
        return existing, (
            f"换装交接 {handover_id} 已接收，回执原样返回"
            f"（装机 {existing['id']}，状态 {existing.get('status')}）"
        )

    current = current_install(beacon)
    if current is not None and current.get("status") == "待核验":
        return None, (
            f"航标 {beacon} 的上一段换装（装机 {current.get('id')}）现场装机联尚未核验，"
            "不能再次换装"
        )
    if current is not None and _start(current) > installed_at:
        return None, (
            f"航标 {beacon} 在 {_start(current)} 已有更新装机 {current.get('id')}，"
            "不能把换装时间回退到更早时刻"
        )
    if current is not None and _start(current) == installed_at:
        return None, (
            f"航标 {beacon} 在 {installed_at} 已有一条生效装机 {current.get('id')}，"
            "同一时刻只允许一个生效装机"
        )
    if current is not None:
        if old_battery and current.get("电池编号") != old_battery:
            return None, (
                f"航标 {beacon} 当前在役电池是 {current.get('电池编号')}，"
                f"与换下电池 {old_battery} 不符"
            )
        if not old_battery:
            old_battery = str(current.get("电池编号", ""))
    if old_battery and old_battery == battery:
        return None, "换下电池与新装电池不能相同"

    previous = None
    if old_battery:
        previous, _ = ensure_previous_install(
            beacon=beacon,
            old_battery=old_battery,
            handover_time=installed_at,
            handover_id=handover_id,
            operator=operator,
        )
        if previous is not None and previous.get("status") == "在役":
            close_install(previous, installed_at)

    status = "在役" if slip_verified or not old_battery else "待核验"
    install = make_install(
        beacon=beacon,
        battery=battery,
        old_battery=old_battery,
        installed_at=installed_at,
        status=status,
        handover_id=handover_id,
        field_slip=field_slip if old_battery else (field_slip or "无需核验"),
        return_state="待点验" if old_battery else "无需点验",
        previous_id=previous.get("id") if previous else None,
        operator=operator,
        note=note,
        accepted_at=now_text(),
    )
    if not old_battery:
        install["读数可采用"] = True
        install["pending"] = False

    clear_adopted(beacon)
    refresh_power_from_install(beacon)
    reattribute_readings(beacon)
    power = power_for(beacon, create=True, operator=operator)
    if power is not None:
        power["待办类型"] = "换装交接"
        power["待办状态"] = "待现场装机联核验" if status == "待核验" else (
            "待旧电池回库点验" if old_battery else "已办结")
        power["换装结论"] = (
            f"{beacon} 于 {installed_at} 由 {old_battery or '无'} 换装为 {battery}，"
            f"交接 {handover_id}，装机记录 {install['id']}，当前状态 {status}"
        )
        power["最近交接"] = receipt(install)
    if status == "在役":
        adopt_pending_for_install(install)
    return install, (
        f"换装交接已接收：{beacon} 于 {installed_at} 由 {old_battery or '无'} "
        f"换为 {battery}，装机记录 {install['id']} 状态 {status}"
        + ("，现场装机联已核验" if status == "在役" else "，待核验现场装机联")
        + ("，旧电池待回库点验" if old_battery and status == "在役" else "")
    )


def verify_slip(install: dict[str, Any], values: dict[str, Any] | None = None) -> tuple[dict[str, Any], str]:
    values = values or {}
    if install.get("status") == "已归档":
        return install, f"装机记录 {install.get('id')} 已归档，不能再核验"
    slip = str(_pick(values, "现场装机联", "field_slip", default=install.get("现场装机联", "")) or "")
    if not is_signed_slip(slip):
        return install, "缺少现场装机联签收信息，无法核验实际装机"
    install["现场装机联"] = slip if slip not in ("", "未核验", "待核验") else "已核验"
    install["status"] = "在役"
    install["读数可采用"] = True
    install["pending"] = bool(
        install.get("换下电池") and install.get("旧电池回库点验") == "待点验")
    install["核验时间"] = now_text()
    beacon = str(install.get("航标编号", ""))
    refresh_power_from_install(beacon)
    reattribute_readings(beacon)
    adopted = adopt_pending_for_install(install)
    power = power_for(beacon, create=True)
    if power is not None:
        power["待办类型"] = "换装交接"
        power["待办状态"] = (
            "待旧电池回库点验" if install["pending"] else "已办结")
        power["换装结论"] = (
            f"{beacon} 装机 {install.get('id')}（{install.get('电池编号')}）"
            f"现场装机联已核验，交接结果：{handover_state(install)}"
        )
        power["采用装机状态"] = install.get("status", "")
        power["最近交接"] = receipt(install)
    message = (
        f"现场装机联已核验：装机 {install.get('id')} 转为在役，"
        f"读数可采用；旧电池回库点验：{install.get('旧电池回库点验') or '无'}"
    )
    if adopted is not None:
        message += f"；先录取的 {adopted.get('电池电压')} @ {adopted.get('采样时间')} 已补采用"
    return install, message


def verify_return(
    install: dict[str, Any],
    values: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    values = values or {}
    current = install.get("status")
    if current == "在役":
        return install, f"装机记录 {install.get('id')} 仍在役，不能办理回库点验"
    if not install.get("换下电池") and current != "待回库":
        return install, f"装机记录 {install.get('id')} 没有待回库电池"
    result = str(_pick(values, "点验结果", "return_state", default="已点验") or "已点验")
    if result not in ("已点验", "无需点验"):
        return install, f"回库点验结果「{result}」无法确认旧电池已回库"
    install["旧电池回库点验"] = result
    install["点验时间"] = now_text()
    install["status"] = "已归档"
    install["pending"] = False
    install["读数可采用"] = False
    for row in store.rows("installation"):
        # 下一段装机的换下电池就是这一枚：把它的回库状态一并补齐。
        if (row.get("原装机") == str(install.get("id"))
                and str(row.get("换下电池", "")) == str(install.get("电池编号", ""))):
            row["旧电池回库点验"] = result
            row["pending"] = False
    beacon = str(install.get("航标编号", ""))
    refresh_power_from_install(beacon)
    reattribute_readings(beacon)
    power = power_for(beacon, create=True)
    if power is not None:
        power["待办类型"] = "换装交接"
        power["待办状态"] = "已办结"
        power["换装结论"] = (
            f"{beacon} 装机 {install.get('id')} 的旧电池 "
            f"{install.get('电池编号')} 已回库点验"
        )
        power["最近交接"] = receipt(install)
    return install, f"旧电池 {install.get('电池编号')} 回库点验完成，装机记录 {install.get('id')} 已归档"


def return_previous_for(install: dict[str, Any]) -> dict[str, Any] | None:
    """新装机行上补办旧电池回库时，找到待回库的上一段装机。"""
    beacon = str(install.get("航标编号", ""))
    candidates = [
        row for row in installs(beacon)
        if row.get("id") != install.get("id") and row.get("status") == "待回库"
    ]
    return candidates[-1] if candidates else None
