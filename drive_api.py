#!/usr/bin/env python3
"""Cloud Drive API — Hermes 网盘工具 (115/夸克/光鸭)

115 部分使用 py115 SDK，支持扫码登录 + Cookie 登录。
夸克和光鸭仍然使用 curl 直调 API。
"""

import base64
import hashlib
import inspect
import os, sys, json, subprocess, tempfile, time
import urllib.parse
import urllib.error
import urllib.request

ENV_PATH = os.environ.get(
    "HERMES_ENV_PATH",
    os.path.join(
        os.environ.get("HERMES_HOME", os.path.expanduser("~/.hermes")),
        ".env"
    )
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ============ 环境变量工具 ============

def _from_env_file(key):
    """从 .env 文件读取变量（优先当前 profile，fallback 到全局）"""
    paths = [ENV_PATH]
    global_env = os.path.expanduser("~/.hermes/.env")
    if global_env != ENV_PATH and os.path.exists(global_env):
        paths.append(global_env)
    for env_path in paths:
        if not os.path.exists(env_path):
            continue
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line.startswith(f"{key}="):
                    return line.split("=", 1)[1].strip("\"'")
                if line.startswith(f"export {key}="):
                    return line.split("=", 1)[1].strip("\"'")
    return None

def _save_env_file(key, value):
    """Create or update one key in ~/.hermes/.env."""
    os.makedirs(os.path.dirname(ENV_PATH), exist_ok=True)
    lines = []
    found = False
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, encoding="utf-8") as f:
            lines = f.readlines()
    new_line = f'{key}="{value}"\n'
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(f"{key}=") or stripped.startswith(f"export {key}="):
            prefix = "export " if stripped.startswith("export ") else ""
            lines[i] = f'{prefix}{new_line}'
            found = True
            break
    if not found:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(new_line)
    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.writelines(lines)

def get_credentials():
    """获取所有网盘凭证"""
    return {
        "pan115": os.environ.get("PAN115_COOKIE") or _from_env_file("PAN115_COOKIE"),
        "quark": os.environ.get("QUARK_COOKIE") or _from_env_file("QUARK_COOKIE"),
        "guangya_access": os.environ.get("GUANGYA_ACCESS_TOKEN") or _from_env_file("GUANGYA_ACCESS_TOKEN"),
        "guangya_refresh": os.environ.get("GUANGYA_REFRESH_TOKEN") or _from_env_file("GUANGYA_REFRESH_TOKEN"),
    }

def check():
    """检查凭证状态"""
    creds = get_credentials()
    results = []
    if creds["pan115"]:
        results.append(("pan115", "115 网盘", "✅"))
    else:
        results.append(("pan115", "115 网盘", "❌ 缺 PAN115_COOKIE"))
    if creds["quark"]:
        results.append(("quark", "夸克网盘", "✅"))
    else:
        results.append(("quark", "夸克网盘", "❌ 缺 QUARK_COOKIE"))
    if creds["guangya_access"]:
        results.append(("guangya", "光鸭云盘", "✅"))
    else:
        results.append(("guangya", "光鸭云盘", "❌ 缺 GUANGYA_ACCESS_TOKEN"))
    return results, creds


# ============ 115 网盘 (py115 SDK) ============

_115_CLOUD = None  # 单例 Cloud 实例

PAN115_QRCODE_CLIENT = "web"
PAN115_QRCODE_EXPIRED = 40199002

def _add_local_deps_to_path():
    """Allow local smoke-test deps without requiring global installation."""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = (
        os.path.join(script_dir, "..", ".deps"),
        os.path.join(script_dir, "..", "..", ".deps"),
    )
    for path in candidates:
        path = os.path.abspath(path)
        if os.path.isdir(path) and path not in sys.path:
            sys.path.insert(0, path)

def _install_py115_py311_compat():
    """Patch py115 0.1.x on Python 3.11 before importing it."""
    import types
    if not hasattr(types, "get_original_bases"):
        def get_original_bases(cls):
            return getattr(cls, "__orig_bases__", cls.__bases__)
        types.get_original_bases = get_original_bases

def _build_py115_credential(cookie_dict):
    from py115.types import Credential

    params = inspect.signature(Credential).parameters
    kwargs = {}
    for name, cookie_key in (("uid", "UID"), ("cid", "CID"), ("kid", "KID"), ("seid", "SEID")):
        if name in params:
            kwargs[name] = cookie_dict.get(cookie_key)
    return Credential(**kwargs)

def _cookie_string(cookie_dict):
    pairs = []
    for key in ("UID", "CID", "KID", "SEID"):
        value = cookie_dict.get(key)
        if value:
            pairs.append(f"{key}={value}")
    return "; ".join(pairs)

