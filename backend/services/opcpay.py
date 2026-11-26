"""Server-only adapter. Purchase entries never grant local credits or membership."""
import os
from decimal import Decimal, InvalidOperation

import httpx
from fastapi import HTTPException

BASE_URL = 'https://ai6666.com/opcpay/api/pay/v1'
PACK_CENTS = (1, 600, 2000, 5000, 10000)


def pack_amount(option):
    """Only the seven fixed general-credit tiers; never trust browser amounts."""
    try:
        price = Decimal(str(option.get('price', '')))
        cents = price * 100
        if not cents.is_finite() or cents != cents.to_integral_value() or int(cents) not in PACK_CENTS:
            return None
        amount = int(cents)
        if (option.get('currency') != 'CNY' or option.get('billing_mode') != 'QUANTITY'
                or option.get('quota_unit') != 'POINT' or type(option.get('quota_amount')) is not int
                or option['quota_amount'] != amount):
            return None
        return amount
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        return None


def configured(project='general'):
    return bool(os.getenv('opcpay_membership_api_key' if project == 'membership' else 'opcpay_api_key', '').strip())


def call(path, payload=None, project='general'):
    key = os.getenv('opcpay_membership_api_key' if project == 'membership' else 'opcpay_api_key', '').strip()
    if not key:
        raise HTTPException(503, '支付宝购买尚未配置')
    try:
        with httpx.Client(timeout=25, follow_redirects=False) as client:
            response = client.request('GET' if payload is None else 'POST', BASE_URL + path,
                                      headers={'Authorization': 'Bearer ' + key}, json=payload)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError('invalid response')
        return data
    except (httpx.HTTPError, ValueError):
        # Never propagate upstream bodies, URLs or credential-bearing requests.
        raise HTTPException(502, '支付平台暂未确认，请稍后恢复原购买记录') from None


def project_call(project, path, payload=None):
    return call(path, payload) if project == 'general' else call(path, payload, project=project)


def catalog(project='general'):
    caps = project_call(project, '/capabilities')
    product = project_call(project, '/product')
    enabled = (caps.get('provider_configured') is True
               and caps.get('capabilities', {}).get('purchase_entry') is True
               and product.get('capability_status') == 'ENABLED')
    # A tier is available only when exactly one real SKU matches its price and quota.
    matches = {}
    for option in product.get('charging_options', []):
        amount = pack_amount(option)
        if amount is not None:
            matches.setdefault(amount, []).append(option)
    packs = [{'price_cents': n, 'credits': n,
              'option': matches[n][0] if len(matches.get(n, [])) == 1 else None} for n in PACK_CENTS]
    return {'configured': True, 'enabled': enabled, 'product': product, 'packs': packs,
            'transaction_query': caps.get('capabilities', {}).get('transaction_query') is True}
