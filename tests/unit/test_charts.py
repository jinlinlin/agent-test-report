"""本地图表生成（Phase 1）单元测试：同源出图、异常降级、渲染层图片行/占位回退。"""
from pathlib import Path

from report_agent.config import load_config
from report_agent.report.charts import render_charts, _pie_pct, _pie_labels, _filter_nonzero
from report_agent.report.renderer import render_report
from report_agent.report import templates as T
from report_agent.tools.render_report import RenderReportTool
from report_agent.tools.statistics import compute_statistics


def _bug(module, severity, status, resolution="fixed", activated=0, opened_by="tester_a", resolved_by="dev_wang", opened_build="V5.0.0"):
    return {"module": module, "severity": severity, "status": status,
            "resolution": resolution, "activatedCount": activated,
            "openedBy": opened_by, "resolvedBy": resolved_by, "openedDate": "2026-01-05T02:00:00Z",
            # 影响版本逐字等于本版本，否则被 collect_people 的精确匹配过滤
            "openedBuild": opened_build}


def _stats():
    bugs = [
        _bug("/登录", 1, "closed"), _bug("/登录", 3, "closed"), _bug("/登录", 3, "active", activated=1),
        _bug("/报表", 2, "resolved"), _bug("/报表", 3, "closed", opened_by="tester_b"), _bug("/报表", 4, "active", resolution="postponed"),
        _bug("/同步", 2, "closed", resolved_by="dev_li"), _bug("/同步", 3, "resolved", activated=2, opened_by="tester_b", resolved_by="dev_li"),
    ]
    return compute_statistics({"name": "UniResearch V5.0.0", "build": "V5.0.0", "fetch_status": "ok"}, bugs)


def test_render_charts_produces_five_pngs(tmp_path):
    out = render_charts(_stats(), tmp_path / "assets")
    assert set(out) == {"status_bar", "activated_bar",
                        "person_submit_bar", "person_resolve_bar", "level_pie"}
    for p in out.values():
        assert Path(p).exists() and Path(p).stat().st_size > 1000  # 真实 PNG 非空壳


def test_render_charts_zero_bugs_degrades_to_empty(tmp_path):
    stats = compute_statistics({"name": "空版本", "build": "V0", "fetch_status": "ok"}, [])
    assert stats.summary.total == 0
    assert render_charts(stats, tmp_path / "assets") == {}


def test_filter_nonzero_drops_zero_value_items():
    """图表 0 值项过滤：数值为 0 的项剔除、保序，0 次档（个数>0）不误删。"""
    items = [("0 次", 292, "g"), ("3 次", 0, "p"), ("4 次", 0, "p"), ("1 次", 44, "p")]
    assert _filter_nonzero(items) == [("0 次", 292, "g"), ("1 次", 44, "p")]
    # 全 0 → 空（上层据此抛 ValueError 跳过该图，不画空图）
    assert _filter_nonzero([("延期", 0, "c")]) == []


def test_activated_bar_with_interior_zero_buckets_still_renders(tmp_path):
    """激活次数含中间 0 值档（如 1 次 0 个）时图仍正常产出，0 值档不绘制不致丢图。"""
    bugs = [
        _bug("/A", 3, "closed", activated=0), _bug("/A", 3, "closed", activated=0),
        _bug("/B", 3, "active", activated=2),  # 2 次，中间 1 次无缺陷→ activated_dist 含 1 次=0
    ]
    st = compute_statistics({"name": "Z", "build": "V1", "fetch_status": "ok"}, bugs)
    totals = [b.total for b in st.summary.activated_dist]
    assert 0 in totals  # 确认存在 0 值中间档
    out = render_charts(st, tmp_path / "assets")
    assert "activated_bar" in out and Path(out["activated_bar"]).stat().st_size > 1000


def test_level_pie_hides_small_slice_pct():
    """小切片百分比防遮挡：低于门槛不画内部百分比，达标照常显示。"""
    assert _pie_pct(0.8) == "" and _pie_pct(4.9) == ""
    assert _pie_pct(5.0) == "5.0%" and _pie_pct(18.0) == "18.0%"


def test_pie_labels_merge_small_pct_outside():
    """小切片百分比合并进外侧标签（信息不丢）；达标切片标签只列件数，百分比在切片内部。"""
    labels = _pie_labels(["P1", "P2", "P3", "P4"], [1, 22, 98, 1])
    assert labels == ["P1（1 个, 0.8%）", "P2（22 个）", "P3（98 个）", "P4（1 个, 0.8%）"]
    assert _pie_labels(["P1"], [0]) == ["P1（0 个, 0.0%）"]  # 零总数不除零


