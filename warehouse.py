import os
import sqlite3
from datetime import date
import numpy as np
import pandas as pd

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, "qoe_diligence.db")


def _month_starts(n_months: int = 24, end_year: int = 2026, end_month: int = 10):
    """Return a sorted list of n_months first-of-month date strings (YYYY-MM-DD)."""
    dates = pd.date_range(
        end=pd.Timestamp(year=end_year, month=end_month, day=1),
        periods=n_months,
        freq="MS",
    )
    return [d.strftime("%Y-%m-%d") for d in dates]


def build_warehouse(db_path: str = DB_PATH, seed: int = 42, force_rebuild: bool = False):
    """Create and populate qoe_diligence.db with star-schema tables."""
    if os.path.exists(db_path) and not force_rebuild:
        return db_path

    if os.path.exists(db_path):
        os.remove(db_path)

    rng = np.random.default_rng(seed)
    months = _month_starts(24)

    # 1. dim_customers (45 B2B customers with realistic concentration & cohorts)
    industries = ["FinTech", "Healthcare", "Logistics", "Retail", "Manufacturing", "SaaS"]
    tiers = ["Enterprise", "Mid-Market", "SMB"]
    regions = ["North America", "EMEA", "APAC"]
    company_prefixes = [
        "Apex", "Vertex", "Northstar", "Cobalt", "Summit", "Helios", "Vanguard", "Meridian",
        "Atlas", "Orion", "Beacon", "Pinnacle", "Cascade", "Stratos", "Aether",
    ]
    company_suffixes = ["Corp", "Systems", "Holdings", "Logistics", "Health", "Cloud", "Labs", "Group"]

    customers = []
    # Assign 24 monthly cohort start dates across the 45 customers
    cohort_assignments = [months[i % len(months)] for i in range(45)]
    # Make sure top customers are early cohorts so they appear throughout
    for idx in range(10):
        cohort_assignments[idx] = months[idx % 6]

    for i in range(45):
        cid = f"CUST-{i + 1:03d}"
        name = f"{company_prefixes[i % len(company_prefixes)]} {company_suffixes[(i * 3) % len(company_suffixes)]} {i + 1}"
        if i == 0:
            tier = "Enterprise"
            base_mrr = 58000.0  # Dominant Top-1 buyer (~16-18% concentration risk)
        elif i < 5:
            tier = "Enterprise"
            base_mrr = float(rng.integers(24000, 36000))
        elif i < 12:
            tier = "Mid-Market"
            base_mrr = float(rng.integers(7500, 14500))
        else:
            tier = tiers[2] if i > 25 else "Mid-Market"
            base_mrr = float(rng.integers(1800, 5800))

        customers.append(
            {
                "customer_id": cid,
                "customer_name": name,
                "industry": industries[i % len(industries)],
                "segment_tier": tier,
                "region": regions[i % len(regions)],
                "cohort_month": cohort_assignments[i],
                "contract_term_months": int(rng.choice([12, 24, 36])) if tier != "SMB" else 12,
                "_base_mrr": base_mrr,
            }
        )

    dim_customers_full = pd.DataFrame(customers)
    dim_customers = dim_customers_full.drop(columns=["_base_mrr"])

    # 2. dim_gl_accounts
    gl_accounts = [
        ("4000", "Recurring SaaS Subscription Revenue", "Revenue", "Operating", "Recurring Revenue"),
        ("4100", "Implementation & One-Time Setup Spike", "Revenue", "One-Time Spike", "One-Time Revenue Spike"),
        ("4200", "Deferred Revenue Cutoff Adjustment", "Revenue", "Cutoff", "Deferred Revenue Cutoff"),
        ("5000", "Cloud Hosting & Infrastructure COGS", "COGS", "Operating", "Cost of Goods Sold"),
        ("5100", "Customer Support & Onboarding COGS", "COGS", "Operating", "Cost of Goods Sold"),
        ("6000", "Sales & Marketing OpEx", "OpEx", "Operating", "Operating Expenses"),
        ("6100", "R&D Engineering Payroll", "OpEx", "Operating", "Operating Expenses"),
        ("6200", "General & Administrative", "OpEx", "Operating", "Operating Expenses"),
        ("6800", "Founder Personal & Non-Operating Travel", "OpEx", "Non-Operating", "Non-Operating Expense"),
        ("6900", "One-Time M&A Legal & Litigation Settlement", "OpEx", "Non-Operating", "Non-Operating Expense"),
    ]
    dim_gl_accounts = pd.DataFrame(
        gl_accounts,
        columns=["account_id", "account_name", "account_type", "ebitda_classification", "qoe_bucket"],
    )

    # 3. fct_arr_cohorts (24 monthly cohorts tracked over time)
    arr_rows = []
    # Track each customer's monthly MRR over the 24 months
    cust_mrr_map = {}
    for _, c in dim_customers_full.iterrows():
        cid = c["customer_id"]
        start_m = c["cohort_month"]
        base_mrr = c["_base_mrr"]
        tier = c["segment_tier"]
        active = True
        curr_mrr = base_mrr

        for m in months:
            if m < start_m:
                continue
            if m == start_m:
                starting_mrr = 0.0
                new_mrr = curr_mrr
                expansion_mrr = 0.0
                contraction_mrr = 0.0
                churned_mrr = 0.0
                ending_mrr = curr_mrr
                is_active = 1
            else:
                if not active:
                    continue
                starting_mrr = curr_mrr
                new_mrr = 0.0
                roll = rng.random()
                # Enterprise expands more, churns less; SMB churns more
                churn_prob = 0.006 if tier == "Enterprise" else (0.015 if tier == "Mid-Market" else 0.032)
                expand_prob = 0.16 if tier == "Enterprise" else (0.11 if tier == "Mid-Market" else 0.05)
                contract_prob = 0.04 if tier == "Enterprise" else 0.06

                expansion_mrr = 0.0
                contraction_mrr = 0.0
                churned_mrr = 0.0

                if roll < churn_prob and cid != "CUST-001":
                    churned_mrr = starting_mrr
                    ending_mrr = 0.0
                    active = False
                    is_active = 0
                elif roll < churn_prob + expand_prob:
                    expansion_mrr = round(starting_mrr * float(rng.uniform(0.05, 0.16)), 2)
                    ending_mrr = round(starting_mrr + expansion_mrr, 2)
                    is_active = 1
                elif roll < churn_prob + expand_prob + contract_prob:
                    contraction_mrr = round(starting_mrr * float(rng.uniform(0.05, 0.14)), 2)
                    ending_mrr = round(max(starting_mrr - contraction_mrr, 500.0), 2)
                    is_active = 1
                else:
                    ending_mrr = starting_mrr
                    is_active = 1

                curr_mrr = ending_mrr

            cust_mrr_map[(cid, m)] = ending_mrr
            arr_rows.append(
                {
                    "cohort_month": start_m,
                    "activity_month": m,
                    "customer_id": cid,
                    "starting_arr": round(starting_mrr * 12.0, 2),
                    "new_arr": round(new_mrr * 12.0, 2),
                    "expansion_arr": round(expansion_mrr * 12.0, 2),
                    "contraction_arr": round(contraction_mrr * 12.0, 2),
                    "churned_arr": round(churned_mrr * 12.0, 2),
                    "ending_arr": round(ending_mrr * 12.0, 2),
                    "is_active_logo": is_active,
                }
            )

    fct_arr_cohorts = pd.DataFrame(arr_rows)

    # 4. fct_gl_entries (monthly GL entries tied to customers and accounts)
    gl_rows = []
    entry_id = 1
    for m_idx, m in enumerate(months):
        # Customer-level recurring revenue (4000)
        month_rev_total = 0.0
        for cid in dim_customers_full["customer_id"]:
            mrr = cust_mrr_map.get((cid, m), 0.0)
            if mrr > 0:
                month_rev_total += mrr
                gl_rows.append(
                    {
                        "entry_id": entry_id,
                        "posting_month": m,
                        "fiscal_year": int(m[:4]),
                        "account_id": "4000",
                        "customer_id": cid,
                        "amount": round(mrr, 2),
                        "memo": "Monthly SaaS subscription billing",
                    }
                )
                entry_id += 1

        # One-time revenue spikes (4100) in specific months
        if m_idx in (4, 11, 17, 21):
            spike_cid = f"CUST-{(m_idx % 5) + 1:03d}"
            spike_amt = float(rng.integers(45000, 95000))
            gl_rows.append(
                {
                    "entry_id": entry_id,
                    "posting_month": m,
                    "fiscal_year": int(m[:4]),
                    "account_id": "4100",
                    "customer_id": spike_cid,
                    "amount": round(spike_amt, 2),
                    "memo": "One-time custom migration / perpetual license spike",
                }
            )
            entry_id += 1

        # Deferred revenue cutoff adjustments (4200) — negative adjustment for premature recognition
        if m_idx in (10, 11, 22, 23):
            cutoff_amt = -round(float(rng.integers(22000, 48000)), 2)
            gl_rows.append(
                {
                    "entry_id": entry_id,
                    "posting_month": m,
                    "fiscal_year": int(m[:4]),
                    "account_id": "4200",
                    "customer_id": "CUST-002",
                    "amount": cutoff_amt,
                    "memo": "ASC 606 deferred revenue cutoff normalization",
                }
            )
            entry_id += 1

        # Operating COGS & OpEx (negative amounts for expenses)
        cogs_infra = -round(month_rev_total * 0.14 + float(rng.uniform(-1500, 1500)), 2)
        cogs_support = -round(month_rev_total * 0.09 + float(rng.uniform(-1000, 1000)), 2)
        opex_sm = -round(month_rev_total * 0.24 + float(rng.uniform(-2500, 2500)), 2)
        opex_rd = -round(month_rev_total * 0.21 + float(rng.uniform(-2000, 2000)), 2)
        opex_ga = -round(month_rev_total * 0.11 + float(rng.uniform(-1200, 1200)), 2)

        for acc_id, amt, memo in [
            ("5000", cogs_infra, "AWS & cloud infrastructure"),
            ("5100", cogs_support, "Customer success & support payroll"),
            ("6000", opex_sm, "Sales & marketing programs"),
            ("6100", opex_rd, "Engineering & product payroll"),
            ("6200", opex_ga, "Finance, HR, & office G&A"),
        ]:
            gl_rows.append(
                {
                    "entry_id": entry_id,
                    "posting_month": m,
                    "fiscal_year": int(m[:4]),
                    "account_id": acc_id,
                    "customer_id": None,
                    "amount": amt,
                    "memo": memo,
                }
            )
            entry_id += 1

        # Non-operating expenses (add-backs in QoE)
        if m_idx % 2 == 0:
            gl_rows.append(
                {
                    "entry_id": entry_id,
                    "posting_month": m,
                    "fiscal_year": int(m[:4]),
                    "account_id": "6800",
                    "customer_id": None,
                    "amount": -round(float(rng.integers(6500, 14500)), 2),
                    "memo": "Founder personal travel & country club dues (add-back)",
                }
            )
            entry_id += 1

        if m_idx in (6, 14, 20):
            gl_rows.append(
                {
                    "entry_id": entry_id,
                    "posting_month": m,
                    "fiscal_year": int(m[:4]),
                    "account_id": "6900",
                    "customer_id": None,
                    "amount": -round(float(rng.integers(32000, 68000)), 2),
                    "memo": "Non-recurring litigation & M&A advisory settlement (add-back)",
                }
            )
            entry_id += 1

    fct_gl_entries = pd.DataFrame(gl_rows)

    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(
            """
            CREATE TABLE dim_customers (
                customer_id TEXT PRIMARY KEY,
                customer_name TEXT NOT NULL,
                industry TEXT NOT NULL,
                segment_tier TEXT NOT NULL,
                region TEXT NOT NULL,
                cohort_month TEXT NOT NULL,
                contract_term_months INTEGER NOT NULL
            );

            CREATE TABLE dim_gl_accounts (
                account_id TEXT PRIMARY KEY,
                account_name TEXT NOT NULL,
                account_type TEXT NOT NULL,
                ebitda_classification TEXT NOT NULL,
                qoe_bucket TEXT NOT NULL
            );

            CREATE TABLE fct_gl_entries (
                entry_id INTEGER PRIMARY KEY,
                posting_month TEXT NOT NULL,
                fiscal_year INTEGER NOT NULL,
                account_id TEXT NOT NULL,
                customer_id TEXT,
                amount REAL NOT NULL,
                memo TEXT,
                FOREIGN KEY (account_id) REFERENCES dim_gl_accounts(account_id),
                FOREIGN KEY (customer_id) REFERENCES dim_customers(customer_id)
            );

            CREATE TABLE fct_arr_cohorts (
                cohort_month TEXT NOT NULL,
                activity_month TEXT NOT NULL,
                customer_id TEXT NOT NULL,
                starting_arr REAL NOT NULL,
                new_arr REAL NOT NULL,
                expansion_arr REAL NOT NULL,
                contraction_arr REAL NOT NULL,
                churned_arr REAL NOT NULL,
                ending_arr REAL NOT NULL,
                is_active_logo INTEGER NOT NULL,
                PRIMARY KEY (cohort_month, activity_month, customer_id),
                FOREIGN KEY (customer_id) REFERENCES dim_customers(customer_id)
            );
            """
        )

        dim_customers.to_sql("dim_customers", conn, if_exists="append", index=False)
        dim_gl_accounts.to_sql("dim_gl_accounts", conn, if_exists="append", index=False)
        fct_gl_entries.to_sql("fct_gl_entries", conn, if_exists="append", index=False)
        fct_arr_cohorts.to_sql("fct_arr_cohorts", conn, if_exists="append", index=False)
        conn.commit()
    finally:
        conn.close()

    return db_path


if __name__ == "__main__":
    path = build_warehouse(force_rebuild=True)
    print(f"Built warehouse at {path}")
