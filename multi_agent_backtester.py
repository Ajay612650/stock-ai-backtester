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
            self._log_exit_reason = "Strategy Signal
