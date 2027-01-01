"""交易指标计算层（数据处理模块「交易」子 Tab）。

只读取 8 张交易原始表 + 政策常量，按确认口径派生指标，写入 trade_observation 宽表。
所有规则为纯函数（compute_trade），便于单测；recompute_trade 负责增量/全量重算与幂等落库。

口径（详见技术方案第四篇）：
  - 全A成交额 = 沪成交金额(亿元) + 深成交金额(元)÷1e8
  - 成交集中度前5% = 快照日按个股成交额降序前 5% 之和 ÷ 全A个股成交额之和 ×100%；历史日取乐咕大盘拥挤度原始值
  - 两融余额 = 融资余额 + 融券余额（全市场，亿元）
  - 融资余额占流通市值比 = 融资余额 ÷（沪流通市值 + 深流通市值÷1e8）×100%
  - 融资买入额占比 = 融资买入额 ÷ 全A成交额 ×100%
  - 涨跌家数 = 快照涨跌幅 >0 / <0 / =0 的股票家数
  - 沪深300风险溢价率 = 韭圈儿 FED 差值直采（1/PE_TTM − 10Y国债收益率）
  - 融资保证金比例 = 政策阶梯常量（按交易日匹配生效值）
  - 国债收益率（中/美各 1/2/5/10/30 年）= 采集层直取，计算层仅透传，不做二次派生
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

import pandas as pd

import market_data.storage as storage
from ..premium_series import (
    CSI_DIVIDEND_PREMIUM_CODE,
    DERIVED_ERP_PE_CODES,
    DERIVED_RISK_PREMIUM_CODES,
    DEFAULT_SERIES_CODE,
    PERCENTILE_WINDOWS,
    PERCENTILE_WINDOW_LABELS,
    RISK_PREMIUM_BY_CODE,
    RISK_PREMIUM_SERIES,
    compute_csi_dividend_premium_rows,
    compute_erp_derived_premium_rows,
    compute_premium_percentile_rows,
)

logger = logging.getLogger(__name__)

GROUPS = {
    "A": "A. 市场成交",
    "B": "B. 两融核心",
    "C": "C. 国债收益率",
}

# 国债收益率 10 项：中/美各 1、2、5、10、30 年期。采集层原样落库，计算层只透传，不做任何派生。
BOND_YIELD_CODES = {
    "cn_1y":  ("CN_BOND_1Y",  "中国国债收益率1年",  "中债国债收益率曲线(1年)，直取"),
    "cn_2y":  ("CN_BOND_2Y",  "中国国债收益率2年",  "东财中美国债收益率(中国2年)，直取（中债曲线无2年列）"),
    "cn_5y":  ("CN_BOND_5Y",  "中国国债收益率5年",  "中债国债收益率曲线(5年)，直取"),
    "cn_10y": ("CN_BOND_10Y", "中国国债收益率10年", "中债国债收益率曲线(10年)，直取"),
    "cn_30y": ("CN_BOND_30Y", "中国国债收益率30年", "中债国债收益率曲线(30年)，直取"),
    "us_1y":  ("US_BOND_1Y",  "美国国债收益率1年",  "新浪美国国债(1年)收盘，直取；仅 2023-01 起有值"),
    "us_2y":  ("US_BOND_2Y",  "美国国债收益率2年",  "东财中美国债收益率(美国2年)，直取"),
    "us_5y":  ("US_BOND_5Y",  "美国国债收益率5年",  "美国国债收益率(5年)，直取"),
    "us_10y": ("US_BOND_10Y", "美国国债收益率10年", "美国国债收益率(10年)，直取"),
    "us_30y": ("US_BOND_30Y", "美国国债收益率30年", "美国国债收益率(30年)，直取"),
}

INDICATORS: dict[str, dict] = {
    "TOTAL_AMOUNT": {"name": "全A成交额", "group": "A", "unit": "亿元",
                     "formula": "沪成交金额(亿元) + 深成交金额(元)÷1e8"},
    "CONCENTRATION5": {"name": "成交集中度(前5%)", "group": "A", "unit": "%",
                       "formula": "个股成交额降序前5%之和 ÷ 全A个股成交额之和 ×100%"},
    "RISK_PREMIUM": {"name": "沪深300风险溢价率", "group": "A", "unit": "%",
                     "formula": "韭圈儿 FED 差值直采：1/沪深300 PE_TTM − 10年期国债收益率"},
    "TURNOVER_RATE": {"name": "自由流通换手率", "group": "A", "unit": "%",
                      "formula": "全A成交额 ÷（沪流通市值 + 深流通市值÷1e8）×100%"},
    "MARGIN_RATIO": {"name": "平均维持担保比例", "group": "B", "unit": "%",
                     "formula": "两融账户平均维持担保比例，直取"},
    "MARGIN_FINANCING_RATIO": {"name": "融资保证金比例", "group": "B", "unit": "%",
                               "formula": "交易所政策下限，按交易日匹配生效常量"},
    "MARGIN_BALANCE": {"name": "两融余额", "group": "B", "unit": "亿元",
                       "formula": "融资余额 + 融券余额（全市场）"},
    "FINANCING_BALANCE": {"name": "融资余额", "group": "B", "unit": "亿元",
                          "formula": "两融账户融资余额，直取"},
    "SECURITIES_BALANCE": {"name": "融券余额", "group": "B", "unit": "亿元",
                           "formula": "两融账户融券余额，直取"},
    "FINANCING_TO_FLOAT_MV": {"name": "融资余额占流通市值比", "group": "B", "unit": "%",
                              "formula": "融资余额 ÷（沪流通市值 + 深流通市值÷1e8）×100%"},
    "FINANCING_BUY_PCT": {"name": "融资买入额占比", "group": "B", "unit": "%",
                          "formula": "融资买入额 ÷ 全A成交额 ×100%"},
    "ACTIVE_INVESTORS": {"name": "参与交易投资者数", "group": "B", "unit": "人",
                         "formula": "两融账户参与交易的投资者数量，直取"},
    **{code: {"name": name, "group": "C", "unit": "%", "formula": formula}
       for code, name, formula in BOND_YIELD_CODES.values()},
}

# 融资保证金比例政策阶梯常量（生效日 -> 比例%）。可被 config.trade_policy.margin_ratio 覆盖。
# 权威口径（证监会/沪深北交易所通知，逆周期调节）：
#   两融业务开展起           最低 50%
#   2015-11-23 起           上调至 100%
#   2023-09-11 起           下调至 80%（2023-08-27 发布，9/8 收市后实施，交易日口径 9/11）
#   2026-01-19 起           上调至 100%（2026-01-14 发布）
#   2026-11-30 起           下调至 80%（2026-11-22 发布；未生效阶梯，到期后自动适用）
DEFAULT_MARGIN_POLICY = [
    {"effective": "2010-03-31", "value": 50.0},
    {"effective": "2015-11-23", "value": 100.0},
    {"effective": "2023-09-11", "value": 80.0},
    {"effective": "2026-01-19", "value": 100.0},
    {"effective": "2026-11-30", "value": 80.0},
]

# compute_trade 输出的宽表列（与 storage.upsert_trade 对齐）
OUTPUT_COLUMNS = [
    "trade_date", "total_amount", "concentration5", "risk_premium", "margin_ratio",
    "margin_financing_ratio", "margin_balance", "financing_balance",
    "securities_balance", "financing_to_float_mv", "financing_buy_pct", "turnover_rate",
    "debt_investors", "active_investors",
    "cn_1y", "cn_2y", "cn_5y", "cn_10y", "cn_30y",
    "us_1y", "us_2y", "us_5y", "us_10y", "us_30y",
    "up_count", "down_count", "flat_count", "source_set",
]


def margin_policy_for(policy: list[dict] | None, trade_date: str) -> float | None:
    """按交易日返回生效的融资保证金比例（%）；取不晚于该日的最近生效值。"""
    steps = sorted(policy or DEFAULT_MARGIN_POLICY, key=lambda x: str(x.get("effective", "")))
    value = None
    for step in steps:
        eff = str(step.get("effective", ""))[:10]
        raw = step.get("value")
        if raw is not None and eff and eff <= str(trade_date)[:10]:
            value = float(raw)
    return value


# 全 A 正常快照 5000+ 行。补数任务偶尔只回补少量个股（实测 2026-12-03 仅 18 行），
# 这种残缺快照派生出的集中度/涨跌家数会严重失真（24.02% vs 乐咕 45.49%），
# 必须按「无快照」处理，让 compute_trade 回退到乐咕/东财的原始值。
MIN_SNAPSHOT_ROWS = 4800


def usable_snapshot(snap: pd.DataFrame | None) -> pd.DataFrame:
    """残缺快照视为无快照；完整快照原样返回。"""
    if snap is None:
        return pd.DataFrame()
    if 0 < len(snap) < MIN_SNAPSHOT_ROWS:
        logger.warning("[交易计算] 快照仅 %d 行（<%d），视为残缺并回退原始值",
                       len(snap), MIN_SNAPSHOT_ROWS)
        return snap.iloc[0:0]  # 保留列结构，.empty 为真
    return snap


def compute_trade(exchange_row: dict | None, margin_row: dict | None,
                  snapshot_df: pd.DataFrame | None, policy: list[dict] | None,
                  trade_date: str, breadth_row: dict | None = None,
                  congestion_row: dict | None = None,
                  risk_row: dict | None = None,
                  bond_row: dict | None = None) -> dict:
    """纯函数：输入某交易日原始数据 + 政策常量，输出该日指标 + 涨跌家数。

    exchange_row / margin_row : 对应原始表的单行 dict（无数据传 None）
    snapshot_df               : 该交易日全A个股快照 DataFrame
    breadth_row               : MCP 市场宽度原始行（快照缺失时兜底涨跌家数）
    congestion_row            : 乐咕大盘拥挤度原始行（快照缺失时兜底成交集中度）
    risk_row                  : 韭圈儿 FED 风险溢价原始行（数据源直采值）
    bond_row                  : 国债收益率原始行（中/美各 1/2/5/10/30 年，直取透传）
    """
    ex = exchange_row or {}
    mg = margin_row or {}
    br = breadth_row or {}
    cg = congestion_row or {}
    rp = risk_row or {}
    by = bond_row or {}
    snap = snapshot_df if snapshot_df is not None else pd.DataFrame()

    def num(v):
        try:
            f = float(v)
            return None if pd.isna(f) else f
        except (TypeError, ValueError):
            return None

    # 指标1 全A成交额（亿元）：沪亿元 + 深元÷1e8
    sse_amt = num(ex.get("sse_amount"))
    szse_amt = num(ex.get("szse_amount"))
    total_amount = None
    if sse_amt is not None and szse_amt is not None:
        total_amount = round(sse_amt + szse_amt / 1e8, 4)

    # 指标2 成交集中度前5%：优先乐咕大盘拥挤度原始值，缺失时才从快照派生。
    # 原始值是专门采集的权威口径，快照派生只是近似值，不能反过来覆盖它。
    concentration5 = None
    cg_value = num(cg.get("concentration5")) if cg else None
    snap_used = False
    if cg_value is not None:
        concentration5 = cg_value
    elif not snap.empty and "amount" in snap.columns:
        amounts = pd.to_numeric(snap["amount"], errors="coerce").dropna()
        amounts = amounts[amounts > 0].sort_values(ascending=False)
        if len(amounts) > 0 and amounts.sum() > 0:
            n5 = max(1, int(len(amounts) * 0.05))
            concentration5 = round(amounts.head(n5).sum() / amounts.sum() * 100, 4)
            snap_used = True

    # 指标11 沪深300风险溢价率：数据源直采，不在计算层二次派生
    risk_premium = num(rp.get("risk_premium"))

    # 指标3/6/7/10 两融直取
    margin_ratio = num(mg.get("margin_ratio"))
    financing_balance = num(mg.get("financing_balance"))
    securities_balance = num(mg.get("securities_balance"))
    debt_investors = num(mg.get("debt_investors"))
    active_investors = num(mg.get("active_investors"))

    # 指标4 政策常量
    margin_financing_ratio = margin_policy_for(policy, trade_date)

    # 指标5 两融余额
    margin_balance = None
    if financing_balance is not None and securities_balance is not None:
        margin_balance = round(financing_balance + securities_balance, 4)

    # 指标8 融资余额占流通市值比；自由流通换手率（情绪分项）复用同一流通市值分母
    financing_to_float_mv = None
    turnover_rate = None
    sse_fmv, szse_fmv = num(ex.get("sse_float_mv")), num(ex.get("szse_float_mv"))
    if sse_fmv is not None and szse_fmv is not None:
        denom = sse_fmv + szse_fmv / 1e8
        if denom > 0:
            if financing_balance is not None:
                financing_to_float_mv = round(financing_balance / denom * 100, 4)
            if total_amount is not None:
                turnover_rate = round(total_amount / denom * 100, 4)

    # 指标9 融资买入额占比
    financing_buy_pct = None
    financing_buy = num(mg.get("financing_buy"))
    if financing_buy is not None and total_amount is not None and total_amount > 0:
        financing_buy_pct = round(financing_buy / total_amount * 100, 4)

    # 涨跌家数：优先东财市场宽度原始值，缺失时才从快照派生
    up = down = flat = None
    br_up = num(br.get("up_count")) if br else None
    br_used = False
    if br_up is not None:
        br_down, br_flat = num(br.get("down_count")), num(br.get("flat_count"))
        up = int(br_up)
        down = int(br_down) if br_down is not None else None
        flat = int(br_flat) if br_flat is not None else None
        br_used = True
    elif not snap.empty and "pct_change" in snap.columns:
        pct = pd.to_numeric(snap["pct_change"], errors="coerce").dropna()
        up, down, flat = int((pct > 0).sum()), int((pct < 0).sum()), int((pct == 0).sum())
        snap_used = True

    sources = []
    if ex:
        sources.append("exchange")
    if mg:
        sources.append("margin")
    if snap_used:
        sources.append("snapshot")
    if br_used:
        sources.append("breadth")
    if cg_value is not None:
        sources.append("congestion")
    if rp:
        sources.append("risk_premium")
    if by:
        sources.append("bond_yield")

    bond_values = {col: num(by.get(col)) for col in BOND_YIELD_CODES}

    return {
        "trade_date": trade_date,
        "total_amount": total_amount,
        "concentration5": concentration5,
        "risk_premium": risk_premium,
        "margin_ratio": margin_ratio,
        "margin_financing_ratio": margin_financing_ratio,
        "margin_balance": margin_balance,
        "financing_balance": financing_balance,
        "securities_balance": securities_balance,
        "financing_to_float_mv": financing_to_float_mv,
        "financing_buy_pct": financing_buy_pct,
        "turnover_rate": turnover_rate,
        "debt_investors": debt_investors,
        "active_investors": active_investors,
        **bond_values,
        "up_count": up, "down_count": down, "flat_count": flat,
        "source_set": "+".join(sources),
    }


def pick_hs300_premium_row(df: pd.DataFrame | None) -> dict | None:
    """从权益溢价长表取 hs300_fed（沪深300风险溢价率 FED 差值）单行。"""
    if df is None or df.empty:
        return None
    sub = df
    if "series_code" in df.columns:
        sub = df[df["series_code"] == DEFAULT_SERIES_CODE]
    if sub.empty:
        return None
    return sub.iloc[0].to_dict()


def _load_policy(config: dict | None) -> list[dict]:
    policy = (config or {}).get("trade_policy", {}).get("margin_ratio")
    return policy if isinstance(policy, list) and policy else DEFAULT_MARGIN_POLICY


def sync_a_share_mc_from_exchange(db_path: str | Path,
                                  dates: list[str] | None = None,
                                  run_id: str = "") -> int:
    """由交易所概况原始表生成/刷新「A股总市值（沪深）」表（交易计算阶段执行）。

    - 只在沪市市价总值(亿元)与深市总市值(元)均有效时生成一行：
      a_share_mc(亿元) = sse_total_mv + szse_total_mv / 1e8；任一边缺失跳过，
      不写半市场值，也不删除库内已有历史行（保留早年回填的 a_share_mc 数据）。
    - dates 为 None 时全量扫描交易所原始表；给定时只处理指定交易日。
    - 返回写入（幂等 upsert）的行数。
    """
    from ..collectors.trade import A_SHARE_MC_EARLIEST

    ex = storage.read_trade_raw(db_path, "exchange")
    if ex is None or ex.empty:
        return 0
    wanted = {str(d)[:10] for d in dates} if dates is not None else None
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows: list[dict] = []
    for rec in ex.to_dict("records"):
        day = str(rec.get("trade_date") or "")[:10]
        if not day or day < A_SHARE_MC_EARLIEST:
            continue
        if wanted is not None and day not in wanted:
            continue
        sse = pd.to_numeric(rec.get("sse_total_mv"), errors="coerce")
        szse_yuan = pd.to_numeric(rec.get("szse_total_mv"), errors="coerce")
        if pd.isna(sse) or pd.isna(szse_yuan):
            continue
        rows.append({
            "trade_date": day,
            "sse_total_mv": float(sse),
            "szse_total_mv": float(szse_yuan),
            "a_share_mc": round(float(sse) + float(szse_yuan) / 1e8, 4),
            "source": str(rec.get("source") or ""),
            "collected_at": str(rec.get("collected_at") or now),
        })
    if not rows:
        return 0
    return storage.upsert_trade_a_share_mc(db_path, pd.DataFrame(rows), run_id)


def recompute_trade(db_path: str | Path, config: dict | None = None, run_id: str | None = None,
                    full: bool = False) -> int:
    """从原始表重算交易指标并幂等写 trade_observation。

    run_id : 定时增量时，只重算该 run_id 本次写入的交易所/两融/快照交易日；
             为空或 full=True 时扫描全部有原始数据的交易日。
    full   : True 时全量重算并替换整表（清理陈旧行）。
    返回本次写入的交易日行数。
    """
    policy = _load_policy(config)
    computed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 候选交易日 = 交易所 ∪ 两融 ∪ 市场宽度 ∪ 成交集中度 ∪ 风险溢价 ∪ 快照
    dates: set[str] = set()
    for t in ("exchange", "margin", "breadth", "congestion", "risk_premium", "bond_yield"):
        dates.update(storage.trade_raw_dates(db_path, t))
    snap_dates = storage.trade_raw_dates(db_path, "snapshot")
    dates.update(snap_dates)

    if run_id and not full:
        # 增量：只取本次 run_id 写入的原始交易日
        with storage.connect(db_path) as conn:
            rows = conn.execute(
                "SELECT DISTINCT trade_date FROM ("
                " SELECT trade_date, run_id FROM trade_exchange_raw UNION ALL"
                " SELECT trade_date, run_id FROM trade_margin_raw UNION ALL"
                " SELECT trade_date, run_id FROM trade_snapshot_raw UNION ALL"
                " SELECT trade_date, run_id FROM trade_breadth_raw UNION ALL"
                " SELECT trade_date, run_id FROM trade_congestion_raw UNION ALL"
                " SELECT trade_date, run_id FROM trade_risk_premium_raw UNION ALL"
                " SELECT trade_date, run_id FROM trade_bond_yield_raw"
                ") WHERE run_id=?", (run_id,)
            ).fetchall()
        run_dates = {str(r["trade_date"])[:10] for r in rows}
        dates = dates & run_dates if run_dates else set()

    if not dates:
        logger.info("[交易计算] 无待重算交易日（run_id=%s）", run_id or "全部")
        return 0

    mc_rows = sync_a_share_mc_from_exchange(db_path, sorted(dates), run_id=run_id or "")

    results = []
    for day in sorted(dates):
        ex_df = storage.read_trade_raw(db_path, "exchange", day, day)
        mg_df = storage.read_trade_raw(db_path, "margin", day, day)
        # 快照表代码主键含日期，按 trade_date 过滤已覆盖；残缺快照按无快照处理
        snap_df = usable_snapshot(storage.read_trade_raw(db_path, "snapshot", day, day))
        br_df = storage.read_trade_raw(db_path, "breadth", day, day)
        cg_df = storage.read_trade_raw(db_path, "congestion", day, day)
        rp_df = storage.read_trade_raw(db_path, "risk_premium", day, day)
        by_df = storage.read_trade_raw(db_path, "bond_yield", day, day)
        ex_row = ex_df.iloc[0].to_dict() if not ex_df.empty else None
        mg_row = mg_df.iloc[0].to_dict() if not mg_df.empty else None
        br_row = br_df.iloc[0].to_dict() if not br_df.empty else None
        cg_row = cg_df.iloc[0].to_dict() if not cg_df.empty else None
        # 权益溢价原始表为多序列长表（含中证红利）：宽表 risk_premium 只取沪深300风险溢价(FED差值)
        rp_row = pick_hs300_premium_row(rp_df)
        by_row = by_df.iloc[0].to_dict() if not by_df.empty else None
        rec = compute_trade(ex_row, mg_row, snap_df, policy, day, br_row, cg_row, rp_row,
                            bond_row=by_row)
        rec["computed_at"] = computed_at
        results.append(rec)

    out = pd.DataFrame(results)
    if full:
        n = storage.replace_trade(db_path, out, run_id or "")
    else:
        n = storage.upsert_trade(db_path, out, run_id or "")
    logger.info("[交易计算] 重算完成：%d 个交易日（run_id=%s）；A股总市值表生成/刷新 %d 行",
                n, run_id or "全部", mc_rows)
    return n


def recompute_trade_premium_percentiles(db_path: str | Path, run_id: str = "",
                                        full: bool = False,
                                        dates: list[str] | None = None) -> int:
    """数据处理阶段派生中证红利股息溢价率，并计算权益溢价 6 窗口百分位。

    - 先派生 csi_dividend（股息率 − cn_10y）与 4 条决策 ERP（1/PE − cn_10y，PE>0 才生成），
      幂等写回现有原始长表；再按全部序列（权益溢价 11 + 指数 PE 12 + 指数 PB 12 = 35 序列）计算 6 窗口百分位。
    - full=True 或未给 run_id：按原始长表全量重算并整表替换；
    - run_id 给定（定时增量）：只刷新本次采集写入的交易日（按 biz_key upsert）；
    - dates 指定（手动按日重算）：只刷新指定交易日。
    百分位始终使用该序列截至当日的完整历史，不用未来数据；窗口历史不足按已有样本计算。
    """
    raw = storage.read_trade_raw(db_path, "risk_premium")
    if not raw.empty:
        raw = raw.copy()
        raw["trade_date"] = raw["trade_date"].astype(str).str[:10]
    computed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 增量的目标交易日在写入派生行之前确定，避免派生行全部带本次 run_id 导致全日期刷新
    target: set[str] | None = None
    if not (full or not run_id):
        if dates is None:
            if not raw.empty and "run_id" in raw.columns:
                target = {str(d)[:10] for d in
                          raw.loc[raw["run_id"].astype(str) == str(run_id), "trade_date"]}
            else:
                target = set()
        else:
            target = {str(d)[:10] for d in dates}
        if not target:
            logger.info("[权益溢价百分位] 增量重算：run_id=%s 无目标交易日，跳过", run_id)
            return 0

    # 派生中证红利股息溢价率 + 4 条决策 ERP 并写入现有原始表；随后纳入百分位计算
    if not raw.empty:
        bond = storage.read_trade_raw(db_path, "bond_yield")
        bond_rows = bond.to_dict("records") if not bond.empty else []
        raw_records = raw.to_dict("records")
        derived_rows = compute_csi_dividend_premium_rows(
            raw_records, bond_rows, collected_at=computed_at, run_id=run_id or "")
        derived_rows += compute_erp_derived_premium_rows(
            raw_records, bond_rows, collected_at=computed_at, run_id=run_id or "")
        if derived_rows:
            derived_df = pd.DataFrame(derived_rows)
            storage.upsert_trade_risk_premium(db_path, derived_df, run_id or "")
            if "series_code" in raw.columns:
                raw = raw[~raw["series_code"].astype(str).isin(DERIVED_RISK_PREMIUM_CODES)]
            raw = pd.concat([raw, derived_df], ignore_index=True, sort=False)
        computed = compute_premium_percentile_rows(raw.to_dict("records"))
    else:
        computed = []

    if full or not run_id:
        df = pd.DataFrame(computed)
        if not df.empty:
            df["computed_at"] = computed_at
            df["run_id"] = run_id or ""
        n = storage.replace_trade_risk_premium_percentile(db_path, df, run_id or "")
        logger.info("[权益溢价百分位] 全量重算完成：%d 行（run_id=%s）", n, run_id or "全部")
        return n

    assert target is not None
    rows = [r for r in computed if r.get("trade_date") in target]
    df = pd.DataFrame(rows)
    if df.empty:
        return 0
    df["computed_at"] = computed_at
    df["run_id"] = run_id
    n = storage.upsert_trade_risk_premium_percentile(db_path, df, run_id)
    logger.info("[权益溢价百分位] 增量重算完成：%d 行（%d 个交易日，run_id=%s）",
                n, len(target), run_id)
    return n


def derive_premium_series(db_path: str | Path, codes: list[str] | tuple[str, ...] | None = None, *,
                          start: str | None = None, end: str | None = None,
                          run_id: str = "") -> int:
    """按区间重算并幂等写入派生溢价序列（csi_dividend / 4 条决策 ERP）。

    精确采集单独勾选派生项时调用：只依赖本地已有原始值（PE 序列、股息率、cn_10y），
    同日依赖不齐则跳过；不请求网络。codes 省略 = 全部派生序列。
    """
    wanted = {str(c) for c in codes} if codes else set(DERIVED_RISK_PREMIUM_CODES)
    wanted &= set(DERIVED_RISK_PREMIUM_CODES)
    if not wanted:
        return 0
    raw = storage.read_trade_raw(db_path, "risk_premium")
    if raw.empty:
        return 0
    raw = raw.copy()
    raw["trade_date"] = raw["trade_date"].astype(str).str[:10]
    bond = storage.read_trade_raw(db_path, "bond_yield")
    bond_rows = bond.to_dict("records") if not bond.empty else []
    computed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    records = raw.to_dict("records")
    rows: list[dict] = []
    if CSI_DIVIDEND_PREMIUM_CODE in wanted:
        rows += compute_csi_dividend_premium_rows(
            records, bond_rows, collected_at=computed_at, run_id=run_id)
    erp_codes = [c for c in wanted if c in DERIVED_ERP_PE_CODES]
    if erp_codes:
        rows += compute_erp_derived_premium_rows(
            records, bond_rows, codes=erp_codes,
            collected_at=computed_at, run_id=run_id)
    lo = str(start)[:10] if start else None
    hi = str(end)[:10] if end else None
    if lo:
        rows = [r for r in rows if str(r["trade_date"])[:10] >= lo]
    if hi:
        rows = [r for r in rows if str(r["trade_date"])[:10] <= hi]
    if not rows:
        return 0
    return storage.upsert_trade_risk_premium(db_path, pd.DataFrame(rows), run_id)


def derive_csi_dividend_premium(db_path: str | Path, *, start: str | None = None,
                                end: str | None = None, run_id: str = "") -> int:
    """兼容旧调用：只派生 csi_dividend（中证红利股息溢价率）。"""
    return derive_premium_series(db_path, [CSI_DIVIDEND_PREMIUM_CODE],
                                 start=start, end=end, run_id=run_id)


def recompute_premium_percentiles_for_series(db_path: str | Path,
                                             series_codes: list[str] | tuple[str, ...],
                                             run_id: str = "") -> int:
    """精确采集后只重算所选序列的 6 窗口百分位（按 biz_key 幂等 upsert）。

    单序列新采集/回补的历史数据会改变其后续日期的滚动窗口样本，因此对该序列
    全部历史重算后 upsert，不删除其它序列的百分位行。
    """
    wanted = {str(c) for c in (series_codes or []) if str(c)}
    if not wanted:
        return 0
    raw = storage.read_trade_raw(db_path, "risk_premium")
    if raw.empty:
        return 0
    raw = raw.copy()
    raw["trade_date"] = raw["trade_date"].astype(str).str[:10]
    computed = compute_premium_percentile_rows(raw.to_dict("records"))
    rows = [r for r in computed if r.get("series_code") in wanted]
    if not rows:
        return 0
    df = pd.DataFrame(rows)
    df["computed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    df["run_id"] = run_id
    return storage.upsert_trade_risk_premium_percentile(db_path, df, run_id)


def _finite(value):
    import math
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def latest_percentile_snapshot(db_path: str | Path) -> dict:
    """最新交易日全部序列（35 序列：权益溢价 11 + 指数 PE 12 + 指数 PB 12）× 6 窗口百分位（含样本数），供交易计算页。"""
    df = storage.read_trade_premium_percentile(db_path)
    empty = {"date": "", "windows": [{"key": k, "label": PERCENTILE_WINDOW_LABELS[k]}
                                     for k, _, _, _ in PERCENTILE_WINDOWS],
             "rows": []}
    if df.empty:
        return empty
    df = df.copy()
    df["trade_date"] = df["trade_date"].astype(str).str[:10]
    # 各序列最新日期可能不一致（例如新增 pe_sh 已补到 12-23、其余序列仍在 12-22）：
    # 按序列各取最新一行，避免只选中最新单日导致其它序列整行丢失。
    df = df.sort_values(["series_code", "trade_date"])
    sub = df.groupby("series_code", as_index=False).tail(1)
    latest = str(df["trade_date"].max())
    order = {s["code"]: i for i, s in enumerate(RISK_PREMIUM_SERIES)}
    sub["_ord"] = sub["series_code"].map(order).fillna(99)
    sub = sub.sort_values(["_ord", "series_code"])
    rows = []
    for rec in sub.to_dict("records"):
        code = str(rec.get("series_code") or "")
        meta = RISK_PREMIUM_BY_CODE.get(code, {})
        row = {
            "series_code": code,
            "series_name": meta.get("short") or meta.get("name") or rec.get("series_name") or code,
            "value": _finite(rec.get("value")),
            "unit": meta.get("unit", "%"),
        }
        for key, _label, _kind, _amount in PERCENTILE_WINDOWS:
            row[f"pct_{key}"] = _finite(rec.get(f"pct_{key}"))
            raw_n = rec.get(f"n_{key}")
            row[f"n_{key}"] = int(raw_n) if raw_n is not None and _finite(raw_n) is not None else None
        rows.append(row)
    return {"date": latest,
            "windows": [{"key": k, "label": PERCENTILE_WINDOW_LABELS[k]}
                        for k, _, _, _ in PERCENTILE_WINDOWS],
            "rows": rows}


def latest_snapshot(db_path: str | Path) -> dict:
    """数据处理交易 Tab 展示：11 指标最新值 + 原始数据覆盖概况。"""
    df = storage.read_trade(db_path)
    # 只入库了快照/集中度的不完整交易日（如 12-23）不应顶掉上一完整交易日的核心指标：
    # 优先取最后一个有成交额的最新有效行，无成交量列时退回末行。
    base = df
    if not df.empty and "total_amount" in df.columns:
        valid = df[df["total_amount"].notna()]
        if not valid.empty:
            base = valid
    latest = base.iloc[-1].to_dict() if not base.empty else {}
    # FastAPI 的 json 不接受 NaN/Inf，统一转 None
    import math
    latest = {k: (None if (isinstance(v, float) and not math.isfinite(v)) else v)
              for k, v in latest.items()}
    coverage = {
        "trade_days": len(df),
        "first_date": str(df.iloc[0]["trade_date"]) if not df.empty else "",
        "last_date": str(df.iloc[-1]["trade_date"]) if not df.empty else "",
        "raw_exchange": len(storage.read_trade_raw(db_path, "exchange")),
        "raw_margin": len(storage.read_trade_raw(db_path, "margin")),
        "raw_snapshot": len(storage.read_trade_raw(db_path, "snapshot")),
        "raw_breadth": len(storage.read_trade_raw(db_path, "breadth")),
        "raw_congestion": len(storage.read_trade_raw(db_path, "congestion")),
        "raw_risk_premium": len(storage.read_trade_raw(db_path, "risk_premium")),
        "raw_bond_yield": len(storage.read_trade_raw(db_path, "bond_yield")),
    }
    return {"latest": latest, "coverage": coverage,
            "percentiles": latest_percentile_snapshot(db_path),
            "indicators": [{"code": c, **m} for c, m in INDICATORS.items()]}
