"""干燥炉与炉位接料券领域服务。

业务规则（对应炉位接料需求）：
1. 空炉筛选按“准备进入干燥的发酵茶批”进行，逐项核对：
   炉体运行状态、能否接发酵段上游来料、茶类是否适配、待出料重量是否超过最大投入量、
   炉位当前是否已有真实预约或已经上料。不可用必须给出明确原因，不能只返回空列表。
2. 炉位接料券与发酵批次一一绑定：凭据上写死批号/茶类/班组/重量，
   不属于该批的凭据不能用来出料。
3. 同一台炉只有一个接料位：同一时段同一炉位只能存在一张未作废（已预约/已上料）的券。
   预约与出料都在锁内完成，两个班组同时提交只有一批能拿到炉位。
4. 只允许更正“尚未办理”的占用：已预约未出料可以撤销（券保留、标记作废）；
   已上料（实际进入干燥）的历史占用不得改动，原炉位与实际入炉重量可查回。
5. 发酵出料实际消费一张未作废券，并生成带批号/炉号/原炉位/券号/实际重量的干燥记录，
   最终干燥记录可反查实际入炉的是哪一批。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any

from app.store import store

# 接料券状态
TICKET_RESERVED = "已预约"
TICKET_LOADED = "已上料"
TICKET_VOID = "已作废"
ACTIVE_TICKET_STATUS = (TICKET_RESERVED, TICKET_LOADED)

# 干燥炉运行状态
OVEN_RUNNING = "运行中"
# 发酵出料对应的上游工序标识
UPSTREAM_FERMENTATION = "fermentation"


class OvenService:
    """干燥炉资源调度服务，不继承 BaseModuleService（资源型对象，无登记状态机）。"""

    def __init__(self) -> None:
        # 预约/上料涉及“查占用 + 写券”复合操作，用锁保证同一炉位不被两批同时拿到
        self._lock = threading.RLock()

    # ── 基础读取 ──

    def list_ovens(self) -> list[dict[str, Any]]:
        return list(store.rows("drying_oven"))

    def find_oven(self, oven_id: int) -> dict[str, Any] | None:
        return store.find("drying_oven", oven_id)

    def list_tickets(self, fermentation_id: int | None = None,
                     status: str | None = None) -> list[dict[str, Any]]:
        rows = store.rows("oven_voucher")
        if fermentation_id is not None:
            rows = [r for r in rows if int(r.get("发酵记录ID", -1)) == fermentation_id]
        if status:
            rows = [r for r in rows if r.get("状态") == status]
        return rows

    def find_ticket(self, ticket_id: int) -> dict[str, Any] | None:
        return store.find("oven_voucher", ticket_id)

    def active_ticket_of_oven(self, oven_id: int) -> dict[str, Any] | None:
        """返回炉位当前未作废的接料券（已预约或已上料）。同一炉位至多一张。"""
        for row in store.rows("oven_voucher"):
            if int(row.get("炉ID", -1)) == oven_id and row.get("状态") in ACTIVE_TICKET_STATUS:
                return row
        return None

    def active_ticket_of_fermentation(self, fermentation_id: int) -> dict[str, Any] | None:
        """返回发酵批次当前持有的未作废接料券（一批同时最多持有一张）。"""
        for row in store.rows("oven_voucher"):
            if (int(row.get("发酵记录ID", -1)) == fermentation_id
                    and row.get("状态") in ACTIVE_TICKET_STATUS):
                return row
        return None

    # ── 发酵批次解析 ──

    def _load_fermentation(self, fermentation_id: int) -> dict[str, Any]:
        ferm = store.find("fermentation", fermentation_id)
        if ferm is None:
            raise ValueError(f"发酵记录 {fermentation_id} 不存在，无法按茶批筛选炉位")
        if ferm.get("status") != "已确认":
            raise ValueError(
                f"发酵记录 {fermentation_id} 状态为「{ferm.get('status')}」，须确认完成后才能申请干燥炉位")
        return ferm

    def _fermentation_context(self, ferm: dict[str, Any],
                              weight_override: float | None = None) -> dict[str, Any]:
        """从发酵记录提取筛炉所需的茶批上下文。"""
        tea_type = str(ferm.get("茶类") or "").strip()
        batch_no = str(ferm.get("批次号") or ferm.get("登记编号") or "").strip()
        team = str(ferm.get("班组") or ferm.get("负责人") or "").strip()
        if weight_override is not None:
            weight = weight_override
        else:
            weight = store.parse_weight(ferm.get("待出料重量", 0))
            if weight <= 0:
                # 回退：沿用血缘/鲜叶重量字段
                weight = store.parse_weight(ferm.get("鲜叶重量", 0))
        return {"茶类": tea_type, "批次号": batch_no, "班组": team, "重量": round(weight, 3)}

    # ── 空炉筛选（带资格解释）──

    def evaluate_oven(self, oven: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
        """对单台炉做资格判定，返回可用结论与逐条原因。"""
        reasons: list[str] = []
        checks: dict[str, Any] = {}

        running = oven.get("运行状态") == OVEN_RUNNING
        checks["炉体运行"] = {"通过": running, "说明": oven.get("运行状态", "")}
        if not running:
            reasons.append(f"炉体{oven.get('运行状态', '不可用')}，当前无资格接料")

        accept_upstream = str(oven.get("可接上游", "")).strip()
        upstream_ok = accept_upstream == UPSTREAM_FERMENTATION
        checks["上游衔接"] = {
            "通过": upstream_ok,
            "说明": f"本炉接 {accept_upstream or '未配置'} 段来料，茶批来自发酵(fermentation)段",
        }
        if not upstream_ok:
            reasons.append("该炉不接发酵段上游的货，不能给这批发酵茶凭据")

        supported = [t.strip() for t in str(oven.get("适用茶类", "")).split(",") if t.strip()]
        tea_ok = bool(ctx["茶类"]) and ctx["茶类"] in supported
        checks["茶类适配"] = {
            "通过": tea_ok,
            "说明": f"茶批为{ctx['茶类'] or '未标注茶类'}，炉位适用：{'、'.join(supported) or '未配置'}",
        }
        if not tea_ok:
            reasons.append(f"茶类不匹配：{ctx['茶类'] or '未标注'} 不在炉位适用范围")

        max_load = store.parse_weight(oven.get("最大投入量", 0))
        weight_ok = ctx["重量"] > 0 and max_load > 0 and ctx["重量"] <= max_load
        checks["最大投入量"] = {
            "通过": weight_ok,
            "说明": f"待出料 {ctx['重量']}kg / 炉位上限 {max_load}kg",
        }
        if not weight_ok:
            reasons.append(f"待出料 {ctx['重量']}kg 超过炉位最大投入量 {max_load}kg")

        # 占用判定：已上料优先于已预约提示
        active = self.active_ticket_of_oven(int(oven["id"]))
        if active is None:
            occupancy = "空炉"
            occupancy_detail = "当前无未作废接料券"
        elif active.get("状态") == TICKET_LOADED:
            occupancy = "已经上料"
            occupancy_detail = (
                f"炉位已实际上料：券 {active.get('券号')} / 批 {active.get('批次号')} "
                f"/ 入炉 {active.get('实际入炉重量')}kg")
        else:
            occupancy = "已有真实预约"
            occupancy_detail = (
                f"已被真实预约占用：券 {active.get('券号')} / 批 {active.get('批次号')} "
                f"/ 班组 {active.get('班组')} / 预约 {active.get('预约重量')}kg（尚未出料）")
        checks["炉位占用"] = {"通过": active is None, "说明": occupancy_detail}
        if active is not None:
            reasons.append(occupancy_detail)

        eligible = running and upstream_ok and tea_ok and weight_ok
        available = eligible and active is None
        return {
            "炉ID": int(oven["id"]),
            "炉号": oven.get("炉号"),
            "炉位名称": oven.get("炉位名称"),
            "适用茶类": oven.get("适用茶类"),
            "最大投入量": max_load,
            "可接上游": accept_upstream,
            "运行状态": oven.get("运行状态"),
            "占用状态": occupancy,
            "可用": available,
            "资格判定": "可用" if available else ("无资格" if not eligible else "有资格但炉位被占"),
            "不可用原因": reasons,
            "核对明细": checks,
            "当前凭证": active,
        }

    def search_available_ovens(self, fermentation_id: int,
                               weight: float | None = None) -> dict[str, Any]:
        """按准备进入干燥的发酵茶批筛选炉位，返回全部炉位的资格解释与可用清单。"""
        ferm = self._load_fermentation(fermentation_id)
        ctx = self._fermentation_context(ferm, weight)
        results = [self.evaluate_oven(oven, ctx) for oven in self.list_ovens()]
        available = [item for item in results if item["可用"]]
        return {
            "发酵记录ID": fermentation_id,
            "批次号": ctx["批次号"],
            "茶类": ctx["茶类"],
            "班组": ctx["班组"],
            "待出料重量": ctx["重量"],
            "可用炉位数": len(available),
            "可用炉位": available,
            "全部炉位": results,
        }

    # ── 预约炉位接料券 ──

    def reserve_ticket(self, oven_id: int, fermentation_id: int,
                       team: str | None = None, request_id: str = "",
                       weight: float | None = None) -> tuple[dict[str, Any] | None, str]:
        if request_id:
            cached = store.check_idempotent(request_id)
            if cached:
                return cached.get("ticket"), f"幂等: {cached.get('message', '请求已处理')}"

        with self._lock:
            try:
                ferm = self._load_fermentation(fermentation_id)
            except ValueError as exc:
                return None, str(exc)
            ctx = self._fermentation_context(ferm, weight)
            if team:
                ctx["班组"] = team

            oven = self.find_oven(oven_id)
            if oven is None:
                return None, f"干燥炉 {oven_id} 不存在"

            # 一批同时只能持有一张有效券，避免同一批占多个炉位
            held = self.active_ticket_of_fermentation(fermentation_id)
            if held is not None:
                return None, (
                    f"发酵批 {ctx['批次号']} 已持有有效接料券 {held.get('券号')}"
                    f"（炉位 {held.get('炉位名称')}），请先撤销再改约其他炉位")

            evaluation = self.evaluate_oven(oven, ctx)
            if not evaluation["可用"]:
                return None, f"炉位 {oven.get('炉号')} 不可预约：{'；'.join(evaluation['不可用原因'])}"

            rows = store.rows("oven_voucher")
            new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            ticket = {
                "id": new_id,
                "券号": f"TICKET-{int(time.time() * 1000) % 10_000_000:07d}-{new_id}",
                "炉ID": oven_id,
                "炉号": oven.get("炉号"),
                "炉位名称": oven.get("炉位名称"),
                "发酵记录ID": fermentation_id,
                "批次号": ctx["批次号"],
                "茶类": ctx["茶类"],
                "班组": ctx["班组"],
                "预约重量": ctx["重量"],
                "状态": TICKET_RESERVED,
                "预约时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "上料时间": "",
                "实际入炉重量": "",
                "干燥记录ID": "",
                "作废时间": "",
                "备注说明": "发酵工作台发起的炉位接料预约",
            }
            rows.append(ticket)
            store.log_event("oven_voucher", new_id, "reserve", {
                "oven_id": oven_id, "fermentation_id": fermentation_id,
                "batch_no": ctx["批次号"], "team": ctx["班组"],
            })
            message = (f"班组 {ctx['班组']} 已为批次 {ctx['批次号']} 预约炉位 "
                       f"{oven.get('炉位名称')}，接料券 {ticket['券号']}（未出料）")
            if request_id:
                store.record_idempotent(request_id, {"ticket": dict(ticket), "message": message})
            return ticket, message

    # ── 撤销未出料预约 ──

    def revoke_ticket(self, ticket_id: int) -> tuple[dict[str, Any] | None, str]:
        with self._lock:
            ticket = self.find_ticket(ticket_id)
            if ticket is None:
                return None, f"接料券 {ticket_id} 不存在"
            status = ticket.get("状态")
            if status == TICKET_VOID:
                return ticket, f"接料券 {ticket.get('券号')} 已作废，无需重复撤销"
            if status == TICKET_LOADED:
                # 已实际进入干燥的占用不允许更正
                return None, (
                    f"接料券 {ticket.get('券号')} 已上料（批次 {ticket.get('批次号')} "
                    f"实际进入炉位 {ticket.get('炉位名称')}），历史占用不能撤销")
            ticket["状态"] = TICKET_VOID
            ticket["作废时间"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            ticket["备注说明"] = f"{ticket.get('备注说明', '')}｜班组撤销未出料预约，凭证保留"
            store.log_event("oven_voucher", ticket_id, "revoke", {
                "oven_id": ticket.get("炉ID"), "batch_no": ticket.get("批次号"),
            })
            return ticket, (f"已撤销批次 {ticket.get('批次号')} 对炉位 "
                            f"{ticket.get('炉位名称')} 的预约，接料券 {ticket.get('券号')} 标记作废并保留")

    # ── 发酵出料：消费接料券、生成干燥记录 ──

    def discharge_from_fermentation(
        self,
        fermentation_id: int,
        ticket_id: int,
        actual_weight: float | None = None,
        request_id: str = "",
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if request_id:
            cached = store.check_idempotent(request_id)
            if cached:
                return cached.get("drying"), f"幂等: {cached.get('message', '请求已处理')}"

        with self._lock:
            try:
                ferm = self._load_fermentation(fermentation_id)
            except ValueError as exc:
                return None, str(exc)

            ticket = self.find_ticket(ticket_id)
            if ticket is None:
                return None, f"炉位接料券 {ticket_id} 不存在"
            if ticket.get("状态") == TICKET_VOID:
                return None, f"接料券 {ticket.get('券号')} 已作废，不能凭它出料"
            if ticket.get("状态") == TICKET_LOADED:
                return None, (
                    f"接料券 {ticket.get('券号')} 已被批次 {ticket.get('批次号')} 使用上料，"
                    "同一炉位不能重复接料")
            # 凭据必须属于本发酵批，不能拿不相干批的凭据
            if int(ticket.get("发酵记录ID", -1)) != fermentation_id:
                return None, (
                    f"接料券 {ticket.get('券号')} 属于批次 {ticket.get('批次号')}，"
                    f"与当前出料批次 {ferm.get('批次号')} 不符，不能使用不相干批的凭据")

            oven = self.find_oven(int(ticket["炉ID"]))
            if oven is None or oven.get("运行状态") != OVEN_RUNNING:
                return None, f"炉位 {ticket.get('炉位名称')} 当前不可用，出料被拒绝"

            # 锁内复查占用：同一炉同时段不得把同一位置分给两批
            occupier = self.active_ticket_of_oven(int(ticket["炉ID"]))
            if occupier is not None and int(occupier.get("id", -1)) != ticket_id:
                return None, (
                    f"炉位 {oven.get('炉位名称')} 已被券 {occupier.get('券号')}"
                    f"（批次 {occupier.get('批次号')}）占用，本批出料失败")

            ctx = self._fermentation_context(ferm, actual_weight)
            final_weight = ctx["重量"]
            max_load = store.parse_weight(oven.get("最大投入量", 0))
            if final_weight > max_load:
                return None, f"实际出料 {final_weight}kg 超过炉位 {oven.get('炉号')} 最大投入量 {max_load}kg"

            values = values or {}
            drying_rows = store.rows("drying")
            new_id = max((int(r.get("id", 0)) for r in drying_rows), default=0) + 1
            batch_no = ctx["批次号"]
            drying_entry: dict[str, Any] = {
                "id": new_id,
                "起始温度": values.get("起始温度", "110"),
                "终止温度": values.get("终止温度", "80"),
                "干燥时长": values.get("干燥时长", "90min"),
                "含水率": values.get("含水率", "6"),
                "登记编号": values.get("登记编号") or f"{batch_no}-DRYING",
                "负责人": values.get("负责人") or ctx["班组"],
                "生效版本": "v1",
                "备注说明": values.get("备注说明") or "发酵出料自动生成的干燥记录",
                "批次号": batch_no,
                "茶类": ctx["茶类"],
                "炉ID": int(ticket["炉ID"]),
                "炉号": ticket.get("炉号"),
                "原炉位": ticket.get("炉位名称"),
                "炉位名称": ticket.get("炉位名称"),
                "接料券号": ticket.get("券号"),
                "上游工序": UPSTREAM_FERMENTATION,
                "上游记录ID": fermentation_id,
                "实际入炉重量": final_weight,
                "上游重量": final_weight,
                "产出重量": round(final_weight * 0.95, 3),
                "status": "草稿",
                "pending": True,
                "abnormal": False,
                "frozen": False,
            }
            drying_rows.append(drying_entry)

            ticket["状态"] = TICKET_LOADED
            ticket["上料时间"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            ticket["实际入炉重量"] = final_weight
            ticket["干燥记录ID"] = new_id

            store.register_lineage(batch_no, "drying", new_id)
            store.log_event("oven_voucher", ticket_id, "discharge", {
                "fermentation_id": fermentation_id, "drying_id": new_id,
                "oven_id": ticket["炉ID"], "actual_weight": final_weight,
            })
            store.log_event("drying", new_id, "create", {
                "source": "fermentation_discharge", "ticket": ticket.get("券号"),
                "batch_no": batch_no,
            })
            message = (f"批次 {batch_no} 已凭 {ticket.get('券号')} 出料并进入炉位 "
                       f"{ticket.get('炉位名称')}，实际入炉 {final_weight}kg，干燥记录 #{new_id}")
            if request_id:
                store.record_idempotent(request_id, {"drying": dict(drying_entry), "message": message})
            return drying_entry, message

    # ── 占用与历史查询 ──

    def get_oven_occupation(self, oven_id: int) -> dict[str, Any]:
        """查炉位当前占用与全部历史凭据；只反映真实数据，不改写历史。"""
        oven = self.find_oven(oven_id)
        if oven is None:
            raise ValueError(f"干燥炉 {oven_id} 不存在")
        tickets = [r for r in store.rows("oven_voucher") if int(r.get("炉ID", -1)) == oven_id]
        tickets.sort(key=lambda r: int(r["id"]))
        active = self.active_ticket_of_oven(oven_id)
        drying_records = [
            r for r in store.rows("drying") if int(r.get("炉ID", -1)) == oven_id
        ]
        return {
            "炉ID": oven_id,
            "炉号": oven.get("炉号"),
            "炉位名称": oven.get("炉位名称"),
            "运行状态": oven.get("运行状态"),
            "当前占用": active,
            "是否空炉": active is None,
            "凭据历史": tickets,
            "干燥记录": drying_records,
        }

    def get_drying_records(self, batch_no: str | None = None,
                           oven_id: int | None = None) -> list[dict[str, Any]]:
        """干燥记录反查：按批号查实际入炉批次，或按炉查历史入炉记录。"""
        rows = store.rows("drying")
        if batch_no:
            rows = [r for r in rows if r.get("批次号") == batch_no]
        if oven_id is not None:
            rows = [r for r in rows if int(r.get("炉ID", -1)) == oven_id]
        return rows


# 全局单例
oven_service = OvenService()
