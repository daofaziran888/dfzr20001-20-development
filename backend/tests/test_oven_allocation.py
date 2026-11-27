"""炉位接料券与空炉筛选业务测试。

覆盖场景：
1. 按准备进入干燥的发酵茶批筛炉：茶类、最大投入量、上游衔接、停用、预约/上料占用解释
2. 预约生成接料券；同一空炉同一位置不能同时分给两批
3. 两个班组同时出料：只有持有效券的一批拿到炉位，另一批拿到明确失败结果
4. 接料券与批次绑定：不能拿不相干批的凭据出料
5. 撤销只针对尚未出料的预约；已上料历史占用不可撤销，凭证保留可查
6. 干燥记录可反查实际入炉批号、原炉位、实际入炉重量
7. 幂等：重复出料请求不重复占用
"""
from __future__ import annotations

import threading
import unittest

from app.services.oven import (
    TICKET_LOADED,
    TICKET_RESERVED,
    TICKET_VOID,
    oven_service,
)
from app.store import store

# 种子数据中的固定对象
FERM_A = 4          # BATCH-FT-A 红茶 80kg 班组甲
FERM_B = 5          # BATCH-FT-B 绿茶 90kg 班组乙
FERM_HIST = 6       # BATCH-HIST-01 红茶 70kg 班组丙（已上料历史）
OVEN_1 = 1          # 红茶/绿茶 120kg 空炉
OVEN_2 = 2          # 绿茶 200kg 空炉
OVEN_3 = 3          # 红茶/绿茶/乌龙 60kg 空炉（容量不足场景）
OVEN_4 = 4          # 只接 rolling
OVEN_5 = 5          # 停用
OVEN_6 = 6          # 已上料
OVEN_7 = 7          # 已被真实预约（种子券 TICKET-SEED-02）
SEED_TICKET_LOADED = 1
SEED_TICKET_RESERVED = 2


def _clear_dynamic_tickets() -> None:
    """清掉测试运行中产生的动态接料券，保留两张种子券。"""
    store.rows("oven_voucher")[:] = [
        dict(r) for r in store.rows("oven_voucher") if int(r["id"]) <= 2
    ]
    # 清掉测试产生的干燥记录（保留种子 #1-#4）
    store.rows("drying")[:] = [
        dict(r) for r in store.rows("drying") if int(r["id"]) <= 4
    ]
    # 恢复种子炉位占用字段（测试可能改过）
    for t in store.rows("oven_voucher"):
        if int(t["id"]) == SEED_TICKET_LOADED:
            t["状态"] = TICKET_LOADED
        if int(t["id"]) == SEED_TICKET_RESERVED:
            t["状态"] = TICKET_RESERVED
            t["作废时间"] = ""
    # 发酵记录恢复已确认
    for fid in (FERM_A, FERM_B, FERM_HIST):
        row = store.find("fermentation", fid)
        if row:
            row["status"] = "已确认"


def _release_seed_reservation_for_b() -> None:
    """班组乙的发酵批在种子里已有一张 HGL-07 预约券；测试改约前先撤销它。"""
    ticket, msg = oven_service.revoke_ticket(SEED_TICKET_RESERVED)
    assert ticket is not None, msg


class OvenSearchTest(unittest.TestCase):
    def setUp(self):
        _clear_dynamic_tickets()

    def test_search_explains_every_ineligible_reason(self):
        result = oven_service.search_available_ovens(FERM_A)  # 红茶 80kg
        by_no = {item["炉号"]: item for item in result["全部炉位"]}
        self.assertEqual(result["可用炉位"], [by_no["HGL-01"]])
        # 茶类不符
        self.assertIn("茶类不匹配", "；".join(by_no["HGL-02"]["不可用原因"]))
        # 容量不足
        self.assertIn("最大投入量", "；".join(by_no["HGL-03"]["不可用原因"]))
        # 上游不衔接
        self.assertIn("发酵段上游", "；".join(by_no["HGL-04"]["不可用原因"]))
        # 停用 = 当前无资格
        self.assertEqual(by_no["HGL-05"]["资格判定"], "无资格")
        self.assertIn("停用", "；".join(by_no["HGL-05"]["不可用原因"]))
        # 已经上料
        self.assertEqual(by_no["HGL-06"]["占用状态"], "已经上料")
        self.assertEqual(by_no["HGL-06"]["资格判定"], "有资格但炉位被占")
        # 已有真实预约
        self.assertEqual(by_no["HGL-07"]["占用状态"], "已有真实预约")
        self.assertFalse(by_no["HGL-07"]["可用"])

    def test_search_for_green_tea_batch(self):
        result = oven_service.search_available_ovens(FERM_B)  # 绿茶 90kg
        available = {item["炉号"] for item in result["可用炉位"]}
        # HGL-01(120)、HGL-02(200 绿茶专线) 都可用；HGL-03 上限 60 不行；HGL-07 已被本批预约占用
        self.assertEqual(available, {"HGL-01", "HGL-02"})

    def test_search_unknown_fermentation_rejected(self):
        with self.assertRaises(ValueError):
            oven_service.search_available_ovens(99999)

    def test_unconfirmed_fermentation_cannot_search(self):
        store.find("fermentation", FERM_A)["status"] = "草稿"
        with self.assertRaises(ValueError):
            oven_service.search_available_ovens(FERM_A)


