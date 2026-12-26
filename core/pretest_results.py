"""📊 Pre-test results: read the school's result PDFs (one per child), match
them to our applicants / students, and show them sortable, filterable, per
class, with an Excel export. The PDFs are read in memory and never stored."""
from __future__ import annotations

import json
import re
from io import BytesIO

import openpyxl
import pypdfium2
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from .models import Enrollment, PretestApplication, PretestResult, Student
from .pretest import _can_use, _student_label, split_name

SUBJECTS = [("math", "คณิต", "คณิต"), ("eng", "อังกฤษ", "อังกฤษ"), ("sci", "วิทย์", "วิทย"),
            ("thai", "ไทย", "ไทย"), ("soc", "สังคม", "สังคม")]
_ROW = re.compile(r"^(.+?) (\d+) (\d+(?:\.\d+)?) ([\d.]+) ([\d.]+) ([\d,]+)/([\d,]+) ([\d.]+) ([\d,]+)/([\d,]+)$", re.M)


def _n(x: str) -> int:
    return int(x.replace(",", ""))


def parse_result(text: str, filename: str = "") -> dict:
    """Fields of one 'ใบแจ้งผลการสอบ SSP Pre-Entrance' page. The name comes from
    the file name when it has one (ผลสอบ_0565_ชื่อ_นามสกุล.pdf): Thai text taken
    out of these PDFs repeats some letters."""
    text = text.replace("\r", "")
    out: dict = {"first": "", "last": ""}
    m = re.match(r"ผลสอบ_(\d+)_([^_]+)_(.+?)\.pdf$", filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])
    if m:
        out.update(seat=m[1], first=m[2], last=m[3])
    else:
        s = re.search(r"เลขที่นั่งสอบ\s*\n\s*(\d+)", text)
        n = re.search(r"ชื่อ - นามสกุล\s*\n(.+)", text)
        out["seat"] = s[1] if s else ""
        if n:
            out["first"], out["last"] = split_name(n[1])
    if not out["seat"]:
        raise ValueError("ไม่พบเลขที่นั่งสอบ")
    g = re.search(r"\nชั้น\s*\n\s*([ปม]\.\s?\d)", text)
    out["grade"] = g[1].replace(" ", "") if g else ""
    s = re.search(r"\nโรงเรียน\s*\n(.+)", text)
    out["school"] = s[1].strip()[:150] if s else ""
    t = re.search(r"คะแนนรวม\s*\n\s*([\d.]+)\s*/\s*(\d+)", text)
    if not t:
        raise ValueError("ไม่พบคะแนนรวม (ไม่ใช่ใบแจ้งผลสอบ?)")
    out["total"], out["total_full"] = float(t[1]), _n(t[2])
    t = re.search(r"คะแนน T รวม[^\n]*\n\s*([\d.]+)", text)
    out["t_score"] = float(t[1]) if t else None
    r = re.search(r"ดับที่ในชั้น[^\n]*\n\s*([\d,]+) จาก ([\d,]+)", text)
    out["rank_grade"], out["grade_count"] = (_n(r[1]), _n(r[2])) if r else (None, None)
    r = re.search(r"ดับที่รวมทุกชั้น[^\n]*\n\s*([\d,]+) จาก ([\d,]+)", text)
    out["rank_all"], out["all_count"] = (_n(r[1]), _n(r[2])) if r else (None, None)
    subjects = {}
    for row in _ROW.finditer(text):
        key = next((k for k, _l, word in SUBJECTS if word in row[1].replace(" ", "")), None)
        if key and key not in subjects:
            subjects[key] = {"full": _n(row[2]), "score": float(row[3]), "avg": float(row[4]),
                             "t": float(row[5]), "rank": _n(row[6])}
    if len(subjects) != len(SUBJECTS):
        raise ValueError(f"อ่านคะแนนรายวิชาได้ {len(subjects)}/5 วิชา")
    out["subjects"] = subjects
    return out


def _seat_key(v) -> str:
    return (str(v or "").strip().lstrip("0")) or "0"


