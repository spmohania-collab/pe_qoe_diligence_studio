import io
import os
import sqlite3
import zipfile
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from warehouse import DB_PATH, build_warehouse

APP_DIR = os.path.dirname(os.path.abspath(__file__))

QOE_BRIDGE_SQL = """
WITH filtered_gl AS (
    SELECT
        f.posting_month,
        f.fiscal_year,
        f.account_id,
        a.account_name,
        a.account_type,
        a.ebitda_classification,
        a.qoe_bucket,
        f.amount
    FROM fct_gl_entries f
    JOIN dim_gl_accounts a ON f.account_id = a.account_id
    WHERE f.posting_month BETWEEN ? AND ?
)
SELECT
    SUM(CASE WHEN ebitda_classification IN ('Operating', 'One-Time Spike', 'Non-Operating') THEN amount ELSE 0 END) AS reported_ebitda,
    -SUM(CASE WHEN ebitda_classification = 'One-Time Spike' THEN amount ELSE 0 END) AS adj_onetime_revenue_spike,
    -SUM(CASE WHEN ebitda_classification = 'Non-Operating' THEN amount ELSE 0 END) AS adj_non_operating_expense,
    SUM(CASE WHEN ebitda_classification = 'Cutoff' THEN amount ELSE 0 END) AS adj_deferred_rev_cutoff,
    SUM(CASE WHEN account_id = '4000' THEN amount ELSE 0 END) AS recurring_revenue,
    SUM(CASE WHEN account_type = 'Revenue' AND ebitda_classification != 'Cutoff' THEN amount ELSE 0 END) AS reported_revenue
FROM filtered_gl;
"""

QOE_MONTHLY_SQL = """
SELECT
    f.posting_month,
    SUM(CASE WHEN a.ebitda_classification IN ('Operating', 'One-Time Spike', 'Non-Operating') THEN f.amount ELSE 0 END) AS reported_ebitda,
    SUM(CASE WHEN a.ebitda_classification = 'Operating' THEN f.amount ELSE 0 END)
      + SUM(CASE WHEN a.ebitda_classification = 'Cutoff' THEN f.amount ELSE 0 END) AS adjusted_ebitda,
    SUM(CASE WHEN a.account_id = '4000' THEN f.amount ELSE 0 END) AS recurring_revenue
FROM fct_gl_entries f
JOIN dim_gl_accounts a ON f.account_id = a.account_id
WHERE f.posting_month BETWEEN ? AND ?
GROUP BY f.posting_month
ORDER BY f.posting_month;
"""

NDR_COHORT_SQL = """
WITH cohort_base AS (
    SELECT
        cohort_month,
        COUNT(DISTINCT customer_id) AS initial_logos,
        SUM(new_arr) AS initial_arr
    FROM fct_arr_cohorts
    WHERE activity_month = cohort_month
    GROUP BY cohort_month
),
latest_month AS (
    SELECT MAX(activity_month) AS max_m
    FROM fct_arr_cohorts
    WHERE activity_month <= ?
),
cohort_latest AS (
    SELECT
        c.cohort_month,
        SUM(c.is_active_logo) AS active_logos,
        SUM(c.ending_arr) AS ending_arr
    FROM fct_arr_cohorts c
    CROSS JOIN latest_month lm
    WHERE c.activity_month = lm.max_m
    GROUP BY c.cohort_month
),
cohort_flows AS (
    SELECT
        cohort_month,
        SUM(expansion_arr) AS total_expansion_arr,
        SUM(contraction_arr) AS total_contraction_arr,
        SUM(churned_arr) AS total_churned_arr
    FROM fct_arr_cohorts
    WHERE activity_month <= ?
    GROUP BY cohort_month
)
SELECT
    b.cohort_month,
    b.initial_logos,
    COALESCE(l.active_logos, 0) AS active_logos,
    ROUND(100.0 * COALESCE(l.active_logos, 0) / NULLIF(b.initial_logos, 0), 2) AS logo_retention_pct,
    ROUND(b.initial_arr, 2) AS initial_arr,
    ROUND(COALESCE(f.total_expansion_arr, 0), 2) AS expansion_arr,
    ROUND(COALESCE(f.total_contraction_arr, 0), 2) AS contraction_arr,
    ROUND(COALESCE(f.total_churned_arr, 0), 2) AS churned_arr,
    ROUND(COALESCE(l.ending_arr, 0), 2) AS ending_arr,
    ROUND(
        100.0 * MAX(b.initial_arr - COALESCE(f.total_contraction_arr, 0) - COALESCE(f.total_churned_arr, 0), 0)
        / NULLIF(b.initial_arr, 0),
        2
    ) AS gdr_pct,
    ROUND(100.0 * COALESCE(l.ending_arr, 0) / NULLIF(b.initial_arr, 0), 2) AS ndr_pct
FROM cohort_base b
LEFT JOIN cohort_latest l ON b.cohort_month = l.cohort_month
LEFT JOIN cohort_flows f ON b.cohort_month = f.cohort_month
ORDER BY b.cohort_month;
"""

