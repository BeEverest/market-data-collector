"""任务执行体：采集 / 派生计算 / 交易计算 / 编排 / 重试，以及任务类型目录与参数校验。

各执行体之间互调一律走 ``_svc``（本模块自身的别名），
不直接写裸名。原因：裸名调用在对内是"写死的本地函数"，测试 ``monkeypatch.setattr(tasks,
"_do_collect", fake)`` 打不上；统一走模块属性后，谁调谁都是取当前属性，补丁自然穿透。
运行时配置一律走 ``runtime._cfg()`` 等属性，理由同上。
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta

import pandas as pd
from fastapi import APIRouter

# 业务层依赖（单向，不反向引用上层）
from .. import pipeline as _pipeline
import market_data.storage as storage
from market_data.task_center import TaskCancelled, TaskSpec
from ..processors import trade as trade_calc
from market_data.monitoring import Monitor, format_failure_detail
from ..collectors.trade_calendar import last_completed_trade_day_n
from ..premium_series import (
    DERIVED_RISK_PREMIUM_CODES,
    RISK_PREMIUM_BY_CODE,
)
from ..processors.derived import AUX_MACRO_CODES, compute_derived

router = APIRouter()

from . import dataio, runtime, state  # 模块级引用：调用时才取属性，测试打桩才能穿透
from .state import (  # 导入期使用（装饰器等），必须直接绑定
    FLOW_STAGES,
    ON_ERROR_VALUES,
    PIPELINE_PRESETS,
    logger,
)

# 本模块的系统别名：模块内部互调写 ``_svc.xxx(...)``，与外部 ``tasks.xxx(...)`` 等价；
# 让"内部调用必须可被打桩"这条约定在代码里看得见。
_svc = sys.modules[__name__]

def _post_task_hooks() -> None:
    """任务结束后的统一收尾：看板缓存失效 + DWS 补齐水位（未变更时是空操作）。"""
    runtime._invalidate_dash_cache()
    try:
        from market_data.processors import dw as dw_etl

        dw_path = runtime._db_path(runtime._cfg())
        if dw_path:
            dw_etl.refresh_dws(dw_path)
    except Exception as exc:  # noqa: BLE001 - ETL 失败不影响任务结果，读取侧会回退
        logger.warning("任务结束后刷新 DWS 失败：%s", exc)

def _submit(kind: str, func, *, name: str = "", params: dict | None = None,
            trigger: str = "manual") -> str:
    """提交一个任务并立即返回任务 ID（排队执行，不再因忙直接拒绝）。"""

    def runner(_handle):
        try:
            return func()
        finally:
            _post_task_hooks()

    spec = TaskSpec(kind=kind, params=dict(params or {}), trigger=trigger,
                    name=name, runner=runner)
    task_id = runtime.TASK_CENTER.submit(spec)
    logger.info("已提交任务 %s：%s（触发=%s）", task_id, spec.display_name, trigger)
    return task_id

def _submit_runner(kind: str, runner, *, name: str = "", params: dict | None = None,
                   trigger: str = "manual") -> str:
    """提交需要感知取消/进度的任务（runner 接收 TaskHandle）。"""

    def wrapped(handle):
        try:
            return runner(handle)
        finally:
            _post_task_hooks()

    spec = TaskSpec(kind=kind, params=dict(params or {}), trigger=trigger,
                    name=name, runner=wrapped)
    task_id = runtime.TASK_CENTER.submit(spec)
    logger.info("已提交任务 %s：%s（触发=%s）", task_id, spec.display_name, trigger)
    return task_id

def _recompute_derived(config: dict, trigger: str = "手动",
                       month: str | None = None, code: str | None = None,
                       run_id: str | None = None) -> int:
    """按现有宏观观测重算宏观指标并写入 SQLite。

    三种模式（优先级从高到低）：
      - run_id 给定（定时调度步骤 6/6）：增量模式。只读取本次采集写入的宏观
        变更范围，推导受影响的派生 (指标, 月份)，仅计算这些行并按 biz_key 幂等
        upsert，不删全表、不对全量历史重复计算。派生表为空（首次）时回退全量。
      - month/code 指定（手动兜底）：局部重算，仅计算目标子集按 biz_key 覆盖。
      - 两者皆空（手动全量）：全量重算并整表替换，清理陈旧口径行。
    """
    from market_data.processors.derived import incremental_targets

    db = runtime._db_path(config)
    if not db:
        logger.warning("【数据处理】未配置 SQLite，跳过宏观指标重算")
        return 0
    # 辅助宏观（巴菲特指标 / 中国实际利率 / 美国实际利率）需要月末国债收益率；
    # A股总市值已改为日交易采集，月末值优先于 macro_observation 旧月度观测
    bond_df = storage.read_trade_raw(db, "bond_yield")
    daily_mc_df = storage.read_trade_raw(db, "a_share_mc")

    def _with_aux(result: pd.DataFrame, full: bool = False) -> pd.DataFrame:
        """把辅助宏观三项并入结果；增量/局部模式始终按全量历史重建这三项（仅百余月）。"""
        _, mdf = storage.read_macro(db, limit=None)
        aux = compute_derived(mdf, bond_df=bond_df,
                              daily_mc_df=daily_mc_df,
                              target_codes=set(AUX_MACRO_CODES))
        if aux.empty:
            return result
        base = result
        if not full and base is not None and not base.empty:
            base = base[~base["code"].isin(AUX_MACRO_CODES)]
        if base is None or base.empty:
            return aux
        return pd.concat([base, aux], ignore_index=True)

    # ---- 增量模式：定时调度随采集触发 ----
    if run_id:
        changed_codes, changed_months = storage.read_macro_changes_by_run(db, run_id)
        if not changed_codes or not changed_months:
            logger.info("【数据处理】%s派生增量重算：本次 run_id=%s 无宏观数据写入，跳过",
                        trigger, run_id)
            return 0
        target_codes, target_months = incremental_targets(changed_codes, changed_months)
        # 日交易 A股总市值写入当 run 时，同步重算依赖它的 A股总市值/M2 与巴菲特指标
        mc_run = (daily_mc_df[daily_mc_df["run_id"] == run_id]
                  if "run_id" in daily_mc_df.columns else pd.DataFrame())
        if not mc_run.empty:
            target_codes |= {"A_SHARE_MC_M2", "BUFFETT_RATIO"}
            target_months |= set(str(d)[:7] for d in mc_run["trade_date"])
        if not target_codes or not target_months:
            logger.info("【数据处理】%s派生增量重算：无受影响宏观指标，跳过", trigger)
            return 0
        # 派生表为空（如首次部署）时需全量建立基线，否则增量会留下历史空洞
        existing = storage.read_derived(db)
        if existing.empty:
            logger.info("【数据处理】%s派生表为空，增量重算回退为全量建立基线", trigger)
            _, macro_df = storage.read_macro(db, limit=None)
            result = compute_derived(macro_df, bond_df=bond_df,
                                     daily_mc_df=daily_mc_df)
            n = storage.replace_derived(db, result)
            logger.info("【数据处理】%s触发宏观指标全量重算（基线）：%d 行", trigger, n)
            return n
        _, macro_df = storage.read_macro(db, limit=None)
        result = compute_derived(macro_df, target_codes=target_codes,
                                 target_months=target_months, bond_df=bond_df,
                                 daily_mc_df=daily_mc_df)
        result = _with_aux(result)
        n = storage.upsert_derived(db, result)
        logger.info(
            "【数据处理】%s触发宏观指标【增量】重算：本次变更 %d 个原始指标/%d 个月份，"
            "映射为 %d 项宏观指标/%d 个目标月份，写入 %d 行（按业务键覆盖，未删全表）",
            trigger, len(changed_codes), len(changed_months),
            len(target_codes), len(target_months), n,
        )
        return n

    # ---- 手动模式：局部 / 全量（保持原逻辑）----
    _, macro_df = storage.read_macro(db, limit=None)
    partial = bool(month or code)
    result = compute_derived(macro_df, month=month, only_code=code,
                             bond_df=bond_df, daily_mc_df=daily_mc_df)
    if partial:
        result = _with_aux(result)
    if partial:
        n = storage.upsert_derived(db, result)
        scope = f"月份={month or '全部'}/指标={code or '全部'}"
        logger.info("【数据处理】%s触发宏观指标局部重算（%s）：%d 行（按业务键覆盖）", trigger, scope, n)
    else:
        n = storage.replace_derived(db, result)
        logger.info("【数据处理】%s触发宏观指标重算：%d 行（全量替换，已清理陈旧口径行）", trigger, n)
    return n


def _refresh_aux_daily(db, trigger: str = "日交易采集后", since_date: str | None = None) -> int:
    """日交易采集更新总市值或国债收益率后，同步刷新 D 组三项日频辅助派生（幂等 upsert）。

    since_date 给定时只回写该日期起的派生行（全量序列仍先计算以保证最近一期慢变量对齐正确），
    避免单日精确采集也重写全部历史几千行。
    """
    if not db:
        return 0
    _, macro_df = storage.read_macro(db, limit=None)
    bond_df = storage.read_trade_raw(db, "bond_yield")
    daily_mc_df = storage.read_trade_raw(db, "a_share_mc")
    rows = compute_derived(macro_df, bond_df=bond_df, daily_mc_df=daily_mc_df,
                           target_codes=set(AUX_MACRO_CODES))
    if since_date and not rows.empty:
        rows = rows[rows["date"] >= str(since_date)[:10]]
    n = storage.upsert_derived(db, rows)
    logger.info("【数据处理】%s联动刷新日频辅助派生（巴菲特指标/中美实际利率%s，派生计算非采集任务）：%d 行",
                trigger, f"，自 {str(since_date)[:10]} 起" if since_date else "", n)
    return n


def _recompute_trade(config: dict, trigger: str = "手动", run_id: str | None = None,
                     trade_date: str | None = None, full: bool = False) -> int:
    """从交易原始表重算 11 指标写入 trade_observation。

    - run_id 给定（定时调度）：增量重算本次写入的交易日
    - trade_date 指定（手动按日）：只重算该交易日（upsert 覆盖）
    - 全参省略：全量重算并替换整表
    """
    db = runtime._db_path(config)
    if not db:
        logger.warning("【交易计算】未配置 SQLite，跳过")
        return 0
    if trade_date:
        from datetime import datetime as _dt
        ex = storage.read_trade_raw(db, "exchange", trade_date, trade_date)
        mg = storage.read_trade_raw(db, "margin", trade_date, trade_date)
        # 残缺快照（补数只回补少量个股）视为无快照，回退到乐咕/东财原始值
        snap = trade_calc.usable_snapshot(
            storage.read_trade_raw(db, "snapshot", trade_date, trade_date))
        br = storage.read_trade_raw(db, "breadth", trade_date, trade_date)
        cg = storage.read_trade_raw(db, "congestion", trade_date, trade_date)
        rp = storage.read_trade_raw(db, "risk_premium", trade_date, trade_date)
        rp_row = trade_calc.pick_hs300_premium_row(rp)
        rec = trade_calc.compute_trade(
            ex.iloc[0].to_dict() if not ex.empty else None,
            mg.iloc[0].to_dict() if not mg.empty else None,
            snap, trade_calc._load_policy(config), trade_date,
            br.iloc[0].to_dict() if not br.empty else None,
            cg.iloc[0].to_dict() if not cg.empty else None,
            rp_row,
        )
        rec["computed_at"] = _dt.now().strftime("%Y-%m-%d %H:%M:%S")
        n = storage.upsert_trade(db, pd.DataFrame([rec]), "")
        pct_n = trade_calc.recompute_trade_premium_percentiles(
            db, run_id="", full=False, dates=[trade_date])
        logger.info("【交易计算】%s按日重算 %s：%d 行（权益溢价百分位 %d 行）",
                    trigger, trade_date, n, pct_n)
        return n
    n = trade_calc.recompute_trade(db, config=config, run_id=run_id, full=full)
    pct_n = trade_calc.recompute_trade_premium_percentiles(
        db, run_id=run_id or "", full=(full or not run_id))
    logger.info("【交易计算】%s重算完成：%d 个交易日（权益溢价百分位 %d 行）",
                trigger, n, pct_n)
    return n

def _do_collect(macro_only: bool = False, etf_only: bool = False,
                index_only: bool = False, start: str | None = None,
                end: str | None = None, trigger: str = "Web",
                macro_rolling: bool | None = None) -> str:
    """执行采集并入存储。

    macro_rolling 控制宏观是否走「滚动窗口」（当前月往前回溯 macro_lookback_months 个月）：
    - None：沿用旧口径，仅 trigger=="定时调度" 时开启（兼容直接调用）；
    - True/False：显式指定。定时编排的采集范围由调用方传入 scheduled，
      避免默认调度走 orchestration 时触发文案变成「定时编排」而漏开滚动窗口。
    """
    config = runtime._cfg()
    db_path = runtime._db_path(config)
    monitor = Monitor(_pipeline.BASE_DIR, run_type="full", history_path=runtime._history_path(config),
                      db_path=db_path)
    rolling = (trigger == "定时调度") if macro_rolling is None else macro_rolling
    tag = f"【{trigger}】"
    label = "仅宏观" if macro_only else ("仅 ETF" if etf_only else ("仅指数" if index_only else "全量"))
    if start or end:
        label += f"（{start or '起始默认'} ~ {end or '结束默认'}）"
    logger.info("%s步骤 3/5 开始采集：%s | 本次 run_id=%s | 存储=%s",
                tag, label, monitor.run_id, db_path or "文件模式（已弃用）")
    macro_df, etf_df, index_df = _pipeline._collect(
        config, monitor, macro_only=macro_only, etf_only=etf_only, index_only=index_only,
        start_date=start, end_date=end,
        # 定时调度（含定时编排）宏观走滚动窗口，覆盖刚发布的上月数据；手动/接口采集保持原有区间语义
        macro_current_month=rolling,
    )
    # SQLite 按业务键 upsert；空 DataFrame 不会覆盖库中已有数据
    logger.info("%s步骤 4/5 写入存储：宏观 %d 行 / ETF %d 行 / 指数 %d 行（按业务键幂等 upsert）",
                tag, len(macro_df), len(etf_df), len(index_df))
    _pipeline._finish(monitor, macro_df, etf_df, config, monitor.run_id, index_df)
    failed = sum(1 for r in monitor.records if r["status"] == "failed")
    if db_path:
        counts = storage.status_counts(db_path)
        summary = (f"SQLite 已更新：宏观 {counts['macro_rows']} 行 / ETF {counts['etf_rows']} 行 / "
                   f"指数 {counts['index_rows']} 行，接口失败 {failed} 次")
    else:
        summary = (f"宏观 {len(macro_df)} 行 / ETF {len(etf_df)} 行 / "
                   f"指数 {len(index_df)} 行，接口失败 {failed} 次")
    logger.info("%s步骤 5/5 采集完成：%s", tag, summary)
    if trigger == "定时调度":
        # 宏观指标随定时任务完成后重算；改为增量模式：只重算本次采集写入数据
        # 所影响的宏观指标与月份，不再每次都全量重算并替换整表。
        try:
            n = _svc._recompute_derived(config, trigger="定时调度", run_id=monitor.run_id)
            logger.info("%s步骤 6/6 宏观指标定时增量重算完成：%d 行", tag, n)
        except Exception as exc:  # noqa: BLE001 - 派生指标重算失败只告警，采集结果已落库，不应判整体失败
            logger.warning("%s宏观指标定时增量重算失败：%s", tag, exc)
        # 交易原始数据随定时任务采集并重算（仅全量触发时；四类数据并行接入）
        if not (macro_only or etf_only or index_only):
            try:
                tmon = Monitor(_pipeline.BASE_DIR, run_type="scheduled", history_path=runtime._history_path(config),
                               db_path=db_path)
                traw = _pipeline.collect_trade_raw(config, tmon)
                _pipeline._finish_trade(tmon, traw, config)
                tn = _svc._recompute_trade(config, trigger="定时调度", run_id=tmon.run_id, full=True)
                logger.info("%s步骤 6/6 交易原始采集+计算完成：%d 个交易日", tag, tn)
            except Exception as exc:  # noqa: BLE001 - 交易链路失败只告警，采集成果已落库，同上
                logger.warning("%s交易采集/计算失败：%s", tag, exc)
    return summary

def _split_code_list(value: list[str] | tuple[str, ...] | str | None) -> list[str] | None:
    """把逗号字符串/列表规范化为非空去空白的字符串列表；全空返回 None。"""
    if value is None:
        return None
    items = value.split(",") if isinstance(value, str) else list(value)
    codes = [str(c).strip() for c in items if str(c).strip()]
    return codes or None


def normalize_trade_collect_request(
    sources: list[str] | tuple[str, ...] | str | None,
    series_codes: list[str] | tuple[str, ...] | str | None = None,
) -> tuple[list[str] | None, list[str] | None]:
    """规范化交易精确采集的 sources 与 series_codes，返回 (sources, series_codes)。

    - sources 省略/空 = 全部 8 类交易来源（TRADE_RAW_TABLES）；
    - ``index_pe`` 仅为数据预览展示别名，不是独立采集来源：显式拒绝并提示改用
      「权益溢价与指数估值」（risk_premium）+ series_codes 勾选 8 个指数 PE；
    - 未知来源/未知指标一律报错，禁止过滤后变空回退为“全部来源”（避免误采其他指标）；
    - ``series_codes`` 仅适用于 ``risk_premium`` 来源，省略/空 = 全部 15 个采集序列。
    """
    src = _split_code_list(sources)
    sc = _split_code_list(series_codes)
    if src and "index_pe" in src:
        raise ValueError(
            "估值指数PE 仅用于数据预览展示，不是独立采集来源；"
            "请选择「权益溢价与指数估值」并勾选所需指数 PE 指标")
    if src:
        unknown = [s for s in src if s not in state.TRADE_RAW_TABLES]
        if unknown:
            raise ValueError(
                "未知交易来源：" + ", ".join(unknown)
                + "；可选：" + "/".join(state.TRADE_RAW_TABLES))
        src = list(dict.fromkeys(src))
    if sc is not None:
        unknown = [c for c in sc if c not in RISK_PREMIUM_BY_CODE]
        if unknown:
            raise ValueError(
                "series_codes 含未知指标：" + ", ".join(unknown)
                + "；可选：" + "/".join(RISK_PREMIUM_BY_CODE))
        if src is None:
            src = ["risk_premium"]
        elif "risk_premium" not in src:
            raise ValueError("series_codes 仅适用于 risk_premium 来源")
        sc = list(dict.fromkeys(sc))
    return src, sc


TRADE_SOURCE_NAMES = {
    "exchange": "交易所概况", "a_share_mc": "A股总市值", "margin": "两融账户",
    "snapshot": "全A个股快照", "breadth": "涨跌家数", "congestion": "成交集中度",
    "risk_premium": "权益溢价与指数估值", "bond_yield": "国债收益率",
    "index_futures": "股指期货持仓与基差",
    "index_roe": "指数ROE_TTM", "high_low": "20日新高新低",
}


def trade_job_name(sources: list[str] | None, series_codes: list[str] | None = None) -> str:
    """精确采集任务展示名：标明具体数据源，避免单采 A股总市值 只显示笼统的「交易数据采集」。"""
    if series_codes:
        return f"精确采集（交易·权益溢价与指数估值 {len(series_codes)} 项）"
    src = [s for s in (sources or []) if s in TRADE_SOURCE_NAMES]
    if len(src) == 1:
        return f"交易数据采集（{TRADE_SOURCE_NAMES[src[0]]}）"
    if src and len(src) < len(TRADE_SOURCE_NAMES):
        names = "/".join(TRADE_SOURCE_NAMES[s] for s in src[:3])
        suffix = f"等 {len(src)} 类" if len(src) > 3 else ""
        return f"交易数据采集（{names}{suffix}）"
    return "交易数据采集（全部来源）" if not sources else f"交易数据采集（{len(sources)} 类源）"


def validate_trade_collect_window(sources: list[str] | None,
                                  start: str | None, end: str | None) -> None:
    """精确采集交易前校验时间区间（抛出 ValueError → HTTP 400），绝不静默截断日期。

    规则：
    - start/end 任一给定时按交易日历检查是否有交易日；
    - 涉及交易所概况或 A股总市值时，日频支持起点为 A_SHARE_MC_EARLIEST（2010-01-01），
      纯 A股总市值 且全部早于该起点直接报错并给出月度替代入口；
    - 可采交易日数超过 MAX_TRADE_PRECISION_DAYS（5000，覆盖 2010 至今全部交易日）明确报错。
    """
    from market_data.collectors.trade import (
        A_SHARE_MC_EARLIEST, MAX_TRADE_PRECISION_DAYS)
    from market_data.collectors.trade_calendar import trade_dates_between

    if not start and not end:
        return
    s = (start or end or "")[:10]
    e = (end or start or "")[:10]
    if s > e:
        raise ValueError(f"开始日期 {s} 晚于结束日期 {e}，请调整时间区间")
    src_set = set(sources or [])
    # 仅交易所概况/A股总市值这类纯交易日接口要求区间内有交易日；
    # 其他源（如 PE/两融/国债/ROE/新高新低）按区间过滤源序列，允许传入周末边界。
    days = trade_dates_between(s, e) if (not src_set or (src_set & {"exchange", "a_share_mc"})) else ["-"]
    if not days:
        raise ValueError(f"所选区间 {s}~{e} 内无交易日（周末/节假日），请调整时间区间")
    if not src_set or (src_set & {"exchange", "a_share_mc"}):
        mc_days = [d for d in days if d >= A_SHARE_MC_EARLIEST]
        if src_set and src_set <= {"a_share_mc"} and not mc_days:
            raise ValueError(
                f"所选区间 {s}~{e} 早于日频 A股总市值支持起点（{A_SHARE_MC_EARLIEST}），"
                "区间内没有可采集的日频交易日（系统不会自动改采其他日期）。"
                "更早月度总市值请改用「宏观」类别精确采集月度 A_SHARE_MC；"
                "本地已落库的日频数据不受影响")
        if len(mc_days) > MAX_TRADE_PRECISION_DAYS:
            raise ValueError(
                f"精确采集区间跨度过大：{s}~{e} 含 {len(mc_days)} 个可采集交易日，"
                f"超过单次上限 {MAX_TRADE_PRECISION_DAYS} 个。为避免误采其他日期，"
                "系统不做自动截断，请分段重新精确采集（日频 A股总市值 2010 至今可一次采集）")


def _do_collect_trade(sources: list[str] | None = None, start: str | None = None,
                      end: str | None = None, trigger: str = "Web",
                      run_type: str = "interface",
                      series_codes: list[str] | str | None = None) -> str:
    """采集交易原始数据（只落库），供 Web 后台任务与定时编排调用。

    series_codes 仅对「权益溢价与指数估值」来源生效：可选 20 项中任意指标子集。
    - 采集序列：仅请求所选序列并落库（省略/为空=全部 15 个采集序列）；
    - 派生项（csi_dividend 与 4 条 *_fed）：不请求外部接口，按所选区间用本地原始值重算派生行；
    - 随后只重算所选序列的 6 窗口百分位（其余原始表与计算表不动）。
    """
    sources, selected_codes = _svc.normalize_trade_collect_request(sources, series_codes)
    validate_trade_collect_window(sources, start, end)
    config = runtime._cfg()
    db_path = runtime._db_path(config)
    monitor = Monitor(_pipeline.BASE_DIR, run_type=run_type, history_path=runtime._history_path(config),
                      db_path=db_path)
    tag = f"【{trigger}】"
    # 权益溢价/指数估值所选仅在该来源被选中时有意义；其它单一来源（如 bond_yield）
    # 不要把 None 误打成「全部」
    rp_active = sources is None or "risk_premium" in sources
    rp_note = (selected_codes or "全部") if rp_active else "未选该来源"
    logger.info("%s交易原始采集开始：源=%s | 区间=%s~%s | 权益溢价/指数估值所选=%s", tag,
                sources or "全部", start or "默认", end or "默认", rp_note)

    # 纯 A股总市值 跨年长区间（如 2010 至今约 3870 交易日）：按自然年分块采集并逐年落库，
    # 每年结束即完成幂等写入（检查点），中途重启/中断只重跑未完成年份即可，无需从头再来。
    from market_data.collectors.trade import A_SHARE_MC_EARLIEST
    from market_data.collectors.trade_calendar import trade_dates_between
    yearly_mode = False
    if sources and list(sources) == ["a_share_mc"] and start and end:
        s10, e10 = str(start)[:10], str(end)[:10]
        mc_days = [d for d in trade_dates_between(s10, e10) if d >= A_SHARE_MC_EARLIEST]
        yearly_mode = len(mc_days) > 300 and s10[:4] != e10[:4]

    if yearly_mode:
        if db_path is None:
            raise RuntimeError("A股总市值分年采集需要 SQLite 存储")
        s10, e10 = str(start)[:10], str(end)[:10]
        lo_y = max(int(s10[:4]), int(A_SHARE_MC_EARLIEST[:4]))
        hi_y = int(e10[:4])
        total_written = 0
        mc_frames = []
        mon_cursor = 0
        for y in range(lo_y, hi_y + 1):
            cs = max(s10, f"{y}-01-01")
            ce = min(e10, f"{y}-12-31")
            if cs > ce:
                continue
            part = _pipeline.collect_trade_raw(
                config, monitor, start_date=cs, end_date=ce,
                sources=["a_share_mc"], risk_premium_codes=None)
            part_df = part.get("a_share_mc")
            n = storage.upsert_trade_a_share_mc(db_path, part_df, monitor.run_id)
            # 只落库本年新增的监控记录（游标推进，不重复写历史年份）
            storage.append_interface_runs(db_path, monitor.records[mon_cursor:])
            mon_cursor = len(monitor.records)
            total_written += n
            if part_df is not None and not part_df.empty:
                mc_frames.append(part_df)
            logger.info("%sA股总市值分年检查点 %d 年完成：落库 %d 行（累计 %d 行）",
                        tag, y, n, total_written)
        raw = {"a_share_mc": pd.concat(mc_frames, ignore_index=True) if mc_frames else pd.DataFrame()}
        written = {"a_share_mc": total_written}
        # 采集统计汇总记一条本次运行总量
        try:
            from datetime import datetime as _dt
            storage.append_collection_stats(db_path, [{
                "run_id": monitor.run_id, "run_type": monitor.run_type,
                "run_date": monitor.run_date, "category": "交易", "code": "a_share_mc",
                "name": "a_share_mc", "rows": int(total_written),
                "collected_at": _dt.now().strftime("%Y-%m-%d %H:%M:%S"),
            }])
        except Exception:  # noqa: BLE001
            logger.debug("%s记录 A股总市值统计失败", tag)
    else:
        raw = _pipeline.collect_trade_raw(config, monitor, start_date=start, end_date=end,
                                          sources=sources,
                                          risk_premium_codes=selected_codes)
        written = _pipeline._finish_trade(monitor, raw, config,
                                          risk_premium_codes=selected_codes)
    # A股总市值 / 国债收益率实际落库有行时，联动刷新日频巴菲特指标与中美实际利率（仅受影响日期起）
    aux_parts = [df for key, df in (("a_share_mc", raw.get("a_share_mc")), ("bond_yield", raw.get("bond_yield")))
                  if df is not None and not df.empty]
    aux_df = pd.concat(aux_parts, ignore_index=True) if aux_parts else pd.DataFrame()
    touched_daily_aux = any(written.get(k, 0) > 0 for k in ("a_share_mc", "bond_yield"))
    aux_refreshed = 0
    aux_since = None
    if not aux_df.empty and "trade_date" in aux_df.columns:
        aux_since = str(aux_df["trade_date"].min())[:10]
    if db_path and touched_daily_aux:
        try:
            aux_refreshed = _refresh_aux_daily(db_path, trigger=trigger, since_date=aux_since)
            from market_data.api import runtime as _rt
            _rt._invalidate_dash_cache()
        except Exception:  # noqa: BLE001 - 辅助派生刷新失败不影响交易原始落库结果
            logger.exception("%s联动刷新日频辅助派生失败", tag)
    derived_n = 0
    pct_n = 0
    rp_selected = False
    if selected_codes is not None and (sources is None or "risk_premium" in sources):
        rp_selected = True
        if db_path:
            derived_codes = [c for c in selected_codes if c in DERIVED_RISK_PREMIUM_CODES]
            if derived_codes:
                derived_n = trade_calc.derive_premium_series(
                    db_path, derived_codes, start=start, end=end, run_id=monitor.run_id)
            pct_n = trade_calc.recompute_premium_percentiles_for_series(
                db_path, selected_codes, run_id=monitor.run_id)
    failed = sum(1 for r in monitor.records if r["status"] == "failed")
    selected_note = ""
    if rp_selected:
        selected_note = (f"；权益溢价与指数估值 精确采集所选 {len(selected_codes or [])} 项"
                         f"（派生序列 {derived_n} 行 / 百分位重算 {pct_n} 行）")
    if series_codes is not None and selected_codes is None and rp_selected:
        selected_note = f"；权益溢价与指数估值 精确采集全部采集序列（百分位重算 {pct_n} 行）"
    # 汇总只列本次实际选择的源，避免单采 A股总市值 却输出一长串其他源 0 行
    eff_sources = list(sources) if sources else [k for k in TRADE_SOURCE_NAMES if k in raw]
    label_map = {
        "exchange": "交易所概况", "a_share_mc": "A股总市值", "margin": "两融",
        "snapshot": "快照", "breadth": "涨跌家数", "congestion": "成交集中度",
        "risk_premium": "风险溢价与指数PE", "bond_yield": "国债",
        "index_futures": "股指期货持仓与基差",
        "index_roe": "指数ROE_TTM", "high_low": "20日新高新低",
    }
    parts = [f"{label_map[k]} {written.get(k, 0)}" for k in eff_sources if k in label_map]
    if "index_futures" in eff_sources:
        parts.append(f"股指期货全合约 {written.get('index_futures_contracts', 0)}")
    summary = (f"交易原始落库（本次源={('、'.join(label_map[k] for k in eff_sources if k in label_map)) or '无'}）："
               f"{' / '.join(parts)} 行，接口失败 {failed} 次{selected_note}")
    if aux_refreshed or touched_daily_aux:
        summary += f"；已联动刷新日频派生（巴菲特指标/中美实际利率）{aux_refreshed} 行（派生计算，非新增采集任务）"
    if set(eff_sources) - {"a_share_mc", "bond_yield", "index_roe", "high_low"}:
        summary += "。请到数据处理·交易 Tab 计算。"
    logger.info("%s交易采集完成：%s", tag, summary)
    return summary

def _do_process_batch(handle=None) -> str:
    """数据处理批任务：宏观指标全量重算 → 交易指标全量重算 → 数仓分层重建。

    供定时调度 pipeline=process_only 使用，也可在任务中心手动执行，用于「数据修好但
    派生/汇总层没跟上」的兜底修复。全部按业务键幂等覆盖，不删除任何采集原数据。
    """
    if handle:
        handle.check()
    logger.info("【数据处理任务】步骤 1/3 开始：宏观指标全量重算")
    derived_rows = _svc._recompute_derived(runtime._cfg(), trigger="数据处理任务")
    logger.info("【数据处理任务】步骤 1/3 完成：宏观指标 %d 行", derived_rows)

    if handle:
        handle.check()
    logger.info("【数据处理任务】步骤 2/3 开始：交易指标全量重算")
    trade_rows = _svc._recompute_trade(runtime._cfg(), trigger="数据处理任务", full=True)
    logger.info("【数据处理任务】步骤 2/3 完成：交易指标 %d 行", trade_rows)

    from market_data.processors import dw as dw_etl

    if handle:
        handle.check()
    logger.info("【数据处理任务】步骤 3/3 开始：数仓分层重建")
    result = dw_etl.rebuild_all(dataio._require_db(runtime._cfg()))
    logger.info("【数据处理任务】步骤 3/3 完成：DWS %d 行", result["dws"]["rows"])
    return (f"宏观指标 {derived_rows} 行 / 交易指标 {trade_rows} 行 / "
            f"DWS {result['dws']['rows']} 行")

def _normalize_flow(raw) -> list[dict]:
    """校验并归一化自定义编排步骤：去重、去非法、补默认失败策略。

    步骤重复没有意义（同一阶段跑两遍只会重复计算），这里按首次出现保留，
    顺序即用户配置的顺序。
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("flow 应为步骤数组")
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        params: dict
        if isinstance(item, str):
            stage, params = item, {}
            on_error = "stop"
        elif isinstance(item, dict):
            stage = str(item.get("stage") or "")
            default_err = "stop"
            on_error = str(item.get("on_error") or default_err)
            raw_params = item.get("params")
            params = raw_params if isinstance(raw_params, dict) else {}
        else:
            raise ValueError("flow 的每个步骤应为 {stage, on_error} 或步骤名")
        if stage not in FLOW_STAGES:
            raise ValueError(f"未知编排步骤：{stage}（可选 {', '.join(FLOW_STAGES)}）")
        if on_error not in ON_ERROR_VALUES:
            raise ValueError(f"on_error 应为 stop / continue：{stage}")
        if stage in seen:
            continue
        seen.add(stage)
        out.append({"stage": stage, "on_error": on_error, "params": params})
    return out

