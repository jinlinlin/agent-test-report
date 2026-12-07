"""短期记忆 State：贯穿整条链路的状态载体。

Agent 每一步读取/更新 State；Trace 逐轮快照 State 内容（需求文档第 9 章 state_snapshot）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class AgentState:
    user_input: str = ""
    version_name: Optional[str] = None       # 从输入抽取；为 None 触发澄清
    clarify_count: int = 0

    plan: List[str] = field(default_factory=list)
    version_info: Optional[Dict[str, Any]] = None
    bugs: Optional[List[Dict[str, Any]]] = None
    # V2-6 协助关闭 slim 列表（同产品其他版本已关闭缺陷，只带 id/status/closedDate/openedBuild）；
    # 取数层从全产品原始缺陷筛出，经 meta 交统计层计 closed_other_versions，不进 Trace 快照。
    closed_other_bugs: List[Dict[str, Any]] = field(default_factory=list)
    stats: Optional[Dict[str, Any]] = None
    stats_obj: Optional[Any] = None          # StatsResult 对象，供渲染直接使用
    conclusion_polished: bool = False        # F17：润色工具已执行标记（防规划器重复调用）
    report_markdown: Optional[str] = None
    # 无测试用例降级标记（render_report 工具 meta 回传）：报告已去除用例相关章节，
    # 回复消息需附带告知；未触发时保持 False，行为与旧版一致。
    no_test_cases: bool = False

    feishu_doc_url: Optional[str] = None     # 飞书推送成功后的文档链接（V2）
    feishu_error: str = ""                   # 飞书推送失败原因（非致命，不推翻报告）

    step: int = 0
    status: str = "running"                  # running | finished | failed | clarify | step_limit
    fail_reason: str = ""
    history: List[Dict[str, Any]] = field(default_factory=list)  # 已执行动作摘要

    def snapshot(self) -> Dict[str, Any]:
        """供 Trace 记录的轻量快照（不含大列表明细，只记规模）。"""
        return {
            "step": self.step,
            "status": self.status,
            "version_name": self.version_name,
            "has_version_info": self.version_info is not None,
            "bugs_count": len(self.bugs) if self.bugs is not None else None,
            "closed_other_bugs_count": len(self.closed_other_bugs),
            "has_stats": self.stats is not None,
            "conclusion_polished": self.conclusion_polished,
            "has_report": self.report_markdown is not None,
            "no_test_cases": self.no_test_cases,
            "feishu_doc_url": self.feishu_doc_url,
            "fail_reason": self.fail_reason,
        }
