"""Reconcile variable electricity costs on the intersection of closed, sufficiently metered days."""
from collections import Counter
from math import isfinite


def _complete(*numbers):
    return all(type(x) in (float, int) and isfinite(x) for x in numbers)


def check_bill(days, finance, today):
    local = {row["day"]: row for row in finance}
    excluded = Counter()
    pairs = []
    for day in days:
        row = local.get(day.day)
        if day.day >= today:
            excluded["open"] += 1
        elif not _complete(day.import_kwh, day.cost_eur, day.export_kwh, day.profit_eur):
            excluded["supplier"] += 1
        elif not row or not row.get("has_data") or row.get("provisional") or not _complete(
            row.get("grid_import_kwh"), row.get("grid_export_kwh"),
            row.get("import_cost_eur"), row.get("export_credit_eur"),
            row.get("sample_coverage"), row.get("price_coverage"),
        ) or row["sample_coverage"] < 0.95 or row["price_coverage"] < 1:
            excluded["coverage"] += 1
        elif row["grid_export_kwh"] and row.get("export_basis") not in (
            "market", "fixed", "net_metering"
        ):
            excluded["tariff"] += 1
        else:
            pairs.append((day, row))

    result = {"matched": len(pairs), "excluded": dict(excluded)}
    if not pairs:
        return result

    def totals(used, fed, cost, profit):
        return dict(import_kwh=round(used, 3), export_kwh=round(fed, 3),
                    cost_eur=round(cost, 2), profit_eur=round(profit, 2),
                    net_eur=round(cost - profit, 2))

    ems = totals(*(sum(row[k] for _, row in pairs) for k in (
        "grid_import_kwh", "grid_export_kwh", "import_cost_eur", "export_credit_eur")))
    tibber = totals(*(sum(getattr(d, k) for d, _ in pairs) for k in (
        "import_kwh", "export_kwh", "cost_eur", "profit_eur")))
    return result | dict(
        ems=ems, tibber=tibber, difference_eur=round(ems["net_eur"] - tibber["net_eur"], 2),
        export_days=sum(d.export_kwh > 0 and row["grid_export_kwh"] > 0 for d, row in pairs),
    )