def _credential_to_cookie_dict(credential):
    if credential is None:
        return {}
    if hasattr(credential, "to_dict"):
        raw = credential.to_dict()
    elif isinstance(credential, dict):
        raw = credential
    else:
        raw = vars(credential)
    return {
        str(key).upper(): value
        for key, value in raw.items()
        if value is not None
    }

def _export_py115_credential(cloud):
    for method_name in ("export_credentail", "export_credential"):
        method = getattr(cloud, method_name, None)
        if method:
            return method()
    return None

def _pan115_http_json(url, data=None, timeout=35):
    headers = {
        "User-Agent": "Mozilla/5.0 115Browser/27.0.0.0",
        "Accept": "application/json, text/plain, */*",
    }
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))

def _pan115_cookie():
    return get_credentials().get("pan115")

def _pan115_cookie_parts():
    cookie = _pan115_cookie() or ""
    parts = {}
    for part in cookie.split(";"):
        if "=" in part:
            key, value = part.strip().split("=", 1)
            parts[key.strip().upper()] = value.strip()
    return parts

def _pan115_api_json(method, path, params=None, data=None, base_url="https://webapi.115.com", timeout=35):
    cookie = _pan115_cookie()
    if not cookie:
        return {"error": "PAN115_COOKIE is not set"}
    url = f"{base_url}{path}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    body = None
    headers = {
        "Cookie": cookie,
        "User-Agent": "Mozilla/5.0 115Browser/27.0.0.0",
        "Accept": "application/json, text/plain, */*",
    }
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
        return json.loads(text) if text.strip() else {"raw": text}
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = {"raw": text}
        return {"error": f"HTTP {e.code}", "data": payload}
    except Exception as e:
        return {"error": str(e)}

def pan115_upload_info():
    """Fetch 115 upload credentials without py115's broken UploadInfoApi path."""
    result = _pan115_upload_info_raw()
    if result.get("error"):
        return result
    user_id = result.get("user_id") or result.get("data", {}).get("user_id")
    userkey = result.get("userkey") or result.get("data", {}).get("userkey")
    if not user_id or not userkey:
        return {"error": "uploadinfo response missing user_id/userkey", "data": result}
    return {
        "status": "ok",
        "user_id": str(user_id),
        "userkey_prefix": str(userkey)[:8],
    }

def _pan115_upload_info_raw():
    return _pan115_api_json("GET", "/app/uploadinfo", base_url="https://proapi.115.com")

def _pan115_latest_app_version():
    result = _pan115_api_json("GET", "/1/web/1.0/api/getMultiVer", base_url="https://appversion.115.com")
    data = result.get("data") if isinstance(result, dict) else None
    if isinstance(data, dict):
        for key in ("PC-115chrome_x64", "PC-115chrome", "window_115_x64", "window_115"):
            version = (data.get(key) or {}).get("version_code")
            if version:
                return str(version)
    return "36.0.0"

def _sha1_file_upper(local_path):
    h = hashlib.sha1()
    size = 0
    with open(local_path, "rb") as f:
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            h.update(chunk)
    return h.hexdigest().upper(), size

def pan115_upload(local_path, target_cid="0", filename=None):
    """Upload one local file to 115 using py115 EC transport plus raw uploadinfo."""
    if not _pan115_cookie():
        return {"error": "PAN115_COOKIE is not set"}
    if not os.path.isfile(local_path):
        return {"error": f"local file not found: {local_path}"}

    _add_local_deps_to_path()
    try:
        _install_py115_py311_compat()
        import oss2
        from py115._internal import oss as pyoss
        from py115._internal.crypto.hash import digest_range
        from py115.lowlevel import Client
        from py115.lowlevel.api.upload import UploadInitApi, UploadTokenApi
        from py115.lowlevel.types import (
            CommonParams,
            UploadInitDoneResult,
            UploadInitOssResult,
            UploadInitSignResult,
        )
    except ImportError as e:
        return {"error": f"missing upload dependency: {e}. Install py115 and oss2."}

    upload_info = _pan115_upload_info_raw()
    if upload_info.get("error"):
        return upload_info
    user_id = upload_info.get("user_id") or upload_info.get("data", {}).get("user_id")
    userkey = upload_info.get("userkey") or upload_info.get("data", {}).get("userkey")
    if not user_id or not userkey:
        return {"error": "uploadinfo response missing user_id/userkey"}

    app_ver = _pan115_latest_app_version()
    filename = filename or os.path.basename(local_path)
    file_sha1, file_size = _sha1_file_upper(local_path)
    cookie_parts = _pan115_cookie_parts()
    lowlevel_cookies = {k: v for k, v in cookie_parts.items() if k in ("UID", "CID", "SEID", "KID")}

    cp = CommonParams(app_ver)
    cp.set_user_info(user_id, userkey)
    client = Client(timeout=90)
    client.add_to_user_agent(f"115Browser/{app_ver}")
    client.import_cookies(lowlevel_cookies)

    spec = UploadInitApi(cp, target_cid, filename, file_size, file_sha1)
    result = client.call_api(spec)
    if isinstance(result, UploadInitSignResult):
        with open(local_path, "rb") as f:
            sign_value = digest_range(f, result.sign_range)
        spec.update_token(result.sign_key, sign_value)
        result = client.call_api(spec)

    if isinstance(result, UploadInitDoneResult):
        return {
            "status": "rapid",
            "pickcode": result.pickcode,
            "file_name": filename,
            "file_size": file_size,
            "sha1": file_sha1,
            "appversion": app_ver,
        }

    if not isinstance(result, UploadInitOssResult):
        return {"error": "upload init returned an unsupported response", "appversion": app_ver}

    token = client.call_api(UploadTokenApi())
    auth = oss2.StsAuth(token.access_key_id, token.access_key_secret, token.security_token)
    bucket = oss2.Bucket(auth, pyoss.ENDPOINT, result.bucket, connect_timeout=90)
    callback = pyoss.replace_callback_sha1(result.callback, file_sha1)
    headers = {
        "x-oss-callback": base64.b64encode(callback.encode()).decode(),
        "x-oss-callback-var": base64.b64encode(result.callback_var.encode()).decode(),
    }
    oss_result = bucket.put_object_from_file(result.object, local_path, headers=headers)
    return {
        "status": "oss",
        "http_status": oss_result.status,
        "etag": getattr(oss_result, "etag", None),
        "file_name": filename,
        "file_size": file_size,
        "sha1": file_sha1,
        "appversion": app_ver,
    }

