import os
import re
import sys
import importlib.util
import inspect
from typing import TypedDict, List, Dict, Any
import pandas as pd
import yfinance as yf
import backtrader as bt
import openpyxl
from openpyxl.chart import LineChart, BarChart, Reference
from openpyxl.styles import Font, PatternFill
import plotly.graph_objects as go
from langgraph.graph import StateGraph, END

SAVED_STRATEGIES_DIR = "saved_strategies"
os.makedirs(SAVED_STRATEGIES_DIR, exist_ok=True)


class AgentState(TypedDict):
    ticker: str
    start_date: str
    end_date: str
    interval: str
    data_file: str
    initial_cash: float
    commission_pct: float
    sl_mode: str
    sl_value: float
    tp_mode: str
    tp_value: float
    strategies_to_run: List[str]
    backtest_results: List[Dict[str, Any]]
    trade_logs: Dict[str, List[Dict[str, Any]]]
    equity_curves_file: str
    excel_report_path: str
    dashboard_path: str
    summary_text: str


# ==========================================
# BUILT-IN STRATEGIES
# ==========================================
class SMACrossover(bt.Strategy):
    params = (('fast', 20), ('slow', 50),)
    def __init__(self):
        self.crossover = bt.indicators.CrossOver(
            bt.indicators.SMA(period=self.params.fast),
            bt.indicators.SMA(period=self.params.slow)
        )
    def next(self):
        if not self.position and self.crossover > 0:
            self.buy()
        elif self.position and self.crossover < 0:
            self.sell()


class RSIStrategy(bt.Strategy):
    params = (('period', 14), ('oversold', 30), ('overbought', 70),)
    def __init__(self):
        self.rsi = bt.indicators.RSI(period=self.params.period)
    def next(self):
        if not self.position and self.rsi < self.params.oversold:
            self.buy()
        elif self.position and self.rsi > self.params.overbought:
            self.sell()


BUILTIN_STRATEGIES = {
    "SMA_Crossover": SMACrossover,
    "RSI_MeanReversion": RSIStrategy,
}


# ==========================================
# SAVED STRATEGY HELPERS (List / Read / Save / Delete)
# ==========================================
def list_saved_strategy_files() -> List[str]:
    if not os.path.exists(SAVED_STRATEGIES_DIR):
        return []
    return sorted([f for f in os.listdir(SAVED_STRATEGIES_DIR) if f.endswith(".py")])


def save_uploaded_strategy(filename: str, content_bytes: bytes) -> str:
    safe_name = os.path.basename(filename)
    if not safe_name.endswith(".py"):
        safe_name += ".py"
    dest_path = os.path.join(SAVED_STRATEGIES_DIR, safe_name)
    with open(dest_path, "wb") as f:
        f.write(content_bytes)
    return safe_name


def read_saved_strategy_code(filename: str) -> str:
    safe_name = os.path.basename(filename)
    file_path = os.path.join(SAVED_STRATEGIES_DIR, safe_name)
    if not os.path.exists(file_path):
        return ""
    with open(file_path, "r", encoding="utf-8") as f:
        return f.read()


def save_strategy_code(filename: str, code_text: str) -> str:
    safe_name = os.path.basename(filename.strip())
    if not safe_name.endswith(".py"):
        safe_name += ".py"
    dest_path = os.path.join(SAVED_STRATEGIES_DIR, safe_name)
    with open(dest_path, "w", encoding="utf-8") as f:
        f.write(code_text)
    return safe_name


def delete_saved_strategy(filename: str) -> bool:
    safe_name = os.path.basename(filename)
    file_path = os.path.join(SAVED_STRATEGIES_DIR, safe_name)
    if os.path.exists(file_path):
        os.remove(file_path)
        mod_name = f"saved_strat_{os.path.splitext(safe_name)[0]}"
        if mod_name in sys.modules:
            del sys.modules[mod_name]
        return True
    return False


