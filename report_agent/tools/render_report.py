"""F4 报告渲染工具：把统计结果渲染为 Markdown（供 Agent 作为工具调用）。

附带本地图表生成（Phase 1）：charts.enabled 时先按契约数据产出 PNG 到
<output>/assets/<版本>/，报告内以相对路径引用；任何图表失败仅回退占位文字，不阻断渲染。
"""
from __future__ import annotations

from ..report.renderer import render_report
from ..report import templates as T
from .base import Tool, ToolResult
from .feishu_client import FeishuClient


def _safe_name(version_name: str) -> str:
    """与 main.py 的报告文件名规则一致，保证 assets 目录名与报告对应。"""
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in (version_name or "report"))


class RenderReportTool(Tool):
    name = "render_report"
    description = "将独立统计工具产出的结构化结果渲染为 Markdown 测试报告（含本地图表，失败降级占位；开启飞书时自动检索测试大纲/测试用例链接）。由循环注入 stats_obj、product_name、build 与 product_id。"
    parameters = {"stats_obj": "object(注入)", "product_name": "string(注入)", "build": "string(注入)",
                  "product_id": "string(注入)"}

    def __init__(self, cfg=None) -> None:
        self.cfg = cfg  # 未注入 cfg 时不产图、不检索飞书链接，行为与纯 Markdown 渲染一致（兼容旧调用）

    def run(self, stats_obj=None, product_name: str = "", build: str = "", product_id=None,
            project_doc_links=None, **kwargs) -> ToolResult:
        if stats_obj is None:
            return ToolResult(ok=False, error="缺少统计结果，无法渲染报告")
        charts = self._render_charts(stats_obj)
        # 三层合并优先级递增：项目记忆（手册/UI/原型兜底）< 项目层链接汇总实检 < 版本目录实检（大纲/用例/需求）
        doc_index = self._resolve_doc_index(product_name)
        ref_links = {**(project_doc_links or {}), **doc_index, **self._resolve_ref_links(product_name, build)}
        test_scope = self._resolve_test_scope(product_name, build)
        test_env = self._resolve_test_env(product_name)
        # 无测试用例降级检测：范围接地已启用（scope.enabled，即 --scope-grounding 链路）但本版本目录下
        # 提不到任何用例数据（未上传 xlsx/无原生表格/解析失败）→ 报告去除用例相关章节（2.1/3.3/§1.3 用例行），
        # 并在 meta 标记供回复消息附带告知；开关未启用时维持占位表现状，行为与旧版逐字一致。
        scope_on = bool(getattr(getattr(self.cfg, "scope", None), "enabled", False)) if self.cfg is not None else False
        no_test_cases = scope_on and not test_scope
        scope_cfg = getattr(self.cfg, "scope", None) if self.cfg is not None else None
        # 2.1 三列形态（scope.category_col）：开关开且接地到的每一行都带非空所属模块才三列；
        # 未接地（占位表）时跟随开关；接地到但用表无「所属模块」列/有行未填 → 回退两列，不编造 owner。
        three_col_cfg = bool(scope_cfg is not None and getattr(scope_cfg, "category_col", False))
        scope_three_col = three_col_cfg and (
            not test_scope or all(str(r.get("owner", "") or "").strip() for r in test_scope))
        # scope.exec_stats 开启且接地到用例时，把用例聚合行汇总为执行概况（供 2.1 用例条数文字 + 3.3）；
        # 关时 case_summary=None，渲染输出与现状逐字一致。3.3 模块列口径跟随 2.1：三列形态按「所属模块」
        # (owner) 聚合、两列形态按组名(module) 聚合，与 2.1 模块列取值保持一致（用户 2026-12-07 拍板）。
        case_summary = None
        if test_scope and scope_cfg is not None and getattr(scope_cfg, "exec_stats", False):
            from ..report.cases import summarize_case_exec
            case_summary = summarize_case_exec(test_scope, by_owner=scope_three_col)
        embed = self._defect_embed_mode(stats_obj)
        # V2-6 关闭构成展示开关（默认关；关时 4.1.2 整节不出现，渲染与现状逐字一致）
        closure = bool(self.cfg is not None and getattr(getattr(self.cfg, "report", None), "closure_breakdown", False))
        markdown = render_report(stats_obj, charts=charts, ref_links=ref_links,
                                 defect_bitable_inline=embed, test_scope=test_scope, test_env=test_env,
                                 scope_top_modules=int(getattr(getattr(self.cfg, "scope", None), "top_modules", 0) or 0),
                                 closure_breakdown=closure,
                                 case_summary=case_summary,
                                 scope_three_col=scope_three_col,
                                 zentao_bugs_url=self._bugs_browse_url(product_id),
                                 no_test_cases=no_test_cases)
        meta = {"ref_doc_links": ref_links, "defect_bitable_embed": embed,
                "no_test_cases": no_test_cases,
                "test_scope_filled": bool(test_scope),
                "test_scope_modules": len(test_scope or []),
                "test_scope_three_col": scope_three_col,
                "test_env_filled": bool(test_env and test_env.get("rows")),
                "doc_index_filled": bool(doc_index),
                "case_stats_filled": bool(case_summary and case_summary.get("exec_available")),
                "closure_breakdown": closure}
        # V2-7 报告数字自检：默认关，开启时对渲染结果二次核对，不一致按统计源值重渲染并标注。
        if self.cfg is not None and getattr(getattr(self.cfg, "report", None), "numeric_selfcheck", False):
            from ..report import numeric_selfcheck
            markdown, meta["numeric_selfcheck"] = numeric_selfcheck.apply(markdown, stats_obj)
        return ToolResult(ok=True, data=markdown, meta=meta)

    def _bugs_browse_url(self, product_id) -> str:
        """§6 「按版本筛选查阅」的禅道缺陷列表链接：经典路由 bug-browse-{productID}-0-all.html。

        base_url 取配置（live 真实地址由 .env ZENTAO_BASE_URL 注入）；未配 base_url 或 product_id
        一律返回空串 → 第 6 节引导语维持纯文本，与旧产出逐字一致。"""
        base = str(getattr(getattr(self.cfg, "zentao", None), "base_url", "") or "").rstrip("/")
        if not base or product_id in (None, ""):
            return ""
        return f"{base}/bug-browse-{product_id}-0-all.html"

    def _defect_embed_mode(self, stats_obj) -> bool:
        """第 6 节是否走 C（文档内嵌多维表格）：飞书启用 + 开 defect_bitable + 开 defect_bitable_embed + 有缺陷行。
        命中时正文只写计数引导，实体表交由 push_feishu 导入后内嵌；未命中（开关关/无飞书/无缺陷）则回退正文内嵌宽表。
        两种形态都不再创建独立多维表格知识库节点（B 已废弃）。"""
        cfg = self.cfg
        if cfg is None:
            return False
        f = cfg.feishu
        if not (f.enabled and getattr(f, "defect_bitable", False) and getattr(f, "defect_bitable_embed", False)):
            return False
        active = getattr(stats_obj, "active_bugs", None) or []
        postponed = getattr(stats_obj, "postponed_bugs", None) or []
        return bool(active or postponed)

    def _resolve_ref_links(self, product_name: str, build: str) -> dict:
        """仅当飞书启用且配齐凭证/知识库落点时，在“项目+版本”目录下检索大纲/用例文档链接；
        任何异常（网络/权限/未命中）一律返回空→渲染层降级为人工占位，绝不阻断报告生成。"""
        cfg = self.cfg
        if cfg is None:
            return {}
        f = cfg.feishu
        if not (f.enabled and product_name and build and f.app_id and f.app_secret
                and f.wiki_space_id and f.wiki_projects_parent):
            return {}
        try:
            return FeishuClient(f).find_doc_urls(product_name, build, list(T.REF_DOC_LINK_TITLES))
        except Exception:
            return {}

    def _resolve_test_scope(self, product_name: str, build: str):
        """V2-4 测试范围接地：仅当 scope.enabled + 飞书配齐时，从本版本目录下的测试用例表提取 2.1 范围。

        数据源：本版本目录下的测试用例表（上传的 .xlsx 附件或飞书原生电子表格，见 _scope_from_cases）
        ——结构化、含计划内零缺陷模块，且文件严格限定在本项目+版本目录，本身已接地。
        提取后若配了 scope.module_groups（人工确认的一级菜单映射）再归并一次；未配/未命中则原样返回。
        任何异常/提不出均返回 None → 触发无测试用例降级（见 run 的 no_test_cases）；关闭时零触碰，行为与 V1 逐字一致。
        """
        cfg = self.cfg
        if cfg is None:
            return None
        scope_cfg = getattr(cfg, "scope", None)
        if scope_cfg is None or not getattr(scope_cfg, "enabled", False):
            return None
        f = cfg.feishu
        if not (f.enabled and product_name and build and f.app_id and f.app_secret
                and f.wiki_space_id and f.wiki_projects_parent):
            return None
        scope = self._scope_from_cases(FeishuClient(f), product_name, build, scope_cfg)
        # 人工确认的分组映射（可选）：把扁平的细模块归并到一级菜单，只改名不发明、未命中原样保留
        from ..report.cases import apply_display_columns, apply_module_groups
        scope = apply_module_groups(scope, getattr(scope_cfg, "module_groups", ()) or ())
        # 三列形态（scope.category_col）：归并后再派生展示字段 owner/category（剥前缀是纯字符串规则）；
        # 开关关时不调用，行结构与两列形态上线前逐字一致
        if scope and getattr(scope_cfg, "category_col", False):
            scope = apply_display_columns(scope)
        return scope

    def _scope_from_cases(self, client, product_name: str, build: str, scope_cfg):
        """定位本版本目录下的测试用例表并聚合为范围；任一环节失败返回 None（回退占位）。

        两种载体按优先级分流（同一套表头名定位与取段口径，列顺序无关）：
        ① obj_type=file（上传的 .xlsx）→ drive 下载字节 + openpyxl；
        ② obj_type=sheet（飞书原生电子表格）→ sheets 取值接口拿行矩阵。
        先找 file 再找 sheet：同一目录两者共存时以附件为准（历史行为不变）。
        sheet 有多个子表时**依次尝试、取首个能解析出模块的子表**，不跨子表合并（守单源红线）；
        子表列表都列不出来（无权限/接口异常）直接回退占位，不再多发一次重复查询。
        """
        try:
            from ..report.cases import extract_scope_from_cases, extract_scope_from_rows

            kw = dict(module_col=getattr(scope_cfg, "module_col", "模块分类"),
                      name_col=getattr(scope_cfg, "name_col", "用例名称"),
                      group_level=getattr(scope_cfg, "group_level", "top"),
                      exec_col=getattr(scope_cfg, "exec_col", "执行结果"),
                      owner_col=getattr(scope_cfg, "owner_col", "所属模块"))
            title = getattr(scope_cfg, "case_doc_title", "测试用例")
            file_token = client.find_doc_obj_token(product_name, build, title, obj_type="file")
            if file_token:
                return extract_scope_from_cases(client.download_file(file_token), **kw)
            sheet_token = client.find_doc_obj_token(product_name, build, title, obj_type="sheet")
            if not sheet_token:
                return None
            ids = client.list_sheet_ids(sheet_token)
            if not ids:
                return None
            for sid in ids[:5]:
                scope = extract_scope_from_rows(client.read_sheet_rows(sheet_token, sheet_id=sid), **kw)
                if scope:
                    return scope
            return None
        except Exception:
            return None

    def _resolve_test_env(self, product_name: str):
        """2.2 测试环境接地：仅当 test_env.enabled + 飞书配齐时，从项目层环境文档逐字提取地址/账号。

        数据源：知识库项目目录下标题含关键词（默认 测试环境/账号）的 docx，深度 ≤2、跳过版本目录。
        任何异常/未命中返回 None → 2.2 保持人工占位；关闭时零触碰网络，行为与现状逐字一致。
        """
        cfg = self.cfg
        if cfg is None:
            return None
        env_cfg = getattr(cfg, "test_env", None)
        if env_cfg is None or not getattr(env_cfg, "enabled", False):
            return None
        f = cfg.feishu
        if not (f.enabled and product_name and f.app_id and f.app_secret
                and f.wiki_space_id and f.wiki_projects_parent):
            return None
        try:
            from ..report.test_env import resolve_test_env
            return resolve_test_env(FeishuClient(f), product_name, list(env_cfg.doc_keywords))
        except Exception:
            return None

    def _resolve_doc_index(self, product_name: str):
        """§1.3 手册/UI/原型链接接地：仅当 doc_index.enabled + 飞书配齐时，从项目层链接汇总文档逐字提取外链。

        数据源复用 2.2 同一套项目层候选检索（深度 ≤2、跳过版本目录），读 blocks 解析「文档名|链接」相邻行组。
        任何异常/未命中返回 {} → 相应行维持记忆/人工占位；关闭时零触碰网络，行为与现状逐字一致。
        """
        cfg = self.cfg
        if cfg is None:
            return {}
        idx_cfg = getattr(cfg, "doc_index", None)
        if idx_cfg is None or not getattr(idx_cfg, "enabled", False):
            return {}
        f = cfg.feishu
        if not (f.enabled and product_name and f.app_id and f.app_secret
                and f.wiki_space_id and f.wiki_projects_parent):
            return {}
        try:
            from ..report.doc_index import resolve_project_doc_index
            return resolve_project_doc_index(FeishuClient(f), product_name, list(idx_cfg.doc_keywords))
        except Exception:
            return {}

    def _render_charts(self, stats_obj):
        """返回 {图key: 相对报告文件(output/) 的 posix 路径}；未启用/失败一律 None → 占位回退。"""
        cfg = self.cfg
        if cfg is None or not getattr(getattr(cfg, "charts", None), "enabled", False):
            return None
        try:
            from ..report.charts import render_charts

            assets_dir = cfg.report_dir / "assets" / _safe_name(stats_obj.version.name or "report")
            paths = render_charts(stats_obj, assets_dir, dpi=cfg.charts.dpi)
            return {k: p.relative_to(cfg.report_dir).as_posix() for k, p in paths.items()}
        except Exception:
            return None
