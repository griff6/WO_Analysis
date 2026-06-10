#!/usr/bin/env python3
"""Report time booked to Manufacturing Orders for a month."""

from __future__ import annotations

import argparse
import csv
import os
import sys
import xmlrpc.client
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


ODOO_DATETIME = "%Y-%m-%d %H:%M:%S"


@dataclass(frozen=True)
class MonthWindow:
    label: str
    local_start: datetime
    local_end: datetime
    utc_start: datetime
    utc_end: datetime


@dataclass(frozen=True)
class ReportConfig:
    timezone_name: str
    output_dir: str
    month: str | None
    odoo_url: str
    odoo_db: str
    odoo_username: str
    odoo_password: str


_MODEL_FIELD_CACHE: dict[tuple[str, str], set[str]] = {}


def get_timezone(timezone_name: str) -> tzinfo:
    try:
        return ZoneInfo(timezone_name)
    except Exception:
        if timezone_name == "America/Regina":
            return timezone(timedelta(hours=-6), timezone_name)
        raise


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export all time booked to Odoo Manufacturing Orders for a month."
    )
    parser.add_argument("--month", help="Month to report as YYYY-MM. Defaults to the current month.")
    parser.add_argument("--timezone", default=os.getenv("ODOO_TIMEZONE", "America/Regina"))
    parser.add_argument("--output-dir", default="reports")
    parser.add_argument("--url", default=os.getenv("ODOO_URL"))
    parser.add_argument("--db", default=os.getenv("ODOO_DB"))
    parser.add_argument("--username", default=os.getenv("ODOO_USERNAME"))
    parser.add_argument("--password", default=os.getenv("ODOO_PASSWORD"))
    return parser.parse_args()


def load_config(args: argparse.Namespace) -> ReportConfig:
    return ReportConfig(
        timezone_name=(args.timezone or "").strip(),
        output_dir=(args.output_dir or "").strip(),
        month=args.month,
        odoo_url=(args.url or "").strip(),
        odoo_db=(args.db or "").strip(),
        odoo_username=(args.username or "").strip(),
        odoo_password=(args.password or "").strip(),
    )


def validate_config(config: ReportConfig) -> None:
    missing = []
    if not config.odoo_url:
        missing.append("ODOO_URL")
    if not config.odoo_db:
        missing.append("ODOO_DB")
    if not config.odoo_username:
        missing.append("ODOO_USERNAME")
    if not config.odoo_password:
        missing.append("ODOO_PASSWORD")
    if missing:
        raise ValueError(f"Missing required environment variables: {', '.join(missing)}")
    if not config.output_dir:
        raise ValueError("--output-dir must not be empty")
    try:
        get_timezone(config.timezone_name)
    except Exception as exc:
        raise ValueError(f"Invalid timezone: {config.timezone_name}") from exc


def connect_odoo(config: ReportConfig) -> tuple[int | None, Any | None]:
    try:
        base_url = config.odoo_url.rstrip("/")
        common = xmlrpc.client.ServerProxy(f"{base_url}/xmlrpc/2/common", allow_none=True, use_datetime=True)
        uid = common.authenticate(config.odoo_db, config.odoo_username, config.odoo_password, {})
        if not uid:
            return None, None
        models = xmlrpc.client.ServerProxy(f"{base_url}/xmlrpc/2/object", allow_none=True, use_datetime=True)
        return uid, models
    except Exception:
        return None, None


def execute_odoo(models: Any, config: ReportConfig, uid: int, model: str, method: str, *args: Any, **kwargs: Any) -> Any:
    return models.execute_kw(
        config.odoo_db,
        uid,
        config.odoo_password,
        model,
        method,
        list(args),
        kwargs,
    )


def get_model_field_names(models: Any, config: ReportConfig, uid: int, model_name: str) -> set[str]:
    cache_key = (config.odoo_db, model_name)
    if cache_key in _MODEL_FIELD_CACHE:
        return _MODEL_FIELD_CACHE[cache_key]
    fields = execute_odoo(models, config, uid, model_name, "fields_get", attributes=["string"])
    field_names = set(fields.keys())
    field_names.add("id")
    _MODEL_FIELD_CACHE[cache_key] = field_names
    return field_names


