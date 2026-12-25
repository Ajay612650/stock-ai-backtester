import io
import ast
import requests
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from datetime import date, timedelta

from multi_agent_backtester import (
    app as backtest_pipeline,
    list_saved_strategy_files,
    save_uploaded_strategy,
    read_saved_strategy_code,
    save_strategy_code,
    delete_saved_strategy,
)

st.set_page_config(page_title="3-Agent Stock Backtester", page_icon="📈", layout="wide")

st.title("📈 3-Agent Multi-Stock Strategy Backtester")

NSE_INDEX_URLS = {
    "Nifty 50 (NSE)": "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv",
    "Nifty 100 (NSE)": "https://www.niftyindices.com/IndexConstituent/ind_nifty100list.csv",
    "Nifty 200 (NSE)": "https://www.niftyindices.com/IndexConstituent/ind_nifty200list.csv",
}

FALLBACK_NIFTY50 = [
    "ADANIENT.NS", "ADANIPORTS.NS", "APOLLOHOSP.NS", "ASIANPAINT.NS", "AXISBANK.NS",
    "BAJAJ-AUTO.NS", "BAJFINANCE.NS", "BAJAJFINSV.NS", "BEL.NS", "BHARTIARTL.NS",
    "BSE.NS", "CIPLA.NS", "COALINDIA.NS", "DRREDDY.NS", "EICHERMOT.NS",
    "ETERNAL.NS", "GRASIM.NS", "HCLTECH.NS", "HDFCBANK.NS", "HDFCLIFE.NS",
    "HINDALCO.NS", "HINDUNILVR.NS", "ICICIBANK.NS", "INDIGO.NS", "INFY.NS",
    "ITC.NS", "JIOFIN.NS", "JSWSTEEL.NS", "KOTAKBANK.NS", "LT.NS",
    "M&M.NS", "MARUTI.NS", "MAXHEALTH.NS", "NESTLEIND.NS", "NTPC.NS",
    "ONGC.NS", "POWERGRID.NS", "RELIANCE.NS", "SBILIFE.NS", "SBIN.NS",
    "SHRIRAMFIN.NS", "SUNPHARMA.NS", "TATACONSUM.NS", "TATASTEEL.NS", "TCS.NS",
    "TECHM.NS", "TITAN.NS", "TMPV.NS", "TRENT.NS", "ULTRACEMCO.NS",
]

US_POPULAR = ["AAPL", "MSFT", "NVDA", "TSLA", "AMZN", "GOOGL", "META"]

TIMEFRAMES = {
    "Daily (1d)": "1d",
    "Weekly (1wk)": "1wk",
    "Monthly (1mo)": "1mo",
    "1 Hour (1h) - Max 2 yrs": "1h",
    "15 Min (15m) - Max 60 days": "15m",
    "5 Min (5m) - Max 60 days": "5m",
    "Custom Timeframe...": "custom",
}

STARTER_TEMPLATE = """import backtrader as bt


class MyCustomStrategy(bt.Strategy):
    params = (('fast', 10), ('slow', 30),)

    def __init__(self):
        self.crossover = bt.indicators.CrossOver(
            bt.indicators.SMA(period=self.params.fast),
            bt.indicators.SMA(period=self.params.slow),
        )

    def next(self):
        if not self.position and self.crossover > 0:
            self.buy()
        elif self.position and self.crossover < 0:
            self.sell()
"""


@st.cache_data(ttl=86400)
def fetch_nse_index_symbols(index_label: str):
    url = NSE_INDEX_URLS.get(index_label)
    if not url:
        return FALLBACK_NIFTY50
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        resp = requests.get(url, headers=headers, timeout=10)
        resp.raise_for_status()
        df = pd.read_csv(io.StringIO(resp.text))
        symbols = sorted([f"{s.strip()}.NS" for s in df["Symbol"].dropna().unique()])
        return symbols if symbols else FALLBACK_NIFTY50
    except Exception:
        return FALLBACK_NIFTY50