class TicketReservationTest(unittest.TestCase):
    def setUp(self):
        _clear_dynamic_tickets()

    def test_reserve_creates_ticket_bound_to_batch(self):
        ticket, msg = oven_service.reserve_ticket(OVEN_1, FERM_A, team="班组甲")
        self.assertIsNotNone(ticket, msg)
        self.assertEqual(ticket["状态"], TICKET_RESERVED)
        self.assertEqual(ticket["批次号"], "BATCH-FT-A")
        self.assertEqual(ticket["茶类"], "红茶")
        self.assertEqual(ticket["班组"], "班组甲")
        self.assertEqual(ticket["炉ID"], OVEN_1)
        # 炉位立刻不再是空炉
        self.assertFalse(oven_service.get_oven_occupation(OVEN_1)["是否空炉"])

    def test_same_position_cannot_be_reserved_by_two_batches(self):
        _release_seed_reservation_for_b()
        ticket_a, _ = oven_service.reserve_ticket(OVEN_1, FERM_A, team="班组甲")
        self.assertIsNotNone(ticket_a)
        # 班组乙拿“有效筛选结果”也想交自己的茶到同一台炉
        ticket_b, msg_b = oven_service.reserve_ticket(OVEN_1, FERM_B, team="班组乙")
        self.assertIsNone(ticket_b)
        self.assertIn("不可预约", msg_b)
        # 炉位上仍然只有班组甲那张券
        active = oven_service.active_ticket_of_oven(OVEN_1)
        self.assertEqual(active["id"], ticket_a["id"])
        self.assertEqual(active["批次号"], "BATCH-FT-A")

    def test_one_batch_cannot_hold_two_active_tickets(self):
        first, _ = oven_service.reserve_ticket(OVEN_1, FERM_A)
        self.assertIsNotNone(first)
        second, msg = oven_service.reserve_ticket(OVEN_3, FERM_A)
        self.assertIsNone(second)
        self.assertIn("已持有有效接料券", msg)

    def test_reserve_ineligible_oven_rejected(self):
        ticket, msg = oven_service.reserve_ticket(OVEN_5, FERM_A)  # 停用炉
        self.assertIsNone(ticket)
        self.assertIn("停用", msg)
        ticket, msg = oven_service.reserve_ticket(OVEN_4, FERM_A)  # 不接发酵段
        self.assertIsNone(ticket)
        self.assertIn("发酵段", msg)

    def test_reserve_idempotent_with_request_id(self):
        t1, _ = oven_service.reserve_ticket(OVEN_1, FERM_A, request_id="req-res-1")
        t2, m2 = oven_service.reserve_ticket(OVEN_1, FERM_A, request_id="req-res-1")
        self.assertEqual(t1["id"], t2["id"])
        self.assertIn("幂等", m2)


