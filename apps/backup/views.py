from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.views import View

from apps.core.crud import SingletonCrud
from apps.core.models import audit

from .models import BackupFile, BackupSettings
from .services import backup_dir, create_backup, read_backup, restore_backup


class BackupView(View):
    def get(self, request):
        return render(request, "backup/index.html", {"files": BackupFile.objects.all(), "s": BackupSettings.get()})

    def post(self, request):
        a = request.POST.get("action")
        if a == "create":
            bf = create_backup(note=request.POST.get("note", ""))
            audit(request, "backup-create", bf)
            messages.success(request, f"Backup {bf.filename} created.")
        elif a == "upload" and request.FILES.get("file"):
            f = request.FILES["file"]
            name = f"uploaded-{timezone.localtime():%Y%m%d-%H%M%S}.ehsb"
            with open(backup_dir() / name, "wb") as out:
                for chunk in f.chunks():
                    out.write(chunk)
            try:
                meta, _, _ = read_backup(backup_dir() / name, request.POST.get("passphrase") or None)
            except Exception as e:
                (backup_dir() / name).unlink(missing_ok=True)
                messages.error(request, f"Not a valid backup: {e}")
                return redirect("/backup/")
            BackupFile.objects.create(filename=name, size=f.size, kind="uploaded",
                                      note=f"From {meta.get('hostname')} {meta.get('created', '')[:16]}")
            messages.success(request, "Backup uploaded. Use Restore to load it.")
        elif a == "restore":
            bf = get_object_or_404(BackupFile, pk=request.POST.get("file"))
            if request.POST.get("confirm") != "RESTORE":
                messages.error(request, "Type RESTORE to confirm.")
                return redirect("/backup/")
            try:
                meta = restore_backup(backup_dir() / bf.filename, request.POST.get("passphrase") or None)
                messages.success(request, f"Restored backup from {meta.get('hostname')} ({meta.get('created', '')[:16]}).")
            except Exception as e:
                messages.error(request, f"Restore failed, nothing was changed: {e}")
            return redirect("/login/")
        elif a == "delete":
            bf = get_object_or_404(BackupFile, pk=request.POST.get("file"))
            (backup_dir() / bf.filename).unlink(missing_ok=True)
            bf.delete()
        return redirect("/backup/")


class DownloadView(View):
    def get(self, request, pk):
        bf = get_object_or_404(BackupFile, pk=pk)
        p = backup_dir() / bf.filename
        if not p.exists():
            raise Http404
        return FileResponse(open(p, "rb"), as_attachment=True, filename=bf.filename)


class SettingsCrud(SingletonCrud):
    model = BackupSettings
    slug = "settings"
    title = "Backup settings"
    icon = "bi-cloud-arrow-up"
    fields = ["keep", "passphrase", "include_history", "remote_kind", "sftp_host", "sftp_port", "sftp_user",
              "sftp_password", "sftp_path"]

    @classmethod
    def before_save(cls, request, obj, created):
        from apps.devices.models import encrypt
        if obj.sftp_password and not obj.sftp_password.startswith("gAAAA"):
            obj.sftp_password = encrypt(obj.sftp_password)


urlpatterns = [path("", BackupView.as_view()), path("<uuid:pk>/download/", DownloadView.as_view()),
               *SettingsCrud.urls()]