def match(res: PretestResult, apps: list, students: list) -> None:
    """Applicant by seat number, else by first + last name; student from the
    applicant, else a single student with the same first + last name."""
    app = next((a for a in apps if a.exam_number and _seat_key(a.exam_number) == _seat_key(res.seat_no)), None)
    if not app and res.first_name:
        same = [a for a in apps if a.first_name == res.first_name and a.last_name == res.last_name]
        app = same[0] if len(same) == 1 else None
    res.application = app
    if app and app.student_id:
        res.student_id = app.student_id
    elif not res.student_id and res.first_name:
        same = [s for s in students if split_name(s.full_name) == (res.first_name, res.last_name)]
        res.student = same[0] if len(same) == 1 else None


def page_text(page) -> str:
    """Text of a page without the doubled letters these PDFs carry: Thai
    vowel/tone marks are drawn twice (once shifted up), and a plain text dump
    repeats the syllable. Skip a glyph equal to one just drawn at the same x."""
    tp = page.get_textpage()
    out, recent = [], []
    for k in range(tp.count_chars()):
        ch = tp.get_text_range(k, 1)
        if not ch.strip():
            out.append(ch)
            continue
        x0, y0, _x1, _y1 = tp.get_charbox(k)
        if any(c == ch and abs(a - x0) < 1.2 and abs(b - y0) > 0.5 for c, a, b in recent):
            continue
        out.append(ch)
        recent = (recent + [(ch, x0, y0)])[-10:]
    return "".join(out)


def import_pdf(data: bytes, filename: str, apps: list, students: list) -> PretestResult:
    pdf = pypdfium2.PdfDocument(data)
    try:
        text = page_text(pdf[0])
    finally:
        pdf.close()
    p = parse_result(text, filename)
    res = PretestResult.objects.filter(seat_no=p["seat"]).first() or PretestResult(seat_no=p["seat"])
    res.first_name, res.last_name = p["first"][:150], p["last"][:150]
    res.grade, res.school = p["grade"][:10], p["school"]
    res.total, res.total_full, res.t_score = p["total"], p["total_full"], p["t_score"]
    res.rank_grade, res.grade_count = p["rank_grade"], p["grade_count"]
    res.rank_all, res.all_count = p["rank_all"], p["all_count"]
    res.subjects = p["subjects"]
    if not res.manual_link:
        match(res, apps, students)
    res.save()
    return res


def _classes(student_ids) -> dict:
    """{student_id: [class names]} from active enrollments."""
    out: dict = {}
    for e in Enrollment.objects.filter(student_id__in=student_ids, is_active=True).select_related("tutoring_class"):
        out.setdefault(e.student_id, []).append(e.tutoring_class.name)
    return out


def _row(r: PretestResult, classes: dict) -> dict:
    s = r.student
    return {
        "id": r.id, "seat": r.seat_no, "name": f"{r.first_name} {r.last_name}".strip(),
        "nickname": (s.nickname if s else "") or (r.application.nickname if r.application_id else ""),
        "grade": r.grade, "school": r.school, "classes": ", ".join(sorted(classes.get(r.student_id, []))),
        "student_id": r.student_id, "linked": bool(r.student_id), "manual": r.manual_link,
        "applied": bool(r.application_id),
        "total": r.total, "full": r.total_full, "t": r.t_score,
        "rank_grade": r.rank_grade, "grade_count": r.grade_count, "rank_all": r.rank_all, "all_count": r.all_count,
        "pct_grade": round(100 * r.rank_grade / r.grade_count, 1) if r.rank_grade and r.grade_count else None,
        **{k: (r.subjects.get(k) or {}).get("score") for k, _l, _w in SUBJECTS},
        **{f"{k}_rank": (r.subjects.get(k) or {}).get("rank") for k, _l, _w in SUBJECTS},
    }


def _by_class(results: list, classes: dict) -> list:
    """Every active student of each class that has anyone with a result or a
    ป.4-ป.6 name, with their score or a gap."""
    from .views import _grade_from_class_name
    by_student = {r.student_id: r for r in results if r.student_id}
    groups: dict = {}
    for e in (Enrollment.objects.filter(is_active=True, tutoring_class__is_active=True)
              .select_related("student", "tutoring_class").order_by("tutoring_class__name", "student__nickname")):
        c = e.tutoring_class
        g = groups.setdefault(c.id, {"name": c.name, "rows": [], "grade": _grade_from_class_name(c.name)})
        r = by_student.get(e.student_id)
        if any(x["student"].id == e.student_id for x in g["rows"]):
            continue
        g["rows"].append({"student": e.student, "result": r})
    out = []
    for g in groups.values():
        has = [x for x in g["rows"] if x["result"]]
        if not has and g["grade"] not in ("ป.4", "ป.5", "ป.6"):
            continue
        g["rows"].sort(key=lambda x: (x["result"] is None, -(x["result"].total if x["result"] else 0)))
        g["have"], g["missing"] = len(has), len(g["rows"]) - len(has)
        out.append(g)
    return out


