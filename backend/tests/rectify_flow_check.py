"""QC-08 整改复查与结题归档流程校验：直接驱动领域服务，使用独立临时数据库。

运行：cd backend && .venv/bin/python tests/rectify_flow_check.py
"""
from __future__ import annotations

import os
import sys
import tempfile

os.environ["WORKBENCH_DB"] = os.path.join(
    tempfile.mkdtemp(prefix="rectify-check-"), "check.sqlite3"
)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services import service_for  # noqa: E402

rectify = service_for("rectify_item")
projects = service_for("project_register")

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("PASS" if cond else "FAIL"), name, "" if cond else f"-> {detail}")
    if not cond:
        failures.append(name)


def item(item_id: int) -> dict:
    return rectify.get_entry(item_id)


def project(project_id: int) -> dict:
    return projects.get_entry(project_id)


def ledger_count(project_code: str) -> int:
    rows, _ = rectify.list_entries(
        filters={"所属项目": project_code}, status="已核销", page=1, size=200
    )
    return len(rows)


# 场景起点：QC-08 两项不符合项，第一项已复查通过，第二项补证待复查
check("种子：QC-08-1 已核销", item(1)["status"] == "已核销" and item(1)["核销日期"] == "2026-11-25")
check("种子：QC-08-2 待复查", item(2)["status"] == "待复查")
check("种子：别工程同号事项独立", item(3)["所属项目"] == "PROJ-0003" and item(3)["status"] == "待整改")

# 1. 复查通过后的重复提交是幂等的，不多结案
entry, message = rectify.run_action(1, "复查通过")
check("重复核销不报错也不多结案", entry is not None and "已核销" in message, message)
check("重复核销不改凭据", item(1)["核销日期"] == "2026-11-25" and ledger_count("PROJ-0008") == 1)

# 2. 复查在途时撤回同一条样品凭据冲突
entry, message = rectify.run_action(2, "撤回凭据")
check("在途复查与撤回凭据冲突", entry is None and "在途" in message and "冲突" in message, message)
check("冲突后凭据仍在", item(2)["整改凭据"] == "SAMPLE-0008送检登记补扫件" and item(2)["status"] == "待复查")

# 3. 在途复查时重复提交补证同样被拒
entry, message = rectify.run_action(2, "提交补证", "重复提交的凭据")
check("在途复查拒绝重复补证", entry is None and "在途" in message, message)

# 4. 审查人复查第二项仍有缺陷：退回；第一项已关闭的保留
entry, message = rectify.run_action(2, "复查退回", "送检记录缺检测机构章")
check("第二项复查退回", entry is not None and item(2)["status"] == "复查退回")
check("退回意见只落在本事项", item(2)["复查意见"] == "送检记录缺检测机构章")
check("第一项已关闭继续保留", item(1)["status"] == "已核销" and item(1)["复查意见"] == "比例已符合规范，同意核销")

# 5. 尚有未清事项时结题归档被挡，回执指明卡住项与等待内容
entry, message = projects.run_action(4, "结题归档")
check("未核销不能结题", entry is None and "QC-08-2" in message and "未办结" in message, message)
check("回执说明等新凭据/后续复审", "新凭据" in message or "复审" in message, message)
check("项目仍在勘察中且无快照", project(4)["status"] == "勘察中" and "结题归档快照" not in project(4))

# 6. 复查退回后可撤回凭据，回到待整改等新凭据
entry, message = rectify.run_action(2, "撤回凭据")
check("退回后可撤回凭据", entry is not None and item(2)["status"] == "待整改" and not item(2)["整改凭据"])

# 7. 没有凭据不能提交复查
entry, message = rectify.run_action(2, "提交补证")
check("缺凭据不能提交复查", entry is None and "凭据" in message, message)

# 8. 重新补证后进入待复查
entry, message = rectify.run_action(2, "提交补证", "SAMPLE-0008送检记录（补盖检测机构章）")
check("重新补证待复查", entry is not None and item(2)["status"] == "待复查")
check("新凭据已登记", item(2)["整改凭据"] == "SAMPLE-0008送检记录（补盖检测机构章）")

# 9. 复查通过核销第二项；误点重复提交不多结案
entry, message = rectify.run_action(2, "复查通过", "送检记录齐全，同意核销")
check("第二项复查通过核销", entry is not None and item(2)["status"] == "已核销" and item(2)["核销日期"])
first_close_date = item(2)["核销日期"]
entry, message = rectify.run_action(2, "复查通过")
check("误点重复提交幂等", entry is not None and "重复提交" in message, message)
check("核销清册仍只有两条", ledger_count("PROJ-0008") == 2 and item(2)["核销日期"] == first_close_date)

# 10. 全部核销后结题归档办结，封存逐项凭据与本次处置
entry, message = projects.run_action(4, "结题归档")
check("结题归档办结", entry is not None and project(4)["status"] == "已结题", message)
snapshot = project(4).get("结题归档快照") or {}
check("回执编号与本次处置", snapshot.get("回执编号", "").startswith("JT-PROJ-0008") and snapshot.get("本次处置") == "结题归档")
ledger = snapshot.get("整改核销清册") or []
check("清册逐项凭据齐全", len(ledger) == 2 and all(row.get("整改凭据") and row.get("复查意见") and row.get("核销日期") for row in ledger))
check("清册只含本项目事项", {row["事项编号"] for row in ledger} == {"QC-08-1", "QC-08-2"})

# 11. 已结题项目重复结题是幂等的，快照不变
entry, message = projects.run_action(4, "结题归档")
check("重复结题幂等", entry is not None and "重复提交" in message, message)
check("快照未被改写", project(4)["结题归档快照"]["回执编号"] == snapshot["回执编号"])

# 12. 已核销事项不能再退回或撤回，封存资料保持可查
entry, message = rectify.run_action(2, "复查退回")
check("已核销不能退回", entry is None and "已核销" in message, message)
entry, message = rectify.run_action(2, "撤回凭据")
check("已核销不能撤回凭据", entry is None and "封存" in message, message)
check("封存后凭据仍可查", item(2)["整改凭据"] == "SAMPLE-0008送检记录（补盖检测机构章）")

# 13. 别工程同号事项不受本项目核销与结题影响，且卡住自己的结题
check("别工程同号事项未被动", item(3)["status"] == "待整改" and not item(3)["复查意见"])
entry, message = projects.run_action(3, "结题归档")
check("别工程结题被自己的同号事项卡住", entry is None and "QC-08-1" in message and "新凭据" in message, message)
check("别工程未结题", project(3)["status"] == "勘察中")

# 14. 同一项目内事项编号不得重复登记，别的工程可用同号
entry, errors = rectify.create_entry({"事项编号": "QC-08-1", "所属项目": "PROJ-0008", "审查记录": "QC-08", "不符合项": "重复登记"})
check("同项目同号拒绝登记", entry is None and any("不得重复" in e for e in errors), str(errors))
entry, errors = rectify.create_entry({"事项编号": "QC-08-1", "所属项目": "PROJ-0002", "审查记录": "QC-02", "不符合项": "他工程同号"})
check("别工程同号允许登记", entry is not None and not errors, str(errors))

print()
if failures:
    print(f"共 {len(failures)} 项未通过：{failures}")
    sys.exit(1)
print("全部校验通过")