with st.sidebar:
    st.header("1. Stock, Index & Timeframe")

    index_group = st.selectbox(
        "Choose Index / Market",
        ["Nifty 50 (NSE)", "Nifty 100 (NSE)", "Nifty 200 (NSE)", "US Popular", "Custom Ticker(s)"],
    )

    selected_tickers = []
    if index_group in NSE_INDEX_URLS:
        stock_list = fetch_nse_index_symbols(index_group)
        select_all = st.checkbox(f"Select ALL {len(stock_list)} stocks in {index_group}", value=False)
        if select_all:
            selected_tickers = stock_list
            st.caption(f"✅ All **{len(selected_tickers)}** stocks selected.")
        else:
            selected_tickers = st.multiselect(
                f"Select Stock(s) ({len(stock_list)} available)",
                options=stock_list,
                default=[stock_list[0]] if stock_list else [],
            )
    elif index_group == "US Popular":
        select_all_us = st.checkbox(f"Select ALL {len(US_POPULAR)} US stocks", value=False)
        if select_all_us:
            selected_tickers = US_POPULAR
        else:
            selected_tickers = st.multiselect(
                "Select US Stock(s)", options=US_POPULAR, default=["AAPL"]
            )
    else:
        raw_tickers = st.text_input(
            "Enter Yahoo Finance Ticker(s) separated by comma",
            value="RELIANCE.NS, TATASTEEL.NS",
            help="Add .NS for NSE or .BO for BSE (e.g. TATASTEEL.NS, RELIANCE.NS).",
        )
        selected_tickers = [t.strip().upper() for t in raw_tickers.split(",") if t.strip()]

    tf_label = st.selectbox("Timeframe (Candle Interval)", list(TIMEFRAMES.keys()), index=0)
    interval = TIMEFRAMES[tf_label]

    if interval == "custom":
        col_n, col_u = st.columns(2)
        with col_n:
            tf_num = st.number_input("Value", min_value=1, max_value=120, value=4, step=1)
        with col_u:
            tf_unit = st.selectbox(
                "Unit",
                ["m", "h", "d", "wk", "mo"],
                index=1,
                format_func=lambda x: {
                    "m": "Minutes",
                    "h": "Hours",
                    "d": "Days",
                    "wk": "Weeks",
                    "mo": "Months",
                }[x],
            )
        interval = f"{int(tf_num)}{tf_unit}"
        st.caption(f"⏱️ Using custom timeframe: **`{interval}`**")

    if interval.endswith("m") and interval != "1mo":
        default_start = date.today() - timedelta(
            days=5 if interval in ("1m", "2m", "3m", "4m", "6m", "7m") else 55
        )
        st.caption("ℹ️ Yahoo Finance typically limits 1m history to ~7 days and 5m/15m history to ~60 days.")
    elif interval.endswith("h"):
        default_start = date.today() - timedelta(days=365)
        st.caption("ℹ️ Yahoo Finance typically limits hourly history to ~730 days.")
    else:
        default_start = date.today() - timedelta(days=3 * 365)

    start_date = st.date_input("Start Date", value=default_start)
    end_date = st.date_input("End Date", value=date.today())

    st.divider()
    st.header("2. Capital & Risk Rules")
    initial_cash = st.number_input("Initial Capital", min_value=1000.0, value=100000.0, step=10000.0)
    commission_pct = st.number_input("Commission (%)", min_value=0.0, max_value=2.0, value=0.1, step=0.05)

    sl_mode = st.selectbox("Stop Loss Type", ["None", "Percent", "Amount"])
    sl_value = st.number_input(
        f"Stop Loss ({'%' if sl_mode == 'Percent' else 'Amount'})",
        min_value=0.0, value=2.0 if sl_mode == "Percent" else 2000.0,
        disabled=(sl_mode == "None")
    )

    tp_mode = st.selectbox("Take Profit Type", ["None", "Percent", "Amount"])
    tp_value = st.number_input(
        f"Take Profit ({'%' if tp_mode == 'Percent' else 'Amount'})",
        min_value=0.0, value=5.0 if tp_mode == "Percent" else 5000.0,
        disabled=(tp_mode == "None")
    )

    st.divider()
    st.header("3. Strategies Library")

    uploaded_file = st.file_uploader("Upload & Save New Strategy (.py)", type=["py"])
    if uploaded_file is not None:
        if st.button("💾 Save Strategy to Library", width="stretch"):
            saved_name = save_uploaded_strategy(uploaded_file.name, uploaded_file.getvalue())
            st.success(f"Saved '{saved_name}' to library!")
            st.rerun()

    saved_files = list_saved_strategy_files()

    if saved_files:
        with st.expander("🗑️ Manage / Remove Saved Strategies"):
            to_delete = st.selectbox(
                "Choose strategy to remove",
                options=saved_files,
                key="sidebar_delete_select",
            )
            if st.button("🗑️ Delete Selected Strategy", width="stretch"):
                if delete_saved_strategy(to_delete):
                    st.success(f"Removed '{to_delete}'.")
                    st.rerun()

    strategy_options = ["SMA_Crossover", "RSI_MeanReversion"] + [f"file:{f}" for f in saved_files]

    selected_strategies = st.multiselect(
        "Select Strategies to Backtest",
        options=strategy_options,
        default=["SMA_Crossover", "RSI_MeanReversion"],
        format_func=lambda x: f"📄 {x.replace('file:', '')} (Saved)" if x.startswith("file:") else x,
    )

    run_btn = st.button("🚀 Run 3-Agent Pipeline", type="primary", width="stretch")

