# PE QoE & SaaS Diligence Studio

A Streamlit Quality of Earnings (QoE) and SaaS diligence workbench backed by a relational SQLite star-schema warehouse (`qoe_diligence.db`).

## Features
1. **Adjusted EBITDA & QoE Bridge (SQL)** — Reconciles Reported EBITDA to Adjusted EBITDA by isolating one-time revenue spikes, non-operating expense add-backs, and deferred revenue cutoff adjustments.
2. **NDR Cohort Snowball (24 Months)** — Tracks Logo Retention, Gross Dollar Retention (GDR), and Net Dollar Retention (NDR) across 24 monthly cohorts.
3. **Customer Concentration & Red-Flag Audit** — Computes Top-1, Top-5, and Top-10 buyer revenue shares with automated M&A deal-risk warnings.
4. **IC Excel Databook & Power BI Star-Schema Export** — Downloads a 6-tab `.xlsx` Investment Committee databook and a Power BI `.zip` star-schema bundle with DAX measures.

## Run Locally
```bash
pip install -r requirements.txt
python warehouse.py
streamlit run app.py --server.port 8523
```