def test_person_counts_sorted_desc():
    """统计层：每人提交/解决件数按 openedBy/resolvedBy 实算，件数降序。"""
    bugs = [
        _bug("/登录", 3, "closed", opened_by="甲", resolved_by="乙", opened_build="V1.0.0"),
        _bug("/登录", 3, "closed", opened_by="甲", resolved_by="丙", opened_build="V1.0.0"),
        _bug("/报表", 2, "active", opened_by="乙", resolved_by="", opened_build="V1.0.0"),
        _bug("/报表", 3, "closed", opened_by="乙", resolved_by="乙", opened_build="V1.0.0"),
        _bug("/同步", 4, "resolved", opened_by="丙", resolved_by="乙", opened_build="V1.0.0"),
    ]
    st = compute_statistics({"name": "V1.0.0", "build": "V1.0.0", "fetch_status": "ok"}, bugs)
    assert [(p.name, p.total) for p in st.people.submit_counts] == [("甲", 2), ("乙", 2), ("丙", 1)]
    assert [(p.name, p.total) for p in st.people.resolve_counts] == [("乙", 3), ("丙", 1)]  # 未解决无解决人，不计
    md = render_report(st)
    # 4.3/4.4 去表留图：不再输出重复件数表（charts=None 时回退图占位），文字说明行已删除，仅保留图表位
    assert "| 提交人 | Bug 数 |" not in md and "| 解决人 | Bug 数 |" not in md
    assert "## 4.3 每人提交 Bug 数统计" in md and "## 4.4 每人解决 Bug 数统计" in md
    assert "件数标注于柱末" not in md
    assert "每人提交 Bug 数柱状图" in md and "每人解决 Bug 数柱状图" in md


def test_renderer_image_line_and_placeholder_fallback():
    stats = _stats()
    # 无 charts：数据图位回退占位（4.3/4.4 有实算表，图位无 key 也回退占位）
    md = render_report(stats)
    assert T.CHART_PLACEHOLDER.format(item="缺陷状态分布图") in md
    assert "![](" not in md
    # 有 charts：对应位替换为图片行（相对路径、无 alt），缺 key 的仍回退占位；4.1.1 彻底无图无占位
    md2 = render_report(stats, charts={"status_bar": "assets/UniResearch_V5.0.0/status_bar.png"})
    assert "![](assets/UniResearch_V5.0.0/status_bar.png)" in md2
    assert "各模块缺陷分布图" not in md2
    assert T.CHART_PLACEHOLDER.format(item="每人提交 Bug 数柱状图") in md2
    assert T.CHART_PLACEHOLDER.format(item="每人解决 Bug 数柱状图") in md2


def test_tool_with_cfg_embeds_images(tmp_path):
    cfg = load_config(**{"report.output_dir": str(tmp_path), "charts.enabled": True})
    res = RenderReportTool(cfg).run(stats_obj=_stats())
    assert res.ok
    for key in ("status_bar", "activated_bar", "level_pie",
                "person_submit_bar", "person_resolve_bar"):
        assert f"![](assets/UniResearch_V5.0.0/{key}.png)" in res.data
        assert (tmp_path / "assets" / "UniResearch_V5.0.0" / f"{key}.png").exists()


def test_tool_without_cfg_or_disabled_keeps_placeholders(tmp_path):
    stats = _stats()
    assert T.CHART_PLACEHOLDER.format(item="缺陷状态分布图") in RenderReportTool().run(stats_obj=stats).data
    cfg = load_config(**{"report.output_dir": str(tmp_path), "charts.enabled": False})
    md = RenderReportTool(cfg).run(stats_obj=stats).data
    assert "![](" not in md
    assert not (tmp_path / "assets").exists()


def test_renderer_no_module_chart_line():
    """4.1.1 按用户要求彻底去图：模块表后既无图片行也无图表占位。"""
    md = render_report(_stats(), charts={"status_bar": "assets/x/status_bar.png"})
    assert "module_bar" not in md and "各模块缺陷分布" not in md


def test_single_person_sections_note_without_chart(tmp_path):
    """仅一位提交人/解决人：4.3/4.4 留标题+一行事实说明，不出图不回退占位，也不产 person PNG。"""
    bugs = [_bug("/登录", 3, "closed"), _bug("/报表", 2, "closed", activated=1)]
    st = compute_statistics({"name": "UniResearch V5.0.0", "build": "V5.0.0", "fetch_status": "ok"}, bugs)
    assert len(st.people.submit_counts) == 1 and len(st.people.resolve_counts) == 1
    md = render_report(st, charts={"person_submit_bar": "assets/x/person_submit_bar.png",
                                   "person_resolve_bar": "assets/x/person_resolve_bar.png"})
    assert "## 4.3 每人提交 Bug 数统计" in md and "## 4.4 每人解决 Bug 数统计" in md
    assert "本版本提交人仅 tester_a 一人（提交 **2** 个），不作每人对比图。" in md
    assert "本版本解决人仅 dev_wang 一人（解决 **2** 个），不作每人对比图。" in md
    assert "![](assets/x/person_submit_bar.png)" not in md
    assert T.CHART_PLACEHOLDER.format(item="每人提交 Bug 数柱状图") not in md
    out = render_charts(st, tmp_path / "assets")
    assert set(out) == {"status_bar", "activated_bar", "level_pie"}
    assert not (tmp_path / "assets" / "person_submit_bar.png").exists()


def test_single_side_only_hides_that_side_chart():
    """仅一侧单人：只隐该侧图（换事实说明），另一侧多人照常出图位。"""
    bugs = [_bug("/登录", 3, "closed"), _bug("/报表", 2, "closed", opened_by="tester_b")]
    st = compute_statistics({"name": "UniResearch V5.0.0", "build": "V5.0.0", "fetch_status": "ok"}, bugs)
    md = render_report(st)
    assert "本版本提交人仅" not in md  # 两位提交人→图位（无 charts 时回退占位）
    assert T.CHART_PLACEHOLDER.format(item="每人提交 Bug 数柱状图") in md
    assert "本版本解决人仅 dev_wang 一人" in md
    assert T.CHART_PLACEHOLDER.format(item="每人解决 Bug 数柱状图") not in md