if run_btn:
    if not selected_tickers:
        st.error("Please select at least one stock ticker.")
    elif not selected_strategies:
        st.error("Please select at least one strategy.")
    elif start_date >= end_date:
        st.error("Start date must be before end date.")
    else:
        combined_results = []
        combined_trades_rows = []
        per_stock_data = {}
        failed_tickers = []

        progress = st.progress(0, text="Starting multi-stock backtest...")
        total = len(selected_tickers)

        for idx, tkr in enumerate(selected_tickers):
            progress.progress(
                idx / total,
                text=f"Backtesting {tkr} ({idx + 1}/{total}) [{interval}]..."
            )
            initial_state = {
                "ticker": tkr,
                "start_date": start_date.strftime("%Y-%m-%d"),
                "end_date": end_date.strftime("%Y-%m-%d"),
                "interval": interval,
                "initial_cash": initial_cash,
                "commission_pct": commission_pct,
                "sl_mode": sl_mode,
                "sl_value": sl_value,
                "tp_mode": tp_mode,
                "tp_value": tp_value,
                "strategies_to_run": selected_strategies,
            }
            try:
                final_state = backtest_pipeline.invoke(initial_state)
                combined_results.extend(final_state["backtest_results"])

                for sname, tlist in final_state["trade_logs"].items():
                    for tr in tlist:
                        row = {"Ticker": tkr, "Strategy": sname}
                        row.update(tr)
                        combined_trades_rows.append(row)

                per_stock_data[tkr] = {
                    "trade_logs": final_state["trade_logs"],
                    "equity_df": pd.read_csv(
                        final_state["equity_curves_file"], index_col=0, parse_dates=True
                    ),
                    "price_df": pd.read_csv(
                        final_state["data_file"], index_col=0, parse_dates=True
                    ),
                }
            except Exception as e:
                failed_tickers.append(f"{tkr}: {e}")

        progress.progress(1.0, text="Done!")

        if not combined_results:
            st.error("All selected stocks failed to backtest.")
            if failed_tickers:
                with st.expander("See errors"):
                    for err in failed_tickers:
                        st.write(err)
        else:
            results_df = pd.DataFrame(combined_results).sort_values(
                by="Total_Return_Pct", ascending=False
            ).reset_index(drop=True)
            trades_df = pd.DataFrame(combined_trades_rows) if combined_trades_rows else pd.DataFrame()

            excel_buf = io.BytesIO()
            with pd.ExcelWriter(excel_buf, engine="openpyxl") as writer:
                results_df.to_excel(writer, sheet_name="Summary", index=False)
                if not trades_df.empty:
                    trades_df.to_excel(writer, sheet_name="Trade_Logs", index=False)
            excel_bytes = excel_buf.getvalue()

            st.session_state["batch_results_df"] = results_df
            st.session_state["batch_trades_df"] = trades_df
            st.session_state["batch_per_stock"] = per_stock_data
            st.session_state["batch_excel"] = excel_bytes
            st.session_state["batch_interval"] = interval
            st.session_state["batch_failed"] = failed_tickers

# ==========================================
# MAIN TABS (Strategy Editor is always accessible)
# ==========================================
tab_summary, tab_candle, tab_trades, tab_equity, tab_downloads, tab_editor = st.tabs([
    "📊 All Stocks Summary",
    "🕯️ Candlestick & Trades",
    "📋 Trade Log (Entry/Exit/P&L)",
    "📈 Equity Curves",
    "⬇️ Downloads",
    "🛠️ Strategy Editor",
])