def load_strategies_from_saved_file(filename: str) -> Dict[str, type]:
    found = {}
    safe_name = os.path.basename(filename)
    file_path = os.path.join(SAVED_STRATEGIES_DIR, safe_name)
    if not os.path.exists(file_path):
        return found

    mod_name = f"saved_strat_{os.path.splitext(safe_name)[0]}"
    if mod_name in sys.modules:
        del sys.modules[mod_name]

    spec = importlib.util.spec_from_file_location(mod_name, file_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)

    for name, obj in inspect.getmembers(module, inspect.isclass):
        if (
            issubclass(obj, bt.Strategy)
            and obj is not bt.Strategy
            and obj.__module__ == mod_name
        ):
            found[f"{os.path.splitext(safe_name)[0]}:{name}"] = obj
    return found


# ==========================================
# CUSTOM TIMEFRAME RESAMPLING HELPERS
# ==========================================
def resample_ohlcv(df: pd.DataFrame, target_interval: str) -> pd.DataFrame:
    """Resamples a base OHLCV DataFrame into any custom timeframe (e.g. '3m', '45m', '4h', '2d')."""
    match = re.match(r"^(\d+)(m|h|d|wk|mo)$", target_interval.lower())
    if not match:
        return df

    num, unit = int(match.group(1)), match.group(2)
    unit_map = {
        "m": "min",
        "h": "h",
        "d": "D",
        "wk": "W",
        "mo": "ME",
    }
    rule = f"{num}{unit_map[unit]}"

    agg_dict = {
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
    }
    if "Volume" in df.columns:
        agg_dict["Volume"] = "sum"
    if "Adj Close" in df.columns:
        agg_dict["Adj Close"] = "last"

    resampled = df.resample(rule).agg(agg_dict).dropna(subset=["Open", "High", "Low", "Close"])
    return resampled


def get_base_yf_interval(target_interval: str) -> tuple[str, bool]:
    """
    Returns (yfinance_interval, needs_resampling).
    Maps unsupported custom intervals to the finest supported yfinance base interval.
    """
    native_yf = {"1m", "2m", "5m", "15m", "30m", "60m", "90m", "1h", "1d", "5d", "1wk", "1mo", "3mo"}
    t = target_interval.lower()
    if t in native_yf:
        return t, False

    match = re.match(r"^(\d+)(m|h|d|wk|mo)$", t)
    if not match:
        raise ValueError(
            f"Invalid custom timeframe format: '{target_interval}'. Use like 3m, 10m, 45m, 2h, 4h, 2d."
        )

    num, unit = int(match.group(1)), match.group(2)
    if unit == "m":
        if num % 15 == 0:
            return "15m", True
        elif num % 5 == 0:
            return "5m", True
        else:
            return "1m", True
    elif unit == "h":
        return "1h", True
    elif unit in ("d", "wk", "mo"):
        return "1d", True
    return "1d", False