def _pan115_ls_http(cid="0"):
    result = _pan115_api_json("GET", "/files", params={
        "cid": cid,
        "offset": 0,
        "limit": 200,
        "show_dir": 1,
        "natsort": 1,
    })
    if result.get("error"):
        return result
    raw_files = result.get("data")
    if isinstance(raw_files, dict):
        raw_files = raw_files.get("list") or raw_files.get("files") or []
    if raw_files is None:
        raw_files = []
    files = _pan115_normalize_files(raw_files)
    return {"files": files, "source": "115-http", "raw_count": len(raw_files)}

def _pan115_normalize_files(raw_files):
    files = []
    for item in raw_files or []:
        if not isinstance(item, dict):
            continue
        is_dir = not bool(item.get("fid"))
        files.append({
            "name": item.get("n") or item.get("name") or item.get("file_name"),
            "id": item.get("cid") if is_dir else item.get("fid"),
            "cid": item.get("cid"),
            "fid": item.get("fid"),
            "pickcode": item.get("pc") or item.get("pick_code") or item.get("pickcode"),
            "is_dir": is_dir,
            "size": item.get("s") or item.get("size"),
            "sha1": item.get("sha") or item.get("sha1"),
            "updated_at": item.get("te") or item.get("tu") or item.get("updated_at"),
        })
    return files

def _pan115_search_http(keyword, dir_id="0"):
    result = _pan115_api_json("GET", "/files/search", params={
        "search_value": keyword,
        "cid": dir_id,
        "offset": 0,
        "limit": 100,
    })
    if result.get("error"):
        return result
    raw_files = result.get("data")
    if isinstance(raw_files, dict):
        raw_files = raw_files.get("list") or raw_files.get("files") or []
    if raw_files is None:
        raw_files = []
    return {"files": _pan115_normalize_files(raw_files), "source": "115-http", "raw_count": len(raw_files)}

def pan115_mkdir(parent_id, name):
    if not name:
        return {"error": "folder name is required"}
    result = _pan115_api_json("POST", "/files/add", data={"pid": parent_id, "cname": name})
    if result.get("error"):
        return result
    if result.get("state") is False or result.get("errno") not in (None, "", 0, "0"):
        return {"error": result.get("error") or result.get("message") or "mkdir failed", "data": result}
    return {"status": "ok", "source": "115-http", "data": result.get("data") or result}

def _pan115_http_bytes(url, timeout=35):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 115Browser/27.0.0.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()

def _pan115_qrcode_start_http(output_path=None):
    token_url = f"https://qrcodeapi.115.com/api/1.0/{PAN115_QRCODE_CLIENT}/1.0/token"
    token_json = _pan115_http_json(token_url)
    if token_json.get("state") != 1:
        return {"error": f"二维码 token 获取失败: {token_json}"}

    token = token_json.get("data") or {}
    uid = token.get("uid")
    sign = token.get("sign")
    token_time = token.get("time")
    if not uid or not sign or token_time is None:
        return {"error": f"二维码 token 数据不完整: {token_json}"}

    image_url = f"https://qrcodeapi.115.com/api/1.0/web/1.0/qrcode?qrfrom=1&client=0d&uid={urllib.parse.quote(str(uid))}"
    image_data = _pan115_http_bytes(image_url)
    if output_path is None:
        fd, output_path = tempfile.mkstemp(suffix=".png", prefix="115_qrcode_")
        os.close(fd)
    with open(output_path, "wb") as f:
        f.write(image_data)

    return {
        "session_ref": {
            "mode": "http",
            "client": PAN115_QRCODE_CLIENT,
            "uid": uid,
            "time": token_time,
            "sign": sign,
        },
        "qrcode_path": output_path,
        "image_bytes": len(image_data),
        "uid": uid,
        "message": "✅ 二维码已生成，请打开 115 App 扫码",
    }