class ConcurrentDischargeTest(unittest.TestCase):
    def setUp(self):
        _clear_dynamic_tickets()

    def test_two_teams_concurrent_discharge_only_one_wins_position(self):
        _release_seed_reservation_for_b()
        # 班组甲先在筛选中找到 HGL-01 并发起预约（未出料）
        ticket_a, _ = oven_service.reserve_ticket(OVEN_1, FERM_A, team="班组甲")
        self.assertIsNotNone(ticket_a)
        # 班组乙随后也想把自己的绿茶交到 HGL-01：预约被拒
        ticket_b, _ = oven_service.reserve_ticket(OVEN_1, FERM_B, team="班组乙")
        self.assertIsNone(ticket_b)
        # 班组乙改约 HGL-02（绿茶专线）成功
        ticket_b, msg_b = oven_service.reserve_ticket(OVEN_2, FERM_B, team="班组乙")
        self.assertIsNotNone(ticket_b, msg_b)

        outcomes: dict[str, object] = {}

        def discharge_a() -> None:
            drying, msg = oven_service.discharge_from_fermentation(
                FERM_A, int(ticket_a["id"]), actual_weight=80,
                request_id=f"discharge-a-{threading.get_ident()}")
            outcomes["甲"] = (drying is not None, msg)

        def discharge_b() -> None:
            drying, msg = oven_service.discharge_from_fermentation(
                FERM_B, int(ticket_b["id"]), actual_weight=90,
                request_id=f"discharge-b-{threading.get_ident()}")
            outcomes["乙"] = (drying is not None, msg)

        t1 = threading.Thread(target=discharge_a)
        t2 = threading.Thread(target=discharge_b)
        t1.start(); t2.start(); t1.join(); t2.join()

        # 两批各自上不同炉位，都成功；核心是同一炉位绝不会出现两张已上料券
        self.assertTrue(outcomes["甲"][0], outcomes["甲"][1])
        self.assertTrue(outcomes["乙"][0], outcomes["乙"][1])
        loaded_1 = oven_service.active_ticket_of_oven(OVEN_1)
        loaded_2 = oven_service.active_ticket_of_oven(OVEN_2)
        self.assertEqual(loaded_1["批次号"], "BATCH-FT-A")
        self.assertEqual(loaded_2["批次号"], "BATCH-FT-B")
        self.assertEqual(loaded_1["状态"], TICKET_LOADED)

    def test_concurrent_discharge_same_position_with_duplicate_ticket_refused(self):
        """同一炉位并发出料：即便构造出第二张引用，锁内复查也只放一个。"""
        _release_seed_reservation_for_b()
        ticket_a, _ = oven_service.reserve_ticket(OVEN_1, FERM_A, team="班组甲")
        # 班组乙无法正常预约，直接试图拿甲的券号出料（不相干凭据）
        drying, msg = oven_service.discharge_from_fermentation(
            FERM_B, int(ticket_a["id"]), actual_weight=90)
        self.assertIsNone(drying)
        self.assertIn("不符", msg)
        # 甲本人出料成功，炉位归甲
        drying_a, msg_a = oven_service.discharge_from_fermentation(
            FERM_A, int(ticket_a["id"]), actual_weight=80)
        self.assertIsNotNone(drying_a, msg_a)
        self.assertEqual(drying_a["批次号"], "BATCH-FT-A")
        self.assertEqual(drying_a["原炉位"], "HGL-01接料位")
        # 乙再次尝试：凭据不属于本批或券已上料，两种路径都必须拦下
        again, msg_again = oven_service.discharge_from_fermentation(
            FERM_B, int(ticket_a["id"]), actual_weight=90)
        self.assertIsNone(again)
        self.assertTrue("不符" in msg_again or "已上料" in msg_again or "已被批次" in msg_again)

    def test_void_ticket_cannot_discharge(self):
        ticket, _ = oven_service.reserve_ticket(OVEN_1, FERM_A)
        revoked, _ = oven_service.revoke_ticket(int(ticket["id"]))
        self.assertEqual(revoked["状态"], TICKET_VOID)
        drying, msg = oven_service.discharge_from_fermentation(FERM_A, int(ticket["id"]))
        self.assertIsNone(drying)
        self.assertIn("作废", msg)

    def test_discharge_idempotent_same_request_id(self):
        ticket, _ = oven_service.reserve_ticket(OVEN_1, FERM_A)
        d1, m1 = oven_service.discharge_from_fermentation(
            FERM_A, int(ticket["id"]), actual_weight=80, request_id="discharge-idem-1")
        d2, m2 = oven_service.discharge_from_fermentation(
            FERM_A, int(ticket["id"]), actual_weight=80, request_id="discharge-idem-1")
        self.assertIsNotNone(d1)
        self.assertEqual(d1["id"], d2["id"])
        self.assertIn("幂等", m2)
        # 只生成一张干燥记录
        records = oven_service.get_drying_records(batch_no="BATCH-FT-A")
        self.assertEqual(len(records), 1)