# ==========================================
# RISK & TRADE-LOGGING WRAPPER (Long + Short)
# ==========================================
def wrap_strategy_with_risk_and_logging(
    base_cls: type,
    sl_mode: str,
    sl_value: float,
    tp_mode: str,
    tp_value: float,
    trade_log_store: List[Dict[str, Any]],
    initial_cash: float,
) -> type:
    """
    Accurately logs BOTH Long (BUY) and Short (SELL) trades with exact
    entry/exit dates, prices, position type, stock return %, and capital return %.
    """
    class RiskManagedStrategy(base_cls):
        def __init__(self):
            super().__init__()
            self._log_open_dt = None
            self._log_open_price = None
            self._log_open_size = 0
            self._log_direction = None   # "BUY (Long)" or "SELL (Short)"
            self._log_exit_reason = "Strategy Signal"

        def next(self):
            if self.position and self._log_open_price is not None:
                current_price = self.data.close[0]
                size = abs(self.position.size)
                is_long = self.position.size > 0
                price_diff = (current_price - self._log_open_price) if is_long else (self._log_open_price - current_price)
                unrealized_pnl = price_diff * size
                pct_change = (price_diff / self._log_open_price) * 100.0

                hit_sl = (
                    (sl_mode == "Percent" and sl_value > 0 and pct_change <= -sl_value)
                    or (sl_mode == "Amount" and sl_value > 0 and unrealized_pnl <= -sl_value)
                )
                hit_tp = (
                    (tp_mode == "Percent" and tp_value > 0 and pct_change >= tp_value)
                    or (tp_mode == "Amount" and tp_value > 0 and unrealized_pnl >= tp_value)
                )

                if hit_sl:
                    self._log_exit_reason = "Stop Loss"
                    self.close()
                    return
                if hit_tp:
                    self._log_exit_reason = "Take Profit"
                    self.close()
                    return

            self._log_exit_reason = "Strategy Signal"
            super().next()

        def notify_order(self, order):
            if order.status == order.Completed:
                dt_str = self.data.datetime.datetime(0).strftime("%Y-%m-%d %H:%M")
                exec_price = round(float(order.executed.price), 2)
                exec_size = abs(order.executed.size)

                # Case 1: Opening a NEW position (Long via Buy or Short via Sell)
                if self._log_open_price is None:
                    self._log_open_dt = dt_str
                    self._log_open_price = exec_price
                    self._log_open_size = exec_size
                    self._log_direction = "BUY (Long)" if order.isbuy() else "SELL (Short)"

                # Case 2: Closing the EXISTING position
                else:
                    is_long = self._log_direction == "BUY (Long)"
                    if is_long:
                        gross_pnl = (exec_price - self._log_open_price) * self._log_open_size
                        stock_ret_pct = ((exec_price - self._log_open_price) / self._log_open_price) * 100.0
                    else:
                        gross_pnl = (self._log_open_price - exec_price) * self._log_open_size
                        stock_ret_pct = ((self._log_open_price - exec_price) / self._log_open_price) * 100.0

                    capital_ret_pct = (gross_pnl / initial_cash) * 100.0 if initial_cash > 0 else 0.0
                    reason = getattr(self, "_last_exit_reason", self._log_exit_reason)

                    trade_log_store.append({
                        "Position Type": self._log_direction,
                        "Entry Date/Time": self._log_open_dt,
                        "Entry Price": self._log_open_price,
                        "Exit Date/Time": dt_str,
                        "Exit Price": exec_price,
                        "Qty": int(self._log_open_size),
                        "Exit Reason": reason,
                        "P&L": round(float(gross_pnl), 2),
                        "Return % (Stock)": round(float(stock_ret_pct), 2),
                        "Return % (Capital)": round(float(capital_ret_pct), 2),
                    })

                    # Reset for next trade
                    self._log_open_dt = None
                    self._log_open_price = None
                    self._log_open_size = 0
                    self._log_direction = None
                    self._log_exit_reason = "Strategy Signal"

            if hasattr(super(), "notify_order"):
                super().notify_order(order)

    return RiskManagedStrategy


# ==========================================
# AGENT 1: DATA FETCHER (with Custom Timeframe + Raw Prices)
# ==========================================
def data_fetcher_agent(state: AgentState) -> Dict[str, Any]:
    ticker = state["ticker"]
    interval = state.get("interval", "1d")
    base_interval, needs_resample = get_base_yf_interval(interval)

    df = yf.download(
        ticker,
        start=state["start_date"],
        end=state["end_date"],
        interval=base_interval,
        auto_adjust=False,       # Matches TradingView's raw NSE prices
        multi_level_index=False,
        progress=False,
    )
    df.dropna(inplace=True)
    if df.empty:
        raise ValueError(
            f"No data returned for '{ticker}' at timeframe '{interval}' (base '{base_interval}')."
        )

    if df.index.tz is not None:
        df.index = df.index.tz_localize(None)

    if needs_resample:
        df = resample_ohlcv(df, interval)
        if df.empty:
            raise ValueError(f"No candles formed after resampling '{ticker}' to '{interval}'.")

    filename = f"{ticker.replace('.', '_')}_{interval}_data.csv"
    df.to_csv(filename)
    return {"data_file": filename}