def filter_model_fields(
    models: Any,
    config: ReportConfig,
    uid: int,
    model_name: str,
    field_names: list[str],
) -> list[str]:
    available = get_model_field_names(models, config, uid, model_name)
    return [field for field in field_names if field == "id" or field in available]


def read_existing(
    models: Any,
    config: ReportConfig,
    uid: int,
    model_name: str,
    ids: list[int],
    fields: list[str],
) -> list[dict[str, Any]]:
    if not ids:
        return []
    existing = filter_model_fields(models, config, uid, model_name, fields)
    return execute_odoo(models, config, uid, model_name, "read", ids, fields=existing)


def month_window(month: str | None, tz_name: str) -> MonthWindow:
    tz = get_timezone(tz_name)
    now = datetime.now(tz)
    if month:
        try:
            year, month_number = [int(part) for part in month.split("-", 1)]
            local_start = datetime(year, month_number, 1, tzinfo=tz)
        except ValueError as exc:
            raise ValueError("--month must use YYYY-MM format") from exc
    else:
        local_start = datetime(now.year, now.month, 1, tzinfo=tz)

    if local_start.month == 12:
        local_end = datetime(local_start.year + 1, 1, 1, tzinfo=tz)
    else:
        local_end = datetime(local_start.year, local_start.month + 1, 1, tzinfo=tz)

    return MonthWindow(
        label=f"{local_start.year:04d}-{local_start.month:02d}",
        local_start=local_start,
        local_end=local_end,
        utc_start=local_start.astimezone(timezone.utc),
        utc_end=local_end.astimezone(timezone.utc),
    )


def odoo_datetime(value: datetime | str | bool | None) -> datetime | None:
    if isinstance(value, datetime):
        if value.tzinfo:
            return value.astimezone(timezone.utc)
        return value.replace(tzinfo=timezone.utc)
    if not value or not isinstance(value, str):
        return None
    return datetime.strptime(value, ODOO_DATETIME).replace(tzinfo=timezone.utc)


