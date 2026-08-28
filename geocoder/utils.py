import os
import time
import json
import random
import threading
from typing import List, Dict, Any, Optional
import requests
import openpyxl
from django.conf import settings
import logging

logger = logging.getLogger(__name__)

thread_local = threading.local()
cache_lock = threading.Lock()
address_cache: Dict[str, str] = {}

# Global session for authentication headers (dt-req-info) to be injected here
global_session = requests.Session()


def build_dt_req_info(app_id: str, token: str, tenant_id: int) -> str:
    info = {"appId": app_id, "token": token, "tenantId": tenant_id, "ignoreTenant": "false"}
    return json.dumps(info, separators=(",", ":"))


def update_session_token(token: str, app_id: str, tenant_id: int):
    """Inject dt-req-info into global_session headers. Do NOT set global Content-Type here."""
    header_json = build_dt_req_info(app_id, token, tenant_id)
    # Only inject dt-req-info (and keep other headers intact)
    global_session.headers.update({
        "dt-req-info": header_json
    })
    logger.info("global_session: dt-req-info injected")


def login_account(account: str, pwd: str, auth_url: str, timeout: int = 10) -> Optional[str]:
    """Call auth API (using global_session) and inject dt-req-info into global_session on success.
    Returns token on success, or None on failure.
    """
    payload = {"account": account, "pwd": pwd, "tenantId": getattr(settings, "DEFAULT_TENANT_ID", 0)}
    try:
        resp = global_session.post(auth_url, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        if data.get("success") or data.get("code") == 200:
            user_data = data.get("data") or {}
            token = user_data.get("token")
            if token:
                update_session_token(token, getattr(settings, "APP_ID", "200"), getattr(settings, "DEFAULT_TENANT_ID", 0))
                return token
            else:
                logger.error("auth response missing token")
        else:
            logger.error("auth failed: %s", data.get("msg"))
    except requests.RequestException:
        logger.exception("auth request exception")
    except ValueError:
        logger.exception("auth returned non-JSON")
    return None


def get_thread_session():
    s = getattr(thread_local, "session", None)
    if s is None:
        s = requests.Session()
        # copy authentication header(s) from global_session (e.g., dt-req-info)
        s.headers.update(global_session.headers)
        thread_local.session = s
    return s


def normalize_coord(lng, lat, precision=6):
    try:
        return f"{float(lng):.{precision}f}_{float(lat):.{precision}f}"
    except Exception:
        return f"{lng}_{lat}"


def reverse_geocode_with_retries(lng, lat, url, timeout=10, max_retries=3, initial_backoff=1.0):
    try:
        payload = {"lon": float(lng), "lat": float(lat)}
    except Exception:
        return "REQUEST_ERROR"
    backoff = initial_backoff
    sess = get_thread_session()
    for attempt in range(1, max_retries + 1):
        try:
            resp = sess.post(
                url,
                data=payload,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=timeout,
            )
            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError:
                    return "接口返回: 非JSON响应"
                if data.get("code") == 200 or data.get("success") is True:
                    d = data.get("data")
                    if isinstance(d, (str, int, float)):
                        return str(d)
                    if isinstance(d, dict):
                        return d.get("address") or d.get("result") or json.dumps(d, ensure_ascii=False)
                    if isinstance(d, list):
                        first = d[0] if d else ""
                        if isinstance(first, dict):
                            return first.get("address") or json.dumps(first, ensure_ascii=False)
                        return str(first)
                    return d or ""
                else:
                    return f"接口返回: {data.get('msg', '未知错误')}"
            elif resp.status_code in (429, 500, 502, 503, 504):
                sleep_for = backoff * (0.5 + random.random())
                time.sleep(sleep_for)
                backoff *= 2
            else:
                return f"状态码异常: {resp.status_code}"
        except requests.RequestException:
            sleep_for = backoff * (0.5 + random.random())
            time.sleep(sleep_for)
            backoff *= 2
    return "REQUEST_ERROR"


def process_uploaded_file(input_path: str, output_path: str,
                          api_url: str,
                          timeout: int = 10,
                          max_workers: int = 4,
                          max_retries: int = 3,
                          interval: float = 0):
    wb = openpyxl.load_workbook(input_path)
    ws = wb.active
    headers = [cell.value for cell in ws[1]]
    try:
        lng_col = headers.index("wgs84Lng") + 1
        lat_col = headers.index("wgs84Lat") + 1
    except ValueError:
        raise RuntimeError("缺少 wgs84Lng 或 wgs84Lat 列")
    try:
        res_col = headers.index("geocoded_address") + 1
    except ValueError:
        res_col = ws.max_column + 1
        ws.cell(row=1, column=res_col, value="geocoded_address")
    tasks = []
    for r in range(2, ws.max_row + 1):
        lng = ws.cell(row=r, column=lng_col).value
        lat = ws.cell(row=r, column=lat_col).value
        cur_addr = ws.cell(row=r, column=res_col).value
        if lng is None or lat is None:
            ws.cell(row=r, column=res_col, value="无坐标数据")
            continue
        key = normalize_coord(lng, lat)
        if cur_addr:
            with cache_lock:
                address_cache[key] = cur_addr
        else:
            with cache_lock:
                if key in address_cache:
                    ws.cell(row=r, column=res_col, value=address_cache[key])
                else:
                    tasks.append((r, lng, lat, key))
    total = len(tasks)
    if total > 0:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        def worker(task):
            r, lng, lat, key = task
            addr = reverse_geocode_with_retries(lng, lat, api_url, timeout, max_retries)
            with cache_lock:
                address_cache[key] = addr
            if interval and interval > 0:
                time.sleep(interval)
            return r, addr
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures = [ex.submit(worker, t) for t in tasks]
            for fut in as_completed(futures):
                r, addr = fut.result()
                ws.cell(row=r, column=res_col, value=addr)
    wb.save(output_path)
    return output_path
