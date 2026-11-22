"""Historical NG expiration and EIA delivery-month checks; no live requests."""

from datetime import date

import pytest

from data.eia.natgas.prices.contracts import dated_contract, last_trading_date


# The EIA reports name the delivery months and mark the expiring contracts.
# Their dates check both sides of the boundary independently of rank labels.
# https://www.eia.gov/naturalgas/weekly/archivenew_ngwu/2014/05_01/
# https://www.eia.gov/naturalgas/weekly/archivenew_ngwu/2018/03_29/
# https://www.eia.gov/naturalgas/weekly/archivenew_ngwu/2018/05_31/
# https://www.eia.gov/naturalgas/weekly/archivenew_ngwu/2020/12_03/
# https://www.eia.gov/naturalgas/weekly/archivenew_ngwu/2022/01_06/
# https://www.eia.gov/naturalgas/weekly/archivenew_ngwu/2023/11_30/
# https://www.eia.gov/naturalgas/weekly/archivenew_ngwu/2024/03_28/
@pytest.mark.parametrize("day,rank,contract", [
    ("2014-04-28", 1, "NGK14"),
    ("2014-04-28", 2, "NGM14"),
    ("2014-04-29", 2, "NGN14"),
    ("2018-03-27", 1, "NGJ18"),
    ("2018-03-28", 1, "NGK18"),
    ("2018-05-29", 2, "NGN18"),
    ("2018-05-30", 2, "NGQ18"),
    ("2020-11-25", 1, "NGZ20"),
    ("2020-11-25", 2, "NGF21"),
    ("2020-11-27", 2, "NGG21"),
    ("2021-12-28", 2, "NGG22"),
    ("2021-12-29", 1, "NGF22"),
    ("2021-12-29", 2, "NGG22"),
    ("2021-12-30", 2, "NGH22"),
    ("2021-12-31", 2, "NGH22"),
    ("2023-11-28", 2, "NGF24"),
    ("2023-11-29", 2, "NGG24"),
    ("2023-11-28", 3, "NGG24"),
    ("2023-11-29", 3, "NGH24"),
    ("2023-11-28", 4, "NGH24"),
    ("2023-11-29", 4, "NGJ24"),
    ("2024-03-26", 2, "NGK24"),
    ("2024-03-27", 2, "NGM24"),
])
def test_dated_contract_matches_historical_delivery_months(day, rank, contract):
    assert dated_contract(date.fromisoformat(day), rank) == contract


@pytest.mark.parametrize("month,expected", [
    ("2014-05-01", "2014-04-28"),
    ("2016-12-01", "2016-11-28"),  # Thanksgiving Thursday is excluded, Friday counts.
    ("2018-04-01", "2018-03-27"),  # Good Friday is excluded.
    ("2018-06-01", "2018-05-29"),  # Memorial Day is excluded.
    ("2020-12-01", "2020-11-25"),
    ("2021-06-01", "2021-05-26"),  # Memorial Day falls on the final calendar day.
    ("2022-01-01", "2021-12-29"),  # Dec 31 was a settlement business day.
    ("2023-12-01", "2023-11-28"),
    ("2024-04-01", "2024-03-26"),
])
def test_expiration_uses_historical_settlement_business_days(month, expected):
    assert last_trading_date(date.fromisoformat(month)) == date.fromisoformat(expected)


@pytest.mark.parametrize("day", [date(2014, 4, 4), date(2024, 4, 8), date(2024, 4, 6), "2024-04-05"])
def test_unverified_dates_are_rejected(day):
    with pytest.raises(ValueError, match="Trade date"):
        dated_contract(day, 2)


@pytest.mark.parametrize("rank", [0, 5, True, 2.0, "2"])
def test_invalid_ranks_are_rejected(rank):
    with pytest.raises(ValueError, match="rank"):
        dated_contract(date(2024, 4, 5), rank)


@pytest.mark.parametrize("month", [date(2014, 4, 1), date(2024, 6, 1), date(2024, 4, 2)])
def test_expiration_calendar_does_not_extrapolate(month):
    with pytest.raises(ValueError, match="Delivery month"):
        last_trading_date(month)