def _pan115_qrcode_poll_http(session_ref):
    uid = session_ref["uid"]
    params = urllib.parse.urlencode({
        "uid": uid,
        "time": session_ref["time"],
        "sign": session_ref["sign"],
        "_": str(int(time.time())),
    })
    try:
        status_json = _pan115_http_json(f"https://qrcodeapi.115.com/get/status/?{params}", timeout=5)
    except TimeoutError:
        return {"status": "waiting", "message": "⏳ 等待扫码中..."}
    except urllib.error.URLError as e:
        if "timed out" in str(e.reason).lower():
            return {"status": "waiting", "message": "⏳ 等待扫码中..."}
        raise
    if status_json.get("code") == PAN115_QRCODE_EXPIRED:
        return {"status": "expired", "message": "⏰ 二维码已过期，请重新生成"}
    if status_json.get("state") not in (None, 1):
        return {"status": "error", "message": f"二维码状态获取失败: {status_json}"}

    data = status_json.get("data") or {}
    status = int(data.get("status", 0) or 0)
    if status == 0:
        return {"status": "waiting", "message": "⏳ 等待扫码中..."}
    if status == 1:
        return {"status": "scanned", "message": "✅ 已扫码，请在 115 App 中确认登录"}
    if status == 9:
        return {"status": "expired", "message": "⏰ 二维码已过期，请重新生成"}
    if status != 2:
        return {"status": "error", "message": f"未知二维码状态: {status_json}"}

    login_url = f"https://passportapi.115.com/app/1.0/{session_ref.get('client', PAN115_QRCODE_CLIENT)}/1.0/login/qrcode"
    login_json = _pan115_http_json(login_url, {"account": uid, "app": session_ref.get("client", PAN115_QRCODE_CLIENT)})
    if login_json.get("state") != 1:
        return {"status": "error", "message": f"扫码登录确认失败: {login_json}"}

    cookies = (login_json.get("data") or {}).get("cookie") or {}
    cookie_str = _cookie_string({str(k).upper(): v for k, v in cookies.items()})
    if not cookie_str:
        return {"status": "error", "message": f"扫码登录未返回 Cookie: {login_json}"}

    cloud_result = pan115_import_cookie(cookie_str)
    if "error" in cloud_result:
        cloud_result = None
    _save_env_file("PAN115_COOKIE", cookie_str)
    return {
        "status": "ok",
        "credential": {str(k).lower(): v for k, v in cookies.items()},
        "cookie": cookie_str,
        "message": "✅ 扫码登录成功！",
    }

def _get_py115_cloud():
    """获取 py115 Cloud 实例（延迟初始化 + 单例）"""
    global _115_CLOUD
    if _115_CLOUD is not None:
        return _115_CLOUD

    try:
        _install_py115_py311_compat()
        from py115 import Cloud
        from py115.types import Credential
    except ImportError:
        return None

    # 尝试用环境变量中的 Cookie 初始化
    cookie_str = get_credentials().get("pan115")
    if cookie_str:
        try:
            cookies = {}
            for part in cookie_str.split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    cookies[k.strip().upper()] = v.strip()
            cred = _build_py115_credential(cookies)
            cloud = Cloud(credential=cred)
            if cloud.import_credential(cred):
                _115_CLOUD = cloud
                return cloud
        except Exception:
            pass
    return None

def _py115_available():
    """检查 py115 是否可用"""
    return _get_py115_cloud() is not None

# --- 扫码登录 ---

def pan115_qrcode_start(output_path=None):
    """启动 115 扫码登录，保存二维码图片
    
    Args:
        output_path: 二维码图片保存路径，默认自动生成临时文件
    
    Returns:
        (session_id, qr_image_bytes, qr_image_path) 或 error dict
    """
    try:
        return _pan115_qrcode_start_http(output_path)
    except Exception as http_error:
        http_error_message = str(http_error)

    try:
        _install_py115_py311_compat()
        from py115 import Cloud
    except ImportError:
        return {"error": f"HTTP 扫码启动失败: {http_error_message}; py115 SDK 未安装，请运行: pip install py115"}

    try:
        cloud = Cloud()
        session = cloud.qrcode_start()  # QrcodeClient.WEB
        
        # 保存二维码图片
        if output_path is None:
            fd, output_path = tempfile.mkstemp(suffix=".png", prefix="115_qrcode_")
            os.close(fd)
        
        with open(output_path, "wb") as f:
            f.write(session.image_data)
        
        return {
            "session_ref": session,  # 内部引用，供 poll 使用
            "qrcode_path": output_path,
            "image_bytes": len(session.image_data),
            "uid": session._uid,
            "message": "✅ 二维码已生成，请打开 115 App 扫码"
        }
    except Exception as e:
        return {"error": f"扫码启动失败: HTTP={http_error_message}; py115={e}"}