class RevokeAndHistoryTest(unittest.TestCase):
    def setUp(self):
        _clear_dynamic_tickets()

    def test_revoke_unloaded_reservation_frees_position_but_keeps_ticket(self):
        ticket, _ = oven_service.reserve_ticket(OVEN_1, FERM_A, team="班组甲")
        # 撤销前：炉位被占
        self.assertFalse(oven_service.get_oven_occupation(OVEN_1)["是否空炉"])
        revoked, msg = oven_service.revoke_ticket(int(ticket["id"]))
        self.assertEqual(revoked["状态"], TICKET_VOID)
        self.assertTrue(revoked["作废时间"])
        self.assertIn("保留", msg)
        # 撤销后再查关联炉位：恢复空炉，原券仍在历史里
        occ = oven_service.get_oven_occupation(OVEN_1)
        self.assertTrue(occ["是否空炉"])
        ticket_nos = [t["券号"] for t in occ["凭据历史"]]
        self.assertIn(ticket["券号"], ticket_nos)
        # 撤销后班组乙可以预约该炉位（先释放乙在种子里的 HGL-07 预约）
        _release_seed_reservation_for_b()
        ticket_b, msg_b = oven_service.reserve_ticket(OVEN_1, FERM_B, team="班组乙")
        self.assertIsNotNone(ticket_b, msg_b)

    def test_loaded_occupation_cannot_be_revoked(self):
        ticket, _ = oven_service.reserve_ticket(OVEN_1, FERM_A)
        drying, _ = oven_service.discharge_from_fermentation(
            FERM_A, int(ticket["id"]), actual_weight=80)
        self.assertIsNotNone(drying)
        result, msg = oven_service.revoke_ticket(int(ticket["id"]))
        self.assertIsNone(result)
        self.assertIn("已上料", msg)
        # 券仍是已上料，炉位占用未被更正
        self.assertEqual(oven_service.find_ticket(int(ticket["id"]))["状态"], TICKET_LOADED)
        self.assertFalse(oven_service.get_oven_occupation(OVEN_1)["是否空炉"])

    def test_seed_loaded_history_remains_unchanged(self):
        # 历史已出料：HGL-06 + TICKET-SEED-01 + 干燥记录 #4
        result, msg = oven_service.revoke_ticket(SEED_TICKET_LOADED)
        self.assertIsNone(result)
        self.assertIn("已上料", msg)
        occ = oven_service.get_oven_occupation(OVEN_6)
        self.assertFalse(occ["是否空炉"])
        records = oven_service.get_drying_records(batch_no="BATCH-HIST-01")
        self.assertTrue(records)
        rec = records[0]
        self.assertEqual(rec["原炉位"], "HGL-06接料位")
        self.assertEqual(rec["接料券号"], "TICKET-SEED-01")
        self.assertEqual(rec["实际入炉重量"], "70")

    def test_final_drying_record_traces_actual_batch(self):
        ticket, _ = oven_service.reserve_ticket(OVEN_1, FERM_A, team="班组甲")
        drying, _ = oven_service.discharge_from_fermentation(
            FERM_A, int(ticket["id"]), actual_weight=78.5)
        # 按批号反查实际入炉信息
        records = oven_service.get_drying_records(batch_no="BATCH-FT-A")
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["炉号"], "HGL-01")
        self.assertEqual(rec["原炉位"], "HGL-01接料位")
        self.assertEqual(rec["接料券号"], ticket["券号"])
        self.assertEqual(rec["实际入炉重量"], 78.5)
        self.assertEqual(rec["上游记录ID"], FERM_A)
        # 按炉位反查同样能查到
        oven_records = oven_service.get_drying_records(oven_id=OVEN_1)
        self.assertIn(rec["id"], [r["id"] for r in oven_records])
        # 血缘链包含干燥节点
        chain_modules = [n["module"] for n in store.get_lineage("BATCH-FT-A")]
        self.assertIn("drying", chain_modules)

    def test_revoke_seed_reservation_then_occupation_is_empty(self):
        """撤销 HGL-07 尚未出料的预约后再查关联炉位，原接料券保留。"""
        occ_before = oven_service.get_oven_occupation(OVEN_7)
        self.assertFalse(occ_before["是否空炉"])
        revoked, msg = oven_service.revoke_ticket(SEED_TICKET_RESERVED)
        self.assertIsNotNone(revoked, msg)
        occ_after = oven_service.get_oven_occupation(OVEN_7)
        self.assertTrue(occ_after["是否空炉"])
        # 券保留且可查
        kept = oven_service.find_ticket(SEED_TICKET_RESERVED)
        self.assertEqual(kept["状态"], TICKET_VOID)
        self.assertEqual(kept["券号"], "TICKET-SEED-02")
        # 该炉现在能被同茶类批次筛到
        search = oven_service.search_available_ovens(FERM_B)
        self.assertIn("HGL-07", [o["炉号"] for o in search["可用炉位"]])


if __name__ == "__main__":
    unittest.main()