CUSTOMER_CONCENTRATION_SQL = """
WITH cust_rev AS (
    SELECT
        c.customer_id,
        c.customer_name,
        c.industry,
        c.segment_tier,
        c.region,
        c.contract_term_months,
        SUM(f.amount) AS total_revenue,
        SUM(CASE WHEN f.account_id = '4000' THEN f.amount ELSE 0 END) AS recurring_revenue
    FROM fct_gl_entries f
    JOIN dim_customers c ON f.customer_id = c.customer_id
    WHERE f.posting_month BETWEEN ? AND ?
      AND f.amount > 0
    GROUP BY c.customer_id, c.customer_name, c.industry, c.segment_tier, c.region, c.contract_term_months
),
ranked AS (
    SELECT
        *,
        ROW_NUMBER() OVER (ORDER BY recurring_revenue DESC) AS rev_rank,
        SUM(recurring_revenue) OVER () AS total_recurring_pool
    FROM cust_rev
)
SELECT
    rev_rank,
    customer_id,
    customer_name,
    industry,
    segment_tier,
    region,
    contract_term_months,
    ROUND(recurring_revenue, 2) AS recurring_revenue,
    ROUND(total_revenue, 2) AS total_revenue,
    ROUND(100.0 * recurring_revenue / NULLIF(total_recurring_pool, 0), 2) AS revenue_share_pct,
    ROUND(
        100.0 * SUM(recurring_revenue) OVER (ORDER BY rev_rank ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
        / NULLIF(total_recurring_pool, 0),
        2
    ) AS cumulative_share_pct
FROM ranked
ORDER BY rev_rank;
"""


def get_conn():
    build_warehouse(DB_PATH, force_rebuild=False)
    return sqlite3.connect(DB_PATH)


def run_query(sql: str, params=()):
    conn = get_conn()
    try:
        return pd.read_sql_query(sql, conn, params=params)
    finally:
        conn.close()


