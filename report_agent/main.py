"""CLI 入口：输入版本名称 → 运行 Agent → 输出 Markdown 报告 + Trace。

用法：
    python -m report_agent.main "帮我生成 UniResearch V5.0.0 的测试报告"
    python -m report_agent.main "UniResearch V5.0.0" --fault not_found
    python -m report_agent.main "UniResearch V5.0.0" --max-steps 3

程序化入口（命令行 / 定时任务 / 飞书机器人共用同一内核，各调用方只换外壳）：
    from report_agent.main import generate_report
    result = generate_report("UniResearch V5.1.0", mode="live", push=True)
    print(result["status"], result["feishu_url"], result["summary"])
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .agent.loop import ReportAgent
from .agent.planner import build_planner
from .config import load_config
from .llm.client import LLMClient
from .tools.base import ToolRegistry
from .tools.polish_conclusion import PolishConclusionTool
from .tools.push_feishu import PushFeishuTool
from .tools.render_report import RenderReportTool
from .tools.statistics import ComputeStatisticsTool
from .tools.version_candidates import ListVersionCandidatesTool
from .tools.zentao_bugs import GetVersionBugsTool
from .tools.zentao_version import GetVersionInfoTool
from .trace.tracer import Tracer


def build_registry(cfg, llm=None) -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(GetVersionInfoTool(cfg))
    reg.register(GetVersionBugsTool(cfg))
    reg.register(ComputeStatisticsTool())
    # V2-1：只读候选列举工具（供模糊输入澄清时模型/循环调用）；不依赖开关，
    # 仅在 interactive_clarify 开启时才会被 loop 触发，否则链路行为与现状一致。
    reg.register(ListVersionCandidatesTool(cfg))
    # F17：仅开关开启时注册润色工具，关闭时工具集与链路行为与现状完全一致
    if cfg.report.polish_conclusion:
        reg.register(PolishConclusionTool(cfg, llm))
    reg.register(RenderReportTool(cfg))  # cfg 用于 charts 开关与 assets 落盘目录
    reg.register(PushFeishuTool(cfg))
    return reg


def build_agent(cfg, ask=None) -> tuple[ReportAgent, Tracer]:
    llm = LLMClient(cfg)
    registry = build_registry(cfg, llm)
    planner = build_planner(cfg, llm, registry.specs())
    tracer = Tracer(enabled=cfg.trace.enabled, trace_dir=cfg.trace_dir)
    # llm 同时透传给 loop：仅供 V2-1 延伸的 LLM 兜底翻译（llm_intent_fallback 开启才使用），默认关不影响现有链路
    return ReportAgent(cfg, registry, planner, tracer, ask=ask, llm=llm), tracer


def _safe_name(version_name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in (version_name or "report"))


def _with_local_title(markdown: str, display: str) -> str:
    """本地 md 落盘时补 H1 标题行：正文与飞书推送维持无 H1（飞书节点标题即文档名，
    renderer 章节整体上移一级），仅文件产物首行加「# {display} 测试报告」便于离线阅读识别版本。"""
    if not markdown or markdown.lstrip().startswith(f"# {display} 测试报告"):
        return markdown
    return f"# {display} 测试报告\n\n{markdown}"


def _terminal_ask(question: str, options) -> str:
    """命令行交互澄清：打印候选并读一行输入。仅在 interactive_clarify 开启且输入歧义时被 loop 调用；
    非交互环境（管道/EOF）返回空串，由 loop 优雅退回 clarify，不会挂起。"""
    print(question)
    for i, opt in enumerate(options, 1):
        print(f"  {i}. {opt}")
    try:
        return input("请输入序号或内容（直接回车跳过）：").strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def _summary_of(state) -> dict:
    """从 stats_obj 抽对外摘要（通知/机器人回复要用的关键指标）。

    早退场景（澄清、版本不存在、步数超限）没有 stats_obj，返回空 dict 而不报错——
    调用方按 status 判成败，摘要只用于成功时的展示，缺字段绝不补造数字。
    """
    stats = getattr(state, "stats_obj", None)
    s = getattr(stats, "summary", None) if stats is not None else None
    if s is None:
        return {}
    c = getattr(stats, "conclusion", None)
    return {
        "total": s.total,
        "closed": s.closed,
        "pending_resolve": s.pending_resolve,
        "pending_accept": s.pending_accept,
        "postponed": s.postponed,
        "fix_coverage": s.fix_coverage,
        "activated_rate": s.activated_rate,
        "closed_other_versions": s.closed_other_versions,
        "release_advice": getattr(c, "release_advice", "") or "",
        "gate_pass": bool(getattr(c, "p1_pass", True))
                     and bool(getattr(c, "p2_pass", True))
                     and bool(getattr(c, "p3_pass", True)),
    }