@login_required
def results_page(request: HttpRequest) -> HttpResponse:
    if not _can_use(request.user):
        return HttpResponse(status=403)
    results = list(PretestResult.objects.select_related("student", "application"))
    classes = _classes({r.student_id for r in results if r.student_id})
    rows = [_row(r, classes) for r in results]
    rows.sort(key=lambda x: (x["grade"], -x["total"]))
    return render(request, "core/pretest_results.html", {
        "rows_json": json.dumps(rows, ensure_ascii=False),
        "count": len(rows), "unlinked": sum(1 for x in rows if not x["linked"]),
        "grades": sorted({x["grade"] for x in rows if x["grade"]}),
        "subjects_json": json.dumps([(k, label) for k, label, _w in SUBJECTS], ensure_ascii=False),
        "groups": _by_class(results, classes),
        "full_json": json.dumps(FULL),
        "subject_list": [(k, label) for k, label, _w in SUBJECTS],
        "student_options": [{"id": s.id, "label": _student_label(s)} for s in Student.objects.order_by("-is_active", "nickname")],
    })


@login_required
@require_POST
def results_upload(request: HttpRequest) -> JsonResponse:
    if not _can_use(request.user):
        return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
    apps = list(PretestApplication.objects.defer("application_pdf"))
    students = list(Student.objects.only("id", "full_name", "nickname"))
    done, failed = [], []
    for f in request.FILES.getlist("files"):
        try:
            if f.size > 15 * 1024 * 1024:
                raise ValueError("ไฟล์ใหญ่เกิน 15MB")
            r = import_pdf(f.read(), f.name, apps, students)
            done.append({"seat": r.seat_no, "linked": bool(r.student_id)})
        except Exception as e:  # unreadable or not a result sheet
            failed.append({"file": f.name, "error": str(e)[:200]})
    return JsonResponse({"ok": True, "done": done, "failed": failed})


FULL = {"math": 20, "eng": 25, "sci": 25, "thai": 25, "soc": 25}  # SSP Pre-Entrance M.1


def _num(v, kind=float):
    v = str(v if v is not None else "").strip().replace(",", "")
    if not v:
        return None
    x = kind(float(v))
    if x < 0:
        raise ValueError
    return x


def save_manual(v: dict) -> PretestResult:
    """Scores typed in by hand for one student (from the per-class popup)."""
    student = Student.objects.get(id=int(v["student"]))
    r = PretestResult.objects.filter(id=v["id"]).first() if v.get("id") else None
    r = r or PretestResult.objects.filter(student=student).order_by("-updated_at").first()
    seat = str(v.get("seat") or "").strip()[:20] or (r.seat_no if r else f"M{student.id}")
    clash = PretestResult.objects.filter(seat_no=seat).exclude(id=r.id if r else None).first()
    if clash:
        raise ValueError(f"เลขที่นั่ง {seat} เป็นของ {clash.first_name} {clash.last_name} แล้ว")
    r = r or PretestResult()
    subjects = dict(r.subjects or {})
    for k, _l, _w in SUBJECTS:
        score = _num(v.get(k))
        if score is None:
            subjects.pop(k, None)
        else:
            if score > FULL[k]:
                raise ValueError(f"คะแนน{_l}เกิน {FULL[k]}")
            subjects[k] = {**subjects.get(k, {}), "score": score, "full": FULL[k]}
    total = _num(v.get("total"))
    if total is None:
        if not subjects:
            raise ValueError("กรอกคะแนนรวมหรือคะแนนรายวิชาอย่างน้อย 1 ช่อง")
        total = sum(x["score"] for x in subjects.values())
    first, last = split_name(student.full_name)
    r.seat_no, r.student, r.manual_link = seat, student, True
    r.first_name, r.last_name = r.first_name or first[:150], r.last_name or last[:150]
    r.grade = str(v.get("grade") or "").strip()[:10] or r.grade
    r.total, r.total_full, r.subjects = total, sum(FULL.values()), subjects
    r.t_score = _num(v.get("t"))
    r.rank_grade, r.grade_count = _num(v.get("rank_grade"), int), _num(v.get("grade_count"), int)
    r.rank_all, r.all_count = _num(v.get("rank_all"), int), _num(v.get("all_count"), int)
    r.save()
    return r