def build_excel_databook(qoe_df, monthly_df, cohort_df, conc_df, gl_detail_df) -> bytes:
    """Build a multi-sheet Investment Committee Excel Databook."""
    buf = io.BytesIO()
    row = qoe_df.iloc[0]
    rep_ebitda = float(row["reported_ebitda"] or 0.0)
    adj_spike = float(row["adj_onetime_revenue_spike"] or 0.0)
    adj_nonop = float(row["adj_non_operating_expense"] or 0.0)
    adj_cutoff = float(row["adj_deferred_rev_cutoff"] or 0.0)
    adj_ebitda = rep_ebitda + adj_spike + adj_nonop + adj_cutoff

    top1 = float(conc_df.iloc[0]["revenue_share_pct"]) if len(conc_df) >= 1 else 0.0
    top5 = float(conc_df.iloc[:5]["revenue_share_pct"].sum()) if len(conc_df) >= 1 else 0.0
    top10 = float(conc_df.iloc[:10]["revenue_share_pct"].sum()) if len(conc_df) >= 1 else 0.0

    ic_summary = pd.DataFrame(
        [
            {"Metric": "Reported EBITDA ($)", "Value": round(rep_ebitda, 2)},
            {"Metric": "(-) One-Time Revenue Spikes ($)", "Value": round(adj_spike, 2)},
            {"Metric": "(+) Non-Operating Expense Add-Backs ($)", "Value": round(adj_nonop, 2)},
            {"Metric": "(+/-) Deferred Revenue Cutoff ($)", "Value": round(adj_cutoff, 2)},
            {"Metric": "Adjusted EBITDA ($)", "Value": round(adj_ebitda, 2)},
            {"Metric": "Weighted Ending ARR ($)", "Value": round(float(cohort_df["ending_arr"].sum()), 2)},
            {"Metric": "Mean Cohort NDR (%)", "Value": round(float(cohort_df["ndr_pct"].mean()), 2)},
            {"Metric": "Mean Cohort GDR (%)", "Value": round(float(cohort_df["gdr_pct"].mean()), 2)},
            {"Metric": "Top-1 Customer Share (%)", "Value": round(top1, 2)},
            {"Metric": "Top-5 Customers Share (%)", "Value": round(top5, 2)},
            {"Metric": "Top-10 Customers Share (%)", "Value": round(top10, 2)},
        ]
    )

    qoe_bridge_table = pd.DataFrame(
        [
            {"Bridge Line": "Reported EBITDA", "Amount ($)": round(rep_ebitda, 2), "Category": "Base"},
            {"Bridge Line": "One-Time Revenue Spikes", "Amount ($)": round(adj_spike, 2), "Category": "QoE Adjustment"},
            {"Bridge Line": "Non-Operating Expense Add-Backs", "Amount ($)": round(adj_nonop, 2), "Category": "QoE Adjustment"},
            {"Bridge Line": "Deferred Revenue Cutoff Normalization", "Amount ($)": round(adj_cutoff, 2), "Category": "QoE Adjustment"},
            {"Bridge Line": "Adjusted EBITDA", "Amount ($)": round(adj_ebitda, 2), "Category": "Normalized"},
        ]
    )

    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        ic_summary.to_excel(writer, sheet_name="1_IC_Executive_Summary", index=False)
        qoe_bridge_table.to_excel(writer, sheet_name="2_QoE_EBITDA_Bridge", index=False)
        monthly_df.to_excel(writer, sheet_name="3_Monthly_EBITDA", index=False)
        cohort_df.to_excel(writer, sheet_name="4_NDR_Cohort_Snowball", index=False)
        conc_df.to_excel(writer, sheet_name="5_Customer_Concentration", index=False)
        gl_detail_df.to_excel(writer, sheet_name="6_GL_Account_Summary", index=False)

    return buf.getvalue()


def build_powerbi_zip() -> bytes:
    """Export star-schema tables + Power BI relationship & DAX guide as a ZIP."""
    buf = io.BytesIO()
    tables = ["dim_customers", "dim_gl_accounts", "fct_gl_entries", "fct_arr_cohorts"]
    guide_md = """# Power BI Star-Schema Model Guide (`qoe_diligence.db`)

## 1. Relationships (Many-to-One, Single Direction)
- `fct_gl_entries[customer_id]` (*:1) -> `dim_customers[customer_id]`
- `fct_gl_entries[account_id]` (*:1) -> `dim_gl_accounts[account_id]`
- `fct_arr_cohorts[customer_id]` (*:1) -> `dim_customers[customer_id]`

## 2. Recommended DAX Measures
```dax
Reported EBITDA =
CALCULATE(
    SUM(fct_gl_entries[amount]),
    dim_gl_accounts[ebitda_classification] IN {"Operating", "One-Time Spike", "Non-Operating"}
)

QoE Adjustments =
CALCULATE(-SUM(fct_gl_entries[amount]), dim_gl_accounts[ebitda_classification] IN {"One-Time Spike", "Non-Operating"})
+ CALCULATE(SUM(fct_gl_entries[amount]), dim_gl_accounts[ebitda_classification] = "Cutoff")

Adjusted EBITDA = [Reported EBITDA] + [QoE Adjustments]

Ending ARR = SUM(fct_arr_cohorts[ending_arr])
```
"""
    conn = get_conn()
    try:
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for tbl in tables:
                df = pd.read_sql_query(f"SELECT * FROM {tbl}", conn)
                zf.writestr(f"{tbl}.csv", df.to_csv(index=False))
            zf.writestr("powerbi_star_schema_guide.md", guide_md)
    finally:
        conn.close()

    return buf.getvalue()


