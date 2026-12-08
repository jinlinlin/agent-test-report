"""固定文案与占位符（需求文档 6.1：保留章节的固定内容 + 占位章节）。"""
from __future__ import annotations

from typing import Any, Dict, Optional

PLACEHOLDER = "【待补充：{item}，V2 接入飞书】"
CHART_PLACEHOLDER = "【图表占位：{item}（此处预留截图/图表位置，V2 或人工补充）】"

TEST_OVERVIEW = (
    "本报告为 {version} 版本的功能测试总结报告。测试工作围绕版本提测范围，验证软件功能完整性，"
    "核心目的为：向项目组同步测试执行全貌、分析缺陷分布、评估版本质量达标情况，为版本发布决策提供数据支撑。"
    "预期读者包括：测试工程师、研发工程师、产品经理以及公司管理者。"
)

DEFECT_TOOL = "本次测试全程使用 禅道 进行缺陷的提交、跟踪、回归验证及关闭管理，确保缺陷全生命周期可追溯、可管控。"

TEST_METHOD = (
    "基于需求文档及 UI 图，采用 黑盒测试 结合 探索性测试 的方式开展：\n\n"
    "- 黑盒测试：不关注系统内部实现逻辑，仅针对功能需求、UI 设计及业务场景，验证模块功能的正确性、完整性、易用性；\n"
    "- 探索性测试：基于测试人员经验，模拟真实用户使用场景，自由探索功能边界、异常场景及潜在问题，补充测试覆盖范围。"
)

TEST_STANDARD = (
    "- 测试覆盖标准：基于测试大纲，覆盖所有提测模块的核心功能点、关键业务流程及核心接口；\n"
    "- 缺陷判定标准：以需求文档、UI 设计文档、测试大纲为依据判定缺陷；\n"
    "- 版本交付标准：致命(P1) 激活缺陷须为 0；严重(P2) 激活占比 ≤ 5%；一般(P3) 激活占比 ≤ 30%；建议(P4) 可延期。"
)

LEVEL_DEFINITION = """| 缺陷等级 | 缺陷性质 | 系统中对应的错误分类 | 描述 | 修复优先级 |
| -------- | -------- | ------------ | ------------------ | -------------- |
| 致命（P1） | 致命错误 | 系统崩溃 / 系统死锁 | 系统死锁，对业务和整个系统造成重大损失，对产品基本功能有致命影响 | 最高（阻断上线） |
| 严重（P2） | 严重缺陷 | 严重错误 | 部分模块或系统不可行/不能运转或缺失，对整个系统有重大影响，严重影响使用安全 | 高（优先上线前修复） |
| 一般（P3） | 一般缺陷 | 次要错误 / 布局不合理 / 文字错误 | 单个功能描述或实现有错误、有偏差、不一致或缺失，不影响模块正常运行或有替代办法 | 中（上线前尽量修复） |
| 建议（P4） | 建议缺陷 | 新特性 | 不在定义、范围的约束之内，但从提出者来看是需要完善的建议 | 低（可后续版本修复） |"""

# 参考文档行清单（需求文档/测试大纲/测试用例走飞书版本目录检索；手册/UI/原型可由项目层链接汇总实检/项目记忆/人工提供）。
REFERENCE_DOC_ROWS = ("需求文档", "软件用户手册", "UI 设计文档", "产品原型文档", "测试大纲", "测试用例")
# 可在飞书「项目+版本」目录下按标题检索并自动贴链接的文档名（同时用作检索关键词）。
REF_DOC_LINK_TITLES = ("测试大纲", "测试用例", "需求文档")

# 无测试用例降级：报告去除用例相关章节后，回复消息（机器人/终端）附带的固定告知文案。
NO_TEST_CASES_NOTICE = "本次未发现对应测试用例文档，相关章节不予呈现。"