def _resolve_flow(cfg: dict | None = None) -> list[dict]:
    """把配置解析成实际要执行的步骤列表；配置不可用时回退默认模板。"""
    cfg = cfg if cfg is not None else runtime._scheduler_cfg()
    pipeline = cfg.get("pipeline") or "collect_process"
    if pipeline == "custom":
        try:
            steps = _normalize_flow(cfg.get("flow") or [])
        except ValueError:
            steps = []
    else:
        steps = [{"stage": s, "on_error": "stop",
                  "params": {}} for s in PIPELINE_PRESETS.get(pipeline, [])]
    if not steps:
        steps = [{"stage": s, "on_error": "stop",
                  "params": {}} for s in PIPELINE_PRESETS["collect_process"]]
    return steps

def _flow_runners() -> dict:
    """阶段名 -> 执行函数；params 为该步的参数，handle 用于取消检查与进度。"""

    def _collect_stage(params: dict, handle) -> str:
        # 数据采集一步涵盖宏观 / ETF / 指数 + 交易原始采集。
        # 采集范围：full=四类全采；trade=仅交易；macro/etf/index=只采对应一类、不采交易。
        # 手动编排任务（params 未带 run_type）按四类全采，保持合并前「collect + collect_trade」的等效行为。
        run_type = str(params.get("run_type") or runtime._scheduler_cfg().get("run_type", "full"))
        scheduled = "run_type" in params
        parts = []
        if not (scheduled and run_type == "trade"):
            parts.append(_svc._do_collect(
                macro_only=(run_type == "macro"), etf_only=(run_type == "etf"),
                index_only=(run_type == "index"), trigger="定时编排",
                # 定时编排（调度器 / 任务调度页「立即触发一次」）须开启宏观滚动窗口，
                # 否则 trigger 不是「定时调度」，宏观会被锁死当月、漏掉刚发布的上月数据。
                macro_rolling=scheduled,
            ))
        else:
            parts.append("采集范围=仅交易，跳过宏观/ETF/指数")
        if not (scheduled and run_type in ("macro", "etf", "index")):
            parts.append(_svc._do_collect_trade(
                sources=params.get("sources") or None, trigger="定时编排", run_type="scheduled"))
        else:
            parts.append(f"采集范围={run_type}，本次不采交易")
        return "；".join(parts)

    def _derived_stage(params: dict, handle) -> str:
        n = _svc._recompute_derived(runtime._cfg(), trigger="定时编排")
        return f"宏观指标 {n} 行"

    def _trade_stage(params: dict, handle) -> str:
        n = _svc._recompute_trade(runtime._cfg(), trigger="定时编排", full=True)
        return f"交易指标 {n} 行"

    def _dw_stage(params: dict, handle) -> str:
        from market_data.processors import dw as dw_etl

        result = dw_etl.rebuild_all(dataio._require_db(runtime._cfg()))
        return f"DWS {result['dws']['rows']} 行"

    return {"collect": _collect_stage, "derived": _derived_stage,
            "trade": _trade_stage, "dw": _dw_stage}