def pan115_qrcode_poll(session_ref):
    """轮询扫码状态
    
    Args:
        session_ref: qrcode_start 返回的 session_ref
    
    Returns:
        {"status": "ok/allowed/expired/waiting/scanned/error", "message": ...}
    """
    if isinstance(session_ref, dict) and session_ref.get("mode") == "http":
        try:
            return _pan115_qrcode_poll_http(session_ref)
        except Exception as e:
            return {"status": "error", "message": f"轮询错误: {e}"}

    try:
        _install_py115_py311_compat()
        from py115 import Cloud
        
        cloud = Cloud()
        try:
            ok = cloud.qrcode_poll(session_ref)
            if ok:
                # 登录成功，获取凭证
                cred = _export_py115_credential(cloud)
                cookie_dict = _credential_to_cookie_dict(cred)
                
                # 导出到全局单例
                global _115_CLOUD
                _115_CLOUD = cloud
                
                cookie_str = _cookie_string(cookie_dict)
                return {
                    "status": "ok",
                    "credential": {str(k).lower(): v for k, v in cookie_dict.items()},
                    "cookie": cookie_str,
                    "message": "✅ 扫码登录成功！"
                }
            else:
                # 仍在等待扫码或已扫码未确认
                return {"status": "waiting", "message": "⏳ 等待扫码中..."}
        except Exception as e:
            if "expired" in str(e).lower():
                return {"status": "expired", "message": "⏰ 二维码已过期，请重新生成"}
            return {"status": "error", "message": f"轮询错误: {e}"}
    except ImportError:
        return {"error": "py115 SDK 未安装"}

async def pan115_qrcode_wait(session_ref, timeout=120, interval=3):
    """同步等待扫码完成（轮询直到成功/超时）
    
    Args:
        session_ref: qrcode_start 返回的 session_ref
        timeout: 超时秒数（默认 120）
        interval: 轮询间隔秒数（默认 3）
    
    Returns: pan115_qrcode_poll 结果
    """
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = pan115_qrcode_poll(session_ref)
        status = result.get("status", "")
        if status in ("ok", "expired", "error"):
            return result
        # 还在等待扫码
        time.sleep(interval)
    return {"status": "timeout", "message": f"⏰ 扫码超时（{timeout}秒），请重试"}

# --- Cookie 登录 ---

def pan115_import_cookie(cookie_str):
    """从 Cookie 字符串导入 115 凭证
    
    Args:
        cookie_str: "UID=xxx; CID=xxx; KID=xxx; SEID=xxx"
    """
    global _115_CLOUD
    _115_CLOUD = None
    try:
        _install_py115_py311_compat()
        from py115 import Cloud
        
        cookies = {}
        for part in cookie_str.split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                cookies[k.strip().upper()] = v.strip()
        
        cred = _build_py115_credential(cookies)
        cloud = Cloud(credential=cred)
        if cloud.import_credential(cred):
            _115_CLOUD = cloud
            _save_env_file("PAN115_COOKIE", _cookie_string(cookies))
            return {"status": "ok", "message": "✅ Cookie 导入成功"}
        return {"error": "凭证无效"}
    except ImportError:
        return {"error": "py115 SDK 未安装"}
    except Exception as e:
        return {"error": f"导入失败: {e}"}

# --- 文件操作 ---

def pan115_ls(cid="0"):
    """列出目录"""
    # 优先用 py115
    cloud = _get_py115_cloud()
    if cloud:
        try:
            files = list(cloud.storage().list_files(cid))
            return {"files": [
                {
                    "name": f.name,
                    "id": f.file_id,
                    "is_dir": f.is_dir,
                    "size": f.file_size,
                    "type": f.file_type,
                    "updated_at": str(f.updated_at) if f.updated_at else None,
                }
                for f in files
            ]}
        except Exception as e:
            fallback = _pan115_ls_http(cid)
            if "error" not in fallback:
                fallback["warning"] = f"py115 ls failed, used HTTP fallback: {e}"
                return fallback
            return {"error": f"py115 ls failed: {e}; HTTP fallback failed: {fallback.get('error')}"}
    fallback = _pan115_ls_http(cid)
    if "error" not in fallback:
        return fallback
    # Fallback: curl 方式
    return {"error": "115 未登录，请先扫码或导入 Cookie"}

