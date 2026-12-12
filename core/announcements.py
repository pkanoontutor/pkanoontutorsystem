"""Announcement image builder: everything is drawn client-side on a canvas."""
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render


@login_required
def announcement_builder(request: HttpRequest) -> HttpResponse:
    if not request.user.is_staff:
        return HttpResponse(status=403)
    return render(request, "core/announcement_builder.html")


@login_required
def sheet_shelf_labels(request: HttpRequest) -> HttpResponse:
    """Printable A4 cards for the sheet shelves: code + subject + grade big,
    the long sheet title smaller, print date in the corner."""
    if not request.user.is_staff:
        return HttpResponse(status=403)
    from .models import Sheet
    sheets = [{
        "id": s.id, "code": s.code, "title": s.title,
        "subject": s.subject.name if s.subject_id else "",
        "grade": s.get_grade_level_display(), "active": s.is_active,
    } for s in Sheet.objects.select_related("subject").order_by("grade_level", "code")]
    return render(request, "core/sheet_shelf_labels.html", {"sheets": sheets})
