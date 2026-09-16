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


def fetch_track_history(device_id: Optional[int] = None, device_number: Optional[str] = None,
                        start_time: str = None, end_time: str = None, timeout: int = 10) -> List[Dict[str, Any]]:
    """Fetch track history using the platform API, supports pagination and flexible data shapes."""
    if not start_time or not end_time:
        return []
    all_tracks: List[Dict[str, Any]] = []
    page_number = 1
    page_size = 500
    track_url = getattr(settings, "API_BASE_URL", "") + "/vms/vehicle/trajectory/query"
    while True:
        payload: Dict[str, Any] = {
            "startTime": start_time,
            "endTime": end_time,
            "pageInfo": {"number": page_number, "size": page_size}
        }
        if device_id is not None:
            payload["deviceId"] = device_id
        if device_number:
            payload["deviceNumber"] = device_number
        try:
            resp = global_session.post(track_url, json=payload, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            if data.get("success") or data.get("code") == 200:
                raw = data.get("data")
                if isinstance(raw, list):
                    tracks = raw
                elif isinstance(raw, dict):
                    for k in ("list", "rows", "records", "items", "data"):
                        if k in raw and isinstance(raw[k], list):
                            tracks = raw[k]
                            break
                    else:
                        tracks = []
                else:
                    tracks = []
                if not tracks:
                    break
                all_tracks.extend(tracks)
                page_number += 1
                if len(tracks) < page_size:
                    break
            else:
                break
        except Exception:
            logger.exception("fetch_track_history failed")
            break
    return all_tracks


def fetch_then_geocode(device_id: Optional[int], device_number: Optional[str], start_time: str, end_time: str,
                       max_workers: int = 4, max_retries: int = 3, interval: float = 0.0, timeout: int = 10) -> List[Dict[str, Any]]:
    """Fetch tracks then concurrently reverse-geocode them. Returns the list of tracks with 'geocoded_address'."""
    tracks = fetch_track_history(device_id=device_id, device_number=device_number, start_time=start_time, end_time=end_time, timeout=timeout)
    tasks = []
    for idx, track in enumerate(tracks):
        lng = track.get("wgs84Lng") or track.get("longitude") or track.get("lon")
        lat = track.get("wgs84Lat") or track.get("latitude") or track.get("lat")
        if lng is None or lat is None:
            track["geocoded_address"] = "无坐标数据"
            continue
        key = normalize_coord(lng, lat)
        with cache_lock:
            if key in address_cache:
                track["geocoded_address"] = address_cache[key]
            else:
                tasks.append((idx, lng, lat, key))
    total = len(tasks)
    if total > 0:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        def worker(t):
            idx, lng, lat, key = t
            addr = reverse_geocode_with_retries(lng, lat, getattr(settings, "API_BASE_URL", "") + getattr(settings, "API_GEOCODE_PATH", "/vms/tianditu/reverseGeocoder"), timeout=timeout, max_retries=max_retries)
            with cache_lock:
                address_cache[key] = addr
            if interval and interval > 0:
                time.sleep(interval)
            return idx, addr
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures = [ex.submit(worker, t) for t in tasks]
            for fut in as_completed(futures):
                try:
                    idx, addr = fut.result()
                    tracks[idx]["geocoded_address"] = addr
                except Exception:
                    logger.exception("geocode worker failed")
    return tracks