# ==========================================
# AGENT 2: BACKTESTER (No Buy & Hold + Custom Timeframe)
# ==========================================
def backtester_agent(state: AgentState) -> Dict[str, Any]:
    df = pd.read_csv(state["data_file"], index_col=0, parse_dates=True)
    initial_cash = float(state["initial_cash"])
    commission = float(state["commission_pct"]) / 100.0
    sl_mode = state["sl_mode"]
    sl_value = float(state["sl_value"])
    tp_mode = state["tp_mode"]
    tp_value = float(state["tp_value"])
    interval = state.get("interval", "1d")

    results = []
    all_trade_logs: Dict[str, List[Dict[str, Any]]] = {}
    equity_df = pd.DataFrame(index=df.index)

    active_strategies: Dict[str, type] = {}
    for item in state["strategies_to_run"]:
        if item.startswith("file:"):
            fname = item.replace("file:", "", 1)
            active_strategies.update(load_strategies_from_saved_file(fname))
        elif item in BUILTIN_STRATEGIES:
            active_strategies[item] = BUILTIN_STRATEGIES[item]

    if not active_strategies:
        raise ValueError("No valid strategies selected or found.")

    tf_map = {
        "5m": (bt.TimeFrame.Minutes, 5),
        "15m": (bt.TimeFrame.Minutes, 15),
        "30m": (bt.TimeFrame.Minutes, 30),
        "1h": (bt.TimeFrame.Minutes, 60),
        "1d": (bt.TimeFrame.Days, 1),
        "1wk": (bt.TimeFrame.Weeks, 1),
        "1mo": (bt.TimeFrame.Months, 1),
    }
    if interval in tf_map:
        bt_tf, bt_comp = tf_map[interval]
    else:
        m = re.match(r"^(\d+)(m|h|d|wk|mo)$", interval.lower())
        if m:
            n, u = int(m.group(1)), m.group(2)
            if u == "m":
                bt_tf, bt_comp = bt.TimeFrame.Minutes, n
            elif u == "h":
                bt_tf, bt_comp = bt.TimeFrame.Minutes, n * 60
            elif u == "d":
                bt_tf, bt_comp = bt.TimeFrame.Days, n
            elif u == "wk":
                bt_tf, bt_comp = bt.TimeFrame.Weeks, n
            else:
                bt_tf, bt_comp = bt.TimeFrame.Months, n
        else:
            bt_tf, bt_comp = bt.TimeFrame.Days, 1

    for strat_name, strat_class in active_strategies.items():
        trade_store: List[Dict[str, Any]] = []
        wrapped_cls = wrap_strategy_with_risk_and_logging(
            strat_class, sl_mode, sl_value, tp_mode, tp_value, trade_store, initial_cash
        )

        cerebro = bt.Cerebro()
        cerebro.addstrategy(wrapped_cls)
        cerebro.adddata(bt.feeds.PandasData(dataname=df, timeframe=bt_tf, compression=bt_comp))
        cerebro.broker.setcash(initial_cash)
        cerebro.broker.setcommission(commission=commission)
        cerebro.addsizer(bt.sizers.PercentSizer, percents=95)

        cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
        cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", riskfreerate=0.06)
        cerebro.addanalyzer(bt.analyzers.TimeReturn, _name="timereturn")

        run_result = cerebro.run()
        strat = run_result[0]
        end_val = cerebro.broker.getvalue()

        dd = strat.analyzers.drawdown.get_analysis().max.drawdown
        sharpe = strat.analyzers.sharpe.get_analysis().get("sharperatio")

        returns_dict = strat.analyzers.timereturn.get_analysis()
        ret_series = pd.Series(returns_dict)
        equity_df[strat_name] = (1 + ret_series).cumprod() * initial_cash

        all_trade_logs[strat_name] = trade_store
        results.append({
            "Ticker": state["ticker"],
            "Strategy": strat_name,
            "Starting_Cash": initial_cash,
            "Ending_Value": round(end_val, 2),
            "Total_Return_Pct": round(((end_val - initial_cash) / initial_cash) * 100, 2),
            "Max_Drawdown_Pct": round(dd, 2) if dd else 0.0,
            "Sharpe_Ratio": round(sharpe, 2) if sharpe is not None else 0.0,
            "Total_Trades": len(trade_store),
        })

    eq_file = f"{state['ticker'].replace('.', '_')}_{interval}_equity_curves.csv"
    equity_df.ffill(inplace=True)
    equity_df.to_csv(eq_file)

    return {
        "backtest_results": results,
        "trade_logs": all_trade_logs,
        "equity_curves_file": eq_file,
    }