def pan115_search(keyword, dir_id="0"):
    """搜索文件（py115 支持）"""
    cloud = _get_py115_cloud()
    if cloud:
        try:
            files = list(cloud.storage().search_files(keyword, dir_id))
            return {"files": [
                {
                    "name": f.name,
                    "id": f.file_id,
                    "is_dir": f.is_dir,
                    "size": f.file_size,
                    "type": f.file_type,
                }
                for f in files
            ]}
        except Exception as e:
            fallback = _pan115_search_http(keyword, dir_id)
            if "error" not in fallback:
                fallback["warning"] = f"py115 search failed, used HTTP fallback: {e}"
                return fallback
            return {"error": f"py115 search failed: {e}; HTTP fallback failed: {fallback.get('error')}"}
    fallback = _pan115_search_http(keyword, dir_id)
    if "error" not in fallback:
        return fallback
    return {"error": "115 未登录"}

def pan115_offline_add(urls, save_dir_id=None):
    """添加离线下载任务（磁力/HTTP/电驴）"""
    cloud = _get_py115_cloud()
    if cloud:
        try:
            if isinstance(urls, str):
                urls = [urls]
            cloud.offline().add_urls(*urls, save_dir_id=save_dir_id)
            return {"status": "ok", "message": f"已添加 {len(urls)} 个离线任务"}
        except Exception as e:
            return {"error": f"离线下载失败: {e}"}
    return {"error": "115 未登录"}

def pan115_offline_list():
    """列出离线下载任务"""
    cloud = _get_py115_cloud()
    if cloud:
        try:
            tasks = list(cloud.offline().list())
            return {"tasks": [
                {
                    "name": t.name,
                    "id": t.file_id,
                    "status": str(t.status),
                    "size": t.file_size,
                    "progress": t.percent,
                }
                for t in tasks
            ]}
        except Exception as e:
            return {"error": f"获取离线列表失败: {e}"}
    return {"error": "115 未登录"}

def pan115_get_download_url(file_id):
    """获取文件下载链接"""
    cloud = _get_py115_cloud()
    if cloud:
        try:
            ticket = cloud.storage().get_download_url(file_id)
            return {
                "url": ticket.url,
                "file_name": ticket.file_name,
                "file_size": ticket.file_size,
                "headers": dict(ticket.headers),
            }
        except Exception as e:
            return {"error": f"获取下载链接失败: {e}"}
    return {"error": "115 未登录"}


# ============ 夸克网盘 (curl) ============

def quark(method, path, params=None, post_data=None):
    """夸克 API 调用"""
    cookie = get_credentials()["quark"]
    if not cookie:
        return {"error": "QUARK_COOKIE 未设置"}
    base_qs = "pr=ucpro&fr=pc&uc_param_str="
    url = f"https://drive-pc.quark.cn{path}?{base_qs}"
    if params:
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        url = f"{url}&{qs}"
    return _curl(method, url,
                 headers={"Cookie": cookie, "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"},
                 data=post_data)

def quark_ls(pdir_fid="0"):
    """列出夸克目录"""
    return quark("GET", "/1/clouddrive/file/sort", {"pdir_fid": pdir_fid, "_page": "1", "_size": "50"})

def quark_mkdir(parent_id, name):
    """创建文件夹"""
    return quark("POST", "/1/clouddrive/file", post_data={"pdir_fid": parent_id, "file_name": name, "dir_path": "", "dir_init_lock": False})

def quark_share_token(pwd_id, passcode=""):
    """获取分享 token"""
    return quark("POST", "/1/clouddrive/share/sharepage/token", post_data={"pwd_id": pwd_id, "passcode": passcode})

def quark_share_save(pwd_id, stoken, fid_token):
    """转存分享"""
    return quark("POST", "/1/clouddrive/share/sharepage/save", post_data={"pwd_id": pwd_id, "stoken": stoken, "fid_token": fid_token})


# ============ 光鸭云盘 (curl) ============

def guangya(method, path, post_data=None):
    """光鸭 API 调用"""
    creds = get_credentials()
    access_token = creds["guangya_access"]
    if not access_token:
        return {"error": "GUANGYA_ACCESS_TOKEN 未设置"}
    url = f"https://api.guangyapan.com{path}"
    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
    return _curl(method, url, headers=headers, data=post_data)

def guangya_ls(parent_id="0"):
    """列出光鸭目录"""
    return guangya("POST", "/userres/v1/file/get_file_list", {"parentId": parent_id, "page": 0, "pageSize": 100})

def guangya_mkdir(parent_id, name):
    """创建目录"""
    return guangya("POST", "/nd.bizuserres.s/v1/file/create_dir", {"parentId": parent_id, "dirName": name})


# ============ 通用 curl 封装 ============

