"""Деньги передаются в копейках, годовая ставка — в сотых долях процента."""
from decimal import Decimal, ROUND_HALF_UP, localcontext


def rounded(value):
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def schedule(amount, months, rate):
    with localcontext() as context:
        context.prec = 50
        monthly = Decimal(rate) / 120000
        debt = Decimal(amount)
        regular = rounded(debt * monthly / (1 - (1 + monthly) ** -months)
                          if monthly else debt / months)
        balance = amount
        rows = []
        for month in range(1, months + 1):
            interest = rounded(balance * monthly)
            principal = balance if month == months else min(balance, max(0, regular - interest))
            remaining = balance - principal
            rows.append((month, balance, interest, principal, principal + interest, remaining))
            balance = remaining
        return regular, rows
