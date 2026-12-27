"""Sign-up links tied to a class: grade and time slot (optionally the request
type) are fixed for parents, and the request is booked into that class."""
from __future__ import annotations

import secrets

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse

from .models import AdmissionInquiry, AdmissionLink, TutoringClass

SLOT_FROM_CLASS = {"sat_morning": "sat_morning", "sat_afternoon": "sat_afternoon",
                   "sun_morning": "sun_morning", "sun_afternoon": "sun_afternoon"}


def active_link(code) -> AdmissionLink | None:
    code = (code or "").strip()
    if not code or len(code) > 20:
        return None
    return (AdmissionLink.objects.select_related("tutoring_class")
            .filter(code=code, is_active=True, tutoring_class__is_active=True).first())


def apply_to_form(form, link: AdmissionLink) -> None:
    """Lock the link's fields: disabled fields ignore what the browser sends."""
    locked = {"grade_level": link.grade_level, "preferred_time_slot": link.time_slot}
    if link.request_type:
        locked["request_type"] = link.request_type
    for name, value in locked.items():
        form.fields[name].initial = value
        form.fields[name].disabled = True
        form.initial[name] = value


def hide_queue(form, link) -> None:
    """Advance seat reservations moved to their own page (/reserve/); the
    admission form keeps the option only for a link locked to it."""
    if link and link.request_type == AdmissionInquiry.RequestType.QUEUE:
        return
    field = form.fields["request_type"]
    field.choices = [c for c in field.choices if c[0] != AdmissionInquiry.RequestType.QUEUE]


def _guess_grade(cls) -> str:
    name = (cls.name or "").replace(" ", "").lower()
    for value, label in AdmissionInquiry.GradeLevel.choices:
        if label.replace(" ", "").lower() in name or value in name:
            return value
    return ""


def _url(request, link) -> str:
    return request.build_absolute_uri(reverse("core:admission_inquiry") + f"?link={link.code}")


@login_required
def links_page(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        act = request.POST.get("action")
        raw = request.POST.get("id") or ""
        link = AdmissionLink.objects.filter(pk=int(raw)).first() if raw.isdigit() else None
        if act == "toggle" and link:
            link.is_active = not link.is_active
            link.save(update_fields=["is_active"])
            messages.success(request, ("เปิด" if link.is_active else "ปิด") + "ลิงก์แล้ว")
        elif act == "save":
            link = link or AdmissionLink(code=secrets.token_urlsafe(6)[:8])
            cid = request.POST.get("tutoring_class") or ""
            cls = TutoringClass.objects.filter(pk=int(cid)).first() if cid.isdigit() else None
            grade, slot = request.POST.get("grade_level"), request.POST.get("time_slot")
            rtype = request.POST.get("request_type") or ""
            if not cls or grade not in AdmissionInquiry.GradeLevel.values \
                    or slot not in AdmissionInquiry.PreferredTimeSlot.values \
                    or (rtype and rtype not in AdmissionInquiry.RequestType.values):
                messages.error(request, "กรุณาเลือกห้อง ระดับชั้น และรอบเวลาให้ครบ")
            else:
                link.tutoring_class, link.grade_level, link.time_slot, link.request_type = cls, grade, slot, rtype
                link.label = " ".join((request.POST.get("label") or "").split())[:200]
                link.save()
                messages.success(request, "บันทึกลิงก์แล้ว")
        return redirect("core:admission_links")

    classes = list(TutoringClass.objects.filter(is_active=True).order_by("time_slot", "name"))
    links = list(AdmissionLink.objects.select_related("tutoring_class").all())
    counts = {}
    for cid in AdmissionInquiry.objects.filter(is_completed=False, target_class__isnull=False).values_list("target_class_id", flat=True):
        counts[cid] = counts.get(cid, 0) + 1
    for l in links:
        l.url = _url(request, l)
        l.open_count = counts.get(l.tutoring_class_id, 0)
    return render(request, "core/admission_links.html", {
        "links": links,
        "classes": [{"id": c.id, "name": c.name, "slot": SLOT_FROM_CLASS.get(c.time_slot, ""), "grade": _guess_grade(c)} for c in classes],
        "grade_choices": AdmissionInquiry.GradeLevel.choices,
        "slot_choices": AdmissionInquiry.PreferredTimeSlot.choices,
        "type_choices": AdmissionInquiry.RequestType.choices,
        "general_url": request.build_absolute_uri(reverse("core:admission_inquiry")),
    })
