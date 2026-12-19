"""Edit one sheet's details straight from the sheet inventory page."""
from __future__ import annotations

from django import forms
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from .models import Book, Sheet, SheetInventory, Subject


class SheetEditForm(forms.ModelForm):
    new_subject = forms.CharField(label="หรือเพิ่มวิชาใหม่", max_length=100, required=False)
    storage_location = forms.CharField(label="ตำแหน่งวางชีท", max_length=120, required=False)
    minimum_stock = forms.IntegerField(label="ขั้นต่ำที่ควรมี (เตือนใกล้หมด)", min_value=0, required=False)
    target_stock = forms.IntegerField(label="จำนวนที่ต้องการมีในคลัง", min_value=0, required=False)
    onedrive_url = forms.URLField(label="ลิงก์ไฟล์ (OneDrive)", max_length=2000, required=False)
    is_finished = forms.BooleanField(label="จบชีทแล้ว", required=False)

    class Meta:
        model = Sheet
        fields = ["code", "title", "subject", "grade_level", "total_pages", "total_questions", "source_book", "cover_image", "is_active"]

    def __init__(self, *args, inventory=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.inventory = inventory
        self.fields["subject"].queryset = Subject.objects.order_by("-is_active", "name")
        self.fields["subject"].required = False
        self.fields["subject"].label = "วิชา"
        self.order_fields(["code", "title", "subject", "new_subject", "grade_level"])
        self.fields["source_book"].queryset = Book.objects.order_by("code")
        if inventory and not self.is_bound:
            for f in ("storage_location", "minimum_stock", "target_stock", "onedrive_url", "is_finished"):
                self.initial[f] = getattr(inventory, f)

    def clean_subject(self):
        # runs before the model is validated, so a typed new subject must be
        # resolved here
        new = " ".join((self.data.get("new_subject") or "").split())[:100]
        if new:
            return Subject.objects.filter(name__iexact=new).first() or Subject.objects.create(name=new)
        if not self.cleaned_data.get("subject"):
            raise forms.ValidationError("เลือกวิชา หรือพิมพ์วิชาใหม่")
        return self.cleaned_data["subject"]


@login_required
def sheet_edit(request: HttpRequest, pk: int) -> HttpResponse:
    if not request.user.is_staff:
        return HttpResponse(status=403)
    sheet = get_object_or_404(Sheet.objects.select_related("subject"), pk=pk)
    inventory = SheetInventory.objects.filter(sheet=sheet).first()
    back = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        back = ""
    back = back or f"/sheet-inventory/?q={sheet.code}"
    form = SheetEditForm(request.POST or None, request.FILES or None, instance=sheet, inventory=inventory)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        inv = inventory or SheetInventory(sheet=obj)
        inv.storage_location = (form.cleaned_data.get("storage_location") or "").strip()
        inv.minimum_stock = form.cleaned_data.get("minimum_stock") or 0
        inv.target_stock = form.cleaned_data.get("target_stock") or 0
        inv.onedrive_url = form.cleaned_data.get("onedrive_url") or ""
        inv.is_finished = bool(form.cleaned_data.get("is_finished"))
        inv.updated_at = timezone.now()
        inv.save()
        return redirect(back)
    return render(request, "core/sheet_edit.html", {"form": form, "sheet": sheet, "back": back})