if "batch_results_df" in st.session_state:
    results_df = st.session_state["batch_results_df"]
    trades_df = st.session_state["batch_trades_df"]
    per_stock_data = st.session_state["batch_per_stock"]
    interval = st.session_state["batch_interval"]
    failed_tickers = st.session_state["batch_failed"]

    with tab_summary:
        st.success(
            f"Completed backtest across **{len(per_stock_data)}** stock(s) [{interval}] "
            f"({len(results_df)} strategy runs, Buy & Hold excluded)."
        )
        if failed_tickers:
            with st.expander(f"⚠️ {len(failed_tickers)} stock(s) skipped"):
                for err in failed_tickers:
                    st.write(err)

        best_row = results_df.iloc[0]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Top Stock / Strategy", f"{best_row['Ticker']} · {best_row['Strategy']}")
        c2.metric("Top Return", f"{best_row['Total_Return_Pct']}%")
        c3.metric("Max Drawdown", f"{best_row['Max_Drawdown_Pct']}%")
        c4.metric("Total Trades", int(best_row["Total_Trades"]))

        st.dataframe(results_df, width="stretch", hide_index=True)

    with tab_candle:
        stock_keys = list(per_stock_data.keys())
        chosen_tkr = st.selectbox("Select Stock to Inspect", stock_keys, key="candle_stock")
        stock_info = per_stock_data[chosen_tkr]
        strat_choices = list(stock_info["trade_logs"].keys())

        if strat_choices:
            chosen_strat = st.selectbox("Select Strategy", strat_choices, key="candle_strat")
            tdf = pd.DataFrame(stock_info["trade_logs"][chosen_strat])
            price_df = stock_info["price_df"]

            candle_fig = go.Figure(data=[go.Candlestick(
                x=price_df.index,
                open=price_df["Open"],
                high=price_df["High"],
                low=price_df["Low"],
                close=price_df["Close"],
                name=chosen_tkr,
            )])

            if not tdf.empty:
                candle_fig.add_trace(go.Scatter(
                    x=pd.to_datetime(tdf["Entry Date/Time"]),
                    y=tdf["Entry Price"],
                    mode="markers",
                    marker=dict(symbol="triangle-up", size=12, color="lime"),
                    name="Entry",
                ))
                candle_fig.add_trace(go.Scatter(
                    x=pd.to_datetime(tdf["Exit Date/Time"]),
                    y=tdf["Exit Price"],
                    mode="markers",
                    marker=dict(symbol="triangle-down", size=12, color="red"),
                    name="Exit",
                ))

            candle_fig.update_layout(
                title=f"{chosen_tkr} ({interval}) Candlestick Chart with {chosen_strat} Trades",
                xaxis_title="Date / Time",
                yaxis_title="Price",
                xaxis_rangeslider_visible=False,
                height=520,
            )
            st.plotly_chart(candle_fig, width="stretch")

    with tab_trades:
        if not trades_df.empty:
            st.dataframe(trades_df, width="stretch", hide_index=True)
        else:
            st.info("No closed trades occurred for the selected stocks and date range.")

    with tab_equity:
        chosen_eq_tkr = st.selectbox("Select Stock Equity Curve", list(per_stock_data.keys()), key="eq_stock")
        equity_df = per_stock_data[chosen_eq_tkr]["equity_df"]
        fig = go.Figure()
        for col in equity_df.columns:
            fig.add_trace(go.Scatter(x=equity_df.index, y=equity_df[col], mode="lines", name=col))
        fig.update_layout(
            title=f"{chosen_eq_tkr} ({interval}) Portfolio Value Over Time",
            xaxis_title="Date / Time",
            yaxis_title="Portfolio Value",
            hovermode="x unified",
            height=450,
        )
        st.plotly_chart(fig, width="stretch")

    with tab_downloads:
        st.download_button(
            "📥 Download Combined Multi-Stock Excel Report (.xlsx)",
            data=st.session_state["batch_excel"],
            file_name=f"MultiStock_Backtest_Report_{interval}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
        )
else:
    for t in (tab_summary, tab_candle, tab_trades, tab_equity, tab_downloads):
        with t:
            st.info("Select your stock(s) and strategy in the sidebar, then click **Run 3-Agent Pipeline**.")

# ==========================================
# IN-APP STRATEGY CODE EDITOR TAB
# ==========================================
with tab_editor:
    st.subheader("🛠️ In-App Strategy Code Editor")
    st.caption(
        "Edit an existing saved strategy, create a brand-new `.py` strategy, "
        "check syntax before saving, or delete strategies from your library."
    )

    editor_options = ["➕ Create New Strategy..."] + list_saved_strategy_files()
    selected_to_edit = st.selectbox(
        "Choose a Saved Strategy to Edit (or Create New)",
        options=editor_options,
        key="editor_file_select",
    )

    if selected_to_edit == "➕ Create New Strategy...":
        default_filename = "my_new_strategy.py"
        initial_code = STARTER_TEMPLATE
    else:
        default_filename = selected_to_edit
        initial_code = read_saved_strategy_code(selected_to_edit)

    filename_input = st.text_input(
        "Filename (.py)",
        value=default_filename,
        key=f"editor_fname_{selected_to_edit}",
    )

    code_input = st.text_area(
        "Python Strategy Code",
        value=initial_code,
        height=420,
        key=f"editor_code_{selected_to_edit}",
    )

    col_save, col_del = st.columns([3, 1])

    with col_save:
        if st.button("💾 Save Changes", type="primary", width="stretch"):
            if not filename_input.strip():
                st.error("Please enter a valid filename.")
            else:
                try:
                    ast.parse(code_input)
                    saved_name = save_strategy_code(filename_input, code_input)
                    st.success(f"Saved '{saved_name}'! Select it in the sidebar to backtest.")
                    st.rerun()
                except SyntaxError as e:
                    st.error(f"Syntax error on line {e.lineno}: {e.msg}")

    with col_del:
        if selected_to_edit != "➕ Create New Strategy...":
            if st.button("🗑️ Delete File", width="stretch"):
                if delete_saved_strategy(selected_to_edit):
                    st.success(f"Deleted '{selected_to_edit}'.")
                    st.rerun()
