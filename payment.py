"""Async Zarinpal v4 API client; all amounts are in Iranian toman at the bot boundary."""
import aiohttp

API_LIVE = "https://payment.zarinpal.com/pg/v4/payment"
API_SANDBOX = "https://sandbox.zarinpal.com/pg/v4/payment"

def _api(sandbox):
    return API_SANDBOX if sandbox else API_LIVE

async def _post(url, payload):
    timeout = aiohttp.ClientTimeout(total=25)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(url, json=payload) as response:
            data = await response.json(content_type=None)
            if response.status >= 400:
                raise RuntimeError(f"Zarinpal HTTP {response.status}: {data}")
            return data

async def create_payment(merchant_id, amount_toman, description, callback_url, sandbox=True):
    # Zarinpal API v4 amount is Rials; UI/database prices are Toman.
    payload = {"merchant_id": merchant_id, "amount": int(amount_toman) * 10,
               "description": description[:250], "callback_url": callback_url}
    data = await _post(_api(sandbox) + "/request.json", payload)
    result = data.get("data", {})
    if result.get("code") != 100 or not result.get("authority"):
        raise RuntimeError(f"درگاه درخواست پرداخت را نپذیرفت: {data.get('errors') or result}")
    authority = result["authority"]
    payment_url = ("https://sandbox.zarinpal.com/pg/StartPay/" if sandbox
                   else "https://www.zarinpal.com/pg/StartPay/") + authority
    return {"authority": authority, "payment_url": payment_url}

async def verify_payment(merchant_id, amount_toman, authority, sandbox=True):
    payload = {"merchant_id": merchant_id, "amount": int(amount_toman) * 10,
               "authority": authority}
    data = await _post(_api(sandbox) + "/verify.json", payload)
    result = data.get("data", {})
    # 100 = newly verified; 101 = already verified (idempotent retry).
    code = result.get("code")
    return {"success": code in (100, 101), "code": code,
            "ref_id": str(result.get("ref_id", "")), "raw": data}
