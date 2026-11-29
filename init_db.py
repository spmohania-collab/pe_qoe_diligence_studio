import sqlite3
import os

db_path = r"C:\Users\Shakti\.gemini\antigravity\scratch\pe_qoe_diligence_studio\qoe_diligence.db"
conn = sqlite3.connect(db_path)

# Create dim_customers table
conn.execute("""
CREATE TABLE IF NOT EXISTS dim_customers (
    customer_id INTEGER PRIMARY KEY,
    customer_name TEXT NOT NULL,
    segment TEXT,
    country TEXT,
    signup_date DATE,
    tier TEXT,
    acquisition_channel TEXT,
    annual_revenue_base REAL,
    is_active BOOLEAN DEFAULT TRUE
)
""")

# Create dim_gl_accounts table
conn.execute("""
CREATE TABLE IF NOT EXISTS dim_gl_accounts (
    account_id INTEGER PRIMARY KEY,
    account_code TEXT NOT NULL,
    account_name TEXT NOT NULL,
    account_type TEXT,
    is_operating BOOLEAN DEFAULT TRUE,
    is_non_operating BOOLEAN DEFAULT FALSE,
    is_deferred_revenue BOOLEAN DEFAULT FALSE,
    is_one_time BOOLEAN DEFAULT FALSE
)
""")

# Create fct_gl_entries table
conn.execute("""
CREATE TABLE IF NOT EXISTS fct_gl_entries (
    entry_id INTEGER PRIMARY KEY,
    account_id INTEGER,
    entry_date DATE NOT NULL,
    description TEXT,
    amount REAL NOT NULL,
    period_month INTEGER,
    period_year INTEGER,
    FOREIGN KEY (account_id) REFERENCES dim_gl_accounts(account_id)
)
""")

# Create fct_arr_cohorts table
conn.execute("""
CREATE TABLE IF NOT EXISTS fct_arr_cohorts (
    cohort_id INTEGER PRIMARY KEY,
    customer_id INTEGER,
    cohort_month INTEGER,
    period_month INTEGER,
    period_year INTEGER,
    arr_amount REAL,
    is_churned BOOLEAN DEFAULT FALSE,
    is_expanded BOOLEAN DEFAULT FALSE,
    is_contracted BOOLEAN DEFAULT FALSE,
    FOREIGN KEY (customer_id) REFERENCES dim_customers(customer_id)
)
""")

conn.commit()
conn.close()
print("Database created successfully at: " + db_path)