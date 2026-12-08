"""用例执行统计（用例条数 + 执行通过率）纯函数与渲染链路单测（不联网）。

覆盖：
- cases.extract_scope_from_rows 按「执行结果」列逐模块分桶（通过/失败/阻塞/未执行/其他）；
- 无「执行结果」列 → exec_available=False、分桶全 0；
- summarize_case_exec：执行率=已执行÷总数、通过率=通过÷已执行，其他值不并进通过；
- summarize_case_exec(by_owner=True)：3.3 模块列按所属模块合并为一行，总量与全局分桶不随聚合维度改变；
- apply_module_groups 归并时执行分桶随组相加；
- scope_table 恒为两列（用例数不占表列，只以文字说明，用户 2026-11-20 拍板）；
- render_report：case_summary 非空才出 3.3 与 2.1 表后用例条数文字；执行结果不可用时如实只出条数。
- render_report：有数据但 executed=0 时 3.3 整节与 §5 执行句不输出，2.1 保留条数、去掉「详见 3.3」指针（用户 2026-12-07 拍板）。
"""
from __future__ import annotations

from report_agent.report import templates as T
from report_agent.report.cases import (
    apply_module_groups,
    extract_scope_from_rows,
    summarize_case_exec,
)
from report_agent.report.renderer import render_report
from report_agent.schemas.contracts import StatsResult
from report_agent.tools.statistics import compute_statistics


def _rows():
    return [
        ["用例编号", "模块分类", "用例名称", "执行结果"],
        ["TC-1", "云文档-新建", "a", "通过"],
        ["TC-2", "云文档-分享", "b", "成功"],
        ["TC-3", "云文档-导入", "c", "失败"],
        ["TC-4", "研究-问答", "d", "阻塞"],
        ["TC-5", "研究-溯源", "e", ""],
        ["TC-6", "研究-检索", "f", "跳过本次"],  # 未识别非空 → other
    ]


def test_extract_buckets_exec_per_module():
    rows = extract_scope_from_rows(_rows())
    by = {r["module"]: r for r in rows}
    assert all(r["exec_available"] for r in rows)
    cloud = by["云文档"]
    assert cloud["case_count"] == 3 and cloud["passed"] == 2 and cloud["failed"] == 1
    res = by["研究"]
    assert res["case_count"] == 3 and res["blocked"] == 1 and res["not_run"] == 1 and res["other"] == 1


def test_extract_without_exec_col_marks_unavailable():
    rows = extract_scope_from_rows([["用例编号", "模块分类", "用例名称"], ["1", "A-x", "n"]])
    assert rows[0]["exec_available"] is False
    assert rows[0]["passed"] == 0 and rows[0]["not_run"] == 0


def test_summarize_rates_and_other_excluded_from_pass():
    cs = summarize_case_exec(extract_scope_from_rows(_rows()))
    assert cs["total"] == 6
    # 已执行 = 通过2 + 失败1 + 阻塞1 + 其他1 = 5；未执行 1
    assert cs["executed"] == 5 and cs["not_run"] == 1 and cs["other"] == 1
    assert cs["exec_rate"] == "83.33%"
    assert cs["pass_rate"] == "40.00%"  # 通过 2 ÷ 已执行 5


def test_summarize_no_exec_still_counts_cases():
    rows = extract_scope_from_rows([["用例编号", "模块分类", "用例名称"],
                                    ["1", "A-x", "n"], ["2", "A-y", "m"]])
    cs = summarize_case_exec(rows)
    assert cs["exec_available"] is False and cs["total"] == 2 and cs["pass_rate"] == ""


def _rows_with_owner():
    """带「所属模块」列的行矩阵：模块分类为扁平名（无层级），所属模块把 4 条用例归到两个模块。"""
    return [
        ["用例编号", "所属模块", "模块分类", "用例名称", "执行结果"],
        ["TC-1", "云文档", "新建", "a", "通过"],
        ["TC-2", "云文档", "分享", "b", "失败"],
        ["TC-3", "第三方集成", "飞书应用", "c", "通过"],
        ["TC-4", "第三方集成", "文档同步", "d", ""],
    ]


def test_summarize_by_owner_merges_rows_of_same_owner():
    """by_owner=True（3.3 对齐 2.1 三列模块列）：按所属模块合并、module 列取所属模块；总量不随维度变。"""
    scope = extract_scope_from_rows(_rows_with_owner())
    # 默认（两列口径）：逐聚合行输出，module=模块分类扁平名
    cs_mod = summarize_case_exec(scope)
    assert [m["module"] for m in cs_mod["by_module"]] == ["新建", "分享", "飞书应用", "文档同步"]
    # by_owner=True：同一所属模块的两行合并为一行，module 列=所属模块
    cs = summarize_case_exec(scope, by_owner=True)
    assert [m["module"] for m in cs["by_module"]] == ["云文档", "第三方集成"]
    cloud = cs["by_module"][0]
    assert cloud["case_count"] == 2 and cloud["passed"] == 1 and cloud["failed"] == 1
    assert cloud["executed"] == 2 and cloud["pass_rate"] == "50.00%"
    third = cs["by_module"][1]
    assert third["case_count"] == 2 and third["passed"] == 1 and third["not_run"] == 1
    assert third["executed"] == 1 and third["pass_rate"] == "100.00%"
    # 总量与全局分桶与聚合维度无关（两口径完全一致）
    assert cs["total"] == cs_mod["total"] == 4
    assert cs["executed"] == cs_mod["executed"] == 3
    assert cs["pass_rate"] == cs_mod["pass_rate"] == "66.67%"


def test_apply_module_groups_sums_exec():
    rows = extract_scope_from_rows(_rows())
    grouped = apply_module_groups(rows, [("全部", ("云文档", "研究"))])
    g = grouped[0]
    assert g["module"] == "全部" and g["case_count"] == 6
    assert g["passed"] == 2 and g["failed"] == 1 and g["blocked"] == 1 and g["other"] == 1 and g["not_run"] == 1
    assert g["exec_available"] is True


def test_scope_table_stays_two_columns():
    rows = [{"module": "A", "desc": "x", "case_count": 3}, {"module": "B", "desc": "y", "case_count": 2}]
    out = T.scope_table(rows)
    assert "用例数" not in out and "总计" not in out
    assert out.startswith("| 模块 | 描述 |\n")


def test_render_section_33_and_21_case_count_text():
    rows = extract_scope_from_rows(_rows())
    md = render_report(StatsResult(), test_scope=rows, case_summary=summarize_case_exec(rows))
    assert "## 3.3 测试用例执行概况" in md
    assert "（通过 ÷ 已执行）" in md
    # 2.1：表保持两列，用例条数以文字句给出（用户 2026-11-20 拍板）
    assert "| 模块 | 描述 |" in md and "| 模块 | 描述 | 用例数 |" not in md
    assert "本次测试范围共覆盖测试用例 **6** 条" in md


def test_render_off_has_no_33_no_case_count_text():
    rows = extract_scope_from_rows(_rows())
    md_off = render_report(StatsResult(), test_scope=rows)  # case_summary 默认 None
    assert "## 3.3" not in md_off
    assert "本次测试范围共覆盖测试用例" not in md_off


def test_render_no_exec_fallback_text():
    rows = extract_scope_from_rows([["用例编号", "模块分类", "用例名称"], ["1", "A-x", "n"]])
    md = render_report(StatsResult(), test_scope=rows, case_summary=summarize_case_exec(rows))
    assert "## 3.3 测试用例执行概况" in md
    assert "不输出执行率与通过率" in md


def test_render_zero_exec_hides_exec_sections():
    """用例存在但一条未执行（用户 2026-12-07 拍板）：3.3 整节与 §5 执行句不输出，
    2.1 保留条数、去掉「详见 3.3」指针；有执行与无执行结果列两种旧路径不受影响。"""
    stats = compute_statistics({"name": "X V1.0.0", "build": "V1.0.0", "fetch_status": "ok"}, [])
    rows = [["用例编号", "模块分类", "用例名称", "执行结果"],
            ["TC-1", "云文档-新建", "a", ""], ["TC-2", "云文档-分享", "b", ""]]
    scope = extract_scope_from_rows(rows)
    cs = summarize_case_exec(scope)
    assert cs["exec_available"] and cs["total"] == 2 and cs["executed"] == 0
    md = render_report(stats, test_scope=scope, case_summary=cs)
    assert "## 3.3" not in md and "（通过 ÷ 已执行）" not in md
    assert "已纳入缺陷跟踪" not in md
    assert "共覆盖测试用例 **2** 条" in md and "详见 3.3" not in md
    # 对照①：正常有执行时全部保留
    rows_ok = [["用例编号", "模块分类", "用例名称", "执行结果"], ["TC-1", "云文档-新建", "a", "通过"]]
    scope_ok = extract_scope_from_rows(rows_ok)
    md_ok = render_report(stats, test_scope=scope_ok, case_summary=summarize_case_exec(scope_ok))
    assert "## 3.3 测试用例执行概况" in md_ok and "详见 3.3" in md_ok and "已纳入缺陷跟踪" in md_ok
    # 对照②：无执行结果列（exec_available=False）时旧降级文案照常输出
    rows_ne = [["用例编号", "模块分类", "用例名称"], ["1", "A-x", "n"]]
    scope_ne = extract_scope_from_rows(rows_ne)
    md_ne = render_report(stats, test_scope=scope_ne, case_summary=summarize_case_exec(scope_ne))
    assert "## 3.3 测试用例执行概况" in md_ne and "不输出执行率与通过率" in md_ne
