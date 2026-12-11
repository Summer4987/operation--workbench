"""Aggregate main dishes using the order-margin snapshots and cost table."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata


ALIASES = {
    "滇味牛肝菌牛肉饭": "牛肝菌牛肉饭",
    "炙烤眼肉牛排饭": "炙烤谷饲眼肉牛排饭",
}


def main_dish(name):
    name = unicodedata.normalize("NFKC", name).strip()
    name = re.sub(r"^[^\w]*?(?:「[^」]+」|【[^】]+】|\[[^\]]+\])", "", name)
    base = re.split(r"[(\[]", name, maxsplit=1)[0]
    base = re.sub(r"^[^\w]+|[^\w]+$", "", base)
    if base.startswith(("加一", "单加", "额外")):
        return None
    # The same steak and mash can be listed as a variant or as a standalone dish.
    if "现烤" in name and "土豆泥" in name:
        for cut in ("菲力", "板腱", "眼肉", "牛腩排"):
            if cut in name:
                return f"现烤{cut}配黄油土豆泥"
    if base.endswith("饭"):
        return ALIASES.get(base, base)
    return None


@dataclass
class DishTotals:
    quantity: int = 0
    income: Decimal = Decimal(0)
    cost: Decimal = Decimal(0)
    missing_cost: bool = False
    missing_income: bool = False


def summarize(orders, unit_cost):
    totals = defaultdict(DishTotals)
    for order in orders:
        if order["canceled"] or order["refunded"]:
            continue
        weights = [Decimal(item["line_amount"]) for item in order["items"]]
        basket_value = sum(weights)
        income = Decimal(order["income"])
        for item, weight in zip(order["items"], weights):
            parts = item["parts"] or [item]
            mains = defaultdict(int)
            for part in parts:
                dish = main_dish(part["name"])
                if dish:
                    mains[dish] += part["quantity"]
            if not mains:
                continue

            # Allocate order income by line amount, then attribute the whole
            # meal (including bundled sides) to its main dish(es).
            unit_costs = [unit_cost(part["name"]) for part in parts]
            missing_cost = any(cost is None for cost in unit_costs)
            line_cost = None if missing_cost else sum(
                cost * part["quantity"] for part, cost in zip(parts, unit_costs)
            )
            line_income = income * weight / basket_value if basket_value else None
            main_units = sum(mains.values())
            for dish, units in mains.items():
                row = totals[dish]
                row.quantity += units
                share = Decimal(units) / main_units
                if line_income is None:
                    row.missing_income = True
                else:
                    row.income += line_income * share
                if line_cost is None:
                    row.missing_cost = True
                else:
                    row.cost += line_cost * share
    return totals


def combine(platforms):
    grouped = defaultdict(list)
    for totals in platforms:
        for dish, row in totals.items():
            grouped[dish].append(row)

    rows = []
    for dish, values in sorted(grouped.items()):
        quantity = sum(row.quantity for row in values)
        income = sum(row.income for row in values)
        cost = sum(row.cost for row in values)
        status = "ok"
        margin = None
        if any(row.missing_cost for row in values):
            status = "missing_cost"
        elif income <= 0 or any(row.missing_income for row in values):
            status = "missing_income"
        else:
            margin = float((income - cost) / income)
        rows.append(dict(dish=dish, quantity=quantity, margin=margin, status=status))
    return rows
