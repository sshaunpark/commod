"""Resolve EIA futures ranks to dated NYMEX contracts for the archived window.

NYMEX rule 220102.F keeps the expiring contract first through its last trading
day. EIA advances the ranks on the following trading day. Expiration uses
settlement business days, not every day on which Globex accepts trades.
"""

from datetime import date
from functools import lru_cache

import pandas as pd
from pandas.tseries.holiday import (
    AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr,
    USMemorialDay, USPresidentsDay, USThanksgivingDay, nearest_workday,
    sunday_to_monday,
)
from pandas.tseries.offsets import CustomBusinessDay


FIRST_TRADE_DATE = date(2014, 4, 6)
LAST_TRADE_DATE = date(2024, 4, 5)
MONTH_CODES = "FGHJKMNQUVXZ"


class _NymexSettlementCalendar(AbstractHolidayCalendar):
    # These rules are scoped to 2014–2024. In particular, a Saturday New Year's
    # Day does not close the preceding Friday: CME settled on 2021-12-31.
    # Juneteenth became a CME settlement holiday in 2022. Early closes remain
    # business days, including the Friday following Thanksgiving.
    rules = [
        Holiday("New Year's Day", month=1, day=1, observance=sunday_to_monday),
        USMartinLutherKingJr,
        USPresidentsDay,
        GoodFriday,
        USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay,
        USThanksgivingDay,
        Holiday("Christmas", month=12, day=25, observance=nearest_workday),
    ]


_BUSINESS_DAY = CustomBusinessDay(calendar=_NymexSettlementCalendar())


def settlement_dates(start_date: date, end_date: date) -> pd.DatetimeIndex:
    """Historical settlement dates within the supported EIA price window."""
    if (type(start_date) is not date or type(end_date) is not date
            or not FIRST_TRADE_DATE <= start_date <= end_date <= LAST_TRADE_DATE):
        raise ValueError("Settlement date bounds must be within 2014-04-06 through 2024-04-05.")
    return pd.date_range(start_date, end_date, freq=_BUSINESS_DAY)


@lru_cache(maxsize=128)
def last_trading_date(delivery_month: date) -> date:
    """Third settlement business day before a supported delivery month begins.

    The bounded historical window avoids projecting today's holiday rules onto
    unverified years or later exchange schedule changes.
    """
    if (type(delivery_month) is not date or delivery_month.day != 1
            or not date(2014, 5, 1) <= delivery_month <= date(2024, 5, 1)):
        raise ValueError("Delivery month must be its first day, from May 2014 through May 2024.")
    return (pd.Timestamp(delivery_month) - 3 * _BUSINESS_DAY).date()


def _add_months(month: date, count: int) -> date:
    year, offset = divmod(month.year * 12 + month.month - 1 + count, 12)
    return date(year, offset + 1, 1)


@lru_cache(maxsize=8192)
def dated_contract(trade_date: date, rank: int) -> str:
    """Identify the unadjusted delivery contract underlying an EIA observation."""
    if (type(trade_date) is not date or trade_date.weekday() >= 5
            or not FIRST_TRADE_DATE <= trade_date <= LAST_TRADE_DATE):
        raise ValueError("Trade date must be a weekday within 2014-04-06 through 2024-04-05.")
    if type(rank) is not int or rank not in (1, 2, 3, 4):
        raise ValueError("EIA contract rank must be an integer from 1 through 4.")
    front_month = _add_months(trade_date.replace(day=1), 1)
    if trade_date > last_trading_date(front_month):
        front_month = _add_months(front_month, 1)
    delivery_month = _add_months(front_month, rank - 1)
    return f"NG{MONTH_CODES[delivery_month.month - 1]}{delivery_month.year % 100:02d}"
