import sqlite3
import os
import random
from datetime import date, timedelta

db_path = r"C:\Users\Shakti\.gemini\antigravity\scratch\pe_qoe_diligence_studio\qoe_diligence.db"
conn = sqlite3.connect(db_path)

# ---- dim_customers ----
random.seed(42)
n_customers = 500
now = date.today()

# Insert customers
for i in range(1, n_customers + 1):
    customer_id = i
    customer_name = f"Customer_{i}"
    segment = random.choice(["SMB", "Enterprise", "Mid-Market"])
    country = random.choice(["US", "CA", "UK", "DE", "AU", "JP"])
    signup_month_offset = random.randint(0, 36)  # last 3 years
    signup_date = now - timedelta(days=signup_month_offset * 30)
    tier = random.choice(["Basic", "Professional", "Enterprise"])
    acquisition_channel = random.choice(["organic", "paid", "referral", "partnership"])
    annual_revenue_base = round(random.uniform(10000, 500000), 2)
    is_active = random.choices([True, False], weights=[80, 20])[0]  # 80% active

    conn.execute("""
        INSERT OR REPLACE INTO dim_customers (customer_id, customer_name, segment, country, signup_date, tier, acquisition_channel, annual_revenue_base, is_active)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (customer_id, customer_name, segment, country, signup_date, tier, acquisition_channel, annual_revenue_base, is_active))

# ---- dim_gl_accounts ----
gl_accounts = [
    (1, "4000", "Subscription Revenue", "Revenue", True, False, False, False),
    (2, "4001", "Professional Services Revenue", "Revenue", True, False, False, False),
    (3, "4002", "One-time Setup Fees", "Revenue", True, False, False, True),
    (4, "4100", "Cost of Services", "Expense", True, False, False, False),
    (5, "4200", "Research & Development", "Expense", True, False, False, False),
    (6, "4300", "Sales & Marketing", "Expense", True, False, False, False),
    (7, "4400", "General & Administrative", "Expense", True, False, False, False),
    (8, "4500", "One-time Legal Settlement", "Expense", True, True, False, True),
    (9, "4600", "Deferred Revenue Recognized", "Revenue", True, False, True, False),
    (10, "4700", "Interest Income", "Other Income", True, False, False, False),
    (11, "4800", "Foreign Exchange Gain", "Other Income", True, True, False, True),
    (12, "4900", "Restructuring Cost", "Expense", True, True, False, True),
]

for acct in gl_accounts:
    conn.execute("""
        INSERT OR REPLACE INTO dim_gl_accounts (account_id, account_code, account_name, account_type, is_operating, is_non_operating, is_deferred_revenue, is_one_time)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, acct)

# ---- fct_gl_entries ----
# Generate realistic GL entries for the past 3 years
base_date = now - timedelta(days=3*365)

import random as rd
entries = []
for month_offset in range(0, 36):  # 3 years of monthly data
    month = base_date + timedelta(days=month_offset * 30)
    year = month.year
    # Generate 8-15 entries per month
    n_entries = rd.randint(8, 15)
    for _ in range(n_entries):
        # Pick account type with bias toward Revenue/Expense
        acct_type = rd.choices(
            ["Revenue", "Expense", "One-time", "Deferred", "Other Income"],
            weights=[0.3, 0.4, 0.1, 0.1, 0.1]
        )[0]
        
        # Map to account_id
        if acct_type == "Revenue":
            account_id = rd.choice([1, 2, 9])  # Subscription, Professional Services, Deferred Rev
        elif acct_type == "Expense":
            account_id = rd.choice([4, 5, 6, 7, 12])  # Cost of Services, R&D, S&G, etc.
        elif acct_type == "One-time":
            account_id = rd.choice([3, 8, 11])  # Setup Fees, Legal, FX Gain
        elif acct_type == "Deferred":
            account_id = 9  # Deferred Revenue Recognized
        else:  # Other Income
            account_id = 10  # Interest Income
        
        # Adjust amount based on account type
        if acct_type == "Revenue":
            amount = round(rd.uniform(5000, 100000), 2)
        elif acct_type == "Expense":
            amount = round(rd.uniform(1000, 50000), 2)
        elif acct_type == "One-time":
            amount = round(rd.uniform(5000, 100000), 2)
        elif acct_type == "Deferred":
            amount = round(rd.uniform(1000, 30000), 2)
        else:
            amount = round(rd.uniform(100, 20000), 2)
        
        # Random sign (positive for revenue/income, negative for expenses)
        if acct_type in ["Expense", "One-time"]:
            amount = -amount
        
        entries.append((
            len(entries) + 1,
            account_id,
            month.strftime("%Y-%m-%d"),
            f"{acct_type} entry - month {month_offset}",
            amount,
            month.month,
            year
        ))

conn.executemany("""
    INSERT OR REPLACE INTO fct_gl_entries (entry_id, account_id, entry_date, description, amount, period_month, period_year)
    VALUES (?, ?, ?, ?, ?, ?, ?)
""", entries)

# ---- fct_arr_cohorts ----
# Generate ARR cohort data based on customers
for customer_id in range(1, n_customers + 1):
    # Signup month
    signup_month_offset = random.randint(0, 35)
    signup_month = signup_month_offset + 1  # 1-36
    
    # Initial ARR at signup
    initial_arr = round(random.uniform(1000, 50000), 2)
    
    # Track ARR over 24 months
    current_arr = initial_arr
    churned = False
    
    for period_month in range(1, 25):  # 24 monthly cohorts
        # Some customers churn each month
        if not churned and random.random() < 0.03:  # 3% monthly churn
            churned = True
        
        # Some customers expand
        expansion = 0
        if random.random() < 0.08:  # 8% expansion chance
            expansion = round(random.uniform(200, 5000), 2)
        
        # Some customers contract
        contraction = 0
        if random.random() < 0.06:  # 6% contraction chance
            contraction = round(random.uniform(200, 3000), 2)
        
        # Apply churn - if churned, arr is 0
        if churned:
            arr_amount = 0.0
        else:
            arr_amount = round(max(0, current_arr + expansion - contraction), 2)
        
        current_arr = arr_amount
        
        # Calculate approximate year
        period_year = 2023 + (signup_month + period_month - 1) // 12
        
        conn.execute("""
            INSERT OR REPLACE INTO fct_arr_cohorts (cohort_id, customer_id, cohort_month, period_month, period_year, arr_amount, is_churned, is_expanded, is_contracted)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            customer_id * 100 + period_month,  # cohort_id
            customer_id,
            signup_month,
            period_month,
            period_year,
            arr_amount,
            churned,
            period_month > signup_month and random.random() < 0.1,
            period_month > signup_month and random.random() < 0.08
        ))

conn.commit()
conn.close()
print("Database populated successfully!")
print(f" - dim_customers: {n_customers} rows")
print(f" - dim_gl_accounts: 12 rows")
print(f" - fct_gl_entries: {len(entries)} rows")
print(f" - fct_arr_cohorts: {n_customers * 24} rows")