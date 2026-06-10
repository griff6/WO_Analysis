# WO Analysis

Export time booked against Odoo Manufacturing Orders for the current month.

## Setup

Create a `.env` file from `.env.example` and fill in the Odoo connection values:

```powershell
Copy-Item .env.example .env
```

Use the same Odoo environment variable names as `Executive_Report`:

- `ODOO_URL`
- `ODOO_DB`
- `ODOO_USERNAME`
- `ODOO_PASSWORD`

## Run

Current month:

```powershell
python .\odoo_mo_time_report.py
```

Specific month:

```powershell
python .\odoo_mo_time_report.py --month 2026-06
```

Local run using the sibling `Lead Tools\wix-odoo-webhook` credentials, matching the helper pattern in `Executive_Report`:

```powershell
python .\local_run_from_wix.py
```

To use the commented accounting credential profile from `wix-odoo-webhook`:

```powershell
$env:WIX_ODOO_CREDENTIAL_PROFILE = "accounting"
python .\local_run_from_wix.py
```

The script writes:

- `reports/mo_time_detail_YYYY-MM.csv`
- `reports/mo_time_summary_YYYY-MM.csv`

## What It Reads

The report reads Odoo work center productivity records from `mrp.workcenter.productivity` that overlap the selected month. It links those records to `mrp.workorder` and `mrp.production`, then prorates each productivity interval to only the hours that fall inside the month.

The summary CSV totals those prorated hours by Manufacturing Order.
