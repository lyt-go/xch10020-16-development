"""项目登记领域服务：结题归档须先核销本项目全部整改事项，并封存逐项凭据快照。"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ProjectRegisterService(BaseModuleService):
    MODULE = "project_register"
    ENTITY = "勘察项目"
    OPERATION_TERM = "确认立项"
    ACTION_HOLD = None
    LIST_FIELDS = ["项目编号", "项目名称", "工程地点", "勘察阶段", "建设单位", "项目负责人", "登记日期", "备注说明"]
    REQUIRED_FIELDS = ["项目编号", "项目名称", "工程地点"]
    STATUS_ORDER = ["待立项", "已立项", "勘察中", "已结题"]
    ACTION_RULES = {"确认立项": "已立项", "启动勘察": "勘察中", "结题归档": "已结题"}
    NEGATIVE_ACTIONS = []

    CLOSE_ACTION = "结题归档"
    CLOSED_STATUS = "已结题"
    RECTIFY_MODULE = "rectify_item"
    SNAPSHOT_KEY = "结题归档快照"
    LEDGER_KEYS = ["事项编号", "审查记录", "不符合项", "整改凭据", "整改人", "复查人", "复查意见", "核销日期"]
    WAITING_HINT = {
        "待整改": "待提交整改凭据（等新凭据）",
        "待复查": "复查在途（等复查结果；凭据与在途复查冲突，须待复查办结）",
        "复查退回": "复查未通过，待重新补证并提后续复审（等新凭据）",
    }

    def rectify_items(self, project_code: str) -> list[dict[str, Any]]:
        """本项目的整改事项；其他工程的同号事项不参与核销判断。"""
        return [
            row for row in store.rows(self.RECTIFY_MODULE)
            if str(row.get("所属项目") or "").strip() == project_code
        ]

    def _run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        if action != self.CLOSE_ACTION:
            return super()._run_action(entry_id, action, remark)
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        code = str(entry.get("项目编号") or "").strip()
        if entry.get("status") == self.CLOSED_STATUS:
            # 幂等：已结题项目重复提交不再产生新的归档记录
            receipt = (entry.get(self.SNAPSHOT_KEY) or {}).get("回执编号", "")
            suffix = f"，回执{receipt}" if receipt else ""
            return entry, f"{self.ENTITY}{code}已结题归档{suffix}，重复提交未产生新记录"
        items = self.rectify_items(code) if code else []
        open_items = [row for row in items if row.get("status") != "已核销"]
        if open_items:
            lines = []
            for row in open_items:
                hint = self.WAITING_HINT.get(row.get("status"), f"状态{row.get('status')}待处理")
                lines.append(f"事项{row.get('事项编号')}（{row.get('不符合项')}）：{hint}")
            detail = "；".join(lines)
            return None, f"结题归档未办结：{detail}。共{len(open_items)}项整改事项未核销，不能结题"
        today = date.today().isoformat()
        receipt = f"JT-{code}-{today}"
        entry["status"] = self.CLOSED_STATUS
        entry["pending"] = False
        entry["abnormal"] = False
        entry[self.SNAPSHOT_KEY] = {
            "回执编号": receipt,
            "本次处置": self.CLOSE_ACTION,
            "办结日期": today,
            "整改核销清册": [
                {key: item.get(key, "") for key in self.LEDGER_KEYS}
                for item in items
            ],
            "清册条目": len(items),
        }
        return entry, f"{self.ENTITY}已结题归档，核销整改事项{len(items)}项，回执{receipt}"
