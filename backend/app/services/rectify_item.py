"""整改事项领域服务：不符合项按项目逐条整改、提交凭据、复查与核销。

状态流转：待整改 → 待复查 → 已核销；复查未通过走「复查退回」，撤回凭据回到「待整改」。
核销以（所属项目 + 事项编号）为准，其他工程的同号事项互不影响。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class RectifyItemService(BaseModuleService):
    MODULE = "rectify_item"
    ENTITY = "整改事项"
    OPERATION_TERM = "提交补证"
    ACTION_HOLD = None
    LIST_FIELDS = ["事项编号", "所属项目", "审查记录", "不符合项", "整改凭据", "整改人", "复查人", "复查意见", "核销日期", "备注说明"]
    REQUIRED_FIELDS = ["事项编号", "所属项目", "审查记录", "不符合项"]
    STATUS_ORDER = ["待整改", "待复查", "复查退回", "已核销"]
    ACTION_RULES = {"提交补证": "待复查", "复查通过": "已核销", "复查退回": "复查退回", "撤回凭据": "待整改"}
    NEGATIVE_ACTIONS = ["复查退回"]
    TERMINAL_STATUS = "已核销"

    def _validate_create(self, values: dict[str, Any]) -> list[str]:
        errors = super()._validate_create(values)
        if errors:
            return errors
        project = str(values.get("所属项目") or "").strip()
        code = str(values.get("事项编号") or "").strip()
        clash = next(
            (row for row in store.rows(self.MODULE)
             if str(row.get("所属项目") or "").strip() == project
             and str(row.get("事项编号") or "").strip() == code),
            None,
        )
        if clash is not None:
            return [f"事项{code}在项目{project}已登记（id={clash['id']}），同一项目内事项编号不得重复"]
        return []

    def _run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        handlers = {
            "提交补证": self._submit_evidence,
            "复查通过": self._write_off,
            "复查退回": self._return_for_rectify,
            "撤回凭据": self._withdraw_evidence,
        }
        handler = handlers.get(action)
        if handler is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        return handler(entry, (remark or "").strip())

    @staticmethod
    def _label(entry: dict[str, Any]) -> str:
        return f"事项{entry.get('事项编号', '')}（{entry.get('不符合项', '')}）"

    def _submit_evidence(self, entry: dict[str, Any], remark: str) -> tuple[dict[str, Any] | None, str]:
        status = entry.get("status")
        label = self._label(entry)
        if status == self.TERMINAL_STATUS:
            return None, f"{label}已核销，无需再提交补证"
        if status == "待复查":
            return None, f"{label}复查在途，重复提交无效，请待复查办结"
        if remark:
            entry["整改凭据"] = remark
        if not str(entry.get("整改凭据") or "").strip():
            return None, f"{label}缺少整改凭据，无法提交复查"
        entry["status"] = "待复查"
        entry["pending"] = True
        entry["abnormal"] = False
        return entry, f"{label}已提交补证，待复查"

    def _write_off(self, entry: dict[str, Any], remark: str) -> tuple[dict[str, Any] | None, str]:
        status = entry.get("status")
        label = self._label(entry)
        if status == self.TERMINAL_STATUS:
            # 幂等：复查通过后的重复提交不再产生新的核销记录
            return entry, f"{label}已核销，本次重复提交未产生新记录"
        if status != "待复查":
            return None, f"{label}尚未提交补证，不能复查核销"
        entry["复查意见"] = remark or "复查通过，同意核销"
        entry["核销日期"] = date.today().isoformat()
        entry["status"] = self.TERMINAL_STATUS
        entry["pending"] = False
        entry["abnormal"] = False
        return entry, f"{label}复查通过，已核销"

    def _return_for_rectify(self, entry: dict[str, Any], remark: str) -> tuple[dict[str, Any] | None, str]:
        status = entry.get("status")
        label = self._label(entry)
        if status == self.TERMINAL_STATUS:
            return None, f"{label}已核销并封存，不能退回"
        if status != "待复查":
            return None, f"{label}未在复查中，不能退回"
        entry["复查意见"] = remark or "复查未通过，仍需整改"
        entry["status"] = "复查退回"
        entry["pending"] = True
        entry["abnormal"] = True
        return entry, f"{label}复查未通过，已退回整改"

    def _withdraw_evidence(self, entry: dict[str, Any], remark: str) -> tuple[dict[str, Any] | None, str]:
        status = entry.get("status")
        label = self._label(entry)
        if status == "待复查":
            return None, f"{label}复查在途，凭据与在途复查冲突，不能撤回"
        if status == self.TERMINAL_STATUS:
            return None, f"{label}已核销，凭据已封存，不能撤回"
        if not str(entry.get("整改凭据") or "").strip():
            return None, f"{label}暂无可撤回的整改凭据"
        entry["整改凭据"] = ""
        entry["status"] = "待整改"
        entry["pending"] = True
        entry["abnormal"] = False
        return entry, f"{label}已撤回整改凭据，待重新补证"