# ==========================================
# AGENT 3: REPORTING & DASHBOARD
# ==========================================
def reporting_agent(state: AgentState) -> Dict[str, Any]:
    ticker = state["ticker"].replace(".", "_")
    interval = state.get("interval", "1d")
    results_df = pd.DataFrame(state["backtest_results"])
    equity_df = pd.read_csv(state["equity_curves_file"], index_col=0, parse_dates=True)

    excel_path = f"{ticker}_{interval}_Backtest_Report.xlsx"
    with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
        results_df.to_excel(writer, sheet_name="Summary", index=False)
        equity_df.reset_index().rename(columns={"index": "Date"}).to_excel(
            writer, sheet_name="Equity_Curves", index=False
        )
        all_rows = []
        for sname, tlist in state["trade_logs"].items():
            for t in tlist:
                row = {"Ticker": state["ticker"], "Strategy": sname}
                row.update(t)
                all_rows.append(row)
        if all_rows:
            pd.DataFrame(all_rows).to_excel(writer, sheet_name="Trade_Logs", index=False)

    wb = openpyxl.load_workbook(excel_path)
    ws_sum = wb["Summary"]
    ws_eq = wb["Equity_Curves"]

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for cell in ws_sum[1]:
        cell.fill = header_fill
        cell.font = header_font

    if len(results_df) > 0:
        bar_chart = BarChart()
        bar_chart.title = f"{state['ticker']} ({interval}) - Total Return (%)"
        bar_chart.add_data(
            Reference(ws_sum, min_col=5, min_row=1, max_row=len(results_df) + 1),
            titles_from_data=True,
        )
        bar_chart.set_categories(
            Reference(ws_sum, min_col=2, min_row=2, max_row=len(results_df) + 1)
        )
        ws_sum.add_chart(bar_chart, "A8")

    if len(equity_df.columns) > 0:
        line_chart = LineChart()
        line_chart.title = f"{state['ticker']} ({interval}) - Equity Curves"
        line_chart.add_data(
            Reference(ws_eq, min_col=2, max_col=len(equity_df.columns) + 1, min_row=1, max_row=len(equity_df) + 1),
            titles_from_data=True,
        )
        ws_sum.add_chart(line_chart, "J8")
    wb.save(excel_path)

    dashboard_path = f"{ticker}_{interval}_Dashboard.html"
    fig = go.Figure()
    for col in equity_df.columns:
        fig.add_trace(go.Scatter(x=equity_df.index, y=equity_df[col], mode="lines", name=col))
    fig.update_layout(
        title=f"{state['ticker']} ({interval}) Strategy Comparison",
        xaxis_title="Date",
        yaxis_title="Portfolio Value",
        template="plotly_dark",
        hovermode="x unified",
    )
    fig.write_html(dashboard_path)

    best_strat = results_df.sort_values(by="Total_Return_Pct", ascending=False).iloc[0]
    summary = (
        f"Backtest complete for {state['ticker']} [{interval}]. Best strategy: "
        f"{best_strat['Strategy']} ({best_strat['Total_Return_Pct']}% return, "
        f"{best_strat['Max_Drawdown_Pct']}% max drawdown)."
    )

    return {
        "excel_report_path": excel_path,
        "dashboard_path": dashboard_path,
        "summary_text": summary,
    }


workflow = StateGraph(AgentState)
workflow.add_node("data_fetcher", data_fetcher_agent)
workflow.add_node("backtester", backtester_agent)
workflow.add_node("reporter", reporting_agent)

workflow.set_entry_point("data_fetcher")
workflow.add_edge("data_fetcher", "backtester")
workflow.add_edge("backtester", "reporter")
workflow.add_edge("reporter", END)

app = workflow.compile()
