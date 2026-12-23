"""
LAST MILE DELIVERY - Conversion de montos a unidades minimas (centavos).

Las pasarelas (Stripe, Mercado Pago) reciben enteros en la unidad minima de
la moneda. ``int(monto * 100)`` trunca (19.99 -> 1998) y ademas cobra 100x en
monedas sin decimales (JPY, CLP, KRW...). Toda conversion de dinero pasa por
aqui: Decimal + ROUND_HALF_UP y la tabla oficial de monedas sin decimales.
"""

from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

# Monedas sin decimales segun Stripe
# (https://docs.stripe.com/currencies#zero-decimal).
ZERO_DECIMAL_CURRENCIES = frozenset({
    'bif', 'clp', 'djf', 'gnf', 'jpy', 'kmf', 'krw', 'mga', 'pyg',
    'rwf', 'ugx', 'vnd', 'vuv', 'xaf', 'xof', 'xpf',
})

# Monedas con 3 decimales (Stripe exige que el ultimo digito sea 0).
THREE_DECIMAL_CURRENCIES = frozenset({'bhd', 'jod', 'kwd', 'omr', 'tnd'})


def _decimal(amount):
    if isinstance(amount, Decimal):
        return amount
    try:
        # str() evita arrastrar el error binario del float (19.99 -> 19.989999...)
        return Decimal(str(amount))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f'Monto invalido: {amount!r}')


def decimales_moneda(currency):
    cur = (currency or '').strip().lower()
    if cur in ZERO_DECIMAL_CURRENCIES:
        return 0
    if cur in THREE_DECIMAL_CURRENCIES:
        return 3
    return 2


def to_minor_units(amount, currency='mxn'):
    """Monto en unidades mayores -> entero en la unidad minima de la moneda.

    >>> to_minor_units(19.99, 'mxn')
    1999
    >>> to_minor_units(1500, 'jpy')
    1500
    """
    d = _decimal(amount)
    exp = decimales_moneda(currency)
    if exp == 3:
        # Stripe: monedas de 3 decimales se mandan redondeadas a decenas
        # (un solo redondeo, a 2 decimales, para no redondear dos veces).
        return int((d * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP) * 10)
    factor = Decimal(10) ** exp
    return int((d * factor).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def from_minor_units(minor, currency='mxn'):
    """Entero en unidad minima -> Decimal en unidades mayores (2 decimales para MXN)."""
    exp = decimales_moneda(currency)
    factor = Decimal(10) ** exp
    q = Decimal(1).scaleb(-exp) if exp else Decimal('1')
    return (Decimal(int(minor or 0)) / factor).quantize(q, rounding=ROUND_HALF_UP)


def redondear(amount, currency='mxn'):
    """Redondea un monto en unidades mayores a los decimales de la moneda."""
    exp = decimales_moneda(currency)
    q = Decimal(1).scaleb(-exp) if exp else Decimal('1')
    return _decimal(amount).quantize(q, rounding=ROUND_HALF_UP)
