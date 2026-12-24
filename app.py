import io
import requests
import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from datetime import date, timedelta

from multi_agent_backtester import (
    app as backtest_pipeline,
    list_saved_strategy_files,
    save_uploaded_strategy,
)

st.set_page_config(page_title="3-Agent Stock Backtester", page_icon="📈", layout="wide")

st.title("📈 3-Agent Stock Strategy Backtester")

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
}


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
        ["Nifty 50 (NSE)", "Nifty 100 (NSE)", "Nifty 200 (NSE)", "US Popular", "Custom Ticker"],
    )

    if index_group in NSE_INDEX_URLS:
        stock_list = fetch_nse_index_symbols(index_group)
        ticker = st.selectbox(f"Select Stock ({len(stock_list)} available)", stock_list)
    elif index_group == "US Popular":
        ticker = st.selectbox("Select US Stock", US_POPULAR)
    else:
        ticker = st.text_input(
            "Enter Yahoo Finance Ticker",
            value="TATASTEEL.NS",
            help="Add .NS for NSE or .BO for BSE (e.g. TATASTEEL.NS, RELIANCE.NS).",
        ).strip().upper()

    tf_label = st.selectbox("Timeframe (Candle Interval)", list(TIMEFRAMES.keys()), index=0)
    interval = TIMEFRAMES[tf_label]

    # Set smart default start date based on Yahoo Finance limits
    if interval in ("5m", "15m"):
        default_start = date.today() - timedelta(days=55)
        st.caption("ℹ️ Yahoo Finance typically limits 5m/15m history to the last ~60 days.")
    elif interval == "1h":
        default_start = date.today() - timedelta(days=365)
        st.caption("ℹ️ Yahoo Finance typically limits 1h history to the last ~730 days.")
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
    strategy_options = ["SMA_Crossover", "RSI_MeanReversion"] + [f"file:{f}" for f in saved_files]

    selected_strategies = st.multiselect(
        "Select Strategies to Backtest",
        options=strategy_options,
        default=["SMA_Crossover", "RSI_MeanReversion"],
        format_func=lambda x: f"📄 {x.replace('file:', '')} (Saved)" if x.startswith("file:") else x,
    )

    run_btn = st.button("🚀 Run 3-Agent Pipeline", type="primary", width="stretch")

if run_btn:
    if not ticker:
        st.error("Please select or enter a valid stock ticker.")
    elif not selected_strategies:
        st.error("Please select at least one strategy.")
    elif start_date >= end_date:
        st.error("Start date must be before end date.")
    else:
        with st.status("Running 3-Agent Pipeline...", expanded=True) as status:
            st.write(f"🤖 **Agent 1:** Fetching {ticker} ({interval}) market data...")
            st.write("⚙️ **Agent 2:** Backtesting with Stop Loss / Take Profit & logging trades...")
            st.write("📊 **Agent 3:** Generating Excel report & dashboard...")

            initial_state = {
                "ticker": ticker,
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
                status.update(label="Pipeline Complete!", state="complete", expanded=False)

                st.session_state["final_state"] = final_state
                st.session_state["results_df"] = pd.DataFrame(final_state["backtest_results"])
                st.session_state["equity_df"] = pd.read_csv(
                    final_state["equity_curves_file"], index_col=0, parse_dates=True
                )
                st.session_state["price_df"] = pd.read_csv(
                    final_state["data_file"], index_col=0, parse_dates=True
                )
            except Exception as e:
                status.update(label="Pipeline Failed", state="error")
                st.error(f"Error: {e}")

if "final_state" in st.session_state:
    final_state = st.session_state["final_state"]
    results_df = st.session_state["results_df"]
    equity_df = st.session_state["equity_df"]
    price_df = st.session_state["price_df"]
    trade_logs = final_state["trade_logs"]

    st.success(final_state["summary_text"])

    best_row = results_df.sort_values(by="Total_Return_Pct", ascending=False).iloc[0]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Best Strategy", best_row["Strategy"])
    c2.metric("Best Return", f"{best_row['Total_Return_Pct']}%")
    c3.metric("Max Drawdown", f"{best_row['Max_Drawdown_Pct']}%")
    c4.metric("Total Trades", int(best_row["Total_Trades"]))

    tab1, tab2, tab3, tab4, tab5 = st.tabs([
        "🕯️ Candlestick & Trades",
        "📋 Trade Log (Entry/Exit/P&L)",
        "📈 Equity Curves",
        "📊 Summary Table",
        "⬇️ Downloads",
    ])

    with tab1:
        strat_choices = list(trade_logs.keys())
        if strat_choices:
            chosen_strat = st.selectbox("Select Strategy to Plot on Candlestick Chart", strat_choices)
            tdf = pd.DataFrame(trade_logs[chosen_strat])

            candle_fig = go.Figure(data=[go.Candlestick(
                x=price_df.index,
                open=price_df["Open"],
                high=price_df["High"],
                low=price_df["Low"],
                close=price_df["Close"],
                name=final_state["ticker"],
            )])

            if not tdf.empty:
                entry_dates = pd.to_datetime(tdf["Entry Date/Time"])
                exit_dates = pd.to_datetime(tdf["Exit Date/Time"])

                candle_fig.add_trace(go.Scatter(
                    x=entry_dates,
                    y=tdf["Entry Price"],
                    mode="markers",
                    marker=dict(symbol="triangle-up", size=12, color="lime"),
                    name="Buy (Entry)",
                ))
                candle_fig.add_trace(go.Scatter(
                    x=exit_dates,
                    y=tdf["Exit Price"],
                    mode="markers",
                    marker=dict(symbol="triangle-down", size=12, color="red"),
                    name="Sell (Exit)",
                ))

            candle_fig.update_layout(
                title=f"{final_state['ticker']} ({final_state.get('interval', '1d')}) Candlestick Chart with {chosen_strat} Trades",
                xaxis_title="Date / Time",
                yaxis_title="Price",
                xaxis_rangeslider_visible=False,
                height=520,
            )
            st.plotly_chart(candle_fig, width="stretch")
        else:
            st.info("No strategy trades to display.")

    with tab2:
        if trade_logs:
            chosen_log = st.selectbox("Select Strategy Trade Log", list(trade_logs.keys()), key="log_select")
            trades_list = trade_logs[chosen_log]
            if trades_list:
                log_df = pd.DataFrame(trades_list)
                st.dataframe(log_df, width="stretch", hide_index=True)
            else:
                st.info(f"No closed trades occurred for {chosen_log} in this date range.")
        else:
            st.info("No trade logs available.")

    with tab3:
        fig = go.Figure()
        for col in equity_df.columns:
            fig.add_trace(go.Scatter(x=equity_df.index, y=equity_df[col], mode="lines", name=col))
        fig.update_layout(
            title=f"{final_state['ticker']} ({final_state.get('interval', '1d')}) Portfolio Value Over Time",
            xaxis_title="Date / Time",
            yaxis_title="Portfolio Value",
            hovermode="x unified",
            height=450,
        )
        st.plotly_chart(fig, width="stretch")

    with tab4:
        st.dataframe(results_df, width="stretch", hide_index=True)

    with tab5:
        d1, d2 = st.columns(2)
        with open(final_state["excel_report_path"], "rb") as f:
            d1.download_button(
                "📥 Download Excel Report (.xlsx)",
                data=f.read(),
                file_name=final_state["excel_report_path"],
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
            )
        with open(final_state["dashboard_path"], "rb") as f:
            d2.download_button(
                "📥 Download HTML Dashboard (.html)",
                data=f.read(),
                file_name=final_state["dashboard_path"],
                mime="text/html",
                width="stretch",
            )