def _curl(method, url, headers=None, data=None, timeout=30):
    """通用 curl 封装"""
    cmd = ["curl", "-s", "-X", method, url, "--max-time", str(timeout)]
    if headers:
        for k, v in headers.items():
            cmd += ["-H", f"{k}: {v}"]
    if data is not None:
        if isinstance(data, dict):
            cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(data)]
        else:
            cmd += ["-d", data]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            return {"error": r.stderr}
        return json.loads(r.stdout) if r.stdout.strip() else {"raw": r.stdout}
    except json.JSONDecodeError:
        return {"raw": r.stdout}
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    except Exception as e:
        return {"error": str(e)}


# ============ 主入口 ============

if __name__ == "__main__":
    available, _ = check()
    creds = get_credentials()
    has_any = any(bool(value) for value in creds.values())
    has_115 = bool(creds.get("pan115"))

    if len(sys.argv) > 1:
        cmd = sys.argv[1]

        # --- 凭证检查 ---
        if cmd == "check":
            for key, name, status in available:
                print(f"  {status} {name} ({key})")
            sys.exit(0 if has_any else 1)

        # --- 115 扫码登录 ---
        elif cmd == "115-qrcode":
            result = pan115_qrcode_start()
            if "error" in result:
                print(f"❌ {result['error']}")
                sys.exit(1)
            print(result["message"])
            print(f"📷 二维码图片: {result['qrcode_path']}")
            print("请用 115 App 扫码")

        elif cmd == "115-qrcode-wait":
            # 需要传入 session 引用，简化：重新生成并等待
            import time as _time
            result = pan115_qrcode_start()
            if "error" in result:
                print(f"❌ {result['error']}")
                sys.exit(1)
            qr_path = result.get("qrcode_path", "")
            timeout = int(sys.argv[2]) if len(sys.argv) > 2 else 120
            print(f"📷 二维码图片: {qr_path}")
            print(f"📷 二维码已生成，请在 {timeout} 秒内用 115 App 扫码")
            sys.stdout.flush()
            deadline = _time.time() + timeout
            interval = 3
            while _time.time() < deadline:
                r = pan115_qrcode_poll(result["session_ref"])
                if r.get("status") == "ok":
                    print(f"\n✅ 扫码登录成功！")
                    cookie = r.get("cookie", "")
                    print(f"🔑 Cookie: {cookie[:50]}...")
                    sys.exit(0)
                elif r.get("status") == "expired":
                    print(f"\n⏰ 二维码已过期")
                    sys.exit(1)
                elif r.get("status") == "error":
                    print(f"\n❌ {r.get('message', '未知错误')}")
                    sys.exit(1)
                sys.stdout.write("+" if r.get("status") == "scanned" else ".")
                sys.stdout.flush()
                remaining = deadline - _time.time()
                if remaining <= 0:
                    break
                _time.sleep(min(interval, remaining))
            print(f"\n⏰ 扫码超时")
            sys.exit(1)

        # --- 115 Cookie 导入 ---
        elif cmd == "115-import":
            cookie_str = sys.argv[2] if len(sys.argv) > 2 else None
            if not cookie_str:
                print("用法: drive_api.py 115-import \"UID=xxx; CID=xxx; KID=xxx; SEID=xxx\"")
                sys.exit(1)
            result = pan115_import_cookie(cookie_str)
            if "error" in result:
                print(f"❌ {result['error']}")
                sys.exit(1)
            print(f"✅ {result['message']}")

        # --- 115 文件操作 ---
        elif cmd == "115-ls":
            cid = sys.argv[2] if len(sys.argv) > 2 else "0"
            result = pan115_ls(cid)
            print(json.dumps(result, indent=2, ensure_ascii=False))

        elif cmd == "115-upload-info":
            result = pan115_upload_info()
            print(json.dumps(result, indent=2, ensure_ascii=False))

        elif cmd == "115-mkdir":
            if len(sys.argv) < 4:
                print("用法: drive_api.py 115-mkdir <parent_cid> <文件夹名>")
                sys.exit(1)
            result = pan115_mkdir(sys.argv[2], sys.argv[3])
            print(json.dumps(result, indent=2, ensure_ascii=False))

        elif cmd == "115-upload":
            if len(sys.argv) < 3:
                print("用法: drive_api.py 115-upload <本地路径> [目标cid] [文件名]")
                sys.exit(1)
            target_cid = sys.argv[3] if len(sys.argv) > 3 else "0"
            file_name = sys.argv[4] if len(sys.argv) > 4 else None
            result = pan115_upload(sys.argv[2], target_cid, file_name)
            print(json.dumps(result, indent=2, ensure_ascii=False))

        elif cmd == "115-search":
            keyword = sys.argv[2] if len(sys.argv) > 2 else None
            if not keyword:
                print("用法: drive_api.py 115-search <关键词>")
                sys.exit(1)
            dir_id = sys.argv[3] if len(sys.argv) > 3 else "0"
            result = pan115_search(keyword, dir_id)
            print(json.dumps(result, indent=2, ensure_ascii=False))

        elif cmd == "115-offline":
            urls = sys.argv[2:] if len(sys.argv) > 2 else None
            if not urls:
                print("用法: drive_api.py 115-offline <磁力链接或HTTP链接> [...]")
                sys.exit(1)
            result = pan115_offline_add(urls)
            print(json.dumps(result, indent=2, ensure_ascii=False))

        elif cmd == "115-offline-list":
            result = pan115_offline_list()
            print(json.dumps(result, indent=2, ensure_ascii=False))

        elif cmd == "115-dl":
            file_id = sys.argv[2] if len(sys.argv) > 2 else None
            if not file_id:
                print("用法: drive_api.py 115-dl <文件ID>")
                sys.exit(1)
            result = pan115_get_download_url(file_id)
            print(json.dumps(result, indent=2, ensure_ascii=False))

        # --- 旧版 115 兼容命令 ---
        elif cmd == "115" and len(sys.argv) > 2:
            action = sys.argv[2]
            if action == "ls":
                cid = sys.argv[3] if len(sys.argv) > 3 else "0"
                result = pan115_ls(cid)
                print(json.dumps(result, indent=2, ensure_ascii=False))
            else:
                print(f"用法: {sys.argv[0]} 115 ls [cid]")

        # --- 夸克 ---
        elif cmd == "quark" and len(sys.argv) > 2:
            action = sys.argv[2]
            if action == "ls":
                pid = sys.argv[3] if len(sys.argv) > 3 else "0"
                print(json.dumps(quark_ls(pid), indent=2, ensure_ascii=False))
            elif action == "mkdir" and len(sys.argv) >= 5:
                print(json.dumps(quark_mkdir(sys.argv[3], sys.argv[4]), indent=2, ensure_ascii=False))
            else:
                print(f"用法: {sys.argv[0]} quark ls [pdir_fid]")
                print(f"      {sys.argv[0]} quark mkdir <parent_id> <name>")

        # --- 光鸭 ---
        elif cmd == "guangya" and len(sys.argv) > 2:
            action = sys.argv[2]
            if action == "ls":
                pid = sys.argv[3] if len(sys.argv) > 3 else "0"
                print(json.dumps(guangya_ls(pid), indent=2, ensure_ascii=False))
            elif action == "mkdir" and len(sys.argv) >= 5:
                print(json.dumps(guangya_mkdir(sys.argv[3], sys.argv[4]), indent=2, ensure_ascii=False))
            else:
                print(f"用法: {sys.argv[0]} guangya ls [parent_id]")
                print(f"      {sys.argv[0]} guangya mkdir <parent_id> <name>")

        else:
            print("未知命令。可用:")
            print("  check                    - 检查凭证")
            print("  115-qrcode               - 生成 115 扫码二维码")
            print("  115-qrcode-wait [秒数]    - 生成二维码并等待扫码")
            print('  115-import "UID=..."     - 导入 115 Cookie')
            print("  115-ls [cid]             - 列出目录")
            print("  115-upload-info          - 检查 115 上传凭证接口")
            print("  115-mkdir <cid> <name>   - 创建 115 文件夹")
            print("  115-upload <path> [cid] [name] - 上传文件到 115")
            print("  115-search <关键词>       - 搜索文件")
            print("  115-offline <链接> [...]  - 添加离线下载")
            print("  115-offline-list          - 离线任务列表")
            print("  115-dl <file_id>          - 获取下载链接")
            print("  quark ls [pdir_fid]       - 夸克列目录")
            print("  quark mkdir <pid> <name>  - 夸克创建文件夹")
            print("  guangya ls [parent_id]    - 光鸭列目录")
            print("  guangya mkdir <pid> <n>   - 光鸭创建文件夹")
    else:
        if not has_any:
            print("❌ 未检测到任何网盘凭证")
            print("请将以下变量添加到 ~/.hermes/.env 中：")
            print('  PAN115_COOKIE="UID=xxx; CID=xxx; KID=xxx; SEID=xxx"')
            print('  QUARK_COOKIE="__pus=xxx; __uu=xxx; ..."')
            print('  GUANGYA_ACCESS_TOKEN="xxx"')
            print('  GUANGYA_REFRESH_TOKEN="xxx"')
            print()
            print("或使用扫码登录（不含 Cookie 时自动启用）：")
            print("  drive_api.py 115-qrcode        - 生成二维码")
            print("  drive_api.py 115-qrcode-wait    - 生成并等待扫码")
        else:
            for key, name, status in available:
                print(f"  {status} {name}")
            if has_115 and _py115_available():
                print("  📡 115 (py115 SDK) - 支持扫码登录与文件搜索")
            print()
            print("用法:")
            print(f"  {sys.argv[0]} <命令> [参数]")