def _do_orchestration(handle) -> str:
    """编排任务执行体：按顺序跑步骤，逐步落库状态，按 on_error 决定是否中断。"""
    run_type = handle.params.get("run_type")
    steps = [dict(s) for s in (handle.params.get("steps") or _svc._resolve_flow())]
    if run_type:
        # 采集范围由任务级参数下发，单步显式配置优先
        for s in steps:
            s["params"] = {"run_type": run_type, **(s.get("params") or {})}
    runners = _flow_runners()
    state = [{
        "stage": s["stage"],
        "name": FLOW_STAGES.get(s["stage"], {}).get("name", s["stage"]),
        "on_error": s.get("on_error", "stop"),
        "status": "pending", "start_at": "", "end_at": "",
        "duration_ms": None, "result": "", "error": "",
    } for s in steps]

    # 「从失败节点续跑」：resume_from 之前视为上次已完成，标记为 skipped 而不是重跑。
    # 各步都是幂等 upsert，但重跑采集/重算要付真金白银的时间，没必要。
    try:
        resume_from = max(0, int(handle.params.get("resume_from") or 0))
    except (TypeError, ValueError):
        resume_from = 0
    resume_from = min(resume_from, len(steps))
    for i in range(resume_from):
        state[i]["status"] = "skipped"
        state[i]["error"] = "上次运行已完成（续跑跳过）"
    handle.set_steps(state)

    total = len(steps)
    for idx, step in enumerate(steps):
        if idx < resume_from:
            continue          # 已在上次运行完成，状态保持 skipped
        stage = step["stage"]
        runner = runners.get(stage)
        if runner is None:
            state[idx]["status"] = "skipped"
            state[idx]["error"] = "未知步骤，已跳过"
            handle.set_steps(state)
            continue
        handle.check()
        state[idx]["status"] = "running"
        state[idx]["start_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        handle.set_steps(state)
        started = time.perf_counter()
        logger.info("【任务编排】第 %d/%d 步「%s」开始", idx + 1, total, state[idx]["name"])
        try:
            text = runner(step.get("params") or {}, handle)
            state[idx]["status"] = "success"
            state[idx]["result"] = text or ""
            logger.info("【任务编排】第 %d/%d 步「%s」完成：%s",
                        idx + 1, total, state[idx]["name"], text)
        except TaskCancelled:
            state[idx]["status"] = "cancelled"
            state[idx]["end_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            handle.set_steps(state)
            raise
        except Exception as exc:  # noqa: BLE001 - 单步失败要留痕，再按策略决定是否继续
            state[idx]["status"] = "failed"
            state[idx]["error"] = f"{type(exc).__name__}: {exc}"
            logger.warning("【任务编排】第 %d/%d 步「%s」失败：%s",
                           idx + 1, total, state[idx]["name"], state[idx]["error"])
            state[idx]["end_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            state[idx]["duration_ms"] = int((time.perf_counter() - started) * 1000)
            if step.get("on_error", "stop") != "continue":
                for rest in state[idx + 1:]:
                    rest["status"] = "skipped"
                    rest["error"] = "前序步骤失败，已中止"
                handle.set_steps(state)
                raise
            handle.set_steps(state)
            continue
        state[idx]["end_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        state[idx]["duration_ms"] = int((time.perf_counter() - started) * 1000)
        handle.set_steps(state)

    done = sum(1 for s in state if s["status"] == "success")
    failed = [s["name"] for s in state if s["status"] == "failed"]
    summary = f"编排 {total} 步：成功 {done} 步"
    if failed:
        summary += f"，失败 {len(failed)} 步（{'、'.join(failed)}）"
    return summary

def _do_retry() -> str:
    config = runtime._cfg()
    logger.info("Web 触发失败接口重跑")
    code = _pipeline._retry_failed(config, config.get("monitor", {}))
    return "重跑完成" if code == 0 else "重跑后仍有失败接口"

def _do_retry_task(task_id: str) -> str:
    """按任务ID重跑单条失败任务（来自监控失败明细）。"""
    config = runtime._cfg()
    db_path = runtime._db_path(config)
    monitor = Monitor(_pipeline.BASE_DIR, run_type="retry", history_path=runtime._history_path(config),
                      db_path=db_path)
    history = Monitor.load(runtime._history_path(config), db_path)
    task = monitor.find_failed_task(task_id, history)
    if not task:
        return f"未找到任务ID={task_id} 的失败记录，可能已被清理或已重跑成功"
    logger.info("Web 触发单条失败重跑：%s / %s（%s，%s）",
                task_id, task["interface_name"], task["failed_date"],
                format_failure_detail(task))
    code = _pipeline._retry_failed(config, config.get("monitor", {}), tasks=[task])
    return "单条重跑完成" if code == 0 else "单条重跑后仍有失败接口"

def _do_collect_interface(category: str, codes: list[str],
                          start: str | None, end: str | None,
                          series_codes: list[str] | str | None = None) -> str:
    if category == "trade":
        return _do_collect_trade(codes or None, start, end,
                                 trigger="精确采集",
                                 series_codes=series_codes)
    config = runtime._cfg()
    return _pipeline.collect_interface(config, category, codes, start, end)



# ---------------- 任务中心 API ----------------
def _build_task_runner(kind: str, params: dict):
    """按任务类型重建可执行函数（任务中心「立即执行 / 重试」共用）。

    返回 (runner, 展示名, 归一化参数)；未知或不可重放的类型抛 ValueError。
    """
    params = dict(params or {})
    # 定时任务可能带采集窗口（window=t1/t2/custom），先解析成具体 start/end；
    # 任务中心「立即执行 / 重试」复用同一执行体，也自动支持窗口口径。
    if any(k in params for k in ("window", "start", "end")):
        params = _resolve_task_window(params)

    def _collect(handle=None):
        return _svc._do_collect(
            bool(params.get("macro_only")), bool(params.get("etf_only")),
            bool(params.get("index_only")),
            (params.get("start") or None), (params.get("end") or None),
            trigger="任务中心",
        )

    def _collect_trade(handle=None):
        return _svc._do_collect_trade(params.get("sources") or None,
                                 params.get("start") or None,
                                 params.get("end") or None, trigger="任务中心",
                                 series_codes=params.get("series_codes") or None)

    def _collect_partial(handle=None):
        category = str(params.get("category") or "")
        codes = params.get("codes") or []
        if not category or not codes:
            raise ValueError("精确采集需要 category 与 codes")
        return _do_collect_interface(category, list(codes),
                                     params.get("start") or None,
                                     params.get("end") or None,
                                     series_codes=params.get("series_codes") or None)

    def _derived(handle=None):
        n = _svc._recompute_derived(runtime._cfg(), trigger="任务中心",
                               month=params.get("month") or None,
                               code=params.get("code") or None)
        return f"重算 {n} 行"

    def _trade(handle=None):
        n = _svc._recompute_trade(runtime._cfg(), trigger="任务中心",
                             trade_date=params.get("trade_date") or None,
                             full=bool(params.get("full")))
        return f"重算 {n} 行"

    def _dw(handle=None):
        from market_data.processors import dw as dw_etl

        result = dw_etl.rebuild_all(dataio._require_db(runtime._cfg()))
        return f"DWS {result['dws']['rows']} 行"

    def _orchestration(handle=None):
        # 编排必须拿到真实句柄（用于逐步骤落库状态与取消检查），参数里带着步骤定义
        if handle is None:
            raise ValueError("编排任务需要任务句柄")
        return _svc._do_orchestration(handle)

    def _api_timing_cleanup(handle=None):
        db = runtime._db_path(runtime._cfg())
        if not db:
            raise ValueError("数据库不可用")
        result = storage.delete_api_timing_before(db, params.get("keep_days", 7))
        return (f"保留最近 {result['keep_days']} 天（{result['cutoff'] or '无数据'} 起），"
                f"清理 {result['deleted']} 条")

    table = {
        "process_batch": (_do_process_batch, "数据处理批任务"),
        "collect_full": (_collect, "全量采集"),
        "collect_partial": (_collect_partial, "精确采集"),
        "collect_trade": (_collect_trade, "交易数据采集"),
        "derived_recompute": (_derived, "宏观指标重算"),
        "trade_recompute": (_trade, "交易指标重算"),
        "dw_rebuild": (_dw, "数仓分层重建"),
        "orchestration": (_orchestration, "任务编排"),
        "api_timing_cleanup": (_api_timing_cleanup, "看板接口耗时清理"),
    }
    if kind not in table:
        raise ValueError(f"该任务类型不支持再次执行：{kind}")
    runner, name = table[kind]
    return runner, name, params



# ---------------- 可管理的定时任务 ----------------
# 每条定时任务复用任务中心的执行体（_build_task_runner），因此这里只登记
# 允许被定时触发的类型与默认参数，不重复实现采集逻辑。
SCHED_TASK_KINDS: dict[str, dict] = {
    "collect_trade": {
        "name": "交易数据采集", "category": "collect",
        "params_hint": "sources: 交易源代码数组，如 ['margin']；为空采全部；window: today/t1/t2/custom（today=当天，当日实时快照/股指期货用；t2=最近第2个交易日=T-2），custom 需配 start/end",
        "default_params": {"sources": []},
    },
    "collect_full": {
        "name": "全量采集", "category": "collect",
        "params_hint": "无需参数（macro_only/etf_only/index_only 可按需设 true）",
        "default_params": {},
    },
    "collect_partial": {
        "name": "精确采集", "category": "collect",
        "params_hint": "category: 类别；codes: 标的代码数组；start/end: 可选日期",
        "default_params": {"category": "", "codes": []},
    },
    "derived_recompute": {
        "name": "宏观指标重算", "category": "process", "params_hint": "无需参数",
        "default_params": {},
    },
    "trade_recompute": {
        "name": "交易指标重算", "category": "process",
        "params_hint": "full: true 全量；trade_date: 指定单日",
        "default_params": {"full": True},
    },
    "dw_rebuild": {
        "name": "数仓分层重建", "category": "process", "params_hint": "无需参数",
        "default_params": {},
    },
    "process_batch": {
        "name": "数据处理批任务", "category": "process", "params_hint": "无需参数",
        "default_params": {},
    },
    "api_timing_cleanup": {
        "name": "看板接口耗时清理", "category": "process",
        "params_hint": "keep_days: 保留天数（1~3650，默认 3）。按数据最新日回推，只删更早记录，不会清空最近 N 天数据",
        "default_params": {"keep_days": 3},
    },
}

def _resolve_task_window(params: dict) -> dict:
    """把定时任务的采集窗口配置解析成 start/end（显式日期始终最高优先）。

    window:
      - 缺省 / 'default'：沿用采集层默认（最近一个已结束交易日，即 T-1）；
      - 'today' / 't0'：解析为当天单日区间（start=end=今天）。当日实时快照与
        中金所股指期货只能在当天采（收盘后发布），定时任务用 today；历史日期
        改走精确采集补数/重采，tN 是"严格早于今天"，t1 取不到当天；
      - 't1' / 't2' / 't3'…：解析为对应已结束交易日的单日区间，t2 = T-2；
      - 'custom'：使用 params 中显式填写的 start / end（YYYY-MM-DD）。
    """
    out = dict(params or {})
    mode = str(out.get("window") or "default").strip().lower()
    if mode in ("", "default", "auto"):
        out.pop("window", None)
        return out
    if mode in ("today", "t0"):
        # 当天区间：必须先于 tN 分支判断，否则 "t0" 会被当成 T-0 交易日。
        day = datetime.now().date().isoformat()
        out["start"] = out["end"] = day
        out["window"] = "today"
        return out
    if mode == "custom":
        start = str(out.get("start") or "").strip()
        end = str(out.get("end") or "").strip()
        if not start or not end:
            raise ValueError("自定义采集窗口需要填写 start 与 end（YYYY-MM-DD）")
        out["start"], out["end"] = start, end
        out["window"] = mode
        return out
    if mode.startswith("t") and mode[1:].isdigit():
        day = last_completed_trade_day_n(int(mode[1:]))
        out["start"] = out["end"] = day
        out["window"] = mode
        return out
    raise ValueError(f"未知采集窗口：{mode}（可用 default / today / t1 / t2 / custom）")

def _window_desc(params: dict | None) -> str:
    """任务清单里展示的采集窗口口径（只做文案解析，不触发交易日历查询）。"""
    mode = str((params or {}).get("window") or "default").strip().lower()
    if mode in ("today", "t0"):
        return "当天"
    if mode == "custom":
        start = str((params or {}).get("start") or "—")
        end = str((params or {}).get("end") or "—")
        return f"自定义 {start} ~ {end}"
    if mode.startswith("t") and mode[1:].isdigit():
        return f"T-{mode[1:]} 交易日"
    return "默认 T-1"

def _validate_scheduled_task(payload: dict, *, partial: bool = False,
                             kind_hint: str = "") -> dict:
    """校验定时任务字段，返回归一化后的可写字段；部分更新只含出现的字段。"""
    target_kind = str(payload.get("kind") or kind_hint or "").strip()
    out: dict = {}
    if not partial or "name" in payload:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("任务名称不能为空")
        out["name"] = name
    if not partial or "kind" in payload:
        kind = str(payload.get("kind") or "").strip()
        if kind not in SCHED_TASK_KINDS:
            raise ValueError(f"任务类型应为 {' / '.join(SCHED_TASK_KINDS)}")
        out["kind"] = kind
    if not partial or "params" in payload:
        params = payload.get("params") or {}
        if not isinstance(params, dict):
            raise ValueError("params 应为对象")
        # 保存前预解析一次，非法窗口（如 t9 / custom 缺日期）在写入前就报错
        if "window" in params:
            _resolve_task_window(params)
        # 耗时清理的保留天数必须在保存时就卡住：0 或负数会变成「清空全部」
        if target_kind == "api_timing_cleanup":
            try:
                days = int(params.get("keep_days", 7))
            except (ValueError, TypeError):
                raise ValueError("keep_days 应为 1~3650 的整数")
            if not 1 <= days <= 3650:
                raise ValueError("keep_days 应为 1~3650 的整数")
            params["keep_days"] = days
        out["params"] = params
    if not partial or "time" in payload:
        tm = str(payload.get("time") or "").strip()
        try:
            datetime.strptime(tm, "%H:%M")
        except (ValueError, TypeError):
            raise ValueError("time 应为 HH:MM（24 小时制）")
        out["time"] = tm
    if not partial or "enabled" in payload:
        out["enabled"] = bool(payload.get("enabled", True))
    for field in ("catch_up_minutes", "repeat_minutes"):
        if not partial or field in payload:
            try:
                value = int(payload.get(field, 30 if field == "catch_up_minutes" else 0))
            except (ValueError, TypeError):
                raise ValueError(f"{field} 应为 0~720 的整数")
            if not 0 <= value <= 720:
                raise ValueError(f"{field} 应为 0~720 的整数")
            out[field] = value
    return out

def _scheduled_task_catalog() -> dict:
    db = runtime._db_path(runtime._cfg())
    tasks = storage.list_scheduled_tasks(db) if db else []
    now = datetime.now()
    view = []
    for t in tasks:
        try:
            due = datetime.combine(now.date(), datetime.strptime(t["time"], "%H:%M").time())
            next_run = due.strftime("%Y-%m-%d %H:%M") if due > now else (
                (due + timedelta(days=1)).strftime("%Y-%m-%d %H:%M"))
        except (ValueError, TypeError):
            next_run = "-"
        last = runtime.TASK_CENTER.last_scheduled_at(now.strftime("%Y-%m-%d"), name=t["name"])
        # 「采集窗口」列只对采集类任务有意义；清理/重算类显示 —，避免误导成 T-1
        collect_kinds = ("collect_full", "collect_partial", "collect_trade")
        view.append({**t, "next_run": next_run, "last_trigger": last,
                     "window_desc": (_window_desc(t.get("params"))
                                     if t["kind"] in collect_kinds else "—"),
                     "kind_name": SCHED_TASK_KINDS.get(t["kind"], {}).get("name", t["kind"])})
    return {
        "tasks": view,
        "kinds": [{"key": k, **v} for k, v in SCHED_TASK_KINDS.items()],
    }