@login_required
@require_POST
def results_api(request: HttpRequest) -> JsonResponse:
    if not _can_use(request.user):
        return JsonResponse({"ok": False, "error": "forbidden"}, status=403)
    try:
        p = json.loads(request.body or b"{}")
        if p.get("field") == "manual":
            try:
                r = save_manual(p.get("value") or {})
            except Student.DoesNotExist:
                return JsonResponse({"ok": False, "error": "ไม่พบนักเรียน"}, status=400)
            except (ValueError, KeyError) as e:
                return JsonResponse({"ok": False, "error": str(e) if str(e) and not str(e).startswith("could") else "ตัวเลขไม่ถูกต้อง"}, status=400)
            return JsonResponse({"ok": True, "id": r.id})
        r = PretestResult.objects.get(id=int(p.get("id")))
    except (ValueError, TypeError, PretestResult.DoesNotExist):
        return JsonResponse({"ok": False, "error": "ไม่พบรายการ"}, status=404)
    if p.get("field") == "student":
        sid = p.get("value") or None
        if sid and not Student.objects.filter(id=sid).exists():
            return JsonResponse({"ok": False, "error": "ไม่พบนักเรียน"}, status=400)
        r.student_id, r.manual_link = sid, bool(sid)
        r.save(update_fields=["student", "manual_link"])
        return JsonResponse({"ok": True})
    if p.get("field") == "delete":
        r.delete()
        return JsonResponse({"ok": True})
    return JsonResponse({"ok": False, "error": "ไม่รู้จักคำสั่ง"}, status=400)


@login_required
@require_POST
def results_export(request: HttpRequest) -> HttpResponse:
    """The rows currently shown on the page (after filters), in that order."""
    if not _can_use(request.user):
        return HttpResponse(status=403)
    try:
        ids = [int(i) for i in json.loads(request.POST.get("ids") or "[]")]
    except (ValueError, TypeError):
        return HttpResponse("ข้อมูลไม่ถูกต้อง", status=400)
    found = {r.id: r for r in PretestResult.objects.filter(id__in=ids).select_related("student", "application")}
    results = [found[i] for i in ids if i in found]
    classes = _classes({r.student_id for r in results if r.student_id})
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ผลสอบ"
    ws.append(["เลขที่นั่ง", "ชื่อ-นามสกุล", "ชื่อเล่น", "ชั้น", "โรงเรียน", "คลาสที่เรียน", "คะแนนรวม", "เต็ม",
               "คะแนน T รวม", "ลำดับในชั้น", "จากทั้งหมด (ชั้น)", "% แรกของชั้น", "ลำดับรวมทุกชั้น", "จากทั้งหมด (รวม)",
               *[f"{label}" for _k, label, _w in SUBJECTS], *[f"ลำดับ{label}ในชั้น" for _k, label, _w in SUBJECTS]])
    for r in results:
        x = _row(r, classes)
        ws.append([x["seat"], x["name"], x["nickname"], x["grade"], x["school"], x["classes"], x["total"], x["full"],
                   x["t"], x["rank_grade"], x["grade_count"], x["pct_grade"], x["rank_all"], x["all_count"],
                   *[x[k] for k, _l, _w in SUBJECTS], *[x[f"{k}_rank"] for k, _l, _w in SUBJECTS]])
    for col, width in zip("ABCDEF", (10, 28, 12, 7, 24, 22)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "C2"
    buf = BytesIO()
    wb.save(buf)
    name = re.sub(r"[^A-Za-z0-9.\-]", "", request.POST.get("name") or "") or "pretest-results"
    resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{name}.xlsx"'
    return resp
