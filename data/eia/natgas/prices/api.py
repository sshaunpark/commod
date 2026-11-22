"""Read real EIA prices identified by their dated delivery contracts."""

from collections.abc import Sequence
from datetime import date
import re

import pandas as pd

from database.database import read_query


def get_prices(
    contracts: str | Sequence[str] | None = None,
    start_date: str | date | None = None,
    end_date: str | date | None = None,
) -> pd.DataFrame:
    """Return trade_date, contract, value, in dollars per MMBtu.

    Date bounds are inclusive. Contracts are dated symbols such as NGG24.
    Only prices published in EIA's ranks 1–4 are available for each contract;
    this is not its complete trading history. No returns or roll adjustment
    are calculated. Raw captures preserve the original source snapshots.
    """
    conditions, parameters = [], []
    if contracts is not None:
        selected = [contracts] if isinstance(contracts, str) else list(contracts)
        if any(not isinstance(contract, str) or not re.fullmatch(r"NG[FGHJKMNQUVXZ]\d{2}", contract)
               for contract in selected):
            raise ValueError("Use dated contract symbols such as NGG24.")
        conditions.append("contract IN (" + ", ".join("?" for _ in selected) + ")" if selected else "0")
        parameters.extend(selected)
    bounds = []
    for value in (start_date, end_date):
        if value is None:
            bounds.append(None)
        else:
            timestamp = pd.Timestamp(value)
            if pd.isna(timestamp):
                raise ValueError("Price date filters must contain valid dates.")
            bounds.append(timestamp.date().isoformat())
    if all(value is not None for value in bounds) and bounds[0] > bounds[1]:
        raise ValueError("start_date must not be after end_date.")
    for operator, value in zip((">=", "<="), bounds):
        if value is not None:
            conditions.append(f"trade_date {operator} ?")
            parameters.append(value)
    data = read_query(
        "SELECT trade_date, contract, value FROM eia_natgas_prices "
        f"WHERE {' AND '.join(conditions) or '1'} "
        "ORDER BY trade_date, substr(contract, 4, 2), substr(contract, 3, 1)",
        parameters, dtype={"value": "float64"},
    )
    data["trade_date"] = pd.to_datetime(data["trade_date"])
    return data
