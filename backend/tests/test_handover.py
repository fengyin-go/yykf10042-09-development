"""在役电池换装交接的领域回归测试。

运行：cd backend && .venv/bin/python -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.TemporaryDirectory()
os.environ["WORKBENCH_DB"] = str(Path(_TMP.name) / "test.sqlite3")

from app.services import service_for  # noqa: E402
from app.services import handover  # noqa: E402
from app.store import store  # noqa: E402


def battery_service():
    return service_for("battery")


def power_service():
    return service_for("power")


def reading_service():
    return service_for("reading")


def installation_service():
    return service_for("installation")


def reset():
    for name in list(store.module_names()) + ["installation", "reading"]:
        with store.edit(name):
            rows = store.rows(name)
            if name in ("installation", "reading"):
                rows.clear()
            elif name == "battery":
                rows[:] = [row for row in rows if row.get("电池编号", "").startswith("BATT-")]
            elif name == "power":
                rows[:] = [row for row in rows if str(row.get("航标编号", "")).startswith("POWE-")]


def make_power(beacon="B21"):
    entry, _ = power_service().create_entry({
        "航标编号": beacon,
        "电池电压": "—",
        "太阳能板功率": "40W",
    })
    return entry


def receive(slip_verified=True):
    entry = battery_service().list_entries(keyword="BATT-0001")[0][0]
    _, message = battery_service().run_action(entry["id"], "换装交接", {
        "航标编号": "B21",
        "电池编号": "E9",
        "换下电池": "E4",
        "装机时间": "2026-09-01 09:00:00",
        "现场装机联": "已签收" if slip_verified else "未核验",
        "现场装机联核验": slip_verified,
    })
    return handover.latest_install("B21"), message


class HandoverAttributionTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_boundary_readings_land_in_their_own_install_window(self):
        power = make_power()
        install, message = receive()
        self.assertIsNotNone(install, message)
        self.assertEqual(install["status"], "在役")

        late, message = reading_service().create_entry({
            "航标编号": "B21", "电池编号": "E4", "电池电压": "9V",
            "采样时间": "2026-09-01 08:59:00", "接收时间": "2026-09-01 09:05:00",
        })
        self.assertEqual(late["读数类型"], "迟到历史读数", message)
        self.assertEqual(late["采用状态"], "未采用")

        current, message = reading_service().create_entry({
            "航标编号": "B21", "电池编号": "E9", "电池电压": "12V",
            "采样时间": "2026-09-01 09:00:00", "接收时间": "2026-09-01 09:05:01",
        })
        self.assertEqual(current["读数类型"], "当前读数", message)
        self.assertEqual(current["采用状态"], "已采用")
        self.assertNotEqual(late["归属装机"], current["归属装机"])

        power_now = power_service().get_entry(power["id"])
        self.assertEqual(power_now["电池电压"], "12V")
        self.assertEqual(power_now["当前电池"], "E9")
        self.assertEqual(power_now["采用装机状态"], "在役")

    def test_only_one_active_install_per_beacon_at_a_moment(self):
        receive()
        entry = battery_service().list_entries(keyword="BATT-0001")[0][0]
        rejected, message = battery_service().run_action(entry["id"], "换装交接", {
            "航标编号": "B21", "电池编号": "E10", "换下电池": "E9",
            "装机时间": "2026-09-01 09:00:00",
            "现场装机联": "已签收", "现场装机联核验": True,
        })
        self.assertIsNone(rejected)
        self.assertIn("同一时刻只允许一个生效装机", message)
        active = [row for row in store.rows("installation")
                  if row.get("航标编号") == "B21" and row.get("status") == "在役"]
        self.assertEqual(len(active), 1)

        older, message = battery_service().run_action(entry["id"], "换装交接", {
            "航标编号": "B21", "电池编号": "E10", "换下电池": "E9",
            "装机时间": "2026-09-01 08:00:00",
            "现场装机联": "已签收", "现场装机联核验": True,
        })
        self.assertIsNone(older)
        self.assertIn("不能把换装时间回退", message)

    def test_old_battery_sample_never_becomes_new_battery_judgement(self):
        make_power()
        receive()
        reading_service().create_entry({
            "航标编号": "B21", "电池编号": "E4", "电池电压": "9V",
            "采样时间": "2026-09-01 08:59:00",
        })
        power = power_service().list_entries(keyword="B21")[0][0]
        result, message = power_service().run_action(power["id"], "电源核查", {
            "电池编号": "E4", "电池电压": "9V", "采样时间": "2026-09-01 08:59:00",
        })
        self.assertIsNotNone(result)
        self.assertEqual(result["核查状态"], "待依据", message)
        self.assertFalse(result["受理"]["accepted"])
        self.assertIn("迟到历史读数", message)
        self.assertEqual(result["电池电压"], "")
        self.assertEqual(result["_current_reading"], "")
        # 历史读数仍可按原电池编号和采样时刻召回。
        rows, total = reading_service().list_entries(filters={"电池编号": "E4"})
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["采样时间"], "2026-09-01 08:59:00")
        self.assertEqual(rows[0]["读数类型"], "迟到历史读数")


class HandoverCheckTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_check_accepted_before_full_receipt_keeps_basis(self):
        make_power()
        receive(slip_verified=True)
        reading_service().create_entry({
            "航标编号": "B21", "电池编号": "E9", "电池电压": "12V",
            "采样时间": "2026-09-01 09:00:00",
        })
        power = power_service().list_entries(keyword="B21")[0][0]
        result, message = power_service().run_action(power["id"], "电源核查", {
            "电池编号": "E9", "电池电压": "12V", "采样时间": "2026-09-01 09:00:00",
        })
        self.assertEqual(result["核查状态"], "已受理", message)
        self.assertEqual(result["受理时机"], "提交时受理")
        basis = result["核查依据"]
        self.assertEqual(basis["现场装机联"], "已签收")
        self.assertEqual(basis["旧电池回库点验"], "待点验")
        self.assertFalse(result["最近交接"]["回执完整"])

        e9 = battery_service().list_entries(filters={"电池编号": "E9"})[0][0]
        returned, message = battery_service().run_action(
            e9["id"], "补办旧电池回库点验", {"点验结果": "已点验"})
        self.assertIsNotNone(returned, message)
        power_after = power_service().get_entry(power["id"])
        self.assertEqual(power_after["核查依据"], basis)
        self.assertEqual(power_after["受理时机"], "提交时受理")
        self.assertTrue(power_after["最近交接"]["回执完整"])
        self.assertEqual(power_after["交接状态"] if "交接状态" in power_after else
                         power_after["最近交接"]["交接状态"], "交接完成")

    def test_missing_basis_waits_on_same_application_and_resumes(self):
        make_power()
        # 换装已接收但现场装机联未核验：新装机尚未在役。
        install, message = receive(slip_verified=False)
        self.assertEqual(install["status"], "待核验", message)

        pre, message = reading_service().create_entry({
            "航标编号": "B21", "电池编号": "E9", "电池电压": "12V",
            "采样时间": "2026-09-01 09:00:00",
        })
        self.assertEqual(pre["读数类型"], "当前读数")
        self.assertEqual(pre["采用状态"], "待采用")

        power = power_service().list_entries(keyword="B21")[0][0]
        waiting, message = power_service().run_action(power["id"], "电源核查", {
            "电池编号": "E9", "电池电压": "12V", "采样时间": "2026-09-01 09:00:00",
        })
        self.assertEqual(waiting["核查状态"], "待依据", message)
        self.assertFalse(waiting["受理"]["accepted"])
        self.assertTrue(waiting["受理"]["resumable"])
        first_started = waiting["核查发起时间"]

        # 重连：交接回执仍可按交接编号取回。
        receipt = handover.find_handover(install["交接编号"])
        self.assertIsNotNone(receipt)
        e9 = battery_service().list_entries(filters={"电池编号": "E9"})[0][0]
        verified, message = battery_service().run_action(
            e9["id"], "核验现场装机联",
            {"现场装机联": "已签收", "交接编号": install["交接编号"]})
        self.assertIsNotNone(verified, message)
        self.assertEqual(verified["装机状态"], "在役")
        self.assertEqual(handover.latest_install("B21")["status"], "在役")

        resumed, message = power_service().run_action(power["id"], "接续电源核查", {
            "电池编号": "E9", "电池电压": "12V", "采样时间": "2026-09-01 09:00:00",
        })
        self.assertEqual(resumed["核查状态"], "已受理", message)
        self.assertEqual(resumed["受理时机"], "依据补齐后受理")
        self.assertEqual(resumed["核查发起时间"], first_started)
        self.assertEqual(resumed["核查依据"]["装机状态"], "在役")

    def test_idempotent_receive_returns_same_install(self):
        make_power()
        install, _ = receive()
        again, message = receive()
        self.assertEqual(again["id"], install["id"])
        self.assertIn("回执原样返回", message)
        rows = [row for row in store.rows("installation")
                if row.get("交接编号") == install["交接编号"]]
        self.assertEqual(len(rows), 1)

    def test_historical_9v_survives_after_reconnect(self):
        make_power()
        receive()
        reading_service().create_entry({
            "航标编号": "B21", "电池编号": "E4", "电池电压": "9V",
            "采样时间": "2026-09-01 08:59:00",
        })
        reading_service().create_entry({
            "航标编号": "B21", "电池编号": "E9", "电池电压": "12V",
            "采样时间": "2026-09-01 09:00:00",
        })
        summary = handover.beacon_summary("B21")
        by_battery = {row["电池编号"]: row for row in summary["电压记录"]}
        self.assertEqual(by_battery["E4"]["电池电压"], "9V")
        self.assertEqual(by_battery["E4"]["读数类型"], "迟到历史读数")
        self.assertEqual(by_battery["E9"]["电池电压"], "12V")
        self.assertEqual(summary["当前装机"]["装机状态"], "在役")
        self.assertTrue(summary["可否继续电源核查"])


class HandoverEdgeTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_cannot_replace_install_while_slip_unverified(self):
        make_power()
        first, _ = receive(slip_verified=False)
        self.assertEqual(first["status"], "待核验")
        entry = battery_service().list_entries(filters={"电池编号": "E9"})[0][0]
        second, message = battery_service().run_action(entry["id"], "换装交接", {
            "航标编号": "B21", "电池编号": "E10", "换下电池": "E9",
            "装机时间": "2026-09-01 10:00:00",
            "现场装机联": "已签收", "现场装机联核验": True,
        })
        self.assertIsNone(second)
        self.assertIn("现场装机联尚未核验", message)

    def test_explicit_voltage_creates_new_reading_not_reuse(self):
        make_power()
        receive()
        reading_service().create_entry({
            "航标编号": "B21", "电池编号": "E4", "电池电压": "9V",
            "采样时间": "2026-09-01 08:59:00",
        })
        power = power_service().list_entries(keyword="B21")[0][0]
        result, _ = power_service().run_action(power["id"], "电源核查", {
            "电池编号": "E9", "电池电压": "12V", "采样时间": "2026-09-01 09:00:00",
        })
        self.assertEqual(result["核查状态"], "已受理")
        rows, total = reading_service().list_entries()
        self.assertEqual(total, 2)
        self.assertEqual(rows[-1]["电池电压"], "12V")
        self.assertEqual(rows[-1]["采用状态"], "已采用")

    def test_identical_check_is_idempotent_for_reading(self):
        make_power()
        receive()
        power = power_service().list_entries(keyword="B21")[0][0]
        power_service().run_action(power["id"], "电源核查", {
            "电池编号": "E9", "电池电压": "12V", "采样时间": "2026-09-01 09:00:00",
        })
        power_service().run_action(power["id"], "电源核查", {
            "电池编号": "E9", "电池电压": "12V", "采样时间": "2026-09-01 09:00:00",
        })
        _, total = reading_service().list_entries()
        self.assertEqual(total, 1)

    def test_historical_reading_queryable_by_battery_and_time(self):
        make_power()
        receive()
        reading_service().create_entry({
            "航标编号": "B21", "电池编号": "E4", "电池电压": "9V",
            "采样时间": "2026-09-01 08:59:00",
        })
        e4, total = reading_service().list_entries(
            filters={"电池编号": "E4", "采样时间": "2026-09-01 08:59"})
        self.assertEqual(total, 1)
        self.assertEqual(e4[0]["电池电压"], "9V")
        self.assertEqual(e4[0]["读数类型"], "迟到历史读数")
        receipt = handover.install_chain("B21")
        self.assertTrue(any(row["电池编号"] == "E4" and row["装机状态"] == "待回库"
                            for row in receipt))

    def test_beacon_summary_hides_internal_fields(self):
        make_power()
        receive()
        summary = handover.beacon_summary("B21")
        power = summary["电源状态"]
        self.assertNotIn("_check_attempts", power)
        self.assertNotIn("_current_reading", power)


if __name__ == "__main__":
    unittest.main()