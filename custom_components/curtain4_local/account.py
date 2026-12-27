"""One-time credential retrieval through SwitchBot's own HTTPS account API.

Endpoint details based on MIT KifKick/ha-switchbot-ble, pinned commit
246ea17e26f5d7ef6cc7c7109eb89e4a71fec1f2 (vendor/LICENSE).
No password/token stored or logged. Manual key entry requires no cloud.
"""
import re
import aiohttp

class AccountError(Exception):
    pass

async def fetch_key(session, username, password, mac):
    timeout = aiohttp.ClientTimeout(total=10)
    async def post(host, path, data, token=None):
        headers = {"authorization": token} if token else {}
        try:
            async with session.post(f"https://{host}.api.switchbot.net/{path}",
                                    json=data, headers=headers,
                                    timeout=timeout, allow_redirects=False) as response:
                if response.status != 200:
                    raise AccountError("SwitchBot rejected account request")
                result = await response.json()
            if result.get("statusCode", result.get("resultCode")) not in (100, 200):
                raise AccountError("SwitchBot rejected account request")
            return result.get("body", result.get("data"))
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, AttributeError):
            raise AccountError("SwitchBot account API unavailable") from None
    body = await post("account", "account/api/v1/user/login", {
        "clientId":"5nnwmhmsa9xxskm14hd85lm9bm",
        "username":username, "password":password, "grantType":"password", "verifyCode":""})
    token = body.get("access_token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        raise AccountError("No account access token")
    info = await post("account", "account/api/v1/user/userinfo", {}, token)
    region = info.get("botRegion") if isinstance(info, dict) else None
    if not isinstance(region, str) or not re.fullmatch(r"[a-z0-9-]{1,16}",region):
        raise AccountError("Unknown account region")
    result = await post("wonderlabs."+region, "wonder/keys/v1/communicate",
        {"device_mac": mac.replace(":","").upper(), "keyType":"user"}, token)
    key = result.get("communicationKey") if isinstance(result,dict) else None
    if not isinstance(key,dict):
        raise AccountError("Device key not available")
    if not isinstance(key.get("keyId"),str) or not isinstance(key.get("key"),str):
        raise AccountError("Device key not available")
    return key["keyId"],key["key"]
