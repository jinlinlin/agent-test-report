"""F3 缺陷统计汇总工具（独立统计能力，纯函数计算，禁止 LLM 参与）。

输入缺陷明细列表，输出结构化 StatsResult（第 7 章契约）：
总量、状态分布、模块分布、等级×状态交叉分布、修复覆盖率、激活率。
发布准入结论委托给 rules.release_engine（F8）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from ..rules.release_engine import evaluate
from ..schemas.contracts import (
    ActivatedBucket,
    BugRow,
    Conclusion,
    Integrity,
    LevelStatus,
    ModuleDist,
    People,
    PersonCount,
    StatsResult,
    Summary,
    VersionInfo,
)
from .base import Tool, ToolResult

LEVEL_MAP = {1: "P1", 2: "P2", 3: "P3", 4: "P4"}
LEVELS = ["P1", "P2", "P3", "P4"]
# 延期仅认“延期处理(postponed)”；其余 resolution（fixed/willnotfix/bydesign/duplicate…）不算延期
POSTPONED_RESOLUTIONS = {"postponed"}

# 状态桶：closed 已关闭 / pending_accept 待验收 / pending_resolve 待解决(激活) / postponed 延期
BUCKETS = ["closed", "pending_accept", "pending_resolve", "postponed"]


def level_of(severity: Any) -> str:
    try:
        return LEVEL_MAP.get(int(severity), "P3")
    except (TypeError, ValueError):
        return "P3"


def status_bucket(bug: Dict[str, Any]) -> str:
    """按 3.2 状态映射表归类（互斥，优先级自上而下）：
    1) 已关闭：status=closed（无论 resolution 为何）
    2) 待解决：status=active
    3) 延期：status≠closed 且 resolution=延期处理(postponed)
    4) 待验收：status=resolved 且 resolution≠延期处理
    """
    status = str(bug.get("status") or "").lower()
    res = str(bug.get("resolution") or "").lower()
    if status == "closed":
        return "closed"
    if status == "active":
        return "pending_resolve"
    # 剩余为 resolved（或未知状态）
    if res in POSTPONED_RESOLUTIONS:
        return "postponed"
    if status == "resolved":
        return "pending_accept"
    return "pending_resolve"  # 未知状态兜底计入待解决


def _pct(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "0.00%"
    return f"{round(numerator / denominator * 100, 2):.2f}%"


# 缺陷创建/关闭时间（zentao_bugs 规范化时写入的内部键）与北京时区
_OPENED_DATE_KEY = "openedDate"
_CLOSED_DATE_KEY = "closedDate"
_CN_TZ = timezone(timedelta(hours=8))
_NULLISH = {"", "null", "none", "0000-00-00 00:00:00", "0000-00-00"}


def _parse_dt(value: Any) -> Optional[datetime]:
    """解析禅道时间（ISO8601 UTC，如 2026-11-09T02:01:28Z）为带时区 datetime；无法解析返回 None。"""
    if value is None:
        return None
    s = str(value).strip()
    if s.lower() in _NULLISH:
        return None
    iso = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_CN_TZ)  # 无时区按禅道服务器北京时间处理
    return dt


def _build_exact(value: Any, build: str) -> bool:
    """影响版本「完全等于」目标版本（单值精确匹配）；多值带入（如 'V5.0.0, V5.1.0'）不算。
    build 为空时不过滤（兼容 mock / 无版本 token 场景）。"""
    if not build:
        return True
    return str(value or "").strip().lower() == str(build).strip().lower()


def _window_dates(start_str: str, end_str: str) -> tuple:
    """V2-6 测试起止窗口（北京时间 date）；任一侧缺失/不可解析返回 (None, None)。"""
    a, b = _parse_dt(start_str), _parse_dt(end_str)
    if a is None or b is None:
        return None, None
    return a.astimezone(_CN_TZ).date(), b.astimezone(_CN_TZ).date()


def _classify_closure(bug: Dict[str, Any], win: tuple) -> str:
    """V2-6 关闭事件是否落在测试窗口内（不改四桶判定，仅用于协助关闭归属计数）：
    this_cycle=关闭时刻在窗口内；history=有关闭时刻但在窗口外；
    unknown=关闭时刻缺失/不可解析，或测试窗口未知（如实呈现不猜测）。"""
    lo, hi = win
    dt = _parse_dt(bug.get(_CLOSED_DATE_KEY))
    if lo is None or dt is None:
        return "unknown"
    d = dt.astimezone(_CN_TZ).date()
    return "this_cycle" if lo <= d <= hi else "history"


def opened_date_range(bugs: List[Dict[str, Any]], target_build: str = "") -> tuple:
    """返回测试起止 (最早, 最晚)：只统计影响版本恰好等于 target_build 的缺陷 openedDate，
    排除跨版本带入的多值缺陷；按北京时间 YYYY-MM-DD；无可用日期时返回 ('', '')。"""
    dates = [
        d for d in (
            _parse_dt(b.get(_OPENED_DATE_KEY))
            for b in bugs
            if _build_exact(b.get("openedBuild", ""), target_build)
        ) if d is not None
    ]
    if not dates:
        return "", ""
    lo, hi = min(dates), max(dates)
    return lo.astimezone(_CN_TZ).strftime("%Y-%m-%d"), hi.astimezone(_CN_TZ).strftime("%Y-%m-%d")


def collect_people(bugs: List[Dict[str, Any]], target_build: str = "") -> Dict[str, List]:
    """从「影响版本恰好等于本版本」的缺陷聚合人员（仅当前版本，排除跨版本带入）。

    返回：reporters=提交人去重（openedBy）、developers=解决人去重（resolvedBy），保留首次出现顺序；
    submit_counts/resolve_counts=4.3/4.4 每人件数（PersonCount 列表，按件数降序、同数按首次出现）。
    无任何数据则返回空列表（上层如实标注待补充，不编造）。
    """
    reporters: List[str] = []
    developers: List[str] = []
    submit_n: Dict[str, int] = {}
    resolve_n: Dict[str, int] = {}
    for b in bugs:
        if not _build_exact(b.get("openedBuild", ""), target_build):
            continue
        ob = str(b.get("openedBy") or "").strip()
        rb = str(b.get("resolvedBy") or "").strip()
        if ob:
            if ob not in reporters:
                reporters.append(ob)
            submit_n[ob] = submit_n.get(ob, 0) + 1
        if rb:
            if rb not in developers:
                developers.append(rb)
            resolve_n[rb] = resolve_n.get(rb, 0) + 1

    def _sorted_counts(counter: Dict[str, int]) -> List[PersonCount]:
        # 先按首次出现入列（dict 保序），再稳定排序降序 → 同数保持首次顺序
        return [PersonCount(name=n, total=c) for n, c in sorted(counter.items(), key=lambda kv: -kv[1])]

    return {
        "reporters": reporters,
        "developers": developers,
        "submit_counts": _sorted_counts(submit_n),
        "resolve_counts": _sorted_counts(resolve_n),
    }


def _to_bugrow(bug: Dict[str, Any]) -> BugRow:
    """将一条规范化缺陷映射为第 6 节清单行（存原始值，展示层再中文化/净化）。"""
    return BugRow(
        id=bug.get("id"),
        module=str(bug.get("module") or ""),
        title=str(bug.get("title") or ""),
        priority=bug.get("priority"),
        type=str(bug.get("type") or ""),
        steps=str(bug.get("steps") or ""),
        status=str(bug.get("status") or ""),
        opened_by=str(bug.get("openedBy") or ""),
        opened_date=str(bug.get("openedDate") or ""),
        opened_build=str(bug.get("openedBuild") or ""),
        assigned_to=str(bug.get("assignedTo") or ""),
        resolution=str(bug.get("resolution") or ""),
    )


def collect_defect_lists(bugs: List[Dict[str, Any]]) -> tuple:
    """按用户口径分拣第 6 节两张清单（均取自本版本 scoped 缺陷全集，与缺陷总数/状态分布同口径）：

    - 激活清单：status == active；
    - 延期清单：resolution == postponed 且 status != closed（延期处理且未关闭）。
    禅道激活会清空 resolution，两集通常互斥；若出现 active+postponed 极端数据，按字面定义两表均会包含。
    """
    active_rows: List[BugRow] = []
    postponed_rows: List[BugRow] = []
    for bug in bugs:
        status = str(bug.get("status") or "").lower()
        res = str(bug.get("resolution") or "").lower()
        if status == "active":
            active_rows.append(_to_bugrow(bug))
        if res == "postponed" and status != "closed":
            postponed_rows.append(_to_bugrow(bug))
    return active_rows, postponed_rows


def compute_statistics(
    version_info: Dict[str, Any] | None,
    bugs: List[Dict[str, Any]] | None,
    closed_other_bugs: List[Dict[str, Any]] | None = None,
) -> StatsResult:
    bugs = bugs or []
    version_info = version_info or {}

    vi = VersionInfo(
        name=version_info.get("name", ""),
        build=version_info.get("build", ""),
        description=version_info.get("description", ""),
        test_start=version_info.get("test_start", ""),
        test_end=version_info.get("test_end", ""),
        fetch_status=version_info.get("fetch_status", "ok"),
    )

    # 测试起止时间：只取「影响版本恰好等于本版本」的缺陷创建时间(openedDate) 的最早/最晚，
    # 排除跨版本带入的多值缺陷（其创建时间可能属历史版本，会污染时间范围）；算不出则回退配置占位。
    start, end = opened_date_range(bugs, version_info.get("build") or "")
    if start and end:
        vi.test_start, vi.test_end = start, end
    # V2-6 关闭事件归属的验证窗口：取最终确定的测试起止（实算优先，否则配置兑底）
    closure_win = _window_dates(vi.test_start, vi.test_end)
    # V2-6 协助关闭：同产品其他版本已关闭缺陷中，关闭时刻落在本窗口内的件数
    # （只计数不进总数/覆盖率/准入；无窗口或无关闭时刻自然不计）
    closed_other_versions = sum(
        1 for b in (closed_other_bugs or []) if _classify_closure(b, closure_win) == "this_cycle"
    )

    total = len(bugs)
    bucket_total = {b: 0 for b in BUCKETS}
    activated_ge1 = 0
    activated_counter: Dict[int, int] = {}  # 4.2 激活次数→缺陷个数的逐档计数

    module_map: Dict[str, ModuleDist] = {}
    level_map: Dict[str, LevelStatus] = {lv: LevelStatus(level=lv) for lv in LEVELS}

    for bug in bugs:
        bucket = status_bucket(bug)
        bucket_total[bucket] += 1

        try:
            ac = int(bug.get("activatedCount", 0) or 0)
        except (TypeError, ValueError):
            ac = 0
        if ac < 0:
            ac = 0
        activated_counter[ac] = activated_counter.get(ac, 0) + 1
        if ac >= 1:
            activated_ge1 += 1

        mod = bug.get("module") or "未分类"
        if mod not in module_map:
            module_map[mod] = ModuleDist(module=mod)
        md = module_map[mod]
        md.total += 1
        setattr(md, bucket, getattr(md, bucket) + 1)

        lv = level_of(bug.get("severity"))
        ls = level_map[lv]
        ls.total += 1
        if bucket == "pending_resolve":
            ls.active += 1
        elif bucket == "closed":
            ls.closed += 1
        elif bucket == "pending_accept":
            ls.pending_accept += 1
        elif bucket == "postponed":
            ls.postponed += 1

    # 4.2 逐档分布：从 0 到最大激活次数连续成档（中间无缺陷的次数计 0），保证坐标轴连续。
    max_ac = max(activated_counter) if activated_counter else 0
    activated_dist = [
        ActivatedBucket(times=t, total=activated_counter.get(t, 0))
        for t in range(0, max_ac + 1)
    ]

    summary = Summary(
        total=total,
        closed=bucket_total["closed"],
        pending_resolve=bucket_total["pending_resolve"],
        pending_accept=bucket_total["pending_accept"],
        postponed=bucket_total["postponed"],
        fix_coverage=_pct(bucket_total["closed"], total),
        activated_ge1_count=activated_ge1,
        activated_rate=_pct(activated_ge1, total),
        activated_dist=activated_dist,
        closed_other_versions=closed_other_versions,
    )

    module_distribution = sorted(module_map.values(), key=lambda m: m.total, reverse=True)
    level_status_distribution = [level_map[lv] for lv in LEVELS]

    conclusion: Conclusion = evaluate(level_status_distribution, total)

    # 3.1 参与人员：仅按「影响版本恰好等于本版本」的缺陷聚合 openedBy/resolvedBy（仅当前版本）
    people_raw = collect_people(bugs, version_info.get("build") or "")
    owner = str(version_info.get("project_owner") or "")
    # 项目负责人只落在「项目负责人」行，不重复写入测试负责人/软件工程师/测试人员三行；
    # 测试负责人/测试人员=本版本提交人（openedBy）；软件工程师（开发、运维）=本版本解决人（resolvedBy），
    # 再剔除项目负责人与测试人员——同一人既是提交人又是解决人时只算测试人员，避免跨行重复；
    # 4.3/4.4 提交/解决数属事实统计，不剔除。
    testers = [x for x in people_raw["reporters"] if x != owner]
    dev_exclude = set(testers)
    if owner:
        dev_exclude.add(owner)
    people = People(
        project_owner=owner,
        test_lead=list(testers),
        testers=list(testers),
        developers=[x for x in people_raw["developers"] if x not in dev_exclude],
        submit_counts=list(people_raw["submit_counts"]),
        resolve_counts=list(people_raw["resolve_counts"]),
    )

    missing: List[str] = []
    if not vi.test_start or not vi.test_end:
        # 测试起止时间缺失仅作软性缺口标注，不阻断结论判定
        # （发布结论由缺陷统计推导，与时间字段无关）
        missing.append("测试起止时间")
    # data_complete 只取决于缺陷数据是否取数成功，时间缺失不影响结论输出
    integrity = Integrity(data_complete=(vi.fetch_status == "ok"), missing_fields=missing)

    # 第 6 节缺陷清单：激活（status=active）与延期（postponed 且未关闭），与统计同取自 scoped 全集
    active_bugs, postponed_bugs = collect_defect_lists(bugs)

    return StatsResult(
        version=vi,
        summary=summary,
        module_distribution=module_distribution,
        level_status_distribution=level_status_distribution,
        conclusion=conclusion,
        integrity=integrity,
        people=people,
        active_bugs=active_bugs,
        postponed_bugs=postponed_bugs,
    )


class ComputeStatisticsTool(Tool):
    name = "compute_statistics"
    description = "对已获取的缺陷明细执行独立统计，输出结构化指标（总量/状态/模块/等级/覆盖率）与发布准入结论。由循环注入 version_info 与 bugs。"
    parameters = {"version_info": "object(注入)", "bugs": "array(注入)", "closed_other_bugs": "array(注入)"}

    def run(self, version_info: Dict[str, Any] | None = None, bugs: List[Dict[str, Any]] | None = None,
            closed_other_bugs: List[Dict[str, Any]] | None = None, **kwargs) -> ToolResult:
        result = compute_statistics(version_info, bugs, closed_other_bugs)
        return ToolResult(ok=True, data=result.to_dict(), meta={"stats_obj": result})