def _normalize_ref_links(entry: Any, row_name: str) -> list:
    """把一行参考文档的 ref_links 取值统一规范为 [{"title","url"}, ...]（滤空 url、按 url 去重保序）。

    兼容三种来源形态：str（doc_index 给的裸 url，链接文字回退为行名）、
    dict {"title","url"}（项目记忆 / 版本目录单命中）、list（版本目录多命中，逐个规范）。
    """
    if not entry:
        return []
    items = entry if isinstance(entry, list) else [entry]
    out: list = []
    seen: set = set()
    for it in items:
        if isinstance(it, str):
            it = {"url": it, "title": row_name}
        if not isinstance(it, dict):
            continue
        url = str(it.get("url") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        out.append({"title": str(it.get("title") or row_name).strip() or row_name, "url": url})
    return out


def reference_doc_table(ref_links: Optional[Dict[str, Any]] = None,
                        drop_rows: tuple = ()) -> str:
    """§1.3 参考文档表：任意文档行只要 ref_links 里带了链接就渲染为「文档名」超链接。

    - 测试大纲/测试用例/需求文档：飞书自动检索命中则填；同版本目录下命中多份时**全部收录**
      （同一单元格内多个链接以「、」分隔）；未命中给「未在对应版本目录找到」占位；
    - 手册/UI/原型：优先项目层链接汇总文档实检（doc_index），其次 V2-3 项目记忆；均未提供则保留【待补充】人工占位。
    ref_links 值可为 {"title": 文档名, "url": 链接}、[{"title","url"}, ...]（多份）或直接 url 字符串（此时链接文字用行名）。
    drop_rows 列出的行名整行不渲染（无测试用例降级时去掉「测试用例」行）；无 ref_links 且 drop_rows 为空时行为与旧版逐字一致。
    """
    ref_links = ref_links or {}
    drop = set(drop_rows or ())
    rows = ["| 文档（版本/日期） | 文档链接/附件 |", "| ------------ | -------------------------------- |"]
    for name in REFERENCE_DOC_ROWS:
        if name in drop:
            continue
        links = _normalize_ref_links(ref_links.get(name), name)
        if links:
            cell = "、".join(f"[{li['title']}]({li['url']})" for li in links)
        elif name in REF_DOC_LINK_TITLES:
            cell = f"【待补充：未在对应版本目录找到《{name}》】"
        else:
            cell = "【待补充】"
        rows.append(f"| {name} | {cell} |")
    return "\n".join(rows)

TEST_SCOPE_TABLE = (
    "| 模块 | 描述 |\n"
    "| ------------ | -------------------------------- |\n"
    "| 【待补充，可参照 4.1.1 模块分布】 | 【待补充】 |"
)

# 2.1 三列形态占位表（scope.category_col 开启且接地不到所属模块时用，与提取回退无关的纯占位场景）
TEST_SCOPE_TABLE_3COL = (
    "| 所属模块 | 功能点 | 描述 |\n"
    "| ------------ | ------------ | -------------------------------- |\n"
    "| 【待补充，可参照 4.1.1 模块分布】 | 【待补充】 | 【待补充】 |"
)


def _scope_int(row) -> int:
    """读一个条目的用例数，缺失/非法一律当 0（只用于排序，不进报告展示）。"""
    try:
        return int(str(row.get("case_count")).strip())
    except (TypeError, ValueError):
        return 0


def scope_table(rows, top_modules: int = 0, three_col: bool = False) -> str:
    """2.1 测试范围表：V2-4 从本版本测试用例表接地到可信条目时渲染真实范围。

    rows 为 [{"module","desc","case_count"}, ...]（模块与功能点逐字来自原文）；
    three_col=True 时为「所属模块 | 功能点 | 描述」三列（2026-12-07 用户拍板）：行需带提取层派生的
    owner（所属模块）/category（功能点=用例表「模块分类」逐字原值；停用 module_groups 归并后即原值，
    仍保留剥「所属模块-」前缀规则以兼容层级路径写法），同所属模块多功能点时模块名只在该模块首行写、
    续行留空近似合并单元格（Markdown→pandoc→飞书链路不支持真 rowspan，伪合并已与用户确认）；
    调用方保证三列只在全部行 owner 非空时开启，owner 缺失自动回退两列。
    空/None 由调用方回退 TEST_SCOPE_TABLE（三列形态用 TEST_SCOPE_TABLE_3COL）占位。
    case_count 不展示，只用于「前 N 行」排序（用例条数以正文文字说明，见 renderer 的 2.1 处理）。

    top_modules>0 且条目数超过它时收敛行数：按用例数降序（同数保持原文顺序，sorted 稳定）取前 N 行，
    其余合并为末行「其他（M 个…）」，描述列逐字列出其余模块名（最多 8 个，超出以…收尾）。
    条目数未超阈值或 top_modules=0 时按原文顺序全列，不排序、不合并。
    """
    items = [dict(r or {}) for r in (rows or [])]
    limit = int(top_modules or 0)
    tail: list = []
    head = items
    if limit and len(items) > limit:
        ranked = sorted(items, key=lambda r: -_scope_int(r))
        head, tail = ranked[:limit], ranked[limit:]
    if three_col:
        # 同所属模块的行必须相邻才能体现伪合并：按 owner 首次出现序稳定重排（组内保持排序后的序）
        seen: list = []
        for r in head:
            o = str(r.get("owner", "") or "").strip()
            if o not in seen:
                seen.append(o)
        head = sorted(head, key=lambda r: seen.index(str(r.get("owner", "") or "").strip()))
        out = ["| 所属模块 | 功能点 | 描述 |",
               "| ------------ | ------------ | -------------------------------- |"]
        last_owner = None
        for r in head:
            owner = str(r.get("owner", "") or "").strip()
            cat = (str(r.get("category", "") or "").strip()
                   or str(r.get("module", "")).strip() or "【待补充】")
            desc = str(r.get("desc", "")).strip() or "—"
            # 首行写模块名、续行留空（伪合并）；owner 变化即重新写名
            cell = owner if owner != last_owner else ""
            last_owner = owner
            out.append(f"| {cell} | {cat} | {desc} |")
        if tail:
            names = [str(r.get("module", "")).strip() or "【待补充】" for r in tail]
            shown = "、".join(names[:8]) + ("…" if len(names) > 8 else "")
            out.append(f"| 其他（{len(names)} 个功能点） | — | {shown} |")
        return "\n".join(out)
    out = ["| 模块 | 描述 |", "| ------------ | -------------------------------- |"]
    for r in head:
        module = str(r.get("module", "")).strip() or "【待补充】"
        desc = str(r.get("desc", "")).strip() or "—"
        out.append(f"| {module} | {desc} |")
    if tail:
        names = [str(r.get("module", "")).strip() or "【待补充】" for r in tail]
        shown = "、".join(names[:8]) + ("…" if len(names) > 8 else "")
        out.append(f"| 其他（{len(names)} 个模块） | {shown} |")
    return "\n".join(out)

TEST_ENV_TABLE = (
    "| 环境 | 测试地址 | 账号密码 |\n"
    "| ---------- | ------------------------- | ------------------------- |\n"
    "| 测试环境 | 【待补充】 | 【待补充，凭证涉敏不入报告】 |\n"
    "| 预发布环境 | 【待补充】 | 【待补充，凭证涉敏不入报告】 |\n"
    "| 生产环境 | 【待补充】 | 【待补充，凭证涉敏不入报告】 |"
)

# 3.1 参与人员表已改为渲染层根据本版本缺陷 openedBy/resolvedBy 动态生成（见 renderer._tester_table）。

# 第 6 节引导语尾句：配了 zentao.base_url + product_id 时把「禅道」渲染为缺陷列表链接，未配置维持纯文本原样。
_ZENTAO_LINK_TAIL = "完整缺陷明细仍可在[禅道]({url})按版本筛选查阅。"


def defect_list_note(zentao_url: str = "") -> str:
    """第 6 节正文宽表形态引导语；无 zentao_url 时与旧 DEFECT_LIST_NOTE 逐字一致。"""
    tail = _ZENTAO_LINK_TAIL.format(url=zentao_url) if zentao_url else "完整缺陷明细仍可在禅道按版本筛选查阅。"
    return (
        "说明：下列清单内嵌本版本需重点关注的两类缺陷（延期处理、激活待解决），字段与禅道一致；"
        + tail
    )


DEFECT_LIST_NOTE = defect_list_note()


def defect_bitable_inline_note(postponed_count: int, active_count: int,
                              zentao_url: str = "") -> str:
    """第 6 节以文档内嵌多维表格展开时的正文（只给计数与引导，链接与宽表都不写；实际表由推送环节插入）。

    遗留未解决数与延期处理数为统计数字，按全报告统一口径加粗显示。
    """
    tail = _ZENTAO_LINK_TAIL.format(url=zentao_url) if zentao_url else "完整缺陷明细仍可在禅道按版本筛选查阅。"
    if zentao_url:
        return (
            f"本次测试共汇总遗留未解决 **{active_count}** 条、延期处理 **{postponed_count}** 条，"
            "缺陷详细见下方内嵌清单。" + tail
        )
    return (
        f"本次测试共汇总遗留未解决 **{active_count}** 条、延期处理 **{postponed_count}** 条，"
        "缺陷详细见bug清单。" + tail
    )