def main():
    st.set_page_config(
        page_title="PE QoE & SaaS Diligence Studio",
        page_icon="🏦",
        layout="wide",
    )

    st.title("Private Equity Quality of Earnings (QoE) & Diligence Studio")
    st.caption("SQLite Star-Schema Warehouse (`qoe_diligence.db`) • SQL EBITDA Bridge • 24-Month NDR Snowball • Concentration Red-Flags • IC & Power BI Exports")

    months_df = run_query("SELECT DISTINCT posting_month FROM fct_gl_entries ORDER BY posting_month;")
    all_months = months_df["posting_month"].tolist()

    with st.sidebar:
        st.header("Diligence Scope")
        preset = st.radio(
            "Analysis Window",
            ["Full 24 Months", "LTM (Last 12 Months)", "Custom Range"],
            index=0,
        )
        if preset == "Full 24 Months":
            start_m, end_m = all_months[0], all_months[-1]
        elif preset == "LTM (Last 12 Months)":
            start_m, end_m = all_months[-12], all_months[-1]
        else:
            start_m, end_m = st.select_slider(
                "Select Posting Months",
                options=all_months,
                value=(all_months[0], all_months[-1]),
            )

        st.info(f"Window: **{start_m}** to **{end_m}**")
        st.divider()
        st.subheader("Warehouse Tables")
        counts_df = run_query(
            """
            SELECT 'dim_customers' AS table_name, COUNT(*) AS rows FROM dim_customers
            UNION ALL SELECT 'dim_gl_accounts', COUNT(*) FROM dim_gl_accounts
            UNION ALL SELECT 'fct_gl_entries', COUNT(*) FROM fct_gl_entries
            UNION ALL SELECT 'fct_arr_cohorts', COUNT(*) FROM fct_arr_cohorts;
            """
        )
        st.dataframe(counts_df, use_container_width=True, hide_index=True)

        if st.button("Rebuild Synthetic Warehouse", use_container_width=True):
            build_warehouse(DB_PATH, force_rebuild=True)
            st.success("Rebuilt qoe_diligence.db!")
            st.rerun()

    qoe_df = run_query(QOE_BRIDGE_SQL, (start_m, end_m))
    monthly_df = run_query(QOE_MONTHLY_SQL, (start_m, end_m))
    cohort_df = run_query(NDR_COHORT_SQL, (end_m, end_m))
    conc_df = run_query(CUSTOMER_CONCENTRATION_SQL, (start_m, end_m))
    gl_detail_df = run_query(
        """
        SELECT
            a.account_id,
            a.account_name,
            a.account_type,
            a.ebitda_classification,
            a.qoe_bucket,
            ROUND(SUM(f.amount), 2) AS total_amount
        FROM fct_gl_entries f
        JOIN dim_gl_accounts a ON f.account_id = a.account_id
        WHERE f.posting_month BETWEEN ? AND ?
        GROUP BY a.account_id, a.account_name, a.account_type, a.ebitda_classification, a.qoe_bucket
        ORDER BY a.account_id;
        """,
        (start_m, end_m),
    )

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "1. Adjusted EBITDA & QoE Bridge (SQL)",
            "2. NDR Cohort Snowball (24 Months)",
            "3. Customer Concentration & Red-Flag Audit",
            "4. IC Excel Databook & Power BI Export",
        ]
    )

    # ---------- TAB 1: Adjusted EBITDA & QoE Bridge ----------
    with tab1:
        st.subheader("SQL-Driven Quality of Earnings (QoE) EBITDA Bridge")
        r = qoe_df.iloc[0]
        rep_ebitda = float(r["reported_ebitda"] or 0.0)
        adj_spike = float(r["adj_onetime_revenue_spike"] or 0.0)
        adj_nonop = float(r["adj_non_operating_expense"] or 0.0)
        adj_cutoff = float(r["adj_deferred_rev_cutoff"] or 0.0)
        total_adj = adj_spike + adj_nonop + adj_cutoff
        adj_ebitda = rep_ebitda + total_adj
        rep_rev = float(r["reported_revenue"] or 0.0)
        rec_rev = float(r["recurring_revenue"] or 0.0)
        adj_margin = (adj_ebitda / rec_rev * 100.0) if rec_rev else 0.0

        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Reported EBITDA", f"${rep_ebitda:,.0f}")
        k2.metric("Net QoE Adjustments", f"${total_adj:+,.0f}")
        k3.metric("Adjusted EBITDA", f"${adj_ebitda:,.0f}")
        k4.metric("Adj. EBITDA Margin (on Recurring Rev)", f"{adj_margin:.1f}%")

        c_left, c_right = st.columns(2)
        with c_left:
            fig_wf = go.Figure(
                go.Waterfall(
                    orientation="v",
                    measure=["absolute", "relative", "relative", "relative", "total"],
                    x=[
                        "Reported EBITDA",
                        "One-Time Rev Spikes",
                        "Non-Op Expense Add-Backs",
                        "Deferred Rev Cutoff",
                        "Adjusted EBITDA",
                    ],
                    y=[rep_ebitda, adj_spike, adj_nonop, adj_cutoff, adj_ebitda],
                    text=[
                        f"${rep_ebitda:,.0f}",
                        f"${adj_spike:+,.0f}",
                        f"${adj_nonop:+,.0f}",
                        f"${adj_cutoff:+,.0f}",
                        f"${adj_ebitda:,.0f}",
                    ],
                    textposition="outside",
                )
            )
            fig_wf.update_layout(title="Reported to Adjusted EBITDA Waterfall", showlegend=False)
            st.plotly_chart(fig_wf, use_container_width=True)

        with c_right:
            fig_m = px.line(
                monthly_df,
                x="posting_month",
                y=["reported_ebitda", "adjusted_ebitda"],
                markers=True,
                title="Monthly Reported vs. Adjusted EBITDA",
            )
            st.plotly_chart(fig_m, use_container_width=True)

        st.write("### GL Account-Level QoE Breakdown")
        st.dataframe(gl_detail_df, use_container_width=True, hide_index=True)

        with st.expander("View Underlying SQL Query (QoE Bridge)"):
            st.code(QOE_BRIDGE_SQL.strip(), language="sql")

    # ---------- TAB 2: NDR Cohort Snowball ----------
    with tab2:
        st.subheader("24-Month Net Dollar Retention (NDR) Cohort Snowball")

        total_init_arr = float(cohort_df["initial_arr"].sum())
        total_end_arr = float(cohort_df["ending_arr"].sum())
        total_exp = float(cohort_df["expansion_arr"].sum())
        total_con = float(cohort_df["contraction_arr"].sum())
        total_churn = float(cohort_df["churned_arr"].sum())
        weighted_ndr = (total_end_arr / total_init_arr * 100.0) if total_init_arr else 0.0
        weighted_gdr = (
            max(total_init_arr - total_con - total_churn, 0.0) / total_init_arr * 100.0
            if total_init_arr
            else 0.0
        )
        weighted_logo = (
            cohort_df["active_logos"].sum() / max(cohort_df["initial_logos"].sum(), 1) * 100.0
        )

        n1, n2, n3, n4 = st.columns(4)
        n1.metric("Ending ARR (Active Cohorts)", f"${total_end_arr:,.0f}")
        n2.metric("Weighted NDR", f"{weighted_ndr:.1f}%")
        n3.metric("Weighted GDR", f"{weighted_gdr:.1f}%")
        n4.metric("Logo Retention", f"{weighted_logo:.1f}%")

        # Cohort matrix heatmap (Cohort Month x Activity Month)
        matrix_df = run_query(
            """
            SELECT
                c.cohort_month,
                c.activity_month,
                ROUND(100.0 * SUM(c.ending_arr) / NULLIF(b.initial_arr, 0), 1) AS ndr_pct
            FROM fct_arr_cohorts c
            JOIN (
                SELECT cohort_month, SUM(new_arr) AS initial_arr
                FROM fct_arr_cohorts
                WHERE activity_month = cohort_month
                GROUP BY cohort_month
            ) b ON c.cohort_month = b.cohort_month
            WHERE c.activity_month <= ?
            GROUP BY c.cohort_month, c.activity_month, b.initial_arr
            ORDER BY c.cohort_month, c.activity_month;
            """,
            (end_m,),
        )
        pivot_ndr = matrix_df.pivot(index="cohort_month", columns="activity_month", values="ndr_pct")
        fig_heat = px.imshow(
            pivot_ndr,
            aspect="auto",
            color_continuous_scale="RdYlGn",
            title="24-Month Cohort NDR % Snowball Matrix",
            labels={"x": "Activity Month", "y": "Cohort Start Month", "color": "NDR %"},
        )
        st.plotly_chart(fig_heat, use_container_width=True)

        # Monthly ARR Snowball chart
        arr_flow_df = run_query(
            """
            SELECT
                activity_month,
                SUM(new_arr) AS New_ARR,
                SUM(expansion_arr) AS Expansion_ARR,
                -SUM(contraction_arr) AS Contraction_ARR,
                -SUM(churned_arr) AS Churned_ARR
            FROM fct_arr_cohorts
            WHERE activity_month BETWEEN ? AND ?
            GROUP BY activity_month
            ORDER BY activity_month;
            """,
            (start_m, end_m),
        )
        fig_snow = px.bar(
            arr_flow_df,
            x="activity_month",
            y=["New_ARR", "Expansion_ARR", "Contraction_ARR", "Churned_ARR"],
            title="Monthly ARR Bridge Components (New + Expansion - Contraction - Churn)",
        )
        st.plotly_chart(fig_snow, use_container_width=True)

        st.write("### 24-Month Cohort Retention Summary")
        st.dataframe(cohort_df, use_container_width=True, hide_index=True)

    # ---------- TAB 3: Customer Concentration & Red-Flag Audit ----------
    with tab3:
        st.subheader("Customer Concentration & Automated M&A Deal-Risk Audit")

        top1_share = float(conc_df.iloc[0]["revenue_share_pct"]) if len(conc_df) >= 1 else 0.0
        top5_share = float(conc_df.iloc[:5]["revenue_share_pct"].sum()) if len(conc_df) >= 1 else 0.0
        top10_share = float(conc_df.iloc[:10]["revenue_share_pct"].sum()) if len(conc_df) >= 1 else 0.0

        c1, c2, c3 = st.columns(3)
        c1.metric("Top-1 Buyer Share", f"{top1_share:.2f}%", delta="Threshold < 15%", delta_color="inverse" if top1_share >= 15 else "normal")
        c2.metric("Top-5 Buyers Share", f"{top5_share:.2f}%", delta="Threshold < 40%", delta_color="inverse" if top5_share >= 40 else "normal")
        c3.metric("Top-10 Buyers Share", f"{top10_share:.2f}%", delta="Threshold < 60%", delta_color="inverse" if top10_share >= 60 else "normal")

        # Automated M&A Deal-Risk Warnings
        flags = []
        if top1_share >= 15.0:
            top1_name = conc_df.iloc[0]["customer_name"]
            flags.append(("CRITICAL", f"Single-Customer Dependency: **{top1_name}** represents **{top1_share:.2f}%** of recurring revenue (≥ 15% IC threshold). Recommend customer call & earnout/escrow protection."))
        elif top1_share >= 10.0:
            flags.append(("WARNING", f"Elevated Top-1 Share (**{top1_share:.2f}%** ≥ 10%). Verify multi-year contract lock-in."))

        if top5_share >= 40.0:
            flags.append(("CRITICAL", f"Top-5 Buyer Concentration is **{top5_share:.2f}%** (≥ 40% threshold). High revenue-at-risk if any anchor account churns post-close."))
        elif top5_share >= 30.0:
            flags.append(("WARNING", f"Top-5 Buyer Concentration is **{top5_share:.2f}%** (≥ 30%)."))

        if top10_share >= 60.0:
            flags.append(("WARNING", f"Top-10 Buyer Concentration is **{top10_share:.2f}%** (≥ 60% threshold)."))

        short_top5 = conc_df.head(5)
        short_term_top = short_top5[short_top5["contract_term_months"] <= 12]
        if not short_term_top.empty:
            names = ", ".join(short_term_top["customer_name"].tolist())
            flags.append(("WARNING", f"Short Contract Duration on Top-5 Account(s): {names} on ≤12-month terms."))

        for level, msg in flags:
            if level == "CRITICAL":
                st.error(f"🚩 **M&A RED FLAG ({level}):** {msg}")
            else:
                st.warning(f"⚠️ **M&A RISK ({level}):** {msg}")

        if not flags:
            st.success("All Top-1, Top-5, and Top-10 concentration thresholds are within healthy PE diligence limits.")

        top15 = conc_df.head(15)
        fig_conc = px.bar(
            top15,
            x="revenue_share_pct",
            y="customer_name",
            orientation="h",
            color="segment_tier",
            title="Top 15 Customers by Recurring Revenue Share (%)",
        )
        fig_conc.update_layout(yaxis={"categoryorder": "total ascending"})
        st.plotly_chart(fig_conc, use_container_width=True)

        st.write("### Full Customer Concentration & Contract Audit")
        st.dataframe(conc_df, use_container_width=True, hide_index=True)

    # ---------- TAB 4: IC Excel Databook & Power BI Export ----------
    with tab4:
        st.subheader("Investment Committee Excel Databook & Power BI Star-Schema Export")
        col_xl, col_pbi = st.columns(2)

        with col_xl:
            st.markdown("#### 1. Investment Committee (IC) Excel Databook")
            st.write(
                "Generates a 6-tab `.xlsx` workbook containing the IC Executive Summary, QoE EBITDA Bridge, Monthly EBITDA Trend, 24-Month NDR Cohort Snowball, Customer Concentration Audit, and GL Account Summary."
            )
            xlsx_bytes = build_excel_databook(qoe_df, monthly_df, cohort_df, conc_df, gl_detail_df)
            st.download_button(
                label="Download IC Excel Databook (.xlsx)",
                data=xlsx_bytes,
                file_name=f"IC_QoE_Databook_{start_m}_to_{end_m}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                use_container_width=True,
            )

        with col_pbi:
            st.markdown("#### 2. Power BI Star-Schema Export Bundle")
            st.write(
                "Exports the full relational star schema (`dim_customers.csv`, `dim_gl_accounts.csv`, `fct_gl_entries.csv`, `fct_arr_cohorts.csv`) plus a `powerbi_star_schema_guide.md` with cardinality and DAX measures."
            )
            zip_bytes = build_powerbi_zip()
            st.download_button(
                label="Download Power BI Star-Schema Bundle (.zip)",
                data=zip_bytes,
                file_name="powerbi_qoe_star_schema.zip",
                mime="application/zip",
                type="primary",
                use_container_width=True,
            )

        st.divider()
        st.write("### Star-Schema Preview (`dim_gl_accounts`)")
        st.dataframe(run_query("SELECT * FROM dim_gl_accounts;"), use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