def format_for_odoo(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime(ODOO_DATETIME)


def many2one_name(value: Any) -> str:
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return str(value[1])
    return ""


def many2one_id(value: Any) -> int | None:
    if isinstance(value, (list, tuple)) and value:
        return int(value[0])
    if isinstance(value, int):
        return value
    return None


def overlap_hours(start: datetime | None, end: datetime | None, window: MonthWindow) -> float:
    if start is None:
        return 0.0
    actual_end = end or datetime.now(timezone.utc)
    overlap_start = max(start, window.utc_start)
    overlap_end = min(actual_end, window.utc_end)
    seconds = (overlap_end - overlap_start).total_seconds()
    return max(seconds, 0.0) / 3600.0


def index_by_id(records: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    return {int(record["id"]): record for record in records}


def fetch_report(
    models: Any,
    config: ReportConfig,
    uid: int,
    window: MonthWindow,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    domain = [
        "&",
        ("date_start", "<", format_for_odoo(window.utc_end)),
        "|",
        ("date_end", ">=", format_for_odoo(window.utc_start)),
        ("date_end", "=", False),
    ]
    productivity_ids = execute_odoo(
        models,
        config,
        uid,
        "mrp.workcenter.productivity",
        "search",
        domain,
        order="date_start asc, id asc",
    )

    productivity_fields = [
        "id",
        "date_start",
        "date_end",
        "duration",
        "workorder_id",
        "workcenter_id",
        "employee_id",
        "user_id",
        "loss_id",
        "production_id",
        "description",
    ]
    productivity = read_existing(
        models,
        config,
        uid,
        "mrp.workcenter.productivity",
        productivity_ids,
        productivity_fields,
    )

    workorder_ids = sorted(
        {workorder_id for row in productivity if (workorder_id := many2one_id(row.get("workorder_id")))}
    )
    workorder_fields = [
        "id",
        "name",
        "production_id",
        "product_id",
        "workcenter_id",
        "state",
        "qty_production",
        "duration",
        "duration_expected",
    ]
    workorders = index_by_id(read_existing(models, config, uid, "mrp.workorder", workorder_ids, workorder_fields))

    production_ids = sorted(
        {
            production_id
            for row in productivity
            for production_id in [
                many2one_id(row.get("production_id"))
                or many2one_id(workorders.get(many2one_id(row.get("workorder_id")) or 0, {}).get("production_id"))
            ]
            if production_id
        }
    )
    production_fields = [
        "id",
        "name",
        "origin",
        "product_id",
        "product_qty",
        "state",
        "date_start",
        "date_finished",
        "bom_id",
    ]
    productions = index_by_id(read_existing(models, config, uid, "mrp.production", production_ids, production_fields))

    detail_rows: list[dict[str, Any]] = []
    summary_hours: dict[int, float] = defaultdict(float)

    for row in productivity:
        start = odoo_datetime(row.get("date_start"))
        end = odoo_datetime(row.get("date_end"))
        hours = overlap_hours(start, end, window)
        if hours <= 0:
            continue

        workorder_id = many2one_id(row.get("workorder_id"))
        workorder = workorders.get(workorder_id or 0, {})
        production_id = many2one_id(row.get("production_id")) or many2one_id(workorder.get("production_id"))
        production = productions.get(production_id or 0, {})

        if production_id:
            summary_hours[production_id] += hours

        detail_rows.append(
            {
                "productivity_id": row.get("id", ""),
                "mo_id": production_id or "",
                "mo_name": production.get("name", ""),
                "mo_state": production.get("state", ""),
                "mo_origin": production.get("origin", ""),
                "product": many2one_name(production.get("product_id") or workorder.get("product_id")),
                "workorder": many2one_name(row.get("workorder_id")) or workorder.get("name", ""),
                "workorder_state": workorder.get("state", ""),
                "workcenter": many2one_name(row.get("workcenter_id") or workorder.get("workcenter_id")),
                "employee": many2one_name(row.get("employee_id")),
                "user": many2one_name(row.get("user_id")),
                "loss_reason": many2one_name(row.get("loss_id")),
                "date_start_utc": start.strftime(ODOO_DATETIME) if start else "",
                "date_end_utc": end.strftime(ODOO_DATETIME) if end else "",
                "hours_in_month": round(hours, 4),
                "odoo_duration_minutes": row.get("duration", ""),
                "description": row.get("description", ""),
            }
        )

    summary_rows = []
    for production_id, hours in sorted(summary_hours.items(), key=lambda item: productions.get(item[0], {}).get("name", "")):
        production = productions.get(production_id, {})
        summary_rows.append(
            {
                "mo_id": production_id,
                "mo_name": production.get("name", ""),
                "mo_state": production.get("state", ""),
                "mo_origin": production.get("origin", ""),
                "product": many2one_name(production.get("product_id")),
                "product_qty": production.get("product_qty", ""),
                "bom": many2one_name(production.get("bom_id")),
                "date_start": production.get("date_start", ""),
                "date_finished": production.get("date_finished", ""),
                "hours_in_month": round(hours, 4),
            }
        )

    return detail_rows, summary_rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    load_dotenv(Path(".env"))
    args = parse_args()
    try:
        config = load_config(args)
        validate_config(config)
    except Exception as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    uid, models = connect_odoo(config)
    if not uid or models is None:
        print("Failed to connect to Odoo.", file=sys.stderr)
        return 1

    try:
        window = month_window(config.month, config.timezone_name)
        detail_rows, summary_rows = fetch_report(models, config, uid, window)
    except Exception as exc:
        print(f"Failed to build report: {exc}", file=sys.stderr)
        return 1

    output_dir = Path(config.output_dir)
    detail_path = output_dir / f"mo_time_detail_{window.label}.csv"
    summary_path = output_dir / f"mo_time_summary_{window.label}.csv"
    write_csv(detail_path, detail_rows)
    write_csv(summary_path, summary_rows)

    total_hours = sum(float(row["hours_in_month"]) for row in detail_rows)
    print(f"Month: {window.label} ({config.timezone_name})")
    print(f"Detail rows: {len(detail_rows)}")
    print(f"Manufacturing Orders: {len(summary_rows)}")
    print(f"Total hours: {total_hours:.2f}")
    print(f"Wrote: {detail_path}")
    print(f"Wrote: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