def generate_report(user_input: str, *, mode: str | None = None,
                    push: bool | None = None, ask=None, **overrides) -> dict:
    """程序化入口：跑一次 Agent、落盘报告与 Trace，返回结构化结果（不含任何 print/input 副作用）。

    mode/push 是对外壳友好的便捷参数，内部一律折成 load_config 的点路径覆盖
    （`zentao.mode` / `feishu.enabled`）；同键显式写在 overrides 里时以 overrides 为准。
    ask 为注入式澄清回调（CLI 传 _terminal_ask、机器人传飞书版、None=不反问），
    且只在 V2-1/V2-3 开关开启时才真正接上——两开关均关时行为与 V1 逐字一致。

    返回字段：status / version_name / product_name / build / display_name / report_path /
    trace_path / report_markdown / feishu_url / feishu_error / fail_reason / summary / no_test_cases。
    report_path 无论文件是否写出都给（与 V1 run_once 同口径），调用方自行 exists() 判断。
    no_test_cases=True 表示本次未发现测试用例文档，报告已去除用例相关章节，
    调用方（机器人/CLI）应在回复中附带告知文案 T.NO_TEST_CASES_NOTICE。
    """
    opts = dict(overrides)
    if mode is not None:
        opts.setdefault("zentao.mode", mode)
    if push is not None:
        opts.setdefault("feishu.enabled", bool(push))
    cfg = load_config(**opts)

    # 开关开启时才接上调用方提供的澄清入口（V2-1 歧义澄清 或 V2-3 首次询问参考文档链接）；
    # 两者均关时传 None，行为与 V1 逐字一致。
    need_ask = cfg.agent.interactive_clarify or getattr(cfg.memory, "doc_links_enabled", False)
    agent, tracer = build_agent(cfg, ask=(ask if need_ask else None))
    state = agent.run(user_input)

    # 落盘报告：名称优先取数环节确认的权威产品名+版本号（与飞书文档名同口径），
    # 避免“帮我生成…”等输入噪音进入文件名；version_info 缺失才回退 version_name。
    cfg.report_dir.mkdir(parents=True, exist_ok=True)
    vi = state.version_info or {}
    display = f"{vi.get('product_name', '')} {vi.get('build', '')}".strip() or state.version_name or "report"
    report_path = cfg.report_dir / f"{_safe_name(display)}_测试报告.md"
    if state.report_markdown:
        report_path.write_text(_with_local_title(state.report_markdown, display), encoding="utf-8")

    # 落盘 Trace
    trace_path = tracer.save(f"{_safe_name(display)}.json")

    return {
        "status": state.status,
        "version_name": state.version_name,
        "product_name": vi.get("product_name", ""),
        "build": vi.get("build", ""),
        "display_name": display,
        "report_path": report_path,
        "trace_path": trace_path,
        "report_markdown": state.report_markdown,
        "feishu_url": state.feishu_doc_url,
        "feishu_error": state.feishu_error,
        "fail_reason": state.fail_reason,
        "summary": _summary_of(state),
        "no_test_cases": bool(state.no_test_cases),
    }


def run_once(user_input: str, **overrides) -> tuple[Path | None, Path | None, str, str | None]:
    """CLI 薄壳：转调 generate_report，把终端 input() 作为澄清入口注入，并按 V1 口径回传四元组。"""
    res = generate_report(user_input, ask=_terminal_ask, **overrides)
    return res["report_path"], res["trace_path"], res["status"], res["feishu_url"]


