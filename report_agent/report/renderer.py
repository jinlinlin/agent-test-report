"""F4 报告渲染器：将 StatsResult 填充为 Markdown（按 6.1 章节裁剪对照表）。

同时提供失败/异常说明版报告（5.3）。渲染层不做任何计算，只搬运统计工具产出的数值。
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from ..schemas.contracts import BugRow, StatsResult
from . import templates as T


def _chart_block(charts: Optional[Dict[str, str]], key: str, item: str) -> str:
    """图表位：有对应 PNG（相对路径）则输出图片行（无 alt，避免飞书图下多描述文字），否则回退占位（不阻断）。"""
    if charts and charts.get(key):
        return f"![]({charts[key]})"
    return T.CHART_PLACEHOLDER.format(item=item)


def _remaining_summary(stats: StatsResult) -> str:
    """② 达标分支遗留概况：一行列出待解决/待验收/延期三类跟踪事项计数（与 5.1 发布建议同段，不换行成列表）。"""
    s = stats.summary
    lv = {l.level: l for l in stats.level_status_distribution}
    p2a = lv.get("P2").active if "P2" in lv else 0
    p3a = lv.get("P3").active if "P3" in lv else 0
    p4a = lv.get("P4").active if "P4" in lv else 0
    grade = (f"（含 P3 一般 {_b(p3a)} 条、P4 建议 {_b(p4a)} 条" + ("，无 P2 严重）" if p2a == 0
             else f"、P2 严重 {_b(p2a)} 条）"))
    items = [f"待解决 {_b(s.pending_resolve)} 条{grade}"]
    if s.pending_accept:
        items.append(f"待验收 {_b(s.pending_accept)} 条")
    if s.postponed:
        items.append(f"延期处理 {_b(s.postponed)} 条")
    return "发布后仍需跟踪以下遗留（不阻断准入门槛）：" + "、".join(items) + "。\n"


def _b(value) -> str:
    """把单个统计数值包成 Markdown 加粗（**N**）。仅用于正文关键统计数字，
    不碰表格（表格总计行已自带 **）、不碰门槛常量与「≥1 次」等固定措辞。"""
    return f"**{value}**"


def _module_table(stats: StatsResult) -> str:
    rows = ["| 模块 | 缺陷总数 | 已关闭 | 待解决 | 待验收 | 延期 |", "|---------------|---------|---------|---------|---------|---------|"]
    for m in stats.module_distribution:
        rows.append(f"| {m.module} | {m.total} | {m.closed} | {m.pending_resolve} | {m.pending_accept} | {m.postponed} |")
    s = stats.summary
    rows.append(f"| **总计** | **{s.total}** | **{s.closed}** | **{s.pending_resolve}** | **{s.pending_accept}** | **{s.postponed}** |")
    return "\n".join(rows)


def _level_table(stats: StatsResult) -> str:
    rows = ["| 等级 | 缺陷总数 | 激活(待解决) | 已关闭 | 待验收 | 延期 |", "|---------|---------|------------|---------|---------|---------|"]
    tt = ta = tc = tp = ts = 0
    for lv in stats.level_status_distribution:
        rows.append(f"| {lv.level} | {lv.total} | {lv.active} | {lv.closed} | {lv.pending_accept} | {lv.postponed} |")
        tt += lv.total
        ta += lv.active
        tc += lv.closed
        tp += lv.pending_accept
        ts += lv.postponed
    rows.append(f"| **总计** | **{tt}** | **{ta}** | **{tc}** | **{tp}** | **{ts}** |")
    return "\n".join(rows)


def _closure_breakdown_table(stats: StatsResult) -> str:
    """V2-6 4.1.2 缺陷关闭构成：以版本归属为主轴——本版本关闭（= 4.1 已关闭，整块不拆）
    加上本周期协助关闭的其他版本缺陷，合计为总关闭。"""
    s = stats.summary
    v = stats.version
    ver = v.build or v.name  # 优先用版本 token（如 V5.1.0），回退全名
    window = f"{v.test_start} ~ {v.test_end}" if v.test_start and v.test_end else "未定（测试起止缺失）"
    total_closed = s.closed + s.closed_other_versions
    rows = [
        f"按版本归属拆分关闭量：{ver} 关闭数与 4.1 缺陷分布完全一致，"
        f"另列本测试周期（{window}）内协助关闭的其他版本缺陷：\n",
        "| 关闭构成 | 数量 | 说明 |",
        "| ---------------------- | ------ | -------------------------------------------- |",
        f"| {ver} 关闭（= 4.1 已关闭数） | {s.closed} | 影响版本含 {ver} 且已关闭，计入缺陷总数与修复覆盖率 |",
        f"| 本周期协助关闭的其他版本缺陷 | {s.closed_other_versions} | 关闭时刻落在 {ver} 测试窗口内且不属于 {ver} 的 bug |",
        f"| **总关闭（{ver} 关闭＋协助关闭）** | **{total_closed}** | {ver} 关闭＋周期协助关闭的其他版本缺陷 |",
    ]
    return "\n".join(rows)


def _tester_table(stats: StatsResult) -> str:
    """3.1 参与人员表：由本版本缺陷 openedBy/resolvedBy 如实聚合；无数据则标【待补充】。"""
    p = stats.people

    def _names(lst):
        return "、".join(lst) if lst else "【待补充】"

    rows = [
        "| 岗位角色 | 人员姓名 |",
        "| ---------- | ------------------------ |",
        f"| 项目负责人 | {p.project_owner or '【待补充：未配置 field_product_owner】'} |",
        f"| 测试负责人 | {_names(p.test_lead)} |",
        f"| 软件工程师（开发、运维） | {_names(p.developers)} |",
        f"| 测试人员 | {_names(p.testers)} |",
    ]
    return "\n".join(rows)


def _case_exec_section(case_summary: Dict) -> str:
    """3.3 测试用例执行概况：只搬运 cases.summarize_case_exec 算好的数值，不做任何计算。

    执行结果可用（用例表带「执行结果」列）：总量句 + 分模块执行表；
    不可用：如实只报用例条数并声明不输出通过率（防幻觉：不补造任何数字）。
    """
    cs = case_summary
    lines = []
    if cs.get("exec_available"):
        other_part = f"、其他 {_b(cs['other'])} 条" if cs.get("other") else ""
        lines.append(
            f"本版本共设计测试用例 {_b(cs['total'])} 条，实际执行 {_b(cs['executed'])} 条（执行率 {_b(cs['exec_rate'])}）；"
            f"通过 {_b(cs['passed'])} 条、失败 {_b(cs['failed'])} 条、阻塞 {_b(cs['blocked'])} 条、未执行 {_b(cs['not_run'])} 条"
            f"{other_part}，执行通过率为 {_b(cs['pass_rate'])}（通过 ÷ 已执行）。\n"
        )
        lines.append("| 所属模块 | 用例数 | 已执行 | 通过 | 失败 | 阻塞 | 未执行 | 通过率 |")
        lines.append("| ---- | ---- | ---- | ---- | ---- | ---- | ---- | ---- |")
        for m in cs.get("by_module") or []:
            lines.append(
                f"| {m['module']} | {m['case_count']} | {m['executed']} | {m['passed']} | {m['failed']} "
                f"| {m['blocked']} | {m['not_run']} | {m['pass_rate'] or '—'} |"
            )
        lines.append(
            f"| **总计** | **{cs['total']}** | **{cs['executed']}** | **{cs['passed']}** | **{cs['failed']}** "
            f"| **{cs['blocked']}** | **{cs['not_run']}** | **{cs['pass_rate']}** |"
        )
    else:
        lines.append(
            f"本版本共设计测试用例 {_b(cs['total'])} 条。用例表未记录「执行结果」，"
            "不输出执行率与通过率（依据防幻觉原则，不补造数字）。\n"
        )
    return "\n".join(lines)


# ---- 第 6 节缺陷清单：禅道枚举值→中文、单元格净化、日期格式化 ----
_TAG_RE = re.compile(r"<[^>]+>")
_NULLISH = {"", "null", "none", "0000-00-00 00:00:00", "0000-00-00"}
_CN_TZ = timezone(timedelta(hours=8))

_STATUS_CN = {"active": "激活", "resolved": "已解决", "closed": "已关闭"}
_RESOLUTION_CN = {
    "fixed": "已解决", "willnotfix": "不予解决", "bydesign": "设计如此",
    "duplicate": "重复Bug", "notrepro": "无法重现", "external": "外部原因",
    "postponed": "延期处理",
}
_TYPE_CN = {
    "codeerror": "代码错误", "config": "配置相关", "install": "安装部署",
    "security": "安全相关", "performance": "性能问题", "standard": "规范文档",
    "designdefect": "设计缺陷", "reliability": "可靠性问题", "other": "其他",
}


def _clean_cell(value, limit: int = 0) -> str:
    """去 HTML 标签、反转义、折叠空白、竖线转全角（防破表），可选截断；空值返回 '-'。"""
    s = str(value if value is not None else "")
    s = _TAG_RE.sub(" ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s.replace("|", "｜")).strip()
    if limit and len(s) > limit:
        s = s[:limit] + "…"
    return s or "-"


def _map_cn(value: str, table: Dict[str, str]) -> str:
    key = str(value or "").strip().lower()
    return table.get(key, _clean_cell(value))


def _fmt_date(value) -> str:
    s = str(value or "").strip()
    if s.lower() in _NULLISH:
        return "-"
    iso = s[:-1] + "+00:00" if s.endswith("Z") else s
    dt = None
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return s[:10] if len(s) >= 10 else "-"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_CN_TZ)
    return dt.astimezone(_CN_TZ).strftime("%Y-%m-%d")


_DEFECT_HEADERS = ["ID", "Bug编号", "所属模块", "bug标题", "优先级", "功能类型", "重现步骤",
                   "bug状态", "由谁创建", "创建日期", "影响版本", "指派给", "解决方案"]


def _defect_table(rows: List[BugRow], empty_msg: str) -> str:
    """输出 12 列缺陷清单；无数据则返回提示语（不删列、不编造）。"""
    if not rows:
        return empty_msg
    lines = ["| " + " | ".join(_DEFECT_HEADERS) + " |",
             "| " + " | ".join(["---"] * len(_DEFECT_HEADERS)) + " |"]
    for i, r in enumerate(rows, 1):
        cells = [
            str(i),
            _clean_cell(r.id),
            _clean_cell(r.module),
            _clean_cell(r.title, 60),
            _clean_cell(r.priority),
            _map_cn(r.type, _TYPE_CN),
            _clean_cell(r.steps, 120),
            _map_cn(r.status, _STATUS_CN),
            _clean_cell(r.opened_by),
            _fmt_date(r.opened_date),
            _clean_cell(r.opened_build),
            _clean_cell(r.assigned_to),
            _map_cn(r.resolution, _RESOLUTION_CN),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


# ---- 多维表格（第 6 节导出）：字段规格与记录映射（重现步骤全文不截断）----
# 不设「序号」列：飞书多维表格左侧自带行号，序号列属重复信息（用户 2026-11-16 要求删除）。
DEFECT_FIELD_SPECS: List[Dict[str, Any]] = [
    {"field_name": "Bug编号", "type": 1},
    {"field_name": "所属模块", "type": 1},
    {"field_name": "bug标题", "type": 1},
    {"field_name": "优先级", "type": 1},
    {"field_name": "功能类型", "type": 3},
    {"field_name": "重现步骤", "type": 1},
    {"field_name": "bug状态", "type": 3},
    {"field_name": "由谁创建", "type": 1},
    {"field_name": "创建日期", "type": 1},
    {"field_name": "影响版本", "type": 1},
    {"field_name": "指派给", "type": 1},
    {"field_name": "解决方案", "type": 3},
]


def _bit_text(value) -> str:
    """多维表格文本单元格：去 HTML 标签、反转义、折叠空白；空→空串（bitable 非 markdown，不转义竖线）。"""
    s = _TAG_RE.sub(" ", str(value if value is not None else ""))
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _bit_select(value, table: Dict[str, str]):
    """单选字段：空值返回 None（不建空选项）；枚举命中取中文，否则取净化后的原值。"""
    key = str(value or "").strip().lower()
    if not key:
        return None
    return table.get(key) or (_bit_text(value) or None)


def bug_to_fields(row: BugRow) -> Dict[str, Any]:
    """一条缺陷→多维表格记录（列名→值）：枚举中文化、重现步骤全文不截断、空单选留 None。"""
    d = _fmt_date(row.opened_date)
    return {
        "Bug编号": _bit_text(row.id),
        "所属模块": _bit_text(row.module),
        "bug标题": _bit_text(row.title),
        "优先级": _bit_text(row.priority),
        "功能类型": _bit_select(row.type, _TYPE_CN),
        "重现步骤": _bit_text(row.steps),
        "bug状态": _bit_select(row.status, _STATUS_CN),
        "由谁创建": _bit_text(row.opened_by),
        "创建日期": "" if d == "-" else d,
        "影响版本": _bit_text(row.opened_build),
        "指派给": _bit_text(row.assigned_to),
        "解决方案": _bit_select(row.resolution, _RESOLUTION_CN),
    }


def render_report(stats: StatsResult, charts: Optional[Dict[str, str]] = None,
                  ref_links: Optional[Dict[str, str]] = None,
                  defect_bitable_inline: bool = False,
                  test_scope: Optional[List[Dict[str, str]]] = None,
                  test_env: Optional[Dict[str, object]] = None,
                  scope_top_modules: int = 0,
                  closure_breakdown: bool = False,
                  case_summary: Optional[Dict] = None,
                  scope_three_col: bool = False,
                  zentao_bugs_url: str = "",
                  no_test_cases: bool = False) -> str:
    s = stats.summary
    # 用例未执行（有数据但 executed=0，用户 2026-12-07 拍板）：§3.3 整节与 §5 执行句不输出，
    # §2.1 范围句去掉「详见 3.3」指针；exec_available=False（无执行结果列）的旧降级不受影响
    exec_zero = bool(case_summary and case_summary.get("exec_available")
                     and not case_summary.get("executed"))
    v = stats.version
    c = stats.conclusion

    parts = []
    # 正文不输出 H1 标题：飞书知识库节点标题即文档名（另有页面顶部 H1 展示），
    # 重复会压字；章节标题整体上调一级（原二级→一级）承接层级。
    # 本地 md 文件产物的 H1 标题行由 main._with_local_title 落盘时补加，不影响推送正文。

    # 1. 引言
    parts.append("# 1. 引言\n")
    parts.append("## 1.1 测试概述\n")
    parts.append(T.TEST_OVERVIEW.format(version=v.name or "本") + "\n")
    parts.append("## 1.2 缺陷管理工具\n")
    parts.append(T.DEFECT_TOOL + "\n")
    parts.append("## 1.3 参考文档\n")
    # 无测试用例降级：参考文档表不再出「测试用例」行（连占位也不给）；正常态 drop_rows 为空，与旧版逐字一致
    parts.append(T.reference_doc_table(
        ref_links, drop_rows=(("测试用例",) if no_test_cases else ())) + "\n")

    # 2. 测试概要
    parts.append("# 2. 测试概要\n")
    # 无测试用例降级：2.1 测试范围整节（含标题与占位表）不输出，后续小节编号保持不变；
    # 3.3 执行概况因 case_summary 必为 None 自然不出现，无需额外处理
    if not no_test_cases:
        parts.append("## 2.1 测试范围\n")
        if test_scope:
            # V2-4：从本版本目录下的测试用例表接地提取的范围（三列形态：所属模块=owner列、功能点=模块分类原值；
            # 两列形态：模块=菜单目录、描述=功能点；scope_three_col 由工具层按 owner 接地情况门控）
            # scope_top_modules>0 且条目数超它时收敛为前 N 行 + 「其他」行（用例数只用于排序，不上表）
            parts.append(T.scope_table(test_scope, top_modules=scope_top_modules,
                                       three_col=scope_three_col) + "\n")
            # 用例条数以文字说明不占表列（用户 2026-11-20 拍板）；总数取自提取层算好的 case_summary
            if case_summary:
                note = f"> 本次测试范围共覆盖测试用例 {_b(case_summary['total'])} 条"
                if not exec_zero:
                    note += "，执行概况详见 3.3"
                parts.append(note + "。\n")
        else:
            parts.append((T.TEST_SCOPE_TABLE_3COL if scope_three_col else T.TEST_SCOPE_TABLE) + "\n")
            parts.append("> 模块清单可参照 4.1.1 缺陷分布自动列出；描述需人工或 V2 补齐。\n")
    parts.append("## 2.2 测试环境\n")
    if test_env and test_env.get("rows"):
        # 知识库项目层环境文档接地：命中行逐字引用，未命中行仍占位，表后不加来源标注
        from .test_env import render_env_table
        parts.append(render_env_table(test_env["rows"], str(test_env.get("source_title") or "")) + "\n")
    else:
        parts.append(T.TEST_ENV_TABLE + "\n")
    parts.append("## 2.3 测试方法以及标准\n")
    parts.append("### 2.3.1 测试方法\n")
    parts.append(T.TEST_METHOD + "\n")
    parts.append("### 2.3.2 测试标准\n")
    parts.append(T.TEST_STANDARD + "\n")

    # 3. 执行结果情况记录
    parts.append("# 3. 执行结果情况记录\n")
    parts.append("## 3.1 参与人员\n")
    parts.append(_tester_table(stats) + "\n")
    parts.append("## 3.2 测试时间\n")
    parts.append("| 测试阶段 | 开始时间 | 结束时间 |")
    parts.append("| ---------------- | ------------ | ------------ |")
    parts.append(f"| {v.name or '版本'} | {v.test_start or '待补充'} | {v.test_end or '待补充'} |\n")
    # 3.3 测试用例执行概况（scope.exec_stats 开启才出；关时 case_summary=None，本节整体不出现，与现状逐字一致；
    # 有数据但 executed=0 时同样整节不出现——全 0 数字无信息量，用户 2026-12-07 拍板）
    if case_summary and not exec_zero:
        parts.append("## 3.3 测试用例执行概况\n")
        parts.append(_case_exec_section(case_summary) + "\n")

    # 4. 功能测试执行及测试结果
    parts.append("# 4. 功能测试执行及测试结果\n")
    parts.append("## 4.1 缺陷分布统计\n")
    parts.append(
        f"本次版本迭代测试周期内，累计发现缺陷 {_b(s.total)} 个。截至统计节点，已关闭 {_b(s.closed)} 个，"
        f"待解决 {_b(s.pending_resolve)} 个，待验收 {_b(s.pending_accept)} 个，延期 {_b(s.postponed)} 个。"
        f"经核算，整体修复覆盖率为 {_b(s.fix_coverage)}。\n"
    )
    parts.append(_chart_block(charts, "status_bar", "缺陷状态分布图") + "\n")
    parts.append("### 4.1.1 功能缺陷分布情况\n")
    parts.append(_module_table(stats) + "\n")
    # V2-6：默认关，关时本节整体不出现，报告与现状逐字一致；协助关闭为 0 时整节不显示（无构成可拆）
    if closure_breakdown and s.closed_other_versions > 0:
        parts.append("### 4.1.2 缺陷关闭构成\n")
        parts.append(_closure_breakdown_table(stats) + "\n")
    parts.append("## 4.2 Bug 激活次数统计\n")
    parts.append(
        f"本次缺陷总数 {_b(s.total)}，激活 ≥1 次的缺陷 {_b(s.activated_ge1_count)} 个，激活率 {_b(s.activated_rate)}。\n"
    )
    parts.append(_chart_block(charts, "activated_bar", "Bug 激活次数分布图") + "\n")
    parts.append("## 4.3 每人提交 Bug 数统计\n")
    if len(stats.people.submit_counts) == 1:  # 仅一位提交人：单柱无对比意义，留一行事实说明不出图
        _p = stats.people.submit_counts[0]
        parts.append(f"本版本提交人仅 {_p.name} 一人（提交 {_b(_p.total)} 个），不作每人对比图。\n")
    elif stats.people.submit_counts:
        parts.append(_chart_block(charts, "person_submit_bar", "每人提交 Bug 数柱状图") + "\n")
    else:
        parts.append("【待补充：每人提交 Bug 数统计，需按缺陷 openedBy 字段聚合】\n")
        parts.append(T.CHART_PLACEHOLDER.format(item="每人提交 Bug 数柱状图") + "\n")
    parts.append("## 4.4 每人解决 Bug 数统计\n")
    if len(stats.people.resolve_counts) == 1:  # 仅一位解决人：同 4.3 口径
        _p = stats.people.resolve_counts[0]
        parts.append(f"本版本解决人仅 {_p.name} 一人（解决 {_b(_p.total)} 个），不作每人对比图。\n")
    elif stats.people.resolve_counts:
        parts.append(_chart_block(charts, "person_resolve_bar", "每人解决 Bug 数柱状图") + "\n")
    else:
        parts.append("【待补充：每人解决 Bug 数统计，需按缺陷 resolvedBy 字段聚合】\n")
        parts.append(T.CHART_PLACEHOLDER.format(item="每人解决 Bug 数柱状图") + "\n")
    parts.append("## 4.5 缺陷等级状态分布\n")
    parts.append(_level_table(stats) + "\n")
    parts.append(_chart_block(charts, "level_pie", "缺陷等级分布图") + "\n")
    parts.append("## 4.6 缺陷级别定义\n")
    parts.append(T.LEVEL_DEFINITION + "\n")

    # 5. 测试结论
    parts.append("# 5. 测试结论\n")
    if stats.integrity.data_complete:
        # 叙述式结论（结论先行）：一段测试背景 + 一段缺陷概况/回归稳定性评价/准入总结论，
        # 下方 bullet 逐项核对保留为可回账的判定依据；数字全部搬运自 stats，渲染层不做计算。
        ver_name = v.name or "本版本"
        if v.test_start and v.test_end:
            parts.append(f"{ver_name} 测试时间为 {v.test_start} 至 {v.test_end}，"
                         "采用黑盒测试 + 探索性测试。\n")
        else:
            parts.append(f"{ver_name} 采用黑盒测试 + 探索性测试开展功能验证。\n")
        if s.total > 0:
            # 准入总结论不在此复述（5.1 发布建议为唯一结论落点）；重复激活只作事实括注，不下定性判断
            repeat_note = (f"（{_b(s.activated_ge1_count)} 个缺陷存在重复激活）"
                           if s.activated_ge1_count > 0 else "")
            parts.append(
                f"本版本共发现缺陷 {_b(s.total)} 个，已关闭 {_b(s.closed)} 个、"
                f"待解决 {_b(s.pending_resolve)} 个、待验收 {_b(s.pending_accept)} 个、延期 {_b(s.postponed)} 个，"
                f"缺陷修复覆盖率 {_b(s.fix_coverage)}，缺陷激活率 {_b(s.activated_rate)}{repeat_note}。\n"
            )
        else:
            parts.append("本版本未发现缺陷，各项准入指标自然满足。\n")
        parts.append("依据发布准入标准（激活 P1=0；P2 激活占比 ≤5%；P3 激活占比 ≤30%；P4 不限；"
                         "占比口径：各等级激活数 ÷ 本版本缺陷总数），逐项核对如下：\n")
        for e in c.evidence:
            parts.append(f"- {e}")
        parts.append("")
        # 用例执行概况作为质量背景引用（不影响发布准入门槛，准入仍只按缺陷四项）；
        # executed=0 时不输出——全 0 无信息量且「已纳入缺陷跟踪」表述不实（用户 2026-12-07 拍板）
        if case_summary and case_summary.get("exec_available") and case_summary.get("executed"):
            not_passed = case_summary['executed'] - case_summary['passed']
            parts.append(
                f"本版本共执行测试用例 {_b(case_summary['executed'])} 条，"
                f"通过 {_b(case_summary['passed'])} 条（通过率 {_b(case_summary['pass_rate'])}），"
                f"未通过 {_b(not_passed)} 条已纳入缺陷跟踪。\n"
            )
        parts.append("## 5.1 发布建议\n")
        parts.append(c.release_advice + "\n")
        # ② 达标分支补遗留概况（仅发布通过且有缺陷时输出，不影响判定逻辑）
        if c.p1_pass and c.p2_pass and c.p3_pass and s.total > 0 and s.pending_resolve > 0:
            parts.append(_remaining_summary(stats))
    else:
        parts.append("数据不完整，暂不输出结论。缺口：" + "、".join(stats.integrity.missing_fields) + "\n")

    # 6. 缺陷清单：两类皆空时整节不输出（用户 2026-11-13 要求）；embed 形态由工具层门控保证至少一类非空才进入。
    if defect_bitable_inline:
        # C：正文只写计数与引导，多维表格实体由推送环节内嵌到本文档末尾（失败则降级为仅本段说明）。
        parts.append("# 6. 缺陷清单\n")
        parts.append(T.defect_bitable_inline_note(len(stats.postponed_bugs), len(stats.active_bugs),
                                                  zentao_bugs_url) + "\n")
    else:
        # 空类不展示对应小节：只剩一类时顺次重编号（如 6.1 空则延期/激活只出 6.1），两类皆空则整节连标题一起不显示。
        lists = [("延期处理缺陷清单", stats.postponed_bugs, "本版本无「延期处理且未关闭」的缺陷。"),
                 ("激活（待解决）缺陷清单", stats.active_bugs, "本版本无激活（待解决）的缺陷。")]
        shown = [item for item in lists if item[1]]
        if shown:
            parts.append("# 6. 缺陷清单\n")
            parts.append(T.defect_list_note(zentao_bugs_url) + "\n")
            for i, (title, rows, empty_msg) in enumerate(shown, 1):
                parts.append(f"## 6.{i} {title}\n")
                parts.append(_defect_table(rows, empty_msg) + "\n")

    return "\n".join(parts)


def render_failure_report(reason: str, version_name: Optional[str] = None, detail: str = "") -> str:
    """失败/异常说明版报告（5.3）：仅说明失败，不含任何虚构数据。与正文同口径不出 H1 标题、章节从一级起。"""
    lines = [
        f"**结论：{reason}**\n",
        "# 失败环节与原因\n",
        f"- {detail or reason}\n",
        "# 缺口说明\n",
        "- 缺陷统计、模块分布、等级分布、测试结论与发布建议等章节均未能生成。\n",
        "> 依据防幻觉原则：取数失败时如实标注，不补造任何数字、链接与业务描述。\n",
    ]
    return "\n".join(lines)


def render_step_limit_report(step: int, max_steps: int, version_name: Optional[str] = None) -> str:
    """步数超限说明版报告：与正文同口径不出 H1 标题（version_name 仅为签名兼容）。"""
    return "\n".join([
        f"**执行步数超限，报告生成不完整**（已执行 {step} 步，上限 {max_steps} 步）。\n",
        "> 依据执行上限规则：达到最大步数直接终止，不循环重试，不产出伪造内容。\n",
    ])
