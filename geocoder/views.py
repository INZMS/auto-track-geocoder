import os
import uuid
from django.conf import settings
from django.shortcuts import render, redirect
from django.http import FileResponse, HttpResponse
from .forms import UploadFileForm, LoginForm
from .utils import process_uploaded_file, login_account


def index(request):
    form = UploadFileForm()
    logged_in = request.session.get("logged_in", False)
    return render(request, "upload.html", {"form": form, "logged_in": logged_in})


def login_view(request):
    error = None
    if request.method == "POST":
        form = LoginForm(request.POST)
        if form.is_valid():
            account = form.cleaned_data["account"]
            pwd = form.cleaned_data["password"]
            auth_url = settings.API_BASE_URL + settings.API_AUTH_PATH
            token = login_account(account, pwd, auth_url, timeout=settings.TIMEOUT)
            if token:
                request.session["logged_in"] = True
                return redirect("index")
            else:
                error = "鉴权失败，请检查账号/密码"
    else:
        form = LoginForm()
    return render(request, "login.html", {"form": form, "error": error})


def upload_file(request):
    if not request.session.get("logged_in", False):
        return redirect("login")
    if request.method == "POST":
        form = UploadFileForm(request.POST, request.FILES)
        if form.is_valid():
            f = form.cleaned_data["file"]
            tmp_name = f"{uuid.uuid4().hex}_{f.name}"
            input_path = os.path.join(settings.MEDIA_ROOT, tmp_name)
            with open(input_path, "wb") as fh:
                for chunk in f.chunks():
                    fh.write(chunk)
            output_name = f"processed_{tmp_name}"
            output_path = os.path.join(settings.MEDIA_ROOT, output_name)
            api_url = settings.API_BASE_URL + settings.API_GEOCODE_PATH
            try:
                process_uploaded_file(
                    input_path, output_path,
                    api_url=api_url,
                    timeout=settings.TIMEOUT,
                    max_workers=settings.DEFAULT_MAX_WORKERS,
                    max_retries=settings.DEFAULT_MAX_RETRIES,
                    interval=settings.DEFAULT_INTERVAL,
                )
                return redirect("download", filename=output_name)
            except Exception as e:
                return HttpResponse(f"处理失败: {e}", status=500)
    else:
        form = UploadFileForm()
    return render(request, "upload.html", {"form": form})


def download_file(request, filename):
    file_path = os.path.join(settings.MEDIA_ROOT, filename)
    if os.path.exists(file_path):
        resp = FileResponse(open(file_path, "rb"), as_attachment=True, filename=filename)
        return resp
    return HttpResponse("文件不存在", status=404)