def run_probe(version_name: str = "", **overrides) -> int:
    """禅道接入自检：验证认证/端点是否可用，并打印真实字段名（用于核对 §10 字段映射）。"""
    import json as _json

    cfg = load_config(**{**overrides, "zentao.mode": "live"})
    from .tools.zentao_client import ZentaoError, ZentaoRestClient, _extract_list

    client = ZentaoRestClient(cfg)
    print(f"[probe] base = {cfg.zentao.base_url}{cfg.zentao.api_prefix}")
    try:
        token = client.authenticate()
        print(f"[probe] 认证成功，token 前缀：{str(token)[:8]}...")
    except ZentaoError as exc:
        print(f"[probe][失败] 认证阶段：({exc.kind}) {exc}")
        return 2

    try:
        payload = client.get("/products", params={"limit": 5, "page": 1})
        items = _extract_list(payload, ["products", "data"])
        print(f"[probe] /products 返回 {len(items)} 条（取前 5）")
        if items:
            from .tools.zentao_client import person_name
            print("[probe] product 字段名：" + ", ".join(sorted(items[0].keys())))
            print("[probe] product 样例：" + _json.dumps(items[0], ensure_ascii=False)[:400])
            # 高亮“疑似负责人字段”：值为对象(含 realname/account)或名字含 owner/PO/PM/RD 的键
            cand = []
            for k, v in items[0].items():
                looks = isinstance(v, dict) and ("realname" in v or "account" in v)
                named = any(t in k.lower() for t in ("owner", "po", "pm", "rd", "manager"))
                if looks or named:
                    cand.append(f"{k}={person_name(v) or _json.dumps(v, ensure_ascii=False)[:60]}")
            print("[probe] 疑似负责人字段（供设置 field_product_owner）：" + ("; ".join(cand) or "无"))
            print("[probe] → 若其中某项就是“项目负责人”，把键名填到 settings.yaml 的 zentao.field_product_owner（或 .env 的 ZENTAO_FIELD_PRODUCT_OWNER）。")
    except ZentaoError as exc:
        print(f"[probe][失败] /products：({exc.kind}) {exc}")
        return 2

    # 若指定版本名，进一步拉一条缺陷看字段
    target = version_name or (items[0].get(cfg.zentao.field_product_name) if items else None)
    if target:
        product = client.find_product(str(target)) if version_name else (items[0] if items else None)
        if product:
            pid = product.get("id")
            try:
                bp = client.get(f"/products/{pid}/bugs", params={"limit": 3, "page": 1})
                bugs = _extract_list(bp, ["bugs", "data"])
                print(f"[probe] product[{pid}] /bugs 返回 {len(bugs)} 条（取前 3）")
                if bugs:
                    print("[probe] bug 字段名：" + ", ".join(sorted(bugs[0].keys())))
                    print("[probe] bug 样例：" + _json.dumps(bugs[0], ensure_ascii=False)[:600])
                    print("[probe] → 对照 settings.yaml 的 field_module/field_severity/field_status/"
                          "field_resolution/field_activated 是否与上述字段名一致；不一致则改配置。")
            except ZentaoError as exc:
                print(f"[probe][失败] /bugs：({exc.kind}) {exc}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="测试报告生成 Agent V1.0")
    parser.add_argument("user_input", nargs="?", default="",
                        help="自然语言版本名称，如：帮我生成 UniResearch V5.0.0 的测试报告")
    parser.add_argument("--fault", default=None,
                        help="故障注入：none|not_found|timeout|error|empty_bugs")
    parser.add_argument("--max-steps", type=int, default=None, help="最大执行步数（验证 V1-005 可调小）")
    parser.add_argument("--mode", default=None, help="禅道模式：mock|live")
    parser.add_argument("--probe", action="store_true",
                        help="禅道接入自检：验证认证/端点并打印真实字段名（需先配好 base_url 与账号）")
    parser.add_argument("--push-feishu", action="store_true",
                        help="生成后将报告推送至飞书云文档/知识库（需先在 .env 配好飞书凭据与 token）")
    parser.add_argument("--polish", action="store_true",
                        help="开启 F17 结论段 LLM 润色（覆盖 report.polish_conclusion；数字不一致自动回退模板）")
    parser.add_argument("--selfcheck", action="store_true",
                        help="开启 V2-7 报告数字自检（覆盖 report.numeric_selfcheck；渲染后二次核对，不一致按统计源值重渲染并顶部标注）")
    parser.add_argument("--closure-breakdown", action="store_true", dest="closure_breakdown",
                        help="开启 V2-6 缺陷关闭构成（覆盖 report.closure_breakdown；按关闭时刻把 4.1 已关闭拆为本周期关闭/历史补关/无法判定三行，快照口径与准入不变）")
    parser.add_argument("--interactive-clarify", action="store_true", dest="interactive_clarify",
                        help="开启 V2-1 模糊输入交互澄清（覆盖 agent.interactive_clarify；歧义时列候选并终端反问）")
    parser.add_argument("--llm-intent-fallback", action="store_true", dest="llm_intent_fallback",
                        help="开启 V2-1 延伸 LLM 兜底意图翻译（覆盖 agent.llm_intent_fallback；仅在候选集内选择，需可用 LLM）")
    parser.add_argument("--doc-memory", action="store_true", dest="doc_memory",
                        help="开启 V2-3 项目级参考文档链接记忆（覆盖 memory.doc_links_enabled；手册/UI/原型 首次询问后按项目登记、后续同项目复用）")
    parser.add_argument("--scope-grounding", action="store_true", dest="scope_grounding",
                        help="开启 V2-4 测试范围接地（覆盖 scope.enabled；从本版本目录下的测试用例 xlsx 自动提取 2.1 测试范围，提不出则回退占位）")
    parser.add_argument("--test-env", action="store_true", dest="test_env",
                        help="开启 2.2 测试环境接地（覆盖 test_env.enabled；从知识库项目层环境文档逐字提取地址/账号，未命中则回退占位）")
    parser.add_argument("--doc-index", action="store_true", dest="doc_index",
                        help="开启 §1.3 手册/UI/原型链接接地（覆盖 doc_index.enabled；从知识库项目层链接汇总文档逐字提取外链，未命中则维持记忆/人工占位）")
    args = parser.parse_args(argv)

    overrides = {}
    if args.fault is not None:
        overrides["mock.fault"] = args.fault
    if args.max_steps is not None:
        overrides["agent.max_steps"] = args.max_steps
    if args.mode is not None:
        overrides["zentao.mode"] = args.mode
    if args.push_feishu:
        overrides["feishu.enabled"] = True
    if args.polish:
        overrides["report.polish_conclusion"] = True
    if args.selfcheck:
        overrides["report.numeric_selfcheck"] = True
    if args.closure_breakdown:
        overrides["report.closure_breakdown"] = True
    if args.interactive_clarify:
        overrides["agent.interactive_clarify"] = True
    if args.llm_intent_fallback:
        overrides["agent.llm_intent_fallback"] = True
    if args.doc_memory:
        overrides["memory.doc_links_enabled"] = True
    if args.scope_grounding:
        overrides["scope.enabled"] = True
    if args.test_env:
        overrides["test_env.enabled"] = True
    if args.doc_index:
        overrides["doc_index.enabled"] = True

    if args.probe:
        return run_probe(args.user_input, **overrides)

    if not args.user_input:
        parser.error("缺少版本名称输入（或使用 --probe 自检）")

    # 直接走 generate_report（run_once 四元组对外口径不变）：需要 no_test_cases 标记附带降级告知
    res = generate_report(args.user_input, ask=_terminal_ask, **overrides)
    report_path, trace_path, status, feishu_url = (
        res["report_path"], res["trace_path"], res["status"], res["feishu_url"])

    print(f"[状态] {status}")
    if report_path and report_path.exists():
        print(f"[报告] {report_path}")
    if trace_path and trace_path.exists():
        print(f"[Trace] {trace_path}")
    if feishu_url:
        print(f"[飞书] {feishu_url}")
    if res.get("no_test_cases"):
        from .report.templates import NO_TEST_CASES_NOTICE
        print(f"[告知] {NO_TEST_CASES_NOTICE}")
    if status == "clarify":
        print("[澄清] 未识别到版本名称，请补充完整版本号后重试（例如：UniResearch V5.0.0）。")
    return 0 if status in ("finished", "clarify") else 1


if __name__ == "__main__":
    sys.exit(main())
