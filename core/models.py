import re
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from decimal import Decimal, ROUND_HALF_UP
from django.utils import timezone

class School(models.Model):
    name = models.CharField("ชื่อโรงเรียน", max_length=255, unique=True)
    is_active = models.BooleanField("ใช้งาน", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "School"
        verbose_name_plural = "Schools"
        ordering = ["name"]

    def __str__(self):
        return self.name

# -----------------------
# Student
# -----------------------
class Student(models.Model):
    class ContactChannel(models.TextChoices):
        FACEBOOK = "facebook", "Facebook"
        LINE = "line", "Line"

    class ReferralSource(models.TextChoices):
        REFERRAL = "referral", "คนแนะนำ"
        FACEBOOK = "facebook", "Facebook"
        GOOGLE = "google", "Google"
        FLYER = "flyer", "ใบปลิว"
        WALKIN = "walkin", "เดินผ่าน"

    # -----------------------
    # รหัสนักเรียนอัตโนมัติ: YY + 3 หลัก เช่น 25001
    # -----------------------
    student_code = models.CharField(
        "รหัสนักเรียน",
        max_length=5,
        unique=True,
        blank=True,
        help_text="ระบบสร้างอัตโนมัติรูปแบบ YY### เช่น 25001",
    )

    full_name = models.CharField("ชื่อจริงนามสกุล", max_length=255)
    nickname = models.CharField("ชื่อเล่น", max_length=100, blank=True)

    profile_image = models.ImageField(
        "รูปประจำตัว",
        upload_to="student_profiles/",
        blank=True,
        null=True,
    )

    grade_level = models.CharField("ระดับชั้น", max_length=50, blank=True)
    academic_year = models.CharField("ปีการศึกษา", max_length=20, blank=True)

    # -----------------------
    # ✅ โรงเรียน (ค้นหา / เพิ่มได้)
    # -----------------------
    school = models.ForeignKey(
        School,
        verbose_name="โรงเรียน",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="students",
    )

    parent_phone = models.CharField("เบอร์ผู้ปกครอง", max_length=50)

    contact_channel = models.CharField(
        "ช่องทางติดต่อ",
        max_length=20,
        choices=ContactChannel.choices,
        default=ContactChannel.LINE,
    )

    enroll_date = models.DateField(
        "วันที่สมัคร",
        default=timezone.localdate,
    )

    referral_source = models.CharField(
        "ช่องทางที่รู้จัก",
        max_length=20,
        choices=ReferralSource.choices,
        default=ReferralSource.REFERRAL,
    )

    note = models.TextField("หมายเหตุ", blank=True)
    is_active = models.BooleanField("ใช้งานอยู่", default=True)
    is_free_study = models.BooleanField(
        "เรียนฟรี", default=False,
        help_text="ติ๊กสำหรับนักเรียนที่ให้เรียนฟรี -- ไม่นำครั้งเรียนของคนนี้ไปคิดเป็นรายได้",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Student"
        verbose_name_plural = "Students"

    def __str__(self) -> str:
        return self.display_name

    # -----------------------
    # แสดงชื่อรวม
    # -----------------------
    @property
    def display_name(self) -> str:
        parts = filter(
            None,
            [
                self.student_code,
                self.nickname,
                self.full_name,
                self.grade_level,
                self.school.name if self.school else None,
            ],
        )
        return " | ".join(parts)

    # -----------------------
    # Auto student_code
    # -----------------------
    @staticmethod
    def _next_student_code_for_year(two_digit_year: str) -> str:
        last = (
            Student.objects.filter(student_code__startswith=two_digit_year)
            .order_by("-student_code")
            .values_list("student_code", flat=True)
            .first()
        )
        seq = int(last[-3:]) + 1 if last else 1
        return f"{two_digit_year}{seq:03d}"

    def save(self, *args, **kwargs):
        if self._state.adding and not self.student_code:
            yy = str(timezone.localdate().year)[-2:]
            with transaction.atomic():
                self.student_code = Student._next_student_code_for_year(yy)
                super().save(*args, **kwargs)
            return
        super().save(*args, **kwargs)


# -----------------------
# Class (ห้อง/กลุ่ม)
# -----------------------
class TutoringClass(models.Model):
    class TimeSlot(models.TextChoices):
        SAT_MORNING = "sat_morning", "เสาร์เช้า"
        SAT_AFTERNOON = "sat_afternoon", "เสาร์บ่าย"
        SUN_MORNING = "sun_morning", "อาทิตย์เช้า"
        SUN_AFTERNOON = "sun_afternoon", "อาทิตย์บ่าย"
    
    name = models.CharField("ชื่อคลาส", max_length=100, unique=True)  # เช่น "ป.6 ห้อง A"

    # ✅ เพิ่ม: ราคาคอร์สเต็ม (ใช้ดึงไปใส่ใน Enrollment)
    course_price = models.DecimalField("ราคาคอร์ส (เต็ม)", max_digits=10, decimal_places=2, default=0)

    # ✅ (ข้อ 1) เพิ่ม: ที่นั่งรวม (ต้องกรอกตอนสร้าง Class)
    total_seats = models.PositiveIntegerField(
        "ที่นั่งรวม",
        default=0,
        help_text="จำนวนที่นั่งทั้งหมดของห้องนี้ (ใช้คำนวณ ระหว่างเรียน/ที่นั่งว่าง บน Dashboard)",
    )
    
    time_slot = models.CharField(
        "รอบเวลา",
        max_length=20,
        choices=TimeSlot.choices,
        default=TimeSlot.SAT_MORNING,
    )

    hours_per_session = models.DecimalField("ชั่วโมงต่อครั้ง", max_digits=4, decimal_places=2, default=3.00)
    is_active = models.BooleanField("เปิดใช้งาน", default=True)

    class Meta:
        verbose_name = "Class"
        verbose_name_plural = "Classes"

    def __str__(self) -> str:
        return self.name


# -----------------------
# Subject (วิชา)
# -----------------------
class Subject(models.Model):
    name = models.CharField("ชื่อวิชา", max_length=100, unique=True)
    is_active = models.BooleanField("เปิดใช้งาน", default=True)

    class Meta:
        verbose_name = "Subject"
        verbose_name_plural = "Subjects"
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name


# -----------------------
# Sheet (ชีท) - Admin เพิ่มได้
# -----------------------
class Sheet(models.Model):
    class GradeLevel(models.TextChoices):
        P4 = "p4", "ป.4"
        P5 = "p5", "ป.5"
        P6 = "p6", "ป.6"
        M1 = "m1", "ม.1"
        M2 = "m2", "ม.2"
        M3 = "m3", "ม.3"
        M4 = "m4", "ม.4"
        M5 = "m5", "ม.5"

    code = models.CharField("รหัสชีท", max_length=50, unique=True)
    title = models.CharField("เรื่อง", max_length=255)
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="sheets")
    grade_level = models.CharField(
        "ระดับชั้น",
        max_length=20,
        choices=GradeLevel.choices,
        blank=True,
        default="",
        help_text="ใช้จัดกลุ่มชีทใน Sheet Inventory และช่วย filter ชีทให้ตรงกับ class",
    )

    total_pages = models.PositiveIntegerField(
        "จำนวนหน้า",
        default=0,
        help_text="จำนวนหน้าของไฟล์เนื้อหา ใช้คำนวณ % ความคืบหน้าการสอนในหน้าอัปเดตติวเตอร์",
    )
    total_questions = models.PositiveIntegerField("จำนวนข้อ", default=0)  # ถ้าไม่ใช้ ใส่ 0

    cover_image = models.ImageField(
        "รูปหน้าปก",
        upload_to="sheet_covers/",
        blank=True,
        null=True,
        help_text="วางรูป (Ctrl+V) หรืออัปโหลดได้จากหน้า Sheet Inventory",
    )

    source_book = models.ForeignKey(
        "Book",
        verbose_name="สร้างจากหนังสือเล่ม",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sheets",
        help_text="ใช้อ้างอิงย้อนหลังว่าชีทนี้ทำมาจากหนังสือเล่มไหน",
    )

    is_active = models.BooleanField("เปิดใช้งาน", default=True)

    class Meta:
        verbose_name = "Sheet"
        verbose_name_plural = "Sheets"
        ordering = ("grade_level", "subject__name", "code")

    def __str__(self) -> str:
        return f"{self.code} - {self.title}"


# -----------------------
# Book (คลังหนังสือ) - หนังสือต้นทางที่ใช้ทำชีท
# -----------------------
class Book(models.Model):
    """A source book the school builds its sheets from.

    The book PDF (and a separate answer-key PDF, for books whose answers
    come as another volume) can be uploaded; page 1 of the book PDF becomes
    the cover. A link to the file elsewhere is still accepted as well.
    """

    class GradeLevel(models.TextChoices):
        P4 = "p4", "ป.4"
        P5 = "p5", "ป.5"
        P6 = "p6", "ป.6"
        M1 = "m1", "ม.1"
        M2 = "m2", "ม.2"
        M3 = "m3", "ม.3"
        M4 = "m4", "ม.4"
        M5 = "m5", "ม.5"
        M6 = "m6", "ม.6"
        UPPER_PRIMARY = "upper_primary", "ประถมปลาย"
        LOWER_SECONDARY = "lower_secondary", "มัธยมต้น"
        UPPER_SECONDARY = "upper_secondary", "มัธยมปลาย"

    class AnswerLocation(models.TextChoices):
        INCLUDED = "included", "รวมเฉลยในเล่ม"
        SEPARATE = "separate", "มีเฉลยแยกเล่ม"

    code = models.CharField("รหัสหนังสือ", max_length=50, unique=True)
    title = models.CharField("ชื่อหนังสือ", max_length=255)
    subject = models.ForeignKey(
        Subject,
        verbose_name="วิชา",
        on_delete=models.PROTECT,
        related_name="books",
        null=True,
        blank=True,
    )
    grade_level = models.CharField(
        "ระดับชั้น",
        max_length=20,
        choices=GradeLevel.choices,
        blank=True,
        default="",
    )
    publisher = models.CharField("สำนักพิมพ์", max_length=255, blank=True)
    pdf_file = models.FileField("ไฟล์หนังสือ (PDF)", upload_to="book_files/", blank=True, null=True)
    answer_pdf = models.FileField("ไฟล์เฉลย (PDF)", upload_to="book_files/", blank=True, null=True)
    page_count = models.PositiveIntegerField("จำนวนหน้า", default=0)
    file_url = models.URLField("ลิงก์ไฟล์หนังสือ", max_length=2000, blank=True)
    answer_location = models.CharField(
        "เฉลย",
        max_length=20,
        choices=AnswerLocation.choices,
        default=AnswerLocation.INCLUDED,
    )
    answer_url = models.URLField(
        "ลิงก์ไฟล์เฉลย",
        max_length=2000,
        blank=True,
        help_text="ใช้เมื่อเลือก 'มีเฉลยแยกเล่ม'",
    )
    cover_image = models.ImageField(
        "รูปปก",
        upload_to="book_covers/",
        blank=True,
        null=True,
        help_text="อัปโหลด JPG หรือ PNG ใช้เป็นรูปประจำหนังสือเล่มนี้",
    )
    note = models.TextField("หมายเหตุ", blank=True)
    is_active = models.BooleanField("ใช้งาน", default=True)
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Book"
        verbose_name_plural = "Books"
        ordering = ("grade_level", "subject__name", "code")

    def __str__(self) -> str:
        return f"{self.code} - {self.title}"


# -----------------------
# SheetDocument (ไฟล์ PDF ของชีท: ปก / เนื้อหา / เฉลย)
# -----------------------
class SheetDocument(models.Model):
    """A PDF attached to a sheet.

    A sheet has at most one cover but may have several content and answer
    files, so they all live in one table keyed by `kind` rather than as
    separate fields on Sheet. The cover also carries a PNG thumbnail
    rendered from page 1 in the browser at upload time, so the tutor
    bookshelf can show covers without rendering a PDF per tile.
    """

    class Kind(models.TextChoices):
        COVER = "cover", "ปก"
        CONTENT = "content", "เนื้อหา"
        ANSWER = "answer", "เฉลย"

    sheet = models.ForeignKey(
        Sheet,
        verbose_name="ชีท",
        on_delete=models.CASCADE,
        related_name="documents",
    )
    kind = models.CharField("ประเภทไฟล์", max_length=20, choices=Kind.choices)
    title = models.CharField(
        "ชื่อไฟล์ที่แสดง",
        max_length=255,
        blank=True,
        help_text="เว้นว่างได้ ระบบจะใช้ชื่อไฟล์เดิม",
    )
    pdf = models.FileField("ไฟล์ PDF", upload_to="sheet_documents/")
    thumbnail = models.ImageField(
        "รูปย่อหน้าแรก",
        upload_to="sheet_doc_thumbs/",
        blank=True,
        null=True,
        help_text="สร้างอัตโนมัติจากหน้าแรกของ PDF ตอนอัปโหลด",
    )
    page_count = models.PositiveIntegerField("จำนวนหน้า", default=0)
    source_book = models.ForeignKey(
        Book,
        verbose_name="มาจากหนังสือเล่ม",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sheet_documents",
    )
    source_url = models.URLField("ลิงก์อ้างอิง", max_length=2000, blank=True)
    display_order = models.PositiveIntegerField("ลำดับ", default=1)
    uploaded_by = models.ForeignKey(
        "auth.User",
        verbose_name="ผู้อัปโหลด",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sheet_documents",
    )
    created_at = models.DateTimeField("วันที่อัปโหลด", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Sheet Document"
        verbose_name_plural = "Sheet Documents"
        ordering = ("sheet__code", "kind", "display_order", "id")

    def __str__(self) -> str:
        return f"{self.sheet.code} | {self.get_kind_display()} | {self.display_name}"

    @property
    def display_name(self) -> str:
        if self.title:
            return self.title
        name = (self.pdf.name or "").rsplit("/", 1)[-1]
        return name or self.get_kind_display()


class StagedSheetDocument(models.Model):
    """A PDF uploaded ahead of time, not yet attached to any sheet.

    Lets staff drop a pile of files onto the server first (the slow, network-
    bound part) and pick which sheet/kind each one belongs to afterward (a
    quick local operation) instead of one combined upload -- so a batch of
    large files doesn't all need to succeed in one sitting, and re-linking a
    file after a mistake doesn't mean re-uploading it.
    """

    file = models.FileField("ไฟล์ PDF", upload_to="sheet_staging/")
    original_filename = models.CharField("ชื่อไฟล์เดิม", max_length=255)
    file_size = models.PositiveBigIntegerField("ขนาดไฟล์ (bytes)", default=0)
    uploaded_by = models.ForeignKey(
        "auth.User",
        verbose_name="ผู้อัปโหลด",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_sheet_documents",
    )
    uploaded_at = models.DateTimeField("วันที่อัปโหลด", default=timezone.now)
    linked_document = models.OneToOneField(
        SheetDocument,
        verbose_name="ไฟล์ที่เชื่อมแล้ว",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staged_source",
    )
    linked_at = models.DateTimeField("วันที่เชื่อมกับชีท", null=True, blank=True)

    class Meta:
        verbose_name = "Staged Sheet Document"
        verbose_name_plural = "Staged Sheet Documents"
        ordering = ("-uploaded_at",)

    def __str__(self) -> str:
        return f"{self.original_filename} ({'เชื่อมแล้ว' if self.linked_document_id else 'รอเชื่อม'})"


# -----------------------
# ClassSubject (คลาส/วิชา) - Tutor อัปเดตได้
# (ใช้เป็นฐานของหน้า "Sheet Update" แบบตาราง)
# -----------------------
class ClassSubject(models.Model):
    tutoring_class = models.ForeignKey(TutoringClass, on_delete=models.CASCADE, related_name="class_subjects")
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="class_subjects")

    current_sheet = models.ForeignKey(
        Sheet,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="in_classes",
        verbose_name="ชีทที่กำลังสอน",
    )

    current_page = models.PositiveIntegerField("ถึงหน้า", default=0)
    current_question = models.PositiveIntegerField("ถึงข้อ", default=0)

    # ✅ เพิ่มเพื่อให้ prefill "คนที่สอนครั้งล่าสุด"
    last_teacher = models.CharField("คนที่สอนครั้งล่าสุด", max_length=100, blank=True)

    updated_at = models.DateTimeField(default=timezone.now)
    updated_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True)

    is_active = models.BooleanField("เปิดใช้งาน", default=True)

    class Meta:
        verbose_name = "Class Subject"
        verbose_name_plural = "Class Subjects"
        constraints = [
            models.UniqueConstraint(fields=["tutoring_class", "subject"], name="uniq_subject_per_class")
        ]
        ordering = ("tutoring_class__name", "subject__name")

    def __str__(self) -> str:
        return f"{self.tutoring_class} - {self.subject}"

    @property
    def sheet_code(self) -> str:
        return self.current_sheet.code if self.current_sheet_id else ""

    @property
    def sheet_total_pages(self) -> int:
        return int(self.current_sheet.total_pages) if self.current_sheet_id else 0

    def progress_percent(self) -> int:
        """
        ใช้โชว์ % ใน Dashboard:
        - ถ้ามี total_pages: current_page / total_pages
        - ถ้าไม่มี total_pages แต่มี total_questions: current_question / total_questions
        """
        if self.current_sheet and self.current_sheet.total_pages:
            return int((self.current_page / self.current_sheet.total_pages) * 100)
        if self.current_sheet and self.current_sheet.total_questions:
            return int((self.current_question / self.current_sheet.total_questions) * 100)
        return 0


# -----------------------
# Enrollment (การซื้อคอร์สแบบจำนวนครั้ง)
# -----------------------
class Enrollment(models.Model):
    class EnrollmentType(models.TextChoices):
        NORMAL_10 = "normal_10", "ต่อคอร์สปกติ (10 ครั้ง)"
        NORMAL_20 = "normal_20", "ต่อคอร์สปกติ (20 ครั้ง)"
        FIRST_TRIAL_11 = "first_trial_11", "สมัครครั้งแรกแบบทดลองเรียน (11 ครั้ง)"
        FIRST_BONUS_12 = "first_bonus_12", "สมัครครั้งแรกแบบแถม (12 ครั้ง)"
        SPECIAL = "special", "กรณีพิเศษ"

    TYPE_TO_SESSIONS = {
        EnrollmentType.NORMAL_10: 10,
        EnrollmentType.NORMAL_20: 20,
        EnrollmentType.FIRST_TRIAL_11: 11,
        EnrollmentType.FIRST_BONUS_12: 12,
        EnrollmentType.SPECIAL: 10,
    }

    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name="enrollments")
    tutoring_class = models.ForeignKey(TutoringClass, on_delete=models.PROTECT, related_name="enrollments")

    sale_run_no = models.CharField(
        "เลขที่รายการขายคอร์ส",
        max_length=20,
        unique=True,
        null=True,
        blank=True,
        default=None,
        help_text="ระบบสร้างอัตโนมัติ: {รหัสนักเรียน}-{ลำดับ} เช่น 25001-01",
    )

    enrollment_type = models.CharField(
        "ประเภทการสมัคร",
        max_length=30,
        choices=EnrollmentType.choices,
        default=EnrollmentType.NORMAL_10,
    )

    # ✅ ใช้ค่าที่ import / กรอกมา “ตรงตามจริง”
    sessions_total = models.IntegerField("จำนวนครั้งคงเหลือ", default=0)

    created_at = models.DateTimeField(default=timezone.now)
    remark = models.TextField("หมายเหตุ", blank=True)

    # ❗ จะ inactive ก็ต่อเมื่อกดจบคอร์สเท่านั้น
    is_active = models.BooleanField("Active", default=True)
    pay_after_class = models.BooleanField(
        "คอร์สแบบจ่ายหลังเรียน", default=False,
        help_text="นักเรียนเรียนก่อนแล้วจ่ายทีหลัง -- ระบบจะนับว่าครบคอร์สเมื่อเรียนเกินไปแล้วตามจำนวนครั้งด้านล่าง",
    )
    pay_after_sessions = models.PositiveIntegerField(
        "จ่ายหลังเรียน: เรียนเกินได้กี่ครั้งก่อนครบคอร์ส", default=10,
        help_text="เช่น 10 = แจ้งต่อคอร์สเมื่อคงเหลือติดลบใกล้ -10",
    )
    not_renewed_at = models.DateTimeField(
        "กดไม่ต่อคอร์สเมื่อ", null=True, blank=True,
        help_text="ตั้งจากปุ่ม 🚫 บน dashboard -- การ์ดจะแสดงเป็นสีเทาท้ายห้อง และกด ↩ ดึงกลับได้",
    )

    class PaymentType(models.TextChoices):
        FULL = "full", "ชำระเต็ม"
        INSTALLMENT = "installment", "แบ่งชำระ"

    payment_type = models.CharField(
        "รูปแบบการชำระ",
        max_length=20,
        choices=PaymentType.choices,
        default=PaymentType.FULL,
    )

    installments_count = models.PositiveIntegerField("จำนวนงวด", default=1)

    course_price = models.DecimalField("ราคาคอร์ส", max_digits=10, decimal_places=2, default=0)
    discount_amount = models.DecimalField("ส่วนลด", max_digits=10, decimal_places=2, default=0)
    net_price = models.DecimalField("ราคาสุทธิ", max_digits=10, decimal_places=2, default=0)

    class Meta:
        verbose_name = "Enrollment"
        verbose_name_plural = "Enrollments"
        ordering = ("-created_at",)

    def save(self, *args, **kwargs):
        is_new = self._state.adding

        # -----------------------
        # sale_run_no (เฉพาะตอนสร้างใหม่)
        # -----------------------
        if is_new and not self.sale_run_no:
            student_code = (self.student.student_code or "").strip() if self.student_id else ""
            if student_code:
                with transaction.atomic():
                    last = (
                        Enrollment.objects
                        .select_for_update()
                        .filter(
                            student_id=self.student_id,
                            sale_run_no__startswith=f"{student_code}-"
                        )
                        .order_by("-sale_run_no")
                        .values_list("sale_run_no", flat=True)
                        .first()
                    )
                    seq = int(str(last).split("-")[-1]) + 1 if last else 1
                    self.sale_run_no = f"{student_code}-{seq:02d}"

        # -----------------------
        # ❌ ห้าม override sessions_total
        # ใช้ค่าที่ import / กรอกมาเท่านั้น
        # -----------------------
        if self.sessions_total is None:
            self.sessions_total = 0

        # -----------------------
        # ถ้า <= 0 → ใส่หมายเหตุว่า "ครบคอร์ส"
        # (❗ ไม่เปลี่ยน is_active)
        # -----------------------
        if self.sessions_total <= 0:
            auto_note = "ครบคอร์สแล้ว (นำเข้าข้อมูลย้อนหลัง)"
            note = (self.remark or "").strip()
            if auto_note not in note:
                self.remark = f"{note}\n{auto_note}".strip()

        # snapshot course_price
        if self.tutoring_class_id and not self.course_price:
            self.course_price = self.tutoring_class.course_price or 0

        # normalize installments
        if self.payment_type == self.PaymentType.FULL:
            self.installments_count = 1
        elif not self.installments_count or self.installments_count < 1:
            self.installments_count = 1

        # net_price
        cp = self.course_price or 0
        disc = self.discount_amount or 0
        self.net_price = max(cp - disc, 0)

        super().save(*args, **kwargs)

    # Pages read remaining_sessions several times per enrollment (a CSS class
    # check, the number itself, a progress bar...), and each read used to be
    # its own aggregate query. Both sums are cached on the instance;
    # refresh_from_db() clears them, so anything that changes attendance and
    # then refreshes still sees the new figure.
    def refresh_from_db(self, *args, **kwargs):
        self.__dict__.pop("_session_sums", None)
        return super().refresh_from_db(*args, **kwargs)

    def _sums(self) -> dict:
        cache = self.__dict__.get("_session_sums")
        if cache is None:
            cache = {}
            self.__dict__["_session_sums"] = cache
        return cache

    def used_sessions(self):
        """Sessions consumed, as a Decimal -- a half-day leave burns 0.5."""
        cache = self._sums()
        if "used" not in cache:
            total = self.attendances.aggregate(n=models.Sum("deducted_units"))["n"]
            cache["used"] = Decimal(total or 0)
        return cache["used"]

    def adjusted_sessions(self):
        """Net manual +/- from SessionAdjustment slips.

        Kept out of sessions_total on purpose: sessions_total means "bought
        through receipts" and receipt cancellation restores it from a
        snapshot, which would silently wipe any adjustment folded into it.
        """
        cache = self._sums()
        if "adjusted" not in cache:
            total = self.session_adjustments.aggregate(n=models.Sum("delta"))["n"]
            cache["adjusted"] = Decimal(total or 0)
        return cache["adjusted"]

    @property
    def effective_sessions_total(self):
        return Decimal(self.sessions_total or 0) + self.adjusted_sessions()

    @property
    def remaining_sessions(self):
        return self.effective_sessions_total - self.used_sessions()

    @property
    def completion_remaining(self):
        """Sessions left before the course counts as "ครบคอร์ส". For a
        จ่ายหลังเรียน course the student may run pay_after_sessions into the
        negative first, so the renewal point moves out by that much."""
        r = self.remaining_sessions
        if self.pay_after_class:
            r += Decimal(self.pay_after_sessions or 0)
        return r


# -----------------------
# ✅ Enrollment Installment (งวดชำระ)
# -----------------------
class EnrollmentInstallment(models.Model):
    enrollment = models.ForeignKey(Enrollment, on_delete=models.CASCADE, related_name="installments")
    installment_no = models.PositiveIntegerField("งวดที่", default=1)

    amount_due = models.DecimalField("ยอดงวดนี้", max_digits=10, decimal_places=2, default=0)
    amount_paid = models.DecimalField("จ่ายแล้ว", max_digits=10, decimal_places=2, default=0)

    is_paid = models.BooleanField("ชำระครบแล้ว", default=False)
    paid_at = models.DateTimeField("วันที่ชำระ", null=True, blank=True)

    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Enrollment Installment"
        verbose_name_plural = "Enrollment Installments"
        constraints = [
            models.UniqueConstraint(fields=["enrollment", "installment_no"], name="uniq_installment_no_per_enrollment")
        ]
        ordering = ("enrollment_id", "installment_no")

    def __str__(self) -> str:
        return f"{self.enrollment_id} - งวด {self.installment_no}"

    def save(self, *args, **kwargs):
        if (self.amount_paid or 0) >= (self.amount_due or 0) and (self.amount_due or 0) > 0:
            self.is_paid = True
            if not self.paid_at:
                self.paid_at = timezone.now()
        else:
            if (self.amount_due or 0) == 0:
                self.is_paid = False
            elif (self.amount_paid or 0) < (self.amount_due or 0):
                self.is_paid = False
        super().save(*args, **kwargs)




# -----------------------
# Course Payment / Receipt
# -----------------------
class CoursePayment(models.Model):
    class PaymentMethod(models.TextChoices):
        CASH = "cash", "เงินสด"
        BANK_TRANSFER = "bank_transfer", "โอนธนาคาร"
        PROMPTPAY = "promptpay", "PromptPay"
        CREDIT_CARD = "credit_card", "บัตรเครดิต"

    class PaymentType(models.TextChoices):
        FULL = "full", "ชำระเต็ม"
        INSTALLMENT = "installment", "แบ่งชำระ"

    class EnrollmentAction(models.TextChoices):
        NEW = "new", "สร้าง Enrollment ใหม่"
        ADD_EXISTING = "add_existing", "เพิ่มจำนวนครั้งเข้า Enrollment เดิม"

    class ReceiptStatus(models.TextChoices):
        ISSUED = "issued", "ออกใบเสร็จแล้ว"
        CANCELLED = "cancelled", "ยกเลิก"

    class ReceiptKind(models.TextChoices):
        COURSE = "course", "ค่าคอร์สเรียน"
        OTHER = "other", "รายการอื่น (ไม่ผูกกับคอร์ส)"

    receipt_no = models.CharField(
        "เลขที่ใบเสร็จ",
        max_length=20,
        unique=True,
        blank=True,
        help_text="ระบบสร้างอัตโนมัติรูปแบบ YYMM-001",
    )
    payment_date = models.DateField("วันที่รับเงิน", default=timezone.localdate)

    receipt_kind = models.CharField(
        "ประเภทใบเสร็จ",
        max_length=20,
        choices=ReceiptKind.choices,
        default=ReceiptKind.COURSE,
    )
    item_description = models.CharField(
        "รายการ (สำหรับใบเสร็จที่ไม่ผูกกับคอร์ส)",
        max_length=200,
        blank=True,
        help_text="เช่น ค่าชีทสำหรับทดลองเรียน",
    )

    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name="course_payments")
    tutoring_class = models.ForeignKey(
        TutoringClass,
        on_delete=models.PROTECT,
        related_name="course_payments",
        null=True,
        blank=True,
        help_text="เว้นว่างได้สำหรับใบเสร็จประเภทรายการอื่นที่ไม่ผูกกับคอร์ส/Enrollment",
    )
    enrollment = models.ForeignKey(
        Enrollment,
        on_delete=models.PROTECT,
        related_name="course_payments",
        null=True,
        blank=True,
    )

    enrollment_action = models.CharField(
        "การจัดการ Enrollment",
        max_length=20,
        choices=EnrollmentAction.choices,
        default=EnrollmentAction.NEW,
    )
    enrollment_created = models.BooleanField("สร้าง Enrollment ใหม่จากใบเสร็จนี้", default=False)
    enrollment_sessions_before = models.IntegerField("จำนวนครั้งก่อนเพิ่ม", null=True, blank=True)

    session_package = models.CharField("แพ็กเกจจำนวนครั้ง", max_length=30, default="10")
    sessions_granted = models.PositiveIntegerField("จำนวนครั้งที่ให้เรียน", default=10)

    course_price = models.DecimalField("ราคาคอร์ส", max_digits=10, decimal_places=2, default=0)
    discount_amount = models.DecimalField("ส่วนลด", max_digits=10, decimal_places=2, default=0)
    net_amount = models.DecimalField("ราคาสุทธิ", max_digits=10, decimal_places=2, default=0)
    amount_paid = models.DecimalField("ยอดรับชำระ", max_digits=10, decimal_places=2, default=0)

    payment_type = models.CharField(
        "รูปแบบการชำระ",
        max_length=20,
        choices=PaymentType.choices,
        default=PaymentType.FULL,
    )
    payment_method = models.CharField(
        "วิธีชำระเงิน",
        max_length=20,
        choices=PaymentMethod.choices,
        default=PaymentMethod.BANK_TRANSFER,
    )

    status = models.CharField(
        "สถานะใบเสร็จ",
        max_length=20,
        choices=ReceiptStatus.choices,
        default=ReceiptStatus.ISSUED,
    )
    note = models.TextField("หมายเหตุ", blank=True)

    created_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_course_payments",
    )
    created_at = models.DateTimeField("วันที่บันทึก", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    cancelled_at = models.DateTimeField("วันที่ยกเลิก", null=True, blank=True)
    cancelled_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cancelled_course_payments",
    )
    cancel_reason = models.TextField("เหตุผลการยกเลิก", blank=True)

    class Meta:
        verbose_name = "Course Payment / Receipt"
        verbose_name_plural = "Course Payments / Receipts"
        ordering = ("-payment_date", "-created_at")

    def __str__(self) -> str:
        return f"{self.receipt_no or '-'} | {self.student} | {self.amount_paid}"

    @staticmethod
    def _next_receipt_no_for_month(prefix: str) -> str:
        last = (
            CoursePayment.objects
            .filter(receipt_no__startswith=f"{prefix}-")
            .order_by("-receipt_no")
            .values_list("receipt_no", flat=True)
            .first()
        )
        if last:
            try:
                seq = int(str(last).split("-")[-1]) + 1
            except Exception:
                seq = 1
        else:
            seq = 1
        return f"{prefix}-{seq:03d}"

    def save(self, *args, **kwargs):
        if not self.net_amount:
            self.net_amount = max((self.course_price or 0) - (self.discount_amount or 0), Decimal("0"))

        if not self.amount_paid:
            self.amount_paid = self.net_amount

        if not self.receipt_no:
            pay_date = self.payment_date or timezone.localdate()
            prefix = pay_date.strftime("%y%m")
            with transaction.atomic():
                self.receipt_no = CoursePayment._next_receipt_no_for_month(prefix)
                super().save(*args, **kwargs)
            return

        super().save(*args, **kwargs)

    @property
    def is_cancelled(self) -> bool:
        return self.status == self.ReceiptStatus.CANCELLED

    @property
    def receipt_student_name(self) -> str:
        return self.student.display_name if self.student_id else "-"


# -----------------------
# Promotions: เพื่อนชวนเพื่อน (friend-refers-friend)
# -----------------------
class FriendReferral(models.Model):
    """One successful referral: `referrer` brought in `referred_student`.

    credit_amount is fixed at creation time (100 THB for the referrer's first
    ever referral, 50 THB for every one after that) so the promo's payout rule
    can change later without rewriting history.
    """

    referrer = models.ForeignKey(
        Student, on_delete=models.PROTECT, related_name="referrals_made",
        verbose_name="ผู้ชวน",
    )
    referred_student = models.ForeignKey(
        Student, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="referred_by_entries", verbose_name="ผู้ถูกชวน (นักเรียนใหม่)",
    )
    receipt = models.ForeignKey(
        CoursePayment, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="friend_referrals", verbose_name="ใบเสร็จของนักเรียนใหม่ที่บันทึกการชวนนี้",
    )
    credit_amount = models.DecimalField(
        "มูลค่าเครดิตที่ผู้ชวนได้รับ", max_digits=10, decimal_places=2, default=0,
    )
    created_at = models.DateTimeField("วันที่ชวนสำเร็จ", default=timezone.now)

    class Meta:
        verbose_name = "Friend Referral"
        verbose_name_plural = "Friend Referrals"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.referrer} ชวน {self.referred_student or '-'} (+{self.credit_amount:.0f}฿)"


# -----------------------
# Course Renewal Notice
# -----------------------
class CourseRenewalNotice(models.Model):
    """
    ใบแจ้งการต่อคอร์ส / ใบแจ้งชำระงวดถัดไป:
    สร้างจาก Enrollment และเก็บประวัติใบแจ้งที่เคยสร้างไว้
    """

    class NoticeType(models.TextChoices):
        RENEWAL = "renewal", "ใบแจ้งต่อคอร์ส"
        INSTALLMENT = "installment", "ใบแจ้งชำระงวดที่ 2/3/4"

    notice_type = models.CharField(
        "ประเภทใบแจ้ง",
        max_length=20,
        choices=NoticeType.choices,
        default=NoticeType.RENEWAL,
    )

    enrollment = models.ForeignKey(
        Enrollment,
        verbose_name="Enrollment",
        on_delete=models.PROTECT,
        related_name="renewal_notices",
    )
    student = models.ForeignKey(
        Student,
        verbose_name="นักเรียน",
        on_delete=models.PROTECT,
        related_name="renewal_notices",
    )
    tutoring_class = models.ForeignKey(
        TutoringClass,
        verbose_name="คอร์ส/คลาส",
        on_delete=models.PROTECT,
        related_name="renewal_notices",
    )

    source_payment = models.ForeignKey(
        CoursePayment,
        verbose_name="ใบเสร็จอ้างอิง / งวดแรก",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="renewal_notices",
        help_text="ใช้กับใบแจ้งชำระงวดถัดไป เพื่ออ้างอิงใบเสร็จงวดแรกหรือรายการที่เกี่ยวข้อง",
    )

    expected_course_end_date = models.DateField("วันที่คาดว่าจะครบคอร์ส")
    next_course_start_date = models.DateField("วันที่เริ่มต้นคอร์สใหม่")

    package_10_full_price = models.DecimalField("10 สัปดาห์ - ราคาเต็ม", max_digits=10, decimal_places=2, default=3990)
    package_10_discount = models.DecimalField("10 สัปดาห์ - ส่วนลด", max_digits=10, decimal_places=2, default=100)
    package_10_net_price = models.DecimalField("10 สัปดาห์ - ราคาสุทธิ", max_digits=10, decimal_places=2, default=3890)

    package_20_full_price = models.DecimalField("20 สัปดาห์ - ราคาเต็ม", max_digits=10, decimal_places=2, default=7980)
    package_20_discount = models.DecimalField("20 สัปดาห์ - ส่วนลด", max_digits=10, decimal_places=2, default=500)
    package_20_net_price = models.DecimalField("20 สัปดาห์ - ราคาสุทธิ", max_digits=10, decimal_places=2, default=7480)

    package_30_full_price = models.DecimalField("30 สัปดาห์ - ราคาเต็ม", max_digits=10, decimal_places=2, default=11970)
    package_30_discount = models.DecimalField("30 สัปดาห์ - ส่วนลด", max_digits=10, decimal_places=2, default=1000)
    package_30_net_price = models.DecimalField("30 สัปดาห์ - ราคาสุทธิ", max_digits=10, decimal_places=2, default=10970)

    # ต่อเป็นรายครั้ง: N ครั้ง x ราคาต่อครั้ง (0 ครั้ง = ไม่แสดง)
    per_session_count = models.DecimalField("รายครั้ง - จำนวนครั้ง", max_digits=6, decimal_places=1, default=0)
    per_session_price = models.DecimalField("รายครั้ง - ราคาต่อครั้ง", max_digits=10, decimal_places=2, default=0)
    per_session_only = models.BooleanField("แสดงเฉพาะรายครั้ง (ซ่อนแพ็กเกจ)", default=False)

    installment_full_amount = models.DecimalField(
        "แบ่งชำระ - ยอดเต็ม",
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="ยอดเต็มของคอร์ส ใช้กับใบแจ้งชำระงวดถัดไป",
    )
    installment_paid_amount = models.DecimalField(
        "แบ่งชำระ - ชำระแล้ว",
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="ยอดที่ชำระแล้ว ใช้กับใบแจ้งชำระงวดถัดไป",
    )
    installment_remaining_amount = models.DecimalField(
        "แบ่งชำระ - ยอดคงเหลือ",
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="ยอดคงเหลือ ระบบคำนวณจากยอดเต็ม - ชำระแล้ว แต่ยังสามารถแก้ยอดเต็ม/ชำระแล้วก่อนบันทึกได้",
    )

    installment_no = models.PositiveSmallIntegerField(
        "งวดที่แจ้งชำระ",
        null=True,
        blank=True,
        choices=((2, "งวดที่ 2"), (3, "งวดที่ 3"), (4, "งวดที่ 4")),
        help_text="ใช้กับใบแจ้งชำระงวดที่ 2/3/4",
    )
    installment_sessions = models.PositiveIntegerField(
        "จำนวนครั้งที่ให้เรียนจากงวดนี้",
        default=0,
        help_text="กรอกเองสำหรับใบแจ้งชำระงวดที่ 2/3/4",
    )
    # Multi-installment breakdown (e.g. 3 งวด, billing งวด 2): how much of
    # the remaining balance is due now, and what is still owed after it.
    installment_count = models.PositiveSmallIntegerField("จำนวนงวดทั้งหมด", default=0)
    installment_due_amount = models.DecimalField("ยอดที่ต้องชำระงวดนี้", max_digits=10, decimal_places=2, default=0)
    installment_due_date = models.DateField("กำหนดชำระงวดนี้", null=True, blank=True)
    next_installment_amount = models.DecimalField("ยอดงวดถัดไป (คงเหลือหลังงวดนี้)", max_digits=10, decimal_places=2, default=0)
    next_installment_due_date = models.DateField("กำหนดชำระงวดถัดไป", null=True, blank=True)

    note_wording = models.TextField(
        "ข้อความท้ายใบแจ้ง",
        default="ผู้ปกครองสามารถขอชะลอจ่าย เลื่อนจ่ายเป็นสิ้นเดือนได้โดยนักเรียนไม่ต้องเว้นวรรคการเรียนครับ ติดต่อแจ้งพี่ขนุนทาง Line ID : @pkanoontutor ครับ",
    )

    referral_credit_used = models.DecimalField(
        "ใช้เครดิตชวนเพื่อนเป็นส่วนลด", max_digits=10, decimal_places=2, default=0,
        help_text="หักออกจากราคาสุทธิของทุกแพ็กเกจ/ยอดคงเหลือในใบแจ้งนี้ ไม่เกินเครดิตคงเหลือของนักเรียนคนนี้",
    )

    hide_from_quick_receipt_pick = models.BooleanField(
        "ซ่อนจากการ์ดลัดในหน้าออกใบเสร็จ", default=False,
        help_text="ติ๊กเมื่อกดกากบาทลบการ์ดนี้ออกจากรายการลัดในหน้าออกใบเสร็จ (ไม่ได้ลบใบแจ้งจริง)",
    )

    is_sent_to_parent = models.BooleanField("ส่งแจ้งผู้ปกครองแล้ว", default=False)
    sent_to_parent_at = models.DateTimeField("วันที่ส่งแจ้งผู้ปกครอง", null=True, blank=True)
    sent_to_parent_by = models.ForeignKey(
        "auth.User",
        verbose_name="ผู้กดส่งแจ้ง",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sent_course_renewal_notices",
    )

    created_by = models.ForeignKey(
        "auth.User",
        verbose_name="ผู้สร้าง",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_course_renewal_notices",
    )
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Course Renewal Notice"
        verbose_name_plural = "Course Renewal Notices"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.get_notice_type_display()} | {self.student} | {self.tutoring_class} | {self.expected_course_end_date}"

    @property
    def per_session_total(self):
        return Decimal(str(self.per_session_count or 0)) * Decimal(str(self.per_session_price or 0))

    @property
    def per_session_net(self):
        return max(self.per_session_total - Decimal(str(self.referral_credit_used or 0)), Decimal("0"))

    def save(self, *args, **kwargs):
        credit = Decimal(str(self.referral_credit_used or 0))
        self.package_10_net_price = max((self.package_10_full_price or 0) - (self.package_10_discount or 0) - credit, Decimal("0"))
        self.package_20_net_price = max((self.package_20_full_price or 0) - (self.package_20_discount or 0) - credit, Decimal("0"))
        self.package_30_net_price = max((self.package_30_full_price or 0) - (self.package_30_discount or 0) - credit, Decimal("0"))

        if self.notice_type == self.NoticeType.INSTALLMENT:
            self.installment_remaining_amount = max(
                (self.installment_full_amount or 0) - (self.installment_paid_amount or 0) - credit,
                Decimal("0"),
            )
            if not self.installment_no:
                self.installment_no = 2
            if self.installment_count and self.installment_count > self.installment_no:
                due = min(Decimal(str(self.installment_due_amount or 0)), self.installment_remaining_amount)
                self.installment_due_amount = due
                self.next_installment_amount = self.installment_remaining_amount - due
            else:
                # Last installment: everything left is due now.
                self.installment_due_amount = self.installment_remaining_amount
                self.next_installment_amount = Decimal("0")
                self.next_installment_due_date = None
        else:
            self.installment_no = None
            self.installment_sessions = 0

        super().save(*args, **kwargs)

    @property
    def remaining_sessions_snapshot(self) -> Decimal:
        try:
            return Decimal(self.enrollment.remaining_sessions)
        except Exception:
            return Decimal("0")


# -----------------------
# Attendance (เช็คชื่อแบบ 3 ปุ่ม)
# -----------------------
class Attendance(models.Model):
    class Status(models.TextChoices):
        PRESENT = "present", "มาเรียน (หัก 1 ครั้ง)"
        EXCUSED = "excused", "ลาเรียน (ไม่หักครั้ง)"
        EXCUSED_HALF = "excused_half", "ลาเรียน (หัก 0.5 ครั้ง)"
        NO_SHOW = "no_show", "ขาดเรียนโดยไม่แจ้ง (หัก 1 ครั้ง)"

    # How much of a session each status consumes. Kept as the single source
    # of truth so the value on a row and every total agree.
    DEDUCT_UNITS = {
        "present": Decimal("1"),
        "excused": Decimal("0"),
        "excused_half": Decimal("0.5"),
        "no_show": Decimal("1"),
    }

    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name="attendances")
    enrollment = models.ForeignKey(Enrollment, on_delete=models.PROTECT, related_name="attendances")

    attendance_date = models.DateField("วันที่เช็คชื่อ", default=timezone.localdate)
    status = models.CharField("สถานะ", max_length=20, choices=Status.choices, default=Status.PRESENT)

    deducted = models.BooleanField("หักครั้ง", default=True)
    deducted_units = models.DecimalField(
        "จำนวนครั้งที่หัก", max_digits=4, decimal_places=1, default=Decimal("1"),
        help_text="1 = หักเต็มครั้ง, 0.5 = ลาแบบหักครึ่ง, 0 = ลาแบบไม่หัก",
    )
    checked_at = models.DateTimeField(default=timezone.now)
    # Non-empty = an extra lesson outside the class's own day, charged to this
    # course from the dashboard's หักเพิ่ม mode.
    extra_reason = models.CharField(
        "เหตุผลที่หักเพิ่ม", max_length=200, blank=True, default="",
        help_text="มีข้อความ = เป็นครั้งที่หักเพิ่มนอกวันเรียนปกติ (ผู้ปกครองเห็นเหตุผลนี้)",
    )
    # An extra lesson taught the same content as this replay set: the student
    # has already paid for it, so watching the set is not charged again.
    replay_lesson = models.ForeignKey(
        "ReplayLesson", verbose_name="ชุดคลิปย้อนหลังของรอบนี้", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="onsite_attendances",
        help_text="มาติว onsite ของชุดนี้แล้ว ดูคลิปชุดเดียวกันจะไม่ถูกหักซ้ำ",
    )
    # The student sat in another round this time (still charged to this
    # enrollment); weekly tests list them under that class for the week.
    moved_to_class = models.ForeignKey(
        TutoringClass, verbose_name="ย้ายรอบไปเรียนห้อง", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="moved_in_attendances",
        help_text="มีค่า = วันนี้นักเรียนย้ายไปเรียนกับห้องนี้แทนห้องของตัวเอง (หักจากคอร์สเดิม)",
    )

    class Meta:
        verbose_name = "Attendance"
        verbose_name_plural = "Attendances"
        constraints = [
            models.UniqueConstraint(
                fields=["student", "enrollment", "attendance_date"],
                name="uniq_attendance_per_student_per_day_per_enrollment",
            )
        ]
        ordering = ("-attendance_date", "-checked_at")

    def save(self, *args, **kwargs):
        self.deducted_units = self.DEDUCT_UNITS.get(self.status, Decimal("1"))
        # Kept in sync for the older boolean reports; "did this consume any
        # part of a session" is still a meaningful question.
        self.deducted = self.deducted_units > 0
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.attendance_date} | {self.student.full_name} | {self.status}"


class SheetUpdateEntry(models.Model):
    """
    เก็บความคืบหน้า 'รายวัน' ต่อ (คลาส, วิชา)
    Dashboard จะใช้ record ล่าสุด (date ล่าสุด) เป็นข้อมูลหลัก
    """
    tutoring_class = models.ForeignKey(TutoringClass, on_delete=models.CASCADE, related_name="sheet_updates")
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="sheet_updates")

    date = models.DateField("วันที่", default=timezone.localdate)

    sheet = models.ForeignKey(Sheet, on_delete=models.SET_NULL, null=True, blank=True, related_name="sheet_updates")
    page_taught_to = models.PositiveIntegerField("เลขหน้าที่สอนถึง", default=0)
    question_taught_to = models.PositiveIntegerField("เลขข้อที่สอนถึง", default=0)
    last_teacher = models.CharField("คนที่สอนครั้งล่าสุด", max_length=100, blank=True)

    updated_at = models.DateTimeField(default=timezone.now)
    updated_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        verbose_name = "Sheet Update Entry"
        verbose_name_plural = "Sheet Update Entries"
        constraints = [
            models.UniqueConstraint(fields=["tutoring_class", "subject", "date"], name="uniq_sheet_update_per_day")
        ]
        ordering = ("-date", "tutoring_class__name", "subject__name")

    def progress_percent(self) -> int:
        if self.sheet and self.sheet.total_pages:
            return int((self.page_taught_to / self.sheet.total_pages) * 100)
        if self.sheet and self.sheet.total_questions:
            return int((self.question_taught_to / self.sheet.total_questions) * 100)
        return 0


# -----------------------
# ✅ Sheet Inventory (นับชีทคงเหลือ)
# - 1 Sheet : 1 Inventory record
# - is_finished=True จะย้ายไปอยู่ส่วน "ชีทที่จบแล้ว"
# -----------------------
class SheetInventory(models.Model):
    sheet = models.OneToOneField(Sheet, on_delete=models.CASCADE, related_name="inventory")
    quantity = models.IntegerField("จำนวนคงเหลือ", default=0)
    minimum_stock = models.PositiveIntegerField(
        "ขั้นต่ำที่ควรมี",
        default=0,
        help_text="ใช้สำหรับเตือนชีทใกล้หมด",
    )

    target_stock = models.PositiveIntegerField(
        "จำนวนที่ต้องการมีในคลัง",
        default=0,
        help_text="ใช้คำนวณจำนวนที่ควรสั่งปรินท์เพิ่ม",
    )
    onedrive_url = models.URLField(
        "ลิงก์ไฟล์ OneDrive",
        max_length=2000,
        blank=True,
        help_text="ลิงก์ไฟล์ชีทสำหรับส่งร้านปรินท์",
    )
    storage_location = models.CharField(
        "ตำแหน่งวางชีท",
        max_length=120,
        blank=True,
        help_text="ตำแหน่งที่วางชีทจริงในห้องเก็บของ เช่น ชั้น 2 ฝั่งซ้าย / กล่อง A3 — ให้คนนับชีทกรอกไว้หาง่าย",
    )

    is_finished = models.BooleanField("จบชีทแล้ว", default=False)
    finished_at = models.DateTimeField("วันที่จบชีท", null=True, blank=True)

    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Sheet Inventory"
        verbose_name_plural = "Sheet Inventories"
        ordering = ("sheet__code",)

    def __str__(self) -> str:
        return f"{self.sheet.code} | {self.quantity}"

    def save(self, *args, **kwargs):
        self.updated_at = timezone.now()
        # กันไม่ให้ quantity ติดลบ
        if self.quantity is None:
            self.quantity = 0
        if self.quantity < 0:
            self.quantity = 0
        # ถ้าทำ finished ให้ set finished_at
        if self.is_finished and not self.finished_at:
            self.finished_at = timezone.now()
        if not self.is_finished:
            self.finished_at = None
        super().save(*args, **kwargs)


class SheetInventoryMovement(models.Model):
    class MovementType(models.TextChoices):
        ADD = "add", "เพิ่ม stock"
        DEDUCT = "deduct", "ตัด stock"
        SET = "set", "ตั้งยอดจริง"
        COUNT = "count", "นับ stock"

    sheet = models.ForeignKey(
        Sheet,
        verbose_name="ชีท",
        on_delete=models.PROTECT,
        related_name="inventory_movements",
    )
    movement_type = models.CharField(
        "ประเภท movement",
        max_length=20,
        choices=MovementType.choices,
    )
    quantity = models.PositiveIntegerField("จำนวน", default=0)
    balance_before = models.IntegerField("ยอดก่อนทำรายการ", default=0)
    balance_after = models.IntegerField("ยอดหลังทำรายการ", default=0)
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    created_by = models.ForeignKey(
        "auth.User",
        verbose_name="ผู้บันทึก",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sheet_inventory_movements",
    )
    created_at = models.DateTimeField("วันที่บันทึก", default=timezone.now)

    class Meta:
        verbose_name = "Sheet Inventory Movement"
        verbose_name_plural = "Sheet Inventory Movements"
        ordering = ("-created_at", "-id")

    def __str__(self) -> str:
        return f"{self.sheet.code} | {self.get_movement_type_display()} | {self.quantity}"


class PrintSupply(models.Model):
    """Consumables at the print shop; a spine row is one colour + size."""

    class Category(models.TextChoices):
        COVER_PAPER = "cover_paper", "กระดาษปก"
        A4_PAPER = "a4_paper", "กระดาษ A4"
        SPINE = "spine", "สันรูด"
        INK = "ink", "หมึก"
        DRUM = "drum", "Drum หมึก"
        OTHER = "other", "สินค้าอื่นๆ"

    category = models.CharField("ประเภท", max_length=20, choices=Category.choices)
    name = models.CharField("ชื่อ", max_length=100)
    spine_color = models.CharField("สีสัน", max_length=20, blank=True)
    spine_size = models.CharField("ขนาดสัน", max_length=30, blank=True)
    unit = models.CharField("หน่วย", max_length=20, default="ชิ้น")
    quantity = models.IntegerField("คงเหลือ", default=0)  # may go negative: a short stock never blocks an order
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=50)

    class Meta:
        ordering = ("order", "spine_color", "spine_size")
        constraints = [models.UniqueConstraint(fields=("category", "spine_color", "spine_size", "name"), name="uniq_print_supply_v2")]

    def __str__(self) -> str:
        return self.name

    SHEETS_PER_REAM = 500
    # low when below this many: 5,000 sheets (10 reams) of paper, 12 of a spine, 5 ink/drums
    LOW_BELOW = {"cover_paper": 5000, "a4_paper": 5000, "spine": 12, "ink": 5, "drum": 5}

    @property
    def in_reams(self) -> bool:
        return self.category == self.Category.A4_PAPER

    @property
    def is_low(self) -> bool:
        limit = self.LOW_BELOW.get(self.category)  # free-form items have no fixed rule
        return limit is not None and self.quantity < limit

    @property
    def quantity_label(self) -> str:
        return f"{self.quantity:,} {self.unit}"

    @property
    def reams_label(self) -> str:
        if not self.in_reams:
            return ""
        return f"{self.quantity / self.SHEETS_PER_REAM:,.2f}".rstrip("0").rstrip(".") + " รีม"


class SheetPrintOrder(models.Model):
    class PrintSides(models.TextChoices):
        SINGLE = "single", "ด้านเดียว"
        DOUBLE = "double", "หน้าหลัง"

    class Status(models.TextChoices):
        PENDING = "pending", "รอปรินท์"
        READY = "ready", "ปรินท์เสร็จแล้วพร้อมส่ง"
        RECEIVED = "received", "ตรวจรับเข้าคลังแล้ว"

    class BindingType(models.TextChoices):
        CORNER = "corner", "เย็บมุม"
        SIDE = "side", "เย็บข้าง"

    class SpineColor(models.TextChoices):
        BLUE = "blue", "สีฟ้า"
        RED = "red", "สีแดง"
        PINK = "pink", "สีชมพู"
        GREEN = "green", "สีเขียว"
        ORANGE = "orange", "สีส้ม"
        YELLOW = "yellow", "สีเหลือง"

    sheet = models.ForeignKey(
        Sheet,
        verbose_name="ชีท",
        on_delete=models.PROTECT,
        related_name="print_orders",
        null=True,
        blank=True,
        help_text="เว้นว่างได้สำหรับรายการเอกสารอื่นที่ไม่ใช่ชีทใน Sheet Inventory",
    )
    custom_title = models.CharField(
        "ชื่อเอกสารอื่น",
        max_length=255,
        blank=True,
        help_text="ใช้กรณีสั่งปรินท์เอกสารที่ไม่ได้อยู่ใน Sheet Inventory",
    )
    quantity = models.PositiveIntegerField("จำนวนที่สั่งปรินท์", default=1)
    printed_quantity = models.PositiveIntegerField("จำนวนที่ร้านปรินท์เสร็จแล้ว", default=0)
    print_done = models.BooleanField("ปรินท์แล้ว", default=False)
    bound_done = models.BooleanField("เย็บแล้ว", default=False)
    spine_unavailable = models.BooleanField("สันรูดหมด / รอสันรูด", default=False)
    due_date = models.DateField("วันที่ต้องส่ง", null=True, blank=True)
    onedrive_url = models.URLField("ลิงก์ไฟล์ OneDrive", max_length=2000, blank=True)
    binding_type = models.CharField(
        "ประเภทการเย็บ",
        max_length=20,
        choices=BindingType.choices,
        default=BindingType.SIDE,
    )
    spine_color = models.CharField(
        "สีสันรูด",
        max_length=20,
        choices=SpineColor.choices,
        blank=True,
        default="",
        help_text="ใช้เฉพาะกรณีเย็บข้าง",
    )
    note = models.TextField("หมายเหตุ", blank=True)
    print_sides = models.CharField("การปรินท์", max_length=10, choices=PrintSides.choices, default=PrintSides.DOUBLE)
    content_pages = models.PositiveIntegerField("จำนวนหน้าเนื้อหาต่อเล่ม", default=0)
    covers_used = models.PositiveIntegerField("กระดาษปกที่หัก", default=0)
    a4_used = models.PositiveIntegerField("กระดาษ A4 ที่หัก", default=0)
    spine_supply = models.ForeignKey(PrintSupply, verbose_name="ขนาดสันที่ร้านเลือก", on_delete=models.SET_NULL, null=True, blank=True, related_name="orders")
    spine_used = models.PositiveIntegerField("สันที่หัก", default=0)
    status = models.CharField(
        "สถานะ",
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    requested_by = models.ForeignKey(
        "auth.User",
        verbose_name="ผู้สั่งปรินท์",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sheet_print_orders",
    )
    created_at = models.DateTimeField("วันที่สั่ง", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)
    completed_at = models.DateTimeField("วันที่ร้านกดเสร็จแล้ว", null=True, blank=True)
    received_at = models.DateTimeField("วันที่ตรวจรับเข้าคลัง", null=True, blank=True)
    received_by = models.ForeignKey(
        "auth.User",
        verbose_name="ผู้ตรวจรับ",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="received_sheet_print_orders",
    )

    class Meta:
        verbose_name = "Sheet Print Order"
        verbose_name_plural = "Sheet Print Orders"
        ordering = ("status", "due_date", "created_at")

    def __str__(self) -> str:
        return f"{self.display_code} | {self.quantity} | {self.get_status_display()}"

    @property
    def is_custom_document(self) -> bool:
        return self.sheet_id is None

    @property
    def display_code(self) -> str:
        return self.sheet.code if self.sheet_id else "DOC"

    @property
    def display_title(self) -> str:
        if self.sheet_id:
            return self.sheet.title
        return self.custom_title or "เอกสารส่งปรินท์"

    @property
    def subject_name(self) -> str:
        if self.sheet_id and self.sheet.subject_id:
            return self.sheet.subject.name
        return "เอกสารอื่น"

    @property
    def binding_label(self) -> str:
        return self.get_binding_type_display()

    @property
    def spine_color_label(self) -> str:
        if self.binding_type == self.BindingType.CORNER:
            return "-"
        return self.get_spine_color_display() if self.spine_color else "ไม่ระบุสี"

    @property
    def spine_color_bg(self) -> str:
        if self.binding_type == self.BindingType.CORNER:
            return "#ffffff"
        return {
            self.SpineColor.BLUE: "#dbeafe",
            self.SpineColor.RED: "#fee2e2",
            self.SpineColor.PINK: "#fce7f3",
            self.SpineColor.GREEN: "#dcfce7",
            self.SpineColor.ORANGE: "#ffedd5",
            self.SpineColor.YELLOW: "#fef9c3",
        }.get(self.spine_color, "#ffffff")

    @property
    def spine_color_border(self) -> str:
        if self.binding_type == self.BindingType.CORNER:
            return "#e2e8f0"
        return {
            self.SpineColor.BLUE: "#93c5fd",
            self.SpineColor.RED: "#fca5a5",
            self.SpineColor.PINK: "#f9a8d4",
            self.SpineColor.GREEN: "#86efac",
            self.SpineColor.ORANGE: "#fdba74",
            self.SpineColor.YELLOW: "#fde047",
        }.get(self.spine_color, "#e2e8f0")

    @property
    def printed_remaining(self) -> int:
        return max(int(self.quantity or 0) - int(self.printed_quantity or 0), 0)

    @property
    def print_progress_percent(self) -> int:
        qty = int(self.quantity or 0)
        if qty <= 0:
            return 0
        return min(int((int(self.printed_quantity or 0) / qty) * 100), 100)

    @property
    def can_mark_ready(self) -> bool:
        return (
            self.status == self.Status.PENDING
            and int(self.printed_quantity or 0) >= int(self.quantity or 0)
            and bool(self.bound_done)
            and not bool(self.spine_unavailable)
        )

    def mark_ready(self):
        if not self.can_mark_ready:
            return False
        self.status = self.Status.READY
        self.completed_at = timezone.now()
        self.print_done = True
        self.bound_done = True
        self.save(update_fields=["status", "completed_at", "print_done", "bound_done", "updated_at"])
        return True


class SheetClassMapping(models.Model):
    tutoring_class = models.ForeignKey(
        TutoringClass,
        verbose_name="Class",
        on_delete=models.CASCADE,
        related_name="sheet_mappings",
    )
    sheet = models.ForeignKey(
        Sheet,
        verbose_name="ชีท",
        on_delete=models.CASCADE,
        related_name="class_mappings",
    )
    quantity_per_student = models.PositiveIntegerField(
        "จำนวนชีทต่อเด็ก 1 คน",
        default=1,
        help_text="ใช้คำนวณว่ารายการสมัคร/ทดลองเรียนต้องใช้ชีทกี่ชุด",
    )
    is_active = models.BooleanField("ใช้งาน", default=True)
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Sheet Class Mapping"
        verbose_name_plural = "Sheet Class Mappings"
        ordering = ("tutoring_class__time_slot", "tutoring_class__name", "sheet__code")
        constraints = [
            models.UniqueConstraint(
                fields=["tutoring_class", "sheet"],
                name="uniq_sheet_mapping_per_class",
            )
        ]

    def __str__(self) -> str:
        return f"{self.tutoring_class} | {self.sheet.code}"




class SheetAllocation(models.Model):
    class RecipientType(models.TextChoices):
        STUDENT = "student", "Student ในระบบ"
        ADMISSION = "admission", "สมัครเรียน/ทดลองเรียน"
        MANUAL = "manual", "กรอกเอง"
        UNASSIGNED = "unassigned", "ไม่ระบุชื่อ"

    sheet = models.ForeignKey(
        Sheet,
        verbose_name="ชีท",
        on_delete=models.PROTECT,
        related_name="allocations",
    )
    quantity = models.PositiveIntegerField("จำนวนที่แจก", default=1)
    allocation_date = models.DateField("วันที่แจก", default=timezone.localdate)

    recipient_type = models.CharField(
        "ประเภทผู้รับ",
        max_length=20,
        choices=RecipientType.choices,
        default=RecipientType.UNASSIGNED,
    )
    student = models.ForeignKey(
        Student,
        verbose_name="นักเรียนในระบบ",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sheet_allocations",
    )
    admission_inquiry = models.ForeignKey(
        "AdmissionInquiry",
        verbose_name="รายการสมัคร/ทดลองเรียน",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sheet_allocations",
    )
    manual_nickname = models.CharField("ชื่อเล่นที่กรอกเอง", max_length=100, blank=True)
    manual_grade_level = models.CharField("ระดับชั้นที่กรอกเอง", max_length=50, blank=True)
    tutoring_class = models.ForeignKey(
        TutoringClass,
        verbose_name="Class ที่เกี่ยวข้อง",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sheet_allocations",
    )
    scan_code = models.CharField("รหัสที่สแกน", max_length=80, blank=True)
    batch_key = models.CharField("Batch", max_length=40, blank=True)
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    movement = models.ForeignKey(
        SheetInventoryMovement,
        verbose_name="Movement ที่ตัด stock",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="allocations",
    )
    created_by = models.ForeignKey(
        "auth.User",
        verbose_name="ผู้บันทึก",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sheet_allocations",
    )
    created_at = models.DateTimeField("วันที่บันทึก", default=timezone.now)

    class Meta:
        verbose_name = "Sheet Allocation"
        verbose_name_plural = "Sheet Allocations"
        ordering = ("-allocation_date", "-created_at", "sheet__code")
        indexes = [
            models.Index(fields=["allocation_date", "recipient_type"]),
            models.Index(fields=["sheet", "allocation_date"]),
            models.Index(fields=["student", "allocation_date"]),
            models.Index(fields=["tutoring_class", "allocation_date"]),
        ]

    def __str__(self) -> str:
        return f"{self.allocation_date} | {self.sheet.code} | {self.recipient_display}"

    @property
    def recipient_display(self) -> str:
        if self.student_id:
            return self.student.display_name
        if self.admission_inquiry_id:
            return f"{self.admission_inquiry.nickname} | {self.admission_inquiry.full_name}"
        if self.manual_nickname:
            return f"{self.manual_nickname} {self.manual_grade_level}".strip()
        return "ไม่ระบุชื่อ"


# -----------------------
# ✅ Admission Inquiry (สมัครเรียน / จองทดลองเรียน)
# -----------------------
class AdmissionInquiry(models.Model):
    class RequestType(models.TextChoices):
        TRIAL = "trial", "จองทดลองเรียน"
        ENROLL = "enroll", "สมัครเรียน"
        QUEUE = "queue", "จองที่นั่งล่วงหน้า"

    class GradeLevel(models.TextChoices):
        P4 = "p4", "ป.4"
        P5 = "p5", "ป.5"
        P6 = "p6", "ป.6"
        M1 = "m1", "ม.1"
        M2 = "m2", "ม.2"
        M3 = "m3", "ม.3"
        M4 = "m4", "ม.4"

    class PreferredTimeSlot(models.TextChoices):
        SAT_MORNING = "sat_morning", "เสาร์เช้า (08.30-12.30)"
        SAT_AFTERNOON = "sat_afternoon", "เสาร์บ่าย (13.30-17.30)"
        SUN_MORNING = "sun_morning", "อาทิตย์เช้า (08.30-12.30)"
        SUN_AFTERNOON = "sun_afternoon", "อาทิตย์บ่าย (13.30-17.30)"
        # Holiday-season weekday courses have no matching TutoringClass
        # (those are all weekend slots), so seat-demand matching simply finds
        # nothing for this value -- which is the right answer.
        WEEKDAY_HOLIDAY = "weekday_holiday", "รอบปิดเทอมวันธรรมดา (จันทร์-ศุกร์)"

    class TrialAttended(models.TextChoices):
        PENDING = "pending", "ยังไม่ระบุ"
        YES = "yes", "มาเรียนจริง"
        NO = "no", "ไม่ได้มาเรียน"

    class TrialResult(models.TextChoices):
        PENDING = "pending", "ยังไม่ระบุ"
        ENROLLED = "enrolled", "ทดลองแล้วสมัครต่อ"
        NOT_ENROLLED = "not_enrolled", "ทดลองแล้วไม่สมัคร"
        FOLLOW_UP = "follow_up", "รอติดตามผล"

    request_type = models.CharField(
        "ประเภทการลงทะเบียน",
        max_length=20,
        choices=RequestType.choices,
        default=RequestType.TRIAL,
    )

    nickname = models.CharField("ชื่อเล่น", max_length=100)
    first_name = models.CharField("ชื่อจริง", max_length=150)
    last_name = models.CharField("นามสกุล", max_length=150)
    school_name = models.CharField("โรงเรียน", max_length=255, blank=True)
    contact_phone = models.CharField("เบอร์ติดต่อ", max_length=50)
    latest_gpa = models.DecimalField(
        "เกรดเฉลี่ยเทอมล่าสุด",
        max_digits=4,
        decimal_places=2,
        null=True,
        blank=True,
    )

    first_lesson_date = models.DateField("วันที่ทดลองเรียน/เริ่มเรียนวันแรก")
    grade_level = models.CharField(
        "ระดับชั้น",
        max_length=20,
        choices=GradeLevel.choices,
    )
    preferred_time_slot = models.CharField(
        "รอบเวลาเรียน",
        max_length=30,
        choices=PreferredTimeSlot.choices,
    )
    target_class = models.ForeignKey(
        TutoringClass,
        verbose_name="Class ที่คาดว่าจะเข้าเรียน",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="admission_inquiries",
        help_text="ใช้สำหรับประมาณที่นั่งว่างและติดตามเด็กสมัคร/ทดลองเรียน",
    )

    sheet_prepared = models.BooleanField("เตรียมชีทพร้อมแล้ว", default=False)
    trial_attended = models.CharField(
        "มาเรียนจริงหรือไม่",
        max_length=20,
        choices=TrialAttended.choices,
        default=TrialAttended.PENDING,
        help_text="ใช้สำหรับรายการจองทดลองเรียน",
    )
    trial_result = models.CharField(
        "ผลหลังทดลองเรียน",
        max_length=20,
        choices=TrialResult.choices,
        default=TrialResult.PENDING,
        help_text="ใช้สำหรับรายการจองทดลองเรียน",
    )
    internal_note = models.TextField("หมายเหตุภายใน", blank=True)

    attended_first_lesson = models.BooleanField(
        "มาเรียนแล้ว (รอสร้างใบเสร็จ)",
        default=False,
        help_text="ติ๊กจากปุ่ม “มาแล้ว” ในภาพรวมเรียลไทม์ของ Admin Tool -- การ์ดยังอยู่ต่อจนกว่าจะสร้างใบเสร็จ",
    )

    paid_on_signup = models.BooleanField(
        "สมัครและจ่ายเงินแล้ว", default=False,
        help_text="ติ๊กจากปุ่มในภาพรวม Admin Tool -- การ์ดยังอยู่ จนกว่าจะปิดเอง",
    )

    is_completed = models.BooleanField("ดำเนินการเสร็จแล้ว", default=False)
    completed_at = models.DateTimeField("วันที่ดำเนินการเสร็จ", null=True, blank=True)

    created_at = models.DateTimeField("วันที่ลงทะเบียน", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Admission Inquiry"
        verbose_name_plural = "Admission Inquiries"
        ordering = ("-created_at",)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    def __str__(self) -> str:
        return f"{self.get_request_type_display()} | {self.nickname} | {self.full_name}"


class NewStudentPaymentNotice(models.Model):
    """
    ใบแจ้งชำระค่าคอร์สสำหรับนักเรียนใหม่ที่ยังไม่มี Student/Enrollment จริงในระบบ --
    สร้างจากข้อมูลที่กรอกไว้ใน AdmissionInquiry (ระบบรับสมัคร) เก็บเป็น snapshot
    แก้ไขได้อิสระโดยไม่กระทบข้อมูลต้นทาง แยกจาก CourseRenewalNotice เพราะยังไม่มี
    Enrollment ให้ผูก และไม่มีแนวคิด "ใกล้ครบคอร์ส"/เครดิตชวนเพื่อนแบบนักเรียนเดิม
    """

    admission_inquiry = models.ForeignKey(
        AdmissionInquiry,
        verbose_name="ใบสมัครอ้างอิง",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="new_student_payment_notices",
        help_text="ใบสมัครที่ใช้ดึงข้อมูลมาตอนสร้าง (ไม่ผูกติดกัน แก้ไขในใบแจ้งนี้ได้อิสระ)",
    )

    nickname = models.CharField("ชื่อเล่น", max_length=100, blank=True)
    first_name = models.CharField("ชื่อจริง", max_length=150, blank=True)
    last_name = models.CharField("นามสกุล", max_length=150, blank=True)
    school_name = models.CharField("โรงเรียน", max_length=255, blank=True)
    contact_phone = models.CharField("เบอร์ติดต่อ", max_length=50, blank=True)
    grade_level = models.CharField(
        "ระดับชั้น",
        max_length=20,
        choices=AdmissionInquiry.GradeLevel.choices,
        blank=True,
    )
    target_class = models.ForeignKey(
        TutoringClass,
        verbose_name="Class ที่คาดว่าจะเข้าเรียน",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="new_student_payment_notices",
    )
    first_lesson_date = models.DateField("วันที่เริ่มเรียนวันแรก", null=True, blank=True)
    student = models.ForeignKey(
        Student, verbose_name="นักเรียนเดิมที่ดึงข้อมูลมา", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="new_student_payment_notices",
    )

    class PriceMode(models.TextChoices):
        PACKAGES = "packages", "แพ็กเกจ 10 / 20 / 30"
        CUSTOM = "custom", "กำหนดคอร์สและราคาเอง"

    price_mode = models.CharField("รูปแบบราคา", max_length=10, choices=PriceMode.choices, default=PriceMode.PACKAGES)
    custom_course_name = models.CharField("ชื่อคอร์ส (กำหนดเอง)", max_length=255, blank=True)
    custom_full_price = models.DecimalField("ราคาเต็ม (กำหนดเอง)", max_digits=10, decimal_places=2, default=0)
    custom_discount = models.DecimalField("ส่วนลด (กำหนดเอง)", max_digits=10, decimal_places=2, default=0)
    custom_net_price = models.DecimalField("ราคาสุทธิ (กำหนดเอง)", max_digits=10, decimal_places=2, default=0)

    class PricingOption(models.TextChoices):
        TRIAL_THEN_ENROLL = "trial_then_enroll", "ทดลองเรียนแล้วสมัคร"
        NO_TRIAL = "no_trial", "สมัครโดยไม่ทดลอง"

    pricing_option = models.CharField(
        "รูปแบบการสมัคร",
        max_length=20,
        choices=PricingOption.choices,
        default=PricingOption.TRIAL_THEN_ENROLL,
    )

    # Base ("สมัครโดยไม่ทดลอง") package discounts; "ทดลองเรียนแล้วสมัคร" tops
    # each one up by an extra 190 baht, since that parent already paid for a
    # trial lesson that now counts toward enrolling.
    BASE_PACKAGE_DISCOUNTS = {10: Decimal("0"), 20: Decimal("300"), 30: Decimal("800")}
    TRIAL_TOPUP_DISCOUNT = Decimal("190")

    @classmethod
    def default_discounts_for(cls, pricing_option: str) -> dict[int, Decimal]:
        extra = cls.TRIAL_TOPUP_DISCOUNT if pricing_option == cls.PricingOption.TRIAL_THEN_ENROLL else Decimal("0")
        return {n: base + extra for n, base in cls.BASE_PACKAGE_DISCOUNTS.items()}

    package_10_full_price = models.DecimalField("10 สัปดาห์ - ราคาเต็ม", max_digits=10, decimal_places=2, default=3990)
    package_10_discount = models.DecimalField("10 สัปดาห์ - ส่วนลด", max_digits=10, decimal_places=2, default=0)
    package_10_net_price = models.DecimalField("10 สัปดาห์ - ราคาสุทธิ", max_digits=10, decimal_places=2, default=3990)

    package_20_full_price = models.DecimalField("20 สัปดาห์ - ราคาเต็ม", max_digits=10, decimal_places=2, default=7980)
    package_20_discount = models.DecimalField("20 สัปดาห์ - ส่วนลด", max_digits=10, decimal_places=2, default=300)
    package_20_net_price = models.DecimalField("20 สัปดาห์ - ราคาสุทธิ", max_digits=10, decimal_places=2, default=7680)

    package_30_full_price = models.DecimalField("30 สัปดาห์ - ราคาเต็ม", max_digits=10, decimal_places=2, default=11970)
    package_30_discount = models.DecimalField("30 สัปดาห์ - ส่วนลด", max_digits=10, decimal_places=2, default=800)
    package_30_net_price = models.DecimalField("30 สัปดาห์ - ราคาสุทธิ", max_digits=10, decimal_places=2, default=11170)

    note_wording = models.TextField(
        "ข้อความท้ายใบแจ้ง",
        default="ชำระแล้วรบกวนส่งสลิปแจ้งพี่ขนุนทาง Line @ เพื่อยืนยันที่นั่งและออกใบเสร็จให้ครับ",
    )

    is_sent_to_parent = models.BooleanField("ส่งแจ้งผู้ปกครองแล้ว", default=False)
    sent_to_parent_at = models.DateTimeField("วันที่ส่งแจ้งผู้ปกครอง", null=True, blank=True)
    sent_to_parent_by = models.ForeignKey(
        "auth.User",
        verbose_name="ผู้กดส่งแจ้ง",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sent_new_student_payment_notices",
    )

    created_by = models.ForeignKey(
        "auth.User",
        verbose_name="ผู้สร้าง",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_new_student_payment_notices",
    )
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "New Student Payment Notice"
        verbose_name_plural = "New Student Payment Notices"
        ordering = ("-created_at",)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    def __str__(self) -> str:
        return f"ใบแจ้งชำระนักเรียนใหม่ | {self.nickname or self.full_name} | {self.created_at:%d/%m/%Y}"

    def save(self, *args, **kwargs):
        self.package_10_net_price = max((self.package_10_full_price or 0) - (self.package_10_discount or 0), Decimal("0"))
        self.package_20_net_price = max((self.package_20_full_price or 0) - (self.package_20_discount or 0), Decimal("0"))
        self.package_30_net_price = max((self.package_30_full_price or 0) - (self.package_30_discount or 0), Decimal("0"))
        self.custom_net_price = max((self.custom_full_price or 0) - (self.custom_discount or 0), Decimal("0"))
        super().save(*args, **kwargs)


# =========================================================
# ✅ School Finance / Overview Modules
# =========================================================
class FinanceSetting(models.Model):
    key = models.CharField("Key", max_length=80, unique=True)
    value = models.DecimalField("Value", max_digits=12, decimal_places=2, default=0)
    description = models.CharField("Description", max_length=255, blank=True)
    updated_at = models.DateTimeField("Updated at", auto_now=True)

    class Meta:
        verbose_name = "Finance Setting"
        verbose_name_plural = "Finance Settings"
        ordering = ("key",)

    def __str__(self) -> str:
        return f"{self.key}: {self.value}"


class ExpenseCategory(models.Model):
    name = models.CharField("ประเภทค่าใช้จ่าย", max_length=120, unique=True)
    is_tutor_payroll = models.BooleanField("เป็นค่าจ้างติวเตอร์", default=False)
    is_active = models.BooleanField("ใช้งาน", default=True)
    sort_order = models.PositiveIntegerField("ลำดับ", default=0)

    class Meta:
        verbose_name = "Expense Category"
        verbose_name_plural = "Expense Categories"
        ordering = ("sort_order", "name")

    def __str__(self) -> str:
        return self.name


class SchoolExpense(models.Model):
    class PaymentMethod(models.TextChoices):
        CASH = "cash", "เงินสด"
        TRANSFER = "transfer", "โอนเงิน"
        QR = "qr", "QR / PromptPay"
        CARD = "card", "บัตร"
        OTHER = "other", "อื่น ๆ"

    expense_date = models.DateField("วันที่จ่าย", default=timezone.localdate)
    category = models.ForeignKey(
        ExpenseCategory,
        verbose_name="ประเภทค่าใช้จ่าย",
        on_delete=models.PROTECT,
        related_name="expenses",
    )
    vendor = models.CharField("Vendor / ผู้รับเงิน", max_length=255, blank=True)
    description = models.CharField("รายละเอียด", max_length=255, blank=True)
    amount = models.DecimalField("จำนวนเงิน", max_digits=12, decimal_places=2)
    payment_method = models.CharField(
        "วิธีจ่าย",
        max_length=20,
        choices=PaymentMethod.choices,
        default=PaymentMethod.TRANSFER,
    )
    note = models.TextField("หมายเหตุ", blank=True)
    # set when this row was created from a monthly fixed expense
    fixed_template = models.ForeignKey(
        "MonthlyFixedExpense", on_delete=models.SET_NULL, null=True, blank=True, related_name="expenses",
    )
    fixed_month = models.DateField("รายจ่ายประจำของเดือน", null=True, blank=True)
    created_at = models.DateTimeField("วันที่บันทึก", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "School Expense"
        verbose_name_plural = "School Expenses"
        ordering = ("-expense_date", "-created_at")

    def __str__(self) -> str:
        return f"{self.expense_date} | {self.category} | {self.amount:,.2f}"


class Tutor(models.Model):
    name = models.CharField("ชื่อติวเตอร์", max_length=120, unique=True)
    phone = models.CharField("เบอร์ติดต่อ", max_length=50, blank=True)
    note = models.TextField("หมายเหตุ", blank=True)
    default_special_rate_325 = models.BooleanField(
        "ค่าเริ่มต้นเรทพิเศษ 325 บาท/ชม.",
        default=False,
        help_text="ถ้าติ๊ก ช่องเรทพิเศษ 325 จะถูกติ๊กให้อัตโนมัติเมื่อกรอกค่าสอนของติวเตอร์คนนี้",
    )
    # Details for official documents (payslip / 50 ทวิ)
    first_name = models.CharField("ชื่อจริง", max_length=120, blank=True)
    last_name = models.CharField("นามสกุล", max_length=120, blank=True)
    national_id = models.CharField("เลขประจำตัวผู้เสียภาษี (13 หลัก)", max_length=20, blank=True)
    address = models.CharField("ที่อยู่", max_length=400, blank=True)
    bank_name = models.CharField("ธนาคาร", max_length=100, blank=True)
    bank_account_no = models.CharField("เลขที่บัญชี", max_length=40, blank=True)
    bank_account_name = models.CharField("ชื่อบัญชี", max_length=150, blank=True)
    default_withhold_3 = models.BooleanField(
        "ค่าเริ่มต้นหักภาษี ณ ที่จ่าย 3%", default=False,
        help_text="ถ้าติ๊ก ตอนส่งค่าติวเตอร์ช่อง 'หัก 3%' จะถูกติ๊กให้คนนี้อัตโนมัติ",
    )
    # Default pay per onsite-hours range (<=1 / 1-4 / >=4 hr a day) + online.
    # Pre-filled into the schedule send popups; editable at /tutor-rates/.
    rate_t1 = models.DecimalField("เรท/ชม. (สอน ≤1 ชม.)", max_digits=8, decimal_places=2, default=550)
    travel_t1 = models.DecimalField("ค่าเดินทาง (สอน ≤1 ชม.)", max_digits=8, decimal_places=2, default=200)
    rate_t2 = models.DecimalField("เรท/ชม. (สอน >1 ถึง <4 ชม.)", max_digits=8, decimal_places=2, default=350)
    travel_t2 = models.DecimalField("ค่าเดินทาง (สอน >1 ถึง <4 ชม.)", max_digits=8, decimal_places=2, default=150)
    rate_t3 = models.DecimalField("เรท/ชม. (สอน ≥4 ชม.)", max_digits=8, decimal_places=2, default=300)
    travel_t3 = models.DecimalField("ค่าเดินทาง (สอน ≥4 ชม.)", max_digits=8, decimal_places=2, default=100)
    online_rate = models.DecimalField("เรทออนไลน์/ชม.", max_digits=8, decimal_places=2, default=300)
    pay_order = models.IntegerField("ลำดับในรายงานจ่ายเงิน", default=0)
    is_active = models.BooleanField("ใช้งาน", default=True)
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Tutor"
        verbose_name_plural = "Tutors"
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name

    def rate_travel_for(self, hours):
        """(rate per hour, travel fee) for a day of `hours` onsite hours."""
        hours = Decimal(str(hours or 0))
        if hours <= 0:
            return Decimal("0"), Decimal("0")
        if hours <= 1:
            return Decimal(self.rate_t1), Decimal(self.travel_t1)
        if hours < 4:
            return Decimal(self.rate_t2), Decimal(self.travel_t2)
        return Decimal(self.rate_t3), Decimal(self.travel_t3)

    @property
    def legal_name(self) -> str:
        full = f"{self.first_name} {self.last_name}".strip()
        return full or self.name


class AdminStaff(models.Model):
    """Someone paid an admin wage (may also be a tutor)."""
    name = models.CharField("ชื่อแอดมิน", max_length=120, unique=True)
    tutor = models.ForeignKey(Tutor, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="admin_profiles", verbose_name="เป็นติวเตอร์คนนี้ด้วย")
    is_active = models.BooleanField("ใช้งาน", default=True)
    pay_order = models.IntegerField("ลำดับในรายงานจ่ายเงิน", default=0)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("pay_order", "name")

    def __str__(self) -> str:
        return self.name


class AdminMonthlyPay(models.Model):
    """Admin pay for one month; paid weekly = total / Saturdays in the month."""
    staff = models.ForeignKey(AdminStaff, on_delete=models.CASCADE, related_name="monthly_pays")
    month = models.DateField("เดือน (วันที่ 1)")
    fixed = models.DecimalField("ค่าจ้างประจำ", max_digits=12, decimal_places=2, default=0)
    fixed_special = models.DecimalField("ค่าจ้างประจำพิเศษ", max_digits=12, decimal_places=2, default=0)
    review = models.DecimalField("ค่าทำรีวิว", max_digits=12, decimal_places=2, default=0)
    other = models.DecimalField("ค่าจ้างอื่นพิเศษ", max_digits=12, decimal_places=2, default=0)
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-month", "staff__name")
        constraints = [models.UniqueConstraint(fields=["staff", "month"], name="uniq_admin_pay_month")]

    @property
    def total(self):
        return (self.fixed or 0) + (self.fixed_special or 0) + (self.review or 0) + (self.other or 0)


class TutorPayrollEntry(models.Model):
    work_date = models.DateField("วันที่สอน", default=timezone.localdate)
    tutor = models.ForeignKey(
        Tutor,
        verbose_name="ติวเตอร์",
        on_delete=models.PROTECT,
        related_name="payroll_entries",
    )
    teaching_hours = models.DecimalField("จำนวนชั่วโมงสอน onsite", max_digits=5, decimal_places=2, default=0)
    special_rate_325 = models.BooleanField(
        "ใช้อัตราพิเศษ 325 บาท/ชม. เมื่อสอนตั้งแต่ 4 ชม.",
        default=False,
        help_text="ติ๊กเฉพาะติวเตอร์ที่ได้เรทพิเศษ กรณีสอน onsite ตั้งแต่ 4 ชั่วโมงขึ้นไป",
    )
    special_rate_350 = models.BooleanField(
        "เรทห้องพิเศษ 350/ชม.", default=False,
        help_text="ห้องที่จ่าย 350 บาท/ชม. คงที่ (ตั้งต้นติ๊กให้ห้อง ป.5)",
    )
    hourly_rate = models.DecimalField("เรท onsite ต่อชั่วโมง", max_digits=10, decimal_places=2, default=0)
    hourly_rate_override = models.DecimalField(
        "เรทค่าสอนที่กำหนดเอง", max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="เว้นว่างเพื่อใช้เรทเริ่มต้นตามชั่วโมงสอน/เรทพิเศษ 325 โดยอัตโนมัติ ใส่ตัวเลขเพื่อ override",
    )
    teaching_fee = models.DecimalField("ค่าสอน onsite", max_digits=12, decimal_places=2, default=0)
    online_teaching_hours = models.DecimalField("จำนวนชั่วโมงสอนออนไลน์", max_digits=5, decimal_places=2, default=0)
    online_hourly_rate = models.DecimalField("เรทออนไลน์ต่อชั่วโมง", max_digits=10, decimal_places=2, default=300)
    online_hourly_rate_override = models.DecimalField(
        "เรทออนไลน์ที่กำหนดเอง", max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="เว้นว่างเพื่อใช้เรทออนไลน์เริ่มต้น 300 บาท/ชม. ใส่ตัวเลขเพื่อ override",
    )
    online_teaching_fee = models.DecimalField("ค่าสอนออนไลน์", max_digits=12, decimal_places=2, default=0)
    travel_fee = models.DecimalField("ค่าเดินทาง", max_digits=12, decimal_places=2, default=0)
    travel_fee_override = models.DecimalField(
        "ค่าเดินทางที่กำหนดเอง", max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="เว้นว่างเพื่อใช้ค่าเดินทางเริ่มต้นตามชั่วโมงสอนโดยอัตโนมัติ ใส่ตัวเลขเพื่อ override",
    )
    idle_fee = models.DecimalField("ค่านั่งว่าง / ค่าอื่น ๆ", max_digits=12, decimal_places=2, default=0)
    total_amount = models.DecimalField("ยอดรวม", max_digits=12, decimal_places=2, default=0)
    withholding_3 = models.BooleanField("หักภาษี ณ ที่จ่าย 3%", default=False)
    withholding_amount = models.DecimalField("ภาษีหัก ณ ที่จ่าย", max_digits=12, decimal_places=2, default=0)
    net_amount = models.DecimalField("ยอดโอนสุทธิ", max_digits=12, decimal_places=2, default=0)
    note = models.TextField("หมายเหตุ", blank=True)
    # Set when the onsite / online part came from a timetable page, so sending
    # a corrected timetable knows which older amounts it may replace.
    schedule_sent_at = models.DateTimeField("ส่งจากตารางสอนเมื่อ", null=True, blank=True, editable=False)
    online_sent_at = models.DateTimeField("ส่งจากตารางออนไลน์เมื่อ", null=True, blank=True, editable=False)
    created_at = models.DateTimeField("วันที่บันทึก", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Tutor Payroll Entry"
        verbose_name_plural = "Tutor Payroll Entries"
        ordering = ("-work_date", "tutor__name")
        constraints = [
            models.UniqueConstraint(fields=["work_date", "tutor"], name="uniq_tutor_payroll_per_day")
        ]

    @staticmethod
    def calculate_hourly_rate(
        hours: Decimal, special_rate_325: bool = False, special_rate_350: bool = False,
    ) -> Decimal:
        hours = Decimal(str(hours or 0))
        if hours <= 0:
            return Decimal("0")
        # Some rooms (ป.5) pay a flat 350 whatever the length of the day, so
        # this wins over the hours-based ladder below.
        if special_rate_350:
            return Decimal("350")
        if hours <= 1:
            return Decimal("550")
        if hours < 4:
            return Decimal("350")
        return Decimal("325") if special_rate_325 else Decimal("300")

    @staticmethod
    def calculate_travel_fee(hours: Decimal) -> Decimal:
        hours = Decimal(str(hours or 0))
        if hours <= 0:
            return Decimal("0")
        if hours <= 1:
            return Decimal("200")
        if hours < 4:
            return Decimal("150")
        return Decimal("100")

    # Online teaching is a flat rate regardless of how many hours were taught
    # (unlike onsite, which steps 550/350/325-300 by hours) -- so there is no
    # hours-based calculation here, just a default anyone can override.
    DEFAULT_ONLINE_HOURLY_RATE = Decimal("300")

    @classmethod
    def calculate_online_teaching_fee(cls, online_hours: Decimal, rate: Decimal | None = None) -> Decimal:
        online_hours = Decimal(str(online_hours or 0))
        if online_hours <= 0:
            return Decimal("0")
        rate = cls.DEFAULT_ONLINE_HOURLY_RATE if rate is None else Decimal(str(rate))
        return online_hours * rate

    def recalculate(self):
        hours = Decimal(str(self.teaching_hours or 0))
        online_hours = Decimal(str(self.online_teaching_hours or 0))

        # hourly_rate/travel_fee stay auto-calculated by default; an explicit
        # override (set from the schedule payroll popup or elsewhere) wins.
        self.hourly_rate = (
            Decimal(str(self.hourly_rate_override))
            if self.hourly_rate_override is not None
            else self.calculate_hourly_rate(hours, self.special_rate_325, self.special_rate_350)
        )
        self.teaching_fee = hours * self.hourly_rate
        self.online_teaching_hours = online_hours
        self.online_hourly_rate = (
            Decimal(str(self.online_hourly_rate_override))
            if self.online_hourly_rate_override is not None
            else self.DEFAULT_ONLINE_HOURLY_RATE
        )
        self.online_teaching_fee = self.calculate_online_teaching_fee(online_hours, self.online_hourly_rate)
        self.travel_fee = (
            Decimal(str(self.travel_fee_override))
            if self.travel_fee_override is not None
            else self.calculate_travel_fee(hours)
        )
        self.idle_fee = Decimal(str(self.idle_fee or 0))
        self.total_amount = self.teaching_fee + self.online_teaching_fee + self.travel_fee + self.idle_fee
        self.withholding_amount = (
            (self.total_amount * Decimal("0.03")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if self.withholding_3 else Decimal("0")
        )
        self.net_amount = self.total_amount - self.withholding_amount

    def save(self, *args, **kwargs):
        self.recalculate()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.work_date} | {self.tutor} | {self.total_amount:,.2f}"

# =========================================================
# Tutor Teaching Update Module (Independent from old ClassSubject)
# =========================================================
class TeachingTutor(models.Model):
    DEFAULT_SHEET_PIN = "123456"

    name = models.CharField("ชื่อติวเตอร์", max_length=120, unique=True)
    sheet_pin_hash = models.CharField(
        "รหัส PIN ระบบชีท (เข้ารหัส)",
        max_length=255,
        blank=True,
        help_text="ว่าง = ยังไม่เคยตั้ง PIN ระบบจะใช้ค่าเริ่มต้น 123456",
    )
    phone = models.CharField("เบอร์ติดต่อ", max_length=50, blank=True)
    color = models.CharField("สีประจำตัว (ใช้บนตารางเรียน)", max_length=20, default="#1d4ed8")
    payroll_tutor = models.ForeignKey(
        "Tutor", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="teaching_profiles",
        verbose_name="ผูกกับติวเตอร์ในระบบเงิน (รายจ่าย/ค่าสอน)",
    )
    note = models.TextField("หมายเหตุ", blank=True)
    is_active = models.BooleanField("ใช้งาน", default=True)
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Teaching Tutor"
        verbose_name_plural = "Teaching Tutors"
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name

    def check_sheet_pin(self, raw: str) -> bool:
        """PINs are hashed. A tutor who has never set one keeps the shared
        default, so the reader is usable the day it ships."""
        from django.contrib.auth.hashers import check_password
        raw = (raw or "").strip()
        if not self.sheet_pin_hash:
            return raw == self.DEFAULT_SHEET_PIN
        return check_password(raw, self.sheet_pin_hash)

    def set_sheet_pin(self, raw: str) -> None:
        from django.contrib.auth.hashers import make_password
        self.sheet_pin_hash = make_password((raw or "").strip())

    @property
    def sheet_pin_is_default(self) -> bool:
        return not self.sheet_pin_hash


class TutorSheetProgress(models.Model):
    """Where a class got to in a given sheet.

    Keyed by class rather than tutor: two classes work through the same
    sheet at their own pace, and whoever teaches next should pick up where
    that class stopped, not where that tutor stopped.
    """

    tutoring_class = models.ForeignKey(
        TutoringClass,
        verbose_name="คลาส",
        on_delete=models.CASCADE,
        related_name="tutor_sheet_progress",
    )
    sheet = models.ForeignKey(
        Sheet,
        verbose_name="ชีท",
        on_delete=models.CASCADE,
        related_name="tutor_progress",
    )
    document = models.ForeignKey(
        "SheetDocument",
        verbose_name="ไฟล์ที่เปิดค้างไว้",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tutor_progress",
    )
    last_page = models.PositiveIntegerField("หน้าล่าสุด", default=1)
    last_question = models.CharField("ข้อล่าสุด", max_length=50, blank=True)
    updated_by_name = models.CharField("ผู้บันทึกล่าสุด", max_length=120, blank=True)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)

    class Meta:
        verbose_name = "Tutor Sheet Progress"
        verbose_name_plural = "Tutor Sheet Progress"
        ordering = ("-updated_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["tutoring_class", "sheet"],
                name="uniq_tutor_sheet_progress_per_class_sheet",
            )
        ]

    def __str__(self) -> str:
        return f"{self.tutoring_class} | {self.sheet.code} | หน้า {self.last_page}"


class TutorSheetMarkup(models.Model):
    """Highlighter markup a tutor drew on one page of one PDF file.

    Keyed by tutor + document + page (NOT by class, unlike TutorSheetProgress)
    -- the pen marks belong to that tutor's own copy of the book, so they
    follow the tutor across whichever class they open the sheet from.
    Never rendered back into the PDF; `strokes` is just vector paths (points
    normalized 0-1 against the page's un-zoomed size) redrawn on an overlay
    canvas client-side.
    """

    tutor = models.ForeignKey(
        TeachingTutor,
        verbose_name="ติวเตอร์",
        on_delete=models.CASCADE,
        related_name="sheet_markups",
    )
    document = models.ForeignKey(
        "SheetDocument",
        verbose_name="เล่ม (ไฟล์ PDF)",
        on_delete=models.CASCADE,
        related_name="tutor_markups",
    )
    page = models.PositiveIntegerField("หน้าที่")
    strokes = models.JSONField("ขีดเขียน", default=list, blank=True)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)

    class Meta:
        verbose_name = "Tutor Sheet Markup"
        verbose_name_plural = "Tutor Sheet Markups"
        ordering = ("document", "page")
        constraints = [
            models.UniqueConstraint(
                fields=["tutor", "document", "page"],
                name="uniq_tutor_sheet_markup_per_tutor_document_page",
            )
        ]

    def __str__(self) -> str:
        return f"{self.tutor.name} | {self.document} | หน้า {self.page}"


class TeachingClassSubjectTemplate(models.Model):
    tutoring_class = models.ForeignKey(
        TutoringClass,
        verbose_name="คลาส",
        on_delete=models.CASCADE,
        related_name="teaching_subject_templates",
    )
    subject_name = models.CharField("ชื่อวิชา", max_length=120)
    default_sheet_name = models.CharField(
        "ชื่อชีท/เอกสารตั้งต้น",
        max_length=255,
        blank=True,
        help_text="ใช้ prefill ให้ติวเตอร์ในแต่ละสัปดาห์",
    )
    default_sheet = models.ForeignKey(
        Sheet,
        verbose_name="ชีทในระบบ (ใช้คิด % ความคืบหน้า)",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="default_for_subject_templates",
        help_text=(
            "ปกติระบบจับคู่ชีทให้อัตโนมัติจากรหัสชีทที่ติวเตอร์กรอก "
            "ตั้งค่านี้เมื่ออยากบังคับให้ใช้ชีทเล่มนี้คิด % แทนการจับคู่อัตโนมัติ"
        ),
    )
    next_sheet = models.ForeignKey(
        Sheet,
        verbose_name="ชีทเล่มถัดไป",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="next_for_subject_templates",
        help_text="เลือกจากภาพรวมเรียลไทม์เมื่อติวเตอร์แจ้งใกล้จบชีท จะขึ้นให้ติวเตอร์อัตโนมัติในการอัปเดตครั้งถัดไป",
    )
    display_order = models.PositiveIntegerField("ลำดับแสดงผล", default=1)
    is_active = models.BooleanField("ใช้งาน", default=True)
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Teaching Subject Template"
        verbose_name_plural = "Teaching Subject Templates"
        ordering = ("tutoring_class__name", "display_order", "subject_name")
        constraints = [
            models.UniqueConstraint(
                fields=["tutoring_class", "subject_name"],
                name="uniq_teaching_subject_per_class",
            )
        ]

    def __str__(self) -> str:
        return f"{self.tutoring_class} | {self.subject_name}"


class TeachingWeeklyAssignment(models.Model):
    week_start_date = models.DateField("วันเริ่มสัปดาห์เรียน", help_text="ระบบใช้วันเสาร์เป็นต้นสัปดาห์")
    week_end_date = models.DateField("วันสิ้นสุดสัปดาห์เรียน", help_text="ระบบใช้วันอาทิตย์เป็นวันสิ้นสุด")
    tutoring_class = models.ForeignKey(
        TutoringClass,
        verbose_name="คลาส",
        on_delete=models.CASCADE,
        related_name="teaching_weekly_assignments",
    )
    subject_template = models.ForeignKey(
        TeachingClassSubjectTemplate,
        verbose_name="วิชาใน template",
        on_delete=models.CASCADE,
        related_name="weekly_assignments",
    )
    tutor = models.ForeignKey(
        TeachingTutor,
        verbose_name="ติวเตอร์",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="weekly_assignments",
    )
    is_teaching = models.BooleanField(
        "สัปดาห์นี้มีสอน",
        default=True,
        help_text="ใช้ปิดรายการที่สัปดาห์นี้ไม่มีสอน โดยยังเก็บ assignment ไว้ในระบบ",
    )
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Teaching Weekly Assignment"
        verbose_name_plural = "Teaching Weekly Assignments"
        ordering = ("week_start_date", "tutoring_class__name", "subject_template__display_order")
        constraints = [
            models.UniqueConstraint(
                fields=["week_start_date", "subject_template"],
                name="uniq_teaching_assignment_per_week_subject",
            )
        ]

    def __str__(self) -> str:
        tutor_name = self.tutor.name if self.tutor_id else "ยังไม่ระบุ"
        return f"{self.week_start_date} | {self.tutoring_class} | {self.subject_template.subject_name} | {tutor_name}"


class TeachingProgressUpdate(models.Model):
    assignment = models.ForeignKey(
        TeachingWeeklyAssignment,
        verbose_name="Assignment",
        on_delete=models.CASCADE,
        related_name="progress_updates",
    )
    teaching_date = models.DateField("วันที่สอน", default=timezone.localdate)
    sheet_name = models.CharField("ชื่อชีท/เอกสาร", max_length=255, blank=True)
    page_to = models.CharField("สอนถึงหน้า", max_length=50, blank=True)
    question_to = models.CharField("สอนถึงข้อ", max_length=50, blank=True)
    no_teaching = models.BooleanField("สัปดาห์นี้ไม่มีสอน", default=False)
    sheet_near_end = models.BooleanField(
        "ใกล้จบชีท",
        default=False,
        help_text="ติ๊กเมื่อชีทใกล้จบ เพื่อให้แสดงกรอบเตือนสีแดงในหน้าติวเตอร์",
    )
    updated_by_name = models.CharField("ผู้บันทึก", max_length=120, blank=True)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)

    class Meta:
        verbose_name = "Teaching Progress Update"
        verbose_name_plural = "Teaching Progress Updates"
        ordering = ("-teaching_date", "-updated_at")
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "teaching_date"],
                name="uniq_teaching_progress_per_assignment_date",
            )
        ]

    def __str__(self) -> str:
        return f"{self.assignment} | {self.teaching_date}"

    @property
    def progress_text(self) -> str:
        parts = []
        if self.sheet_name:
            parts.append(self.sheet_name)
        if self.page_to:
            parts.append(f"หน้า {self.page_to}")
        if self.question_to:
            parts.append(f"ข้อ {self.question_to}")
        text = " / ".join(parts) if parts else "-"
        if self.no_teaching:
            return f"สัปดาห์นี้ไม่มีสอน · ข้อมูลล่าสุด: {text}"
        if self.sheet_near_end:
            return f"{text} · ใกล้จบชีท"
        return text

# =========================================================
# ✅ Test Score Announcement Module
# =========================================================


# -----------------------
# Weekly Small Test (Test ย่อยรายสัปดาห์)
# -----------------------
class WeeklyTest(models.Model):
    """รอบ Test ย่อยรายสัปดาห์ ผูกกับสัปดาห์แบบ Sat-Sun ของ Dashboard"""

    DIFFICULTY_CHOICES = [(i, "⭐" * i) for i in range(1, 6)]

    week_start = models.DateField(
        "สัปดาห์ที่เริ่มวันเสาร์",
        help_text="ระบบใช้สัปดาห์เดียวกับ Dashboard: เสาร์-อาทิตย์",
    )
    grade_level = models.CharField(
        "ระดับชั้น",
        max_length=20,
        choices=Sheet.GradeLevel.choices,
        default=Sheet.GradeLevel.P4,
        help_text="แยกหัวข้อ Test เป็นรายระดับชั้น เช่น ป.4 / ป.5 / ม.1",
    )
    test_date = models.DateField("วันที่แสดงบนใบประกาศ", default=timezone.localdate)
    subject = models.ForeignKey(
        Subject,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="weekly_tests",
        verbose_name="วิชาในระบบ",
    )
    subject_name = models.CharField(
        "วิชา / ชื่อวิชาแบบกรอกเอง",
        max_length=120,
        blank=True,
        help_text="ใช้กรณีอยากกรอกชื่อวิชาเอง หรือไม่มีใน Subject",
    )
    topic = models.CharField("เรื่อง", max_length=255, blank=True)
    difficulty = models.PositiveSmallIntegerField("ระดับความยาก", choices=DIFFICULTY_CHOICES, default=3)
    note = models.TextField("หมายเหตุ", blank=True)
    created_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="weekly_tests_created",
    )
    updated_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="weekly_tests_updated",
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Weekly Small Test"
        verbose_name_plural = "Weekly Small Tests"
        constraints = [
            models.UniqueConstraint(fields=["week_start", "grade_level"], name="uniq_weekly_test_per_week_grade")
        ]
        ordering = ("-week_start", "grade_level", "-created_at")

    def __str__(self) -> str:
        return f"Test ย่อย {self.week_start} [{self.grade_display}] - {self.subject_display}"

    @property
    def grade_display(self) -> str:
        try:
            return self.get_grade_level_display()
        except Exception:
            return self.grade_level or "-"

    @property
    def subject_display(self) -> str:
        if self.subject_id and self.subject:
            return self.subject.name
        return self.subject_name or "-"

    @property
    def difficulty_stars(self) -> str:
        return "⭐" * int(self.difficulty or 0)


class WeeklyTestScore(models.Model):
    class Result(models.TextChoices):
        FAIL = "fail", "ไม่ผ่าน"
        MEDIUM = "medium", "ปานกลาง"
        GOOD = "good", "ดี"
        GREAT = "great", "ดีมาก"
        FULL = "full", "เต็ม"
        FULL_PLUS = "full_plus", "เต็มมากๆ"

    class AttendanceStatus(models.TextChoices):
        PRESENT = Attendance.Status.PRESENT, "มา"
        EXCUSED = Attendance.Status.EXCUSED, "ลา"
        NO_SHOW = Attendance.Status.NO_SHOW, "ขาด"
        NOT_CHECKED = "not_checked", "ยังไม่เช็คชื่อ"

    weekly_test = models.ForeignKey(WeeklyTest, on_delete=models.CASCADE, related_name="scores")
    enrollment = models.ForeignKey(Enrollment, on_delete=models.PROTECT, related_name="weekly_test_scores")
    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name="weekly_test_scores")
    tutoring_class = models.ForeignKey(TutoringClass, on_delete=models.PROTECT, related_name="weekly_test_scores")
    attendance_date = models.DateField("วันที่อ้างอิงจาก Dashboard", null=True, blank=True)
    attendance_status = models.CharField(
        "สถานะจาก Dashboard",
        max_length=20,
        choices=AttendanceStatus.choices,
        default=AttendanceStatus.NOT_CHECKED,
    )
    result = models.CharField("ผล Test", max_length=20, choices=Result.choices, blank=True, default="")
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    updated_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Weekly Small Test Score"
        verbose_name_plural = "Weekly Small Test Scores"
        constraints = [
            models.UniqueConstraint(fields=["weekly_test", "enrollment"], name="uniq_weekly_test_score_per_enrollment")
        ]
        ordering = ("weekly_test", "tutoring_class__name", "student__nickname", "student__full_name")

    def __str__(self) -> str:
        return f"{self.weekly_test} | {self.student} | {self.get_result_display() if self.result else self.get_attendance_status_display()}"


class TestRound(models.Model):
    title = models.CharField("ชื่อรอบสอบ", max_length=255)
    exam_date = models.DateField("วันที่สอบ", null=True, blank=True)
    is_published = models.BooleanField("เปิดให้ผู้ปกครองดู", default=False)
    note = models.TextField("หมายเหตุ", blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Test Round"
        verbose_name_plural = "Test Rounds"
        ordering = ("-exam_date", "-created_at")

    def __str__(self) -> str:
        return self.title


class TestSubject(models.Model):
    test_round = models.ForeignKey(TestRound, on_delete=models.CASCADE, related_name="subjects")
    name = models.CharField("ชื่อวิชา", max_length=120)
    full_score = models.DecimalField("คะแนนเต็ม", max_digits=8, decimal_places=2, default=100)
    display_order = models.PositiveIntegerField("ลำดับ", default=1)
    is_active = models.BooleanField("ใช้งาน", default=True)
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Test Subject"
        verbose_name_plural = "Test Subjects"
        ordering = ("test_round", "display_order", "id")

    def __str__(self) -> str:
        return f"{self.test_round} - {self.name}"


class TestParticipant(models.Model):
    class SourceType(models.TextChoices):
        STUDENT = "student", "นักเรียนในระบบ"
        ADMISSION = "admission", "จากระบบรับสมัคร"
        MANUAL = "manual", "กรอกเอง"

    test_round = models.ForeignKey(TestRound, on_delete=models.CASCADE, related_name="participants")
    source_type = models.CharField("แหล่งข้อมูล", max_length=20, choices=SourceType.choices, default=SourceType.MANUAL)
    student = models.ForeignKey("Student", on_delete=models.SET_NULL, null=True, blank=True, related_name="test_participations")
    admission_inquiry = models.ForeignKey("AdmissionInquiry", on_delete=models.SET_NULL, null=True, blank=True, related_name="test_participations")

    nickname = models.CharField("ชื่อเล่น", max_length=100, blank=True)
    full_name = models.CharField("ชื่อจริงนามสกุล", max_length=255)
    school_name = models.CharField("โรงเรียน", max_length=255, blank=True)
    contact_phone = models.CharField("เบอร์ติดต่อ", max_length=50, blank=True)
    grade_level = models.CharField("ระดับชั้น", max_length=50, blank=True)
    note = models.TextField("หมายเหตุ", blank=True)
    is_active = models.BooleanField("ใช้งาน", default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Test Participant"
        verbose_name_plural = "Test Participants"
        ordering = ("test_round", "full_name", "nickname")

    def __str__(self) -> str:
        return f"{self.nickname or '-'} | {self.full_name}"

    @property
    def display_name(self) -> str:
        if self.nickname:
            return f"{self.nickname} - {self.full_name}"
        return self.full_name


class TestScore(models.Model):
    participant = models.ForeignKey(TestParticipant, on_delete=models.CASCADE, related_name="scores")
    subject = models.ForeignKey(TestSubject, on_delete=models.CASCADE, related_name="scores")
    score = models.DecimalField("คะแนนที่ได้", max_digits=8, decimal_places=2, default=0)
    note = models.CharField("หมายเหตุรายวิชา", max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Test Score"
        verbose_name_plural = "Test Scores"
        constraints = [
            models.UniqueConstraint(fields=["participant", "subject"], name="uniq_test_score_per_subject")
        ]
        ordering = ("participant", "subject__display_order", "subject_id")

    def __str__(self) -> str:
        return f"{self.participant} - {self.subject.name}: {self.score}"


class AdminToolCard(models.Model):
    """A configurable menu card shown on the Pkanoon Admin Tool landing page.

    Stored in DB so every admin/device sees the same shared configuration.
    """

    class Section(models.TextChoices):
        PRIVATE = "private", "Private / Management"
        OPERATION = "operation", "Operation"

    section = models.CharField("หมวด", max_length=20, choices=Section.choices, default=Section.PRIVATE)
    icon = models.CharField("ไอคอน", max_length=16, default="🔗")
    name = models.CharField("ชื่อเมนู", max_length=200)
    desc = models.TextField("คำอธิบาย", blank=True)
    url = models.CharField("ลิงก์", max_length=300)
    quick_add_url = models.CharField(
        "ลิงก์ปุ่ม + (ลัดไปหน้าสร้างใหม่)",
        max_length=300,
        blank=True,
        help_text="ถ้าใส่ จะมีปุ่ม + ที่มุมขวาบนของ card เพื่อลัดไปหน้าสร้างรายการใหม่",
    )
    color = models.CharField("สีไอคอน", max_length=20, default="c-sky")
    size = models.CharField("ขนาดปุ่ม", max_length=1, default="m", help_text="s = เล็ก, m = กลาง, l = ใหญ่")
    order = models.IntegerField("ลำดับ", default=0)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Admin Tool Card"
        verbose_name_plural = "Admin Tool Cards"
        ordering = ("section", "order", "id")

    def __str__(self) -> str:
        return f"[{self.section}] {self.name}"

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "section": self.section,
            "icon": self.icon,
            "name": self.name,
            "desc": self.desc,
            "url": self.url,
            "quick_add_url": self.quick_add_url,
            "color": self.color,
            "size": self.size or "m",
            "order": self.order,
        }



# =========================================================
# Teaching schedule (weekly class timetable image generator)
# =========================================================
class ScheduleRoom(models.Model):
    """A physical room shown as a column on the schedule (named after fruits).

    A room hosts one class per half-day, and the classes differ between
    Saturday and Sunday. These bindings are standing defaults (they rarely
    change, so they automatically apply to every following week). They drive
    the subject/tutor/grade options in the editor; the class name itself is
    never shown on the generated image.
    """
    name = models.CharField("ชื่อห้อง", max_length=120)
    icon = models.CharField("ไอคอนผลไม้ (emoji)", max_length=16, blank=True, default="")
    header_color = models.CharField("สีหัวคอลัมน์", max_length=20, default="#fdf3bf")
    display_order = models.PositiveIntegerField("ลำดับคอลัมน์", default=1)
    sat_morning_class = models.ForeignKey(
        "TutoringClass", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="sat_morning_schedule_rooms", verbose_name="เสาร์เช้า (08.30-12.30)",
    )
    sat_afternoon_class = models.ForeignKey(
        "TutoringClass", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="sat_afternoon_schedule_rooms", verbose_name="เสาร์บ่าย (13.30-17.30)",
    )
    sun_morning_class = models.ForeignKey(
        "TutoringClass", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="sun_morning_schedule_rooms", verbose_name="อาทิตย์เช้า (08.30-12.30)",
    )
    sun_afternoon_class = models.ForeignKey(
        "TutoringClass", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="sun_afternoon_schedule_rooms", verbose_name="อาทิตย์บ่าย (13.30-17.30)",
    )
    is_active = models.BooleanField("ใช้งาน", default=True)

    class Meta:
        verbose_name = "Schedule Room"
        verbose_name_plural = "Schedule Rooms"
        ordering = ("display_order", "id")

    def __str__(self) -> str:
        return self.name

    def class_for(self, is_sunday: bool, is_afternoon: bool):
        if is_sunday:
            return self.sun_afternoon_class if is_afternoon else self.sun_morning_class
        return self.sat_afternoon_class if is_afternoon else self.sat_morning_class


class ScheduleExamCountdown(models.Model):
    """An exam date shown as a countdown badge in the schedule footer."""
    grade_label = models.CharField("ระดับชั้น", max_length=40)  # e.g. "ม.1"
    exam_date = models.DateField("วันสอบ")
    note = models.CharField("หมายเหตุ (เช่น รอบแรก - ห้องพิเศษ)", max_length=120, blank=True)
    display_order = models.PositiveIntegerField("ลำดับ", default=1)
    is_active = models.BooleanField("แสดงบนตาราง", default=True)
    show_on_saturday = models.BooleanField("แสดงในตารางวันเสาร์", default=True)
    show_on_sunday = models.BooleanField("แสดงในตารางวันอาทิตย์", default=True)

    class Meta:
        verbose_name = "Schedule Exam Countdown"
        verbose_name_plural = "Schedule Exam Countdowns"
        ordering = ("display_order", "exam_date", "id")

    def __str__(self) -> str:
        return f"{self.grade_label} - {self.exam_date}"


class DailySchedule(models.Model):
    """One day's timetable. The rendered image shows the Thai date derived from it."""
    date = models.DateField("วันที่", unique=True)
    title_note = models.CharField("ข้อความหัวเรื่องเพิ่มเติม", max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Daily Schedule"
        verbose_name_plural = "Daily Schedules"
        ordering = ("-date",)

    def __str__(self) -> str:
        return f"ตารางเรียน {self.date.isoformat()}"


class DailyScheduleCell(models.Model):
    """A single cell (room x time slot) inside a DailySchedule."""
    schedule = models.ForeignKey(DailySchedule, on_delete=models.CASCADE, related_name="cells")
    room = models.ForeignKey(ScheduleRoom, on_delete=models.CASCADE, related_name="cells")
    time_index = models.PositiveIntegerField("ลำดับคาบ")  # index into TEACHING_SCHEDULE_SLOTS

    tutoring_class = models.ForeignKey(
        "TutoringClass", on_delete=models.SET_NULL, null=True, blank=True, related_name="schedule_cells",
    )
    subject_template = models.ForeignKey(
        "TeachingClassSubjectTemplate", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="schedule_cells",
    )
    tutor = models.ForeignKey(
        "TeachingTutor", on_delete=models.SET_NULL, null=True, blank=True, related_name="schedule_cells",
    )
    # Snapshot / override text shown on the image
    grade_label = models.CharField("ระดับชั้น", max_length=40, blank=True)
    subject_label = models.CharField("วิชา", max_length=120, blank=True)

    class Meta:
        verbose_name = "Daily Schedule Cell"
        verbose_name_plural = "Daily Schedule Cells"
        ordering = ("time_index", "room__display_order")
        constraints = [
            models.UniqueConstraint(fields=["schedule", "room", "time_index"], name="uniq_schedule_cell"),
        ]

    def __str__(self) -> str:
        return f"{self.schedule_id} r{self.room_id} t{self.time_index}"

    @property
    def is_empty(self) -> bool:
        return not (self.grade_label or self.subject_label or self.tutor_id)


class TutorDayAvailability(models.Model):
    """Which periods a tutor is free on one day (used to auto-fill the timetable)."""
    date = models.DateField("วันที่")
    tutor = models.ForeignKey(
        "TeachingTutor", on_delete=models.CASCADE, related_name="day_availabilities", verbose_name="ติวเตอร์",
    )
    slots = models.CharField("คาบที่ว่าง", max_length=40, blank=True)  # "0,1,2"; blank = not coming

    class Meta:
        verbose_name = "Tutor Day Availability"
        verbose_name_plural = "Tutor Day Availabilities"
        ordering = ("-date", "tutor__name")
        constraints = [
            models.UniqueConstraint(fields=["date", "tutor"], name="uniq_tutor_day_availability"),
        ]

    def __str__(self) -> str:
        return f"{self.date} {self.tutor} [{self.slots}]"

    def slot_list(self) -> list:
        return [int(x) for x in self.slots.split(",") if x]


# =========================================================
# Online course video clips (embedded playback for parents/students)
# =========================================================
class OnlineCourseVideo(models.Model):
    """A recorded lesson clip stored in Google Drive, embedded for playback
    directly on the Online Course page instead of linking out to Drive."""
    course_key = models.CharField(
        "รหัสคอร์ส", max_length=50, default="p6",
        help_text="ใช้แยกชุดคลิปตามคอร์ส เช่น p6",
    )
    title = models.CharField("ชื่อคลิป", max_length=255)
    drive_url = models.URLField(
        "ลิงก์ Google Drive",
        max_length=1000,
        help_text="วางลิงก์แชร์ไฟล์วิดีโอจาก Google Drive (ต้องแชร์แบบ 'ทุกคนที่มีลิงก์ดูได้')",
    )
    note = models.CharField("หมายเหตุ (เช่น สัปดาห์ที่สอน)", max_length=255, blank=True)
    subject_tag = models.CharField("วิชา", max_length=100, blank=True)
    tutor_name = models.CharField("ชื่อติวเตอร์", max_length=120, blank=True)
    duration_minutes = models.PositiveIntegerField(
        "ความยาวคลิป (นาที)", default=0,
        help_text="ใช้สำหรับ auto play คลิปถัดไปเมื่อคลิปนี้จบ (0 = ไม่ทราบ ระบบจะไม่ auto ต่อ)",
    )
    display_order = models.PositiveIntegerField("ลำดับแสดงผล", default=1)
    is_active = models.BooleanField("แสดงให้ดู", default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Online Course Video"
        verbose_name_plural = "Online Course Videos"
        ordering = ("course_key", "display_order", "-created_at")

    def __str__(self) -> str:
        return f"[{self.course_key}] {self.title}"

    @property
    def drive_file_id(self) -> str:
        m = re.search(r"/file/d/([a-zA-Z0-9_-]+)", self.drive_url or "")
        if m:
            return m.group(1)
        m = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", self.drive_url or "")
        return m.group(1) if m else ""

    @property
    def embed_url(self) -> str:
        file_id = self.drive_file_id
        return f"https://drive.google.com/file/d/{file_id}/preview" if file_id else ""

    @property
    def thumbnail_url(self) -> str:
        file_id = self.drive_file_id
        return f"https://drive.google.com/thumbnail?id={file_id}&sz=w480" if file_id else ""


# =========================================================
# Star Quiz system (weekly quizzes -> stars -> prize redemption)
# =========================================================
class StarQuiz(models.Model):
    """A weekly quiz shown to students of one grade level. Accumulating
    stars from completed quizzes lets students redeem prizes (redemption
    itself is tracked/handled outside the system, offline)."""

    grade_level = models.CharField(
        "ระดับชั้น", max_length=20, choices=Sheet.GradeLevel.choices,
        help_text="แสดงเทสนี้ให้เฉพาะนักเรียนระดับชั้นนี้เห็น",
    )
    code = models.CharField(
        "รหัสเทส", max_length=40, unique=True, blank=True,
        help_text="ระบบสร้างให้อัตโนมัติ เช่น ป.6 Test 001",
    )
    title = models.CharField("ชื่อเทส / หัวข้อ", max_length=255)
    subject_tag = models.CharField("วิชา", max_length=100, blank=True)
    star_reward = models.PositiveIntegerField(
        "ดาวเต็มของเทสนี้", default=5,
        help_text="ดาวที่ได้จะคำนวณตามสัดส่วนคะแนนที่ทำได้ เช่น ได้ 80% ของคะแนน = ได้ 80% ของดาวเต็ม (ปัดเศษ)",
    )
    publish_at = models.DateTimeField(
        "วันเผยแพร่", default=timezone.now,
        help_text="เทสจะเปิดให้ทำตั้งแต่วันเวลานี้เป็นต้นไป (ตั้งล่วงหน้าได้)",
    )
    expires_at = models.DateTimeField(
        "วันหมดอายุ", null=True, blank=True,
        help_text="เว้นว่างได้ถ้าไม่ต้องการวันหมดอายุ",
    )
    is_active = models.BooleanField("เปิดใช้งาน", default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Star Quiz"
        verbose_name_plural = "Star Quizzes"
        ordering = ("-publish_at", "-id")

    def __str__(self) -> str:
        return self.code or self.title

    def save(self, *args, **kwargs):
        if not self.code and self.grade_level:
            grade_label = dict(Sheet.GradeLevel.choices).get(self.grade_level, self.grade_level)
            seq = StarQuiz.objects.filter(grade_level=self.grade_level).count() + 1
            candidate = f"{grade_label} Test {seq:03d}"
            while StarQuiz.objects.filter(code=candidate).exists():
                seq += 1
                candidate = f"{grade_label} Test {seq:03d}"
            self.code = candidate
        super().save(*args, **kwargs)

    @property
    def is_published(self) -> bool:
        now = timezone.now()
        if self.publish_at and self.publish_at > now:
            return False
        if self.expires_at and self.expires_at < now:
            return False
        return True

    @property
    def is_expired(self) -> bool:
        return bool(self.expires_at and self.expires_at < timezone.now())

    @property
    def total_points(self) -> int:
        return sum(q.points for q in self.questions.all())

    @property
    def has_written_questions(self) -> bool:
        return self.questions.filter(question_type=StarQuizQuestion.QuestionType.WRITTEN).exists()


class StarQuizQuestion(models.Model):
    class QuestionType(models.TextChoices):
        MCQ = "mcq", "ข้อกา (ปรนัย)"
        WRITTEN = "written", "ข้อเขียน (อัตนัย)"

    quiz = models.ForeignKey(StarQuiz, on_delete=models.CASCADE, related_name="questions")
    order = models.PositiveIntegerField("ลำดับข้อ", default=1)
    question_type = models.CharField(
        "ประเภทข้อ", max_length=20, choices=QuestionType.choices, default=QuestionType.MCQ,
    )
    question_text = models.TextField("โจทย์")
    points = models.PositiveIntegerField("คะแนนของข้อนี้", default=1)
    correct_choice_index = models.PositiveIntegerField(
        "เฉลย (ลำดับช้อยส์ที่ถูก เริ่มที่ 0)", null=True, blank=True,
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Star Quiz Question"
        verbose_name_plural = "Star Quiz Questions"
        ordering = ("quiz", "order", "id")

    def __str__(self) -> str:
        return f"{self.quiz.code} #{self.order}"


class StarQuizChoice(models.Model):
    question = models.ForeignKey(StarQuizQuestion, on_delete=models.CASCADE, related_name="choices")
    order = models.PositiveIntegerField("ลำดับช้อยส์", default=1)
    text = models.CharField("ข้อความช้อยส์", max_length=500, blank=True)

    class Meta:
        verbose_name = "Star Quiz Choice"
        verbose_name_plural = "Star Quiz Choices"
        ordering = ("question", "order", "id")

    def __str__(self) -> str:
        return f"{self.question_id} - {self.text[:30]}"


class StarQuizAttempt(models.Model):
    quiz = models.ForeignKey(StarQuiz, on_delete=models.CASCADE, related_name="attempts")
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="star_quiz_attempts")
    submitted_at = models.DateTimeField(default=timezone.now)
    score_points = models.PositiveIntegerField("คะแนนที่ได้", default=0)
    max_points = models.PositiveIntegerField("คะแนนเต็ม", default=0)
    stars_awarded = models.PositiveIntegerField("ดาวที่ได้", default=0)
    is_graded = models.BooleanField(
        "ตรวจครบแล้ว", default=False,
        help_text="เป็น False ถ้ามีข้อเขียนที่ยังไม่ได้ตรวจ ดาวจะยังไม่ตัดให้จนกว่าจะตรวจครบ",
    )

    class Meta:
        verbose_name = "Star Quiz Attempt"
        verbose_name_plural = "Star Quiz Attempts"
        ordering = ("-submitted_at",)
        constraints = [
            models.UniqueConstraint(fields=["quiz", "student"], name="uniq_star_quiz_attempt_per_student"),
        ]

    def __str__(self) -> str:
        return f"{self.student} - {self.quiz.code}"

    def recalculate(self):
        answers = list(self.answers.select_related("question"))
        score = sum(a.points_awarded for a in answers)
        pending = any(
            a.question.question_type == StarQuizQuestion.QuestionType.WRITTEN and a.points_awarded is None
            for a in answers
        )
        self.score_points = score
        self.is_graded = not pending
        if self.is_graded and self.max_points:
            self.stars_awarded = round(self.quiz.star_reward * (self.score_points / self.max_points))
        elif self.is_graded:
            self.stars_awarded = 0
        self.save(update_fields=["score_points", "stars_awarded", "is_graded"])


class StarQuizAnswer(models.Model):
    attempt = models.ForeignKey(StarQuizAttempt, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(StarQuizQuestion, on_delete=models.CASCADE, related_name="answers")
    selected_choice = models.ForeignKey(
        StarQuizChoice, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    written_answer = models.TextField("คำตอบข้อเขียน", blank=True)
    points_awarded = models.PositiveIntegerField("คะแนนที่ได้ข้อนี้", null=True, blank=True)

    class Meta:
        verbose_name = "Star Quiz Answer"
        verbose_name_plural = "Star Quiz Answers"
        ordering = ("attempt", "question__order")
        constraints = [
            models.UniqueConstraint(fields=["attempt", "question"], name="uniq_star_quiz_answer_per_question"),
        ]

    def __str__(self) -> str:
        return f"{self.attempt_id} - Q{self.question_id}"


# =========================================================
# Revenue & Cost Analysis (วิเคราะห์รายได้ ต้นทุน กำไร รายห้อง)
# =========================================================
class CostScenario(models.Model):
    """A saved what-if model for one month.

    Every number here is an *assumption* the user can override. Actuals are
    pulled from Attendance/Enrollment/SchoolExpense only to pre-fill the form,
    so a scenario stays reproducible even after the underlying data changes.
    """

    class Allocation(models.TextChoices):
        STUDENTS = "students", "ตามจำนวนนักเรียน (แนะนำ)"
        HOURS = "hours", "ตามชั่วโมงสอน"
        REVENUE = "revenue", "ตามสัดส่วนรายได้"
        EQUAL = "equal", "หารเท่ากันทุกห้อง"

    name = models.CharField("ชื่อ Scenario", max_length=150)
    period_month = models.DateField(
        "เดือนที่วิเคราะห์",
        help_text="ใช้แค่เดือน/ปี (วันที่จะถูกปรับเป็นวันที่ 1 อัตโนมัติ)",
    )
    allocation_method = models.CharField(
        "วิธีปันส่วน Fixed Cost",
        max_length=20,
        choices=Allocation.choices,
        default=Allocation.STUDENTS,
    )
    default_teaching_cost_per_hour = models.DecimalField(
        "ค่าสอนต่อชั่วโมง (ค่าเริ่มต้น)", max_digits=10, decimal_places=2, default=Decimal("300")
    )
    default_revenue_per_student_hour = models.DecimalField(
        "รายได้ต่อคนต่อชั่วโมง (ค่าเริ่มต้น)", max_digits=10, decimal_places=2, default=Decimal("150")
    )
    default_hours_per_session = models.DecimalField(
        "ชั่วโมงต่อครั้ง (ค่าเริ่มต้น)", max_digits=5, decimal_places=2, default=Decimal("4")
    )
    default_sessions_per_month = models.DecimalField(
        "จำนวนครั้งต่อเดือน (ค่าเริ่มต้น)", max_digits=5, decimal_places=2, default=Decimal("4"),
        help_text="ปกติ 1 สัปดาห์เรียน 1 ครั้ง",
    )
    note = models.TextField("บันทึก", blank=True)
    created_at = models.DateTimeField("สร้างเมื่อ", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Cost Scenario"
        verbose_name_plural = "Cost Scenarios"
        ordering = ("-period_month", "-updated_at")

    def save(self, *args, **kwargs):
        if self.period_month:
            self.period_month = self.period_month.replace(day=1)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.name} ({self.period_month:%m/%Y})"

    @property
    def total_fixed_cost(self) -> Decimal:
        return sum((f.amount for f in self.fixed_costs.all()), Decimal("0"))


class CostScenarioFixedCost(models.Model):
    """One monthly fixed-cost line item (rent, staff salary, utilities, ...)."""

    scenario = models.ForeignKey(
        CostScenario, on_delete=models.CASCADE, related_name="fixed_costs", verbose_name="Scenario"
    )
    name = models.CharField("รายการ", max_length=150)
    amount = models.DecimalField("จำนวนเงินต่อเดือน", max_digits=12, decimal_places=2, default=0)
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    order = models.IntegerField("ลำดับ", default=0)

    class Meta:
        verbose_name = "Cost Scenario Fixed Cost"
        verbose_name_plural = "Cost Scenario Fixed Costs"
        ordering = ("order", "id")

    def __str__(self) -> str:
        return f"{self.name} = {self.amount:,.2f}"


class CostScenarioClass(models.Model):
    """Per-class inputs. Blank override fields fall back to the scenario default."""

    scenario = models.ForeignKey(
        CostScenario, on_delete=models.CASCADE, related_name="class_inputs", verbose_name="Scenario"
    )
    tutoring_class = models.ForeignKey(
        TutoringClass, on_delete=models.CASCADE, related_name="cost_inputs", verbose_name="Class"
    )
    is_included = models.BooleanField("รวมในการวิเคราะห์", default=True)

    student_count = models.PositiveIntegerField("จำนวนนักเรียน", default=0)
    sessions_per_month = models.DecimalField(
        "จำนวนครั้งในเดือนนี้", max_digits=5, decimal_places=2, null=True, blank=True
    )
    hours_per_session = models.DecimalField(
        "ชั่วโมงต่อครั้ง", max_digits=5, decimal_places=2, null=True, blank=True
    )
    teaching_cost_per_hour = models.DecimalField(
        "ค่าสอนต่อชั่วโมง", max_digits=10, decimal_places=2, null=True, blank=True
    )
    revenue_per_student_hour = models.DecimalField(
        "รายได้ต่อคนต่อชั่วโมง", max_digits=10, decimal_places=2, null=True, blank=True
    )
    other_variable_cost = models.DecimalField(
        "ต้นทุนผันแปรอื่นต่อเดือน", max_digits=12, decimal_places=2, default=0,
        help_text="เช่น ค่าชีท ค่าขนม เฉพาะห้องนี้",
    )

    class Meta:
        verbose_name = "Cost Scenario Class Input"
        verbose_name_plural = "Cost Scenario Class Inputs"
        ordering = ("tutoring_class__name",)
        constraints = [
            models.UniqueConstraint(
                fields=["scenario", "tutoring_class"], name="uniq_cost_scenario_class"
            )
        ]

    def __str__(self) -> str:
        return f"{self.scenario_id} - {self.tutoring_class_id}"


# =========================================================
# ✅ Class video replay (ดูคลิปย้อนหลัง)
# =========================================================
class ClassVideoSession(models.Model):
    """คลิปเรียนย้อนหลังของ 1 คลาส ใน 1 วัน (ปกติ 4 คาบ = 4 คลิป)"""
    tutoring_class = models.ForeignKey(
        TutoringClass, verbose_name="คลาส", on_delete=models.CASCADE,
        related_name="video_sessions",
    )
    lesson_date = models.DateField("วันที่เรียน")
    is_published = models.BooleanField(
        "เผยแพร่ให้ผู้ปกครองดู", default=False,
        help_text="ติ๊กเมื่อใส่ลิงก์ครบแล้ว ถ้ายังไม่ติ๊กผู้ปกครองจะไม่เห็นวันนี้",
    )
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Class Video Session"
        verbose_name_plural = "Class Video Sessions"
        ordering = ("-lesson_date", "tutoring_class__name")
        constraints = [
            models.UniqueConstraint(
                fields=["tutoring_class", "lesson_date"],
                name="uniq_class_video_session_per_class_date",
            )
        ]

    def __str__(self) -> str:
        return f"{self.tutoring_class} | {self.lesson_date}"


class ClassVideoClip(models.Model):
    """หนึ่งคาบเรียน = หนึ่งคลิป ผูกกับ session"""
    session = models.ForeignKey(
        ClassVideoSession, on_delete=models.CASCADE, related_name="clips",
    )
    slot_index = models.PositiveIntegerField("คาบที่ (1-4)", default=1)
    time_index = models.PositiveIntegerField(
        "ลำดับคาบในตารางสอน", default=0,
        help_text="index ของ TEACHING_SCHEDULE_SLOTS ใช้จับคู่กับตารางสอน",
    )
    video_url = models.URLField("ลิงก์ YouTube", max_length=500, blank=True)
    subject_label = models.CharField("วิชา", max_length=120, blank=True)
    tutor = models.ForeignKey(
        TeachingTutor, verbose_name="ติวเตอร์", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="video_clips",
    )
    # Snapshot of what the schedule said when this clip was saved. Comparing
    # the live schedule against this is how the "ไม่ตรงกับตารางสอน" warning
    # is derived -- it stays correct even if the schedule is edited later.
    schedule_subject = models.CharField("วิชาตามตารางสอน", max_length=120, blank=True)
    schedule_tutor_name = models.CharField("ติวเตอร์ตามตารางสอน", max_length=120, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Class Video Clip"
        verbose_name_plural = "Class Video Clips"
        ordering = ("session", "slot_index")
        constraints = [
            models.UniqueConstraint(
                fields=["session", "slot_index"],
                name="uniq_class_video_clip_per_slot",
            )
        ]

    def __str__(self) -> str:
        return f"{self.session} | คาบ {self.slot_index} | {self.subject_label}"

    @property
    def tutor_name(self) -> str:
        return self.tutor.name if self.tutor_id else ""

    @property
    def youtube_id(self) -> str:
        """Accepts watch?v=, youtu.be/, /embed/, /shorts/ and a bare id."""
        raw = (self.video_url or "").strip()
        if not raw:
            return ""
        for pattern in (
            r"[?&]v=([A-Za-z0-9_-]{6,})",
            r"youtu\.be/([A-Za-z0-9_-]{6,})",
            r"/embed/([A-Za-z0-9_-]{6,})",
            r"/shorts/([A-Za-z0-9_-]{6,})",
            r"/live/([A-Za-z0-9_-]{6,})",
        ):
            m = re.search(pattern, raw)
            if m:
                return m.group(1)
        if re.fullmatch(r"[A-Za-z0-9_-]{6,}", raw):
            return raw
        return ""

    @property
    def has_video(self) -> bool:
        return bool(self.youtube_id)

    @property
    def is_off_schedule(self) -> bool:
        """True when subject/tutor differ from what the schedule held."""
        if not (self.schedule_subject or self.schedule_tutor_name):
            return False
        return (
            (self.subject_label or "") != (self.schedule_subject or "")
            or (self.tutor_name or "") != (self.schedule_tutor_name or "")
        )


class ClassVideoWatch(models.Model):
    """บันทึกว่านักเรียนคนนี้เปิดดูคลิปไหนไปแล้วเมื่อไหร่"""
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="video_watches",
    )
    clip = models.ForeignKey(
        ClassVideoClip, on_delete=models.CASCADE, related_name="watches",
    )
    first_watched_at = models.DateTimeField("ดูครั้งแรก", default=timezone.now)
    last_watched_at = models.DateTimeField("ดูล่าสุด", default=timezone.now)
    watch_count = models.PositiveIntegerField("จำนวนครั้งที่เปิด", default=1)

    class Meta:
        verbose_name = "Class Video Watch"
        verbose_name_plural = "Class Video Watches"
        ordering = ("-last_watched_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["student", "clip"], name="uniq_class_video_watch_per_student_clip",
            )
        ]

    def __str__(self) -> str:
        return f"{self.student} | {self.clip_id} | {self.last_watched_at:%d/%m/%Y}"


# =========================================================
# ✅ รายรับอื่น ๆ (นอกเหนือจากค่าคอร์สที่ออกใบเสร็จ)
# =========================================================
class IncomeCategory(models.Model):
    """Income that does not come through a CoursePayment receipt.

    Course fees are already captured as receipts; this covers everything a
    tutoring school also takes money for -- selling sheets, make-up lessons,
    camp fees, deposits -- which until now had nowhere to live.
    """
    name = models.CharField("ประเภทรายรับ", max_length=120, unique=True)
    is_active = models.BooleanField("ใช้งาน", default=True)
    sort_order = models.PositiveIntegerField("ลำดับ", default=0)

    class Meta:
        verbose_name = "Income Category"
        verbose_name_plural = "Income Categories"
        ordering = ("sort_order", "name")

    def __str__(self) -> str:
        return self.name


class OtherIncome(models.Model):
    class PaymentMethod(models.TextChoices):
        CASH = "cash", "เงินสด"
        TRANSFER = "transfer", "โอนเงิน"
        PROMPTPAY = "promptpay", "พร้อมเพย์ / QR"
        OTHER = "other", "อื่น ๆ"

    income_date = models.DateField("วันที่รับเงิน", default=timezone.localdate)
    category = models.ForeignKey(
        IncomeCategory, verbose_name="ประเภทรายรับ",
        on_delete=models.PROTECT, related_name="incomes",
    )
    payer = models.CharField("ผู้จ่าย / ลูกค้า", max_length=255, blank=True)
    description = models.CharField("รายละเอียด", max_length=255, blank=True)
    amount = models.DecimalField("จำนวนเงิน", max_digits=12, decimal_places=2)
    payment_method = models.CharField(
        "ช่องทางรับเงิน", max_length=20,
        choices=PaymentMethod.choices, default=PaymentMethod.TRANSFER,
    )
    note = models.TextField("หมายเหตุ", blank=True)
    created_at = models.DateTimeField("วันที่บันทึก", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Other Income"
        verbose_name_plural = "Other Incomes"
        ordering = ("-income_date", "-created_at")
        indexes = [models.Index(fields=["income_date"])]

    def __str__(self) -> str:
        return f"{self.income_date} | {self.category} | {self.amount}"



# =========================================================
# ✅ แพ็กเกจคอร์ส + งวดแบ่งชำระ
# =========================================================
class CoursePackage(models.Model):
    """One purchase of a course round, paid in full or in installments.

    A round is what the parent bought in one go -- say "10 แถม 2" for 3,990 --
    even when it is paid over several receipts. Each installment carries its
    own share of the sessions, so the attendance view can lay the whole round
    out up front and colour it by installment.
    """
    enrollment = models.ForeignKey(
        Enrollment, on_delete=models.CASCADE, related_name="packages",
    )
    total_sessions = models.PositiveIntegerField("จำนวนครั้งทั้งแพ็กเกจ")
    total_amount = models.DecimalField("ยอดเต็มทั้งแพ็กเกจ", max_digits=12, decimal_places=2)
    installment_count = models.PositiveIntegerField("จำนวนงวด", default=1)
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Course Package"
        verbose_name_plural = "Course Packages"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.enrollment} | {self.total_sessions} ครั้ง | {self.installment_count} งวด"

    @property
    def is_installment(self) -> bool:
        return (self.installment_count or 1) > 1

    def ordered_installments(self):
        return list(self.installments.select_related("receipt").order_by("installment_no"))

    @property
    def paid_amount(self) -> Decimal:
        return sum((i.amount for i in self.ordered_installments() if i.is_paid), Decimal("0"))

    @property
    def outstanding_amount(self) -> Decimal:
        return max(Decimal(self.total_amount or 0) - self.paid_amount, Decimal("0"))

    def next_unpaid(self):
        for i in self.ordered_installments():
            if not i.is_paid:
                return i
        return None


class CoursePackageInstallment(models.Model):
    package = models.ForeignKey(
        CoursePackage, on_delete=models.CASCADE, related_name="installments",
    )
    installment_no = models.PositiveIntegerField("งวดที่")
    sessions = models.PositiveIntegerField("จำนวนครั้งของงวดนี้")
    amount = models.DecimalField("ยอดงวดนี้", max_digits=12, decimal_places=2)
    due_date = models.DateField("กำหนดชำระ", null=True, blank=True)
    receipt = models.OneToOneField(
        "CoursePayment", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="package_installment",
    )

    class Meta:
        verbose_name = "Course Package Installment"
        verbose_name_plural = "Course Package Installments"
        ordering = ("package", "installment_no")
        constraints = [
            models.UniqueConstraint(
                fields=["package", "installment_no"], name="uniq_package_installment_no",
            )
        ]

    def __str__(self) -> str:
        return f"{self.package} | งวด {self.installment_no}"

    @property
    def is_paid(self) -> bool:
        # A cancelled receipt un-pays the installment rather than leaving a
        # paid-looking row pointing at a void receipt.
        return bool(
            self.receipt_id
            and self.receipt.status == CoursePayment.ReceiptStatus.ISSUED
        )


# =========================================================
# ✅ ใบปรับจำนวนครั้งเรียน (เพิ่ม / ลด)
# =========================================================
class SessionAdjustment(models.Model):
    """A manual +/- to an enrollment's sessions, with a reason and a slip
    that can be sent to the parent. remaining/expected-end are snapshotted
    so the slip keeps saying what it said when it was issued."""
    enrollment = models.ForeignKey(
        Enrollment, on_delete=models.CASCADE, related_name="session_adjustments",
    )
    delta = models.DecimalField("ปรับเพิ่ม / ลด (ครั้ง)", max_digits=5, decimal_places=1)
    reason = models.TextField("เหตุผล")
    remaining_before = models.DecimalField("คงเหลือก่อนปรับ", max_digits=6, decimal_places=1)
    remaining_after = models.DecimalField("คงเหลือหลังปรับ", max_digits=6, decimal_places=1)
    expected_end_before = models.DateField("คาดว่าครบคอร์ส (ก่อน)", null=True, blank=True)
    expected_end_after = models.DateField("คาดว่าครบคอร์ส (หลัง)", null=True, blank=True)
    created_by = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="session_adjustments",
    )
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Session Adjustment"
        verbose_name_plural = "Session Adjustments"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        sign = "+" if self.delta >= 0 else ""
        return f"{self.enrollment} | {sign}{self.delta} | {self.created_at:%d/%m/%Y}"

    @property
    def is_increase(self) -> bool:
        return self.delta >= 0


class SheetReservation(models.Model):
    """A sheet set aside for an incoming trial / new student before their
    first lesson. Reserving deducts it from stock right away (so the shelf
    count stays honest) and parks it as "รอแจก"; handing it out finalizes
    the deduction as a SheetAllocation; releasing puts it back on the shelf."""

    class Status(models.TextChoices):
        RESERVED = "reserved", "รอแจก"
        HANDED_OUT = "handed_out", "แจกแล้ว"
        RELEASED = "released", "คืนคลังแล้ว"

    admission_inquiry = models.ForeignKey(
        AdmissionInquiry, verbose_name="รายการสมัคร/ทดลองเรียน",
        on_delete=models.CASCADE, related_name="sheet_reservations",
    )
    sheet = models.ForeignKey(Sheet, verbose_name="ชีท", on_delete=models.PROTECT, related_name="reservations")
    tutoring_class = models.ForeignKey(
        TutoringClass, verbose_name="Class", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="sheet_reservations",
    )
    quantity = models.PositiveIntegerField("จำนวน", default=1)
    status = models.CharField("สถานะ", max_length=20, choices=Status.choices, default=Status.RESERVED)
    movement = models.ForeignKey(
        SheetInventoryMovement, verbose_name="Movement ที่ตัด stock",
        on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    allocation = models.ForeignKey(
        SheetAllocation, verbose_name="Sheet Allocation",
        on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    created_at = models.DateTimeField("วันที่สร้าง", default=timezone.now)
    updated_at = models.DateTimeField("อัปเดตล่าสุด", auto_now=True)

    class Meta:
        verbose_name = "Sheet Reservation"
        verbose_name_plural = "Sheet Reservations"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.admission_inquiry_id} | {self.sheet.code} | {self.get_status_display()}"


class HomeworkStar(models.Model):
    """One star for handing in homework for one lesson. lesson_date is the
    class's own day in the chosen weekend (same rule as check-in), and a
    student can earn several stars per lesson (several sheets handed in at once). redeemed_at is
    reserved for using stars as a renewal discount later."""

    student = models.ForeignKey(Student, verbose_name="นักเรียน", on_delete=models.CASCADE, related_name="homework_stars")
    enrollment = models.ForeignKey(
        Enrollment, verbose_name="Enrollment", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="homework_stars",
    )
    tutoring_class = models.ForeignKey(
        TutoringClass, verbose_name="Class", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="homework_stars",
    )
    lesson_date = models.DateField("วันที่เรียน")
    redeemed_at = models.DateTimeField("ใช้เป็นส่วนลดแล้วเมื่อ", null=True, blank=True)
    spend = models.ForeignKey("StarSpend", verbose_name="ใช้ในกิจกรรม", on_delete=models.SET_NULL,
                              null=True, blank=True, related_name="stars")
    created_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField("วันที่บันทึก", default=timezone.now)

    class Meta:
        verbose_name = "Homework Star"
        verbose_name_plural = "Homework Stars"
        ordering = ("-lesson_date", "-created_at")

    def __str__(self) -> str:
        return f"⭐ {self.student_id} {self.lesson_date}"


class MemoTask(models.Model):
    """A to-do note for the owner, an admin or a tutor: free-typed owner,
    optional due date, and an optional link to an incoming student on the
    admin tool's real-time overview (e.g. "อย่าลืมแจกชีทให้น้อง…")."""

    text = models.CharField("รายการ", max_length=500)
    owner_name = models.CharField("ผู้รับผิดชอบ", max_length=120, blank=True)
    due_date = models.DateField("กำหนดเสร็จ", null=True, blank=True)
    is_done = models.BooleanField("เสร็จแล้ว", default=False)
    done_at = models.DateTimeField("เสร็จเมื่อ", null=True, blank=True)
    admission_inquiry = models.ForeignKey(
        AdmissionInquiry, verbose_name="เชื่อมกับนักเรียนที่จะมาเรียน", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="memo_tasks",
    )
    created_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField("สร้างเมื่อ", default=timezone.now)

    class Meta:
        verbose_name = "Memo Task"
        verbose_name_plural = "Memo Tasks"
        ordering = ("is_done", "due_date", "-created_at")

    def __str__(self) -> str:
        return self.text[:60]


class SnackShopEntry(models.Model):
    """ร้านขนม (side business) cash book, kept apart from the school's
    finance figures: one income type and two expense types."""

    class Kind(models.TextChoices):
        CASH_IN = "cash_in", "รับเงินสด"
        PURCHASE = "purchase", "ซื้อสินค้า"
        COIN_EXCHANGE = "coin_exchange", "นำเงินไปแลกเหรียญ"

    INCOME_KINDS = ("cash_in",)

    entry_date = models.DateField("วันที่", default=timezone.localdate)
    kind = models.CharField("ประเภท", max_length=20, choices=Kind.choices)
    amount = models.DecimalField("จำนวนเงิน", max_digits=12, decimal_places=2)
    note = models.CharField("รายละเอียด", max_length=255, blank=True)
    created_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField("บันทึกเมื่อ", default=timezone.now)

    class Meta:
        verbose_name = "Snack Shop Entry"
        verbose_name_plural = "Snack Shop Entries"
        ordering = ("-entry_date", "-created_at")

    @property
    def is_income(self) -> bool:
        return self.kind in self.INCOME_KINDS

    def __str__(self) -> str:
        return f"{self.entry_date} {self.get_kind_display()} {self.amount}"


class OnlineSchedule(models.Model):
    """ปฏิทินตารางเรียน Online for one week (usually Mon-Fri evenings)."""

    start_date = models.DateField("วันที่เริ่ม")
    end_date = models.DateField("วันที่สิ้นสุด")
    time_text = models.CharField("เวลาเรียน", max_length=60, default="19.00-20.00น.")
    hours_per_session = models.DecimalField("ชั่วโมงต่อคาบ", max_digits=4, decimal_places=2, default=1)
    note = models.CharField("หมายเหตุใต้ตาราง", max_length=255, blank=True)
    payroll_sent_at = models.DateTimeField("ส่งค่าติวเตอร์ล่าสุด", null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Online Schedule"
        verbose_name_plural = "Online Schedules"
        ordering = ("-start_date",)

    def __str__(self) -> str:
        return f"ตารางออนไลน์ {self.start_date} - {self.end_date}"


class OnlineScheduleRow(models.Model):
    schedule = models.ForeignKey(OnlineSchedule, on_delete=models.CASCADE, related_name="rows")
    grade_label = models.CharField("ระดับชั้น", max_length=40)
    lesson_date = models.DateField("วันที่เรียน")
    subject = models.CharField("วิชา", max_length=120)
    tutor = models.ForeignKey("TeachingTutor", on_delete=models.SET_NULL, null=True, blank=True, related_name="online_rows")
    sheet_code = models.CharField("รหัสชีท", max_length=80, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("order", "lesson_date", "id")


class OnlineScheduleTestTutor(models.Model):
    """ติวเตอร์เฉลยเทส: paid extra hours, never shown on the timetable."""

    schedule = models.ForeignKey(OnlineSchedule, on_delete=models.CASCADE, related_name="test_tutors")
    tutor = models.ForeignKey("TeachingTutor", on_delete=models.CASCADE, related_name="online_test_duties")
    work_date = models.DateField("วันที่เฉลยเทส")
    hours = models.DecimalField("ชั่วโมงที่ได้", max_digits=4, decimal_places=2, default=2)
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)

    class Meta:
        ordering = ("work_date", "id")



class SubAdminTool(models.Model):
    """A cut-down admin tool page for one admin: the owner picks which main
    admin-tool cards appear. The admin can only open it, never edit it."""

    name = models.CharField("ชื่อหน้า / ชื่อแอดมิน", max_length=120)
    slug = models.SlugField("ลิงก์", max_length=40, unique=True)
    user = models.ForeignKey(
        "auth.User", verbose_name="บัญชีผู้ใช้ของแอดมิน", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="sub_admin_tools",
    )
    cards = models.ManyToManyField("AdminToolCard", verbose_name="เมนูที่ให้ใช้", blank=True, related_name="sub_admin_tools")
    note = models.CharField("ข้อความต้อนรับ", max_length=255, blank=True)
    is_active = models.BooleanField("ใช้งาน", default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Sub Admin Tool"
        verbose_name_plural = "Sub Admin Tools"
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name



# =========================================================
# 🏠 Home decoration budget (personal, unrelated to tutoring)
# =========================================================
class HomeBudgetProject(models.Model):
    name = models.CharField("ชื่อโปรเจกต์", max_length=120, default="ตกแต่งบ้านใหม่")
    total_budget = models.DecimalField("งบประมาณทั้งหมด", max_digits=12, decimal_places=2, default=0)
    floor_plan = models.ImageField("แปลนบ้าน ชั้น 1", upload_to="home_budget/plans/", blank=True, null=True)
    floor_plan_2 = models.ImageField("แปลนบ้าน ชั้น 2", upload_to="home_budget/plans/", blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self) -> str:
        return self.name


class HomeBudgetZone(models.Model):
    project = models.ForeignKey(HomeBudgetProject, on_delete=models.CASCADE, related_name="zones")
    name = models.CharField("ชื่อโซน", max_length=80)
    color = models.CharField("สี", max_length=20, default="#6366f1")
    budget = models.DecimalField("งบของโซน (ไม่บังคับ)", max_digits=12, decimal_places=2, null=True, blank=True)
    floor = models.PositiveSmallIntegerField("ชั้น", default=1)
    # area on the floor plan, in % of the image (x, y = top-left)
    plan_x = models.FloatField(null=True, blank=True)
    plan_y = models.FloatField(null=True, blank=True)
    plan_w = models.FloatField(null=True, blank=True)
    plan_h = models.FloatField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("order", "id")


class HomeBudgetItem(models.Model):
    class Kind(models.TextChoices):
        ITEM = "item", "ของที่จะซื้อ"
        LABOR = "labor", "ค่าจ้าง / ค่าแรง"

    project = models.ForeignKey(HomeBudgetProject, on_delete=models.CASCADE, related_name="items")
    zone = models.ForeignKey(HomeBudgetZone, on_delete=models.SET_NULL, null=True, blank=True, related_name="items")
    kind = models.CharField("ประเภท", max_length=10, choices=Kind.choices, default=Kind.ITEM)
    name = models.CharField("รายการ", max_length=200)
    planned_amount = models.DecimalField("งบที่ตั้งไว้", max_digits=12, decimal_places=2, default=0)
    vendor = models.CharField("ร้าน / ผู้รับจ้าง", max_length=150, blank=True)
    note = models.CharField("หมายเหตุ", max_length=300, blank=True)
    is_done = models.BooleanField("ซื้อ/จ้างครบแล้ว", default=False)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("is_done", "-created_at")


class HomeBudgetExpense(models.Model):
    item = models.ForeignKey(HomeBudgetItem, on_delete=models.CASCADE, related_name="expenses")
    spent_on = models.DateField("วันที่จ่าย", default=timezone.localdate)
    amount = models.DecimalField("จำนวนเงินที่จ่ายจริง", max_digits=12, decimal_places=2)
    note = models.CharField("หมายเหตุ", max_length=300, blank=True)
    receipt = models.FileField("ใบเสร็จ", upload_to="home_budget/receipts/", blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("-spent_on", "-id")



class DocumentIssuer(models.Model):
    """ผู้มีหน้าที่หักภาษี ณ ที่จ่าย / ผู้ออกเอกสาร (single row)."""
    name = models.CharField("ชื่อผู้จ่ายเงิน / สถาบัน", max_length=200, default="พี่ขนุนติวเตอร์")
    tax_id = models.CharField("เลขประจำตัวผู้เสียภาษี", max_length=20, blank=True)
    address = models.CharField("ที่อยู่", max_length=400, blank=True)
    signer_name = models.CharField("ชื่อผู้ลงนาม", max_length=150, blank=True)
    signer_position = models.CharField("ตำแหน่งผู้ลงนาม", max_length=100, blank=True, default="ผู้จ่ายเงิน")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.name



class MonthlyFixedExpense(models.Model):
    """A recurring monthly expense (staff salary, rent...). Its amount is
    the last value saved, so it doubles as next month's draft."""
    description = models.CharField("รายการ", max_length=255)
    category = models.ForeignKey(ExpenseCategory, verbose_name="ประเภทค่าใช้จ่าย", on_delete=models.PROTECT, related_name="fixed_templates")
    vendor = models.CharField("ผู้รับเงิน", max_length=255, blank=True)
    amount = models.DecimalField("จำนวนเงิน (ร่างของเดือนถัดไป)", max_digits=12, decimal_places=2, default=0)
    payment_method = models.CharField("ช่องทาง", max_length=20, default="transfer")
    is_active = models.BooleanField("ใช้งาน", default=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("order", "id")

    def __str__(self) -> str:
        return self.description


class PretestStatusColor(models.Model):
    """สีตัวอักษรของแต่ละสถานะใบสมัคร (ไม่มีแถว = ใช้สีเริ่มต้น)."""

    status = models.CharField("สถานะ", max_length=20, unique=True)
    color = models.CharField("สี", max_length=7)

    def __str__(self) -> str:
        return f"{self.status} {self.color}"


class PretestRound(models.Model):
    """รอบที่นำใบสมัครไปยื่น: ตั้งไว้ก่อน แล้วค่อยเลือกให้เด็กแต่ละคน."""

    name = models.CharField("ชื่อรอบ", max_length=50)
    filing_date = models.DateField("วันที่ยื่น")

    class Meta:
        ordering = ("filing_date", "id")

    def __str__(self) -> str:
        return f"{self.name} ({self.filing_date:%d/%m/%Y})"


class PretestApplication(models.Model):
    """ใบสมัครสอบ Pre-test ที่ฝากนำส่งโรงเรียน: เด็ก 1 คน ยื่นได้ 1 ใบ (เลขบัตรไม่ซ้ำ)."""

    student = models.ForeignKey(Student, verbose_name="นักเรียนในระบบ", on_delete=models.SET_NULL, null=True, blank=True, related_name="pretest_applications")
    nickname = models.CharField("ชื่อเล่น", max_length=100, blank=True)
    first_name = models.CharField("ชื่อจริง", max_length=150, blank=True)
    last_name = models.CharField("นามสกุล", max_length=150, blank=True)
    national_id = models.CharField("เลขบัตรประชาชน", max_length=13, unique=True)
    phone = models.CharField("เบอร์มือถือ", max_length=20, blank=True)
    submitted_at = models.DateTimeField("เวลาที่กรอกฟอร์ม", null=True, blank=True)
    is_printed = models.BooleanField("ปรินท์แล้ว", default=False)
    is_signed = models.BooleanField("ส่งใบให้เด็กเซ็นแล้ว", default=False)
    is_paid = models.BooleanField("รับเงินจากเด็กแล้ว", default=False)
    is_filed = models.BooleanField("นำไปยื่นแล้ว", default=False)
    is_returned = models.BooleanField("ส่งกลับให้เด็กแล้ว", default=False)
    exam_number = models.CharField("หมายเลขผู้สอบ", max_length=50, blank=True)
    is_external = models.BooleanField("ไม่ใช่นักเรียนปัจจุบัน", default=False)
    round = models.ForeignKey(PretestRound, verbose_name="รอบที่ยื่น", on_delete=models.SET_NULL, null=True, blank=True, related_name="applications")
    application_no = models.CharField("เลขที่ใบสมัคร", max_length=30, blank=True)
    # kept in the DB, not /media/ (public URLs): the form holds the child's ID and address
    application_pdf = models.BinaryField("ไฟล์ใบสมัคร", null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("submitted_at", "id")

    def __str__(self) -> str:
        return f"{self.nickname} {self.first_name}".strip()


class PretestResult(models.Model):
    """One child's SSP Pre-Entrance result, read from the school's result PDF."""
    seat_no = models.CharField("เลขที่นั่งสอบ", max_length=20, unique=True)
    first_name = models.CharField("ชื่อจริง", max_length=150, blank=True)
    last_name = models.CharField("นามสกุล", max_length=150, blank=True)
    grade = models.CharField("ชั้น", max_length=10, blank=True)
    school = models.CharField("โรงเรียน", max_length=150, blank=True)
    total = models.FloatField("คะแนนรวม", default=0)
    total_full = models.PositiveIntegerField("คะแนนเต็ม", default=0)
    t_score = models.FloatField("คะแนน T รวม (ในชั้น)", null=True, blank=True)
    rank_grade = models.PositiveIntegerField("ลำดับในชั้น", null=True, blank=True)
    grade_count = models.PositiveIntegerField("ผู้สอบในชั้น", null=True, blank=True)
    rank_all = models.PositiveIntegerField("ลำดับรวมทุกชั้น", null=True, blank=True)
    all_count = models.PositiveIntegerField("ผู้สอบทั้งหมด", null=True, blank=True)
    subjects = models.JSONField("คะแนนรายวิชา", default=dict, blank=True)  # {"math": {"score", "full", "avg", "t", "rank"}}
    application = models.ForeignKey(PretestApplication, verbose_name="ใบสมัคร", on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="results")
    student = models.ForeignKey(Student, verbose_name="นักเรียนในระบบ", on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="pretest_results")
    manual_link = models.BooleanField("ผูกนักเรียนเอง", default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("grade", "-total")

    def __str__(self) -> str:
        return f"{self.seat_no} {self.first_name} {self.total}"


class PrintSupplyLog(models.Model):
    class Reason(models.TextChoices):
        ORDER = "order", "สั่งปรินท์"
        SPINE = "spine", "ร้านเลือกสัน"
        SPINE_RETURN = "spine_return", "คืนสัน (เปลี่ยนขนาด)"
        ADJUST = "adjust", "แก้ไขเอง"

    supply = models.ForeignKey(PrintSupply, on_delete=models.CASCADE, related_name="logs")
    delta = models.IntegerField("เปลี่ยนแปลง")
    balance_after = models.IntegerField("คงเหลือหลังเปลี่ยน")
    reason = models.CharField("สาเหตุ", max_length=20, choices=Reason.choices)
    actor = models.CharField("โดย", max_length=100, blank=True)
    note = models.CharField("หมายเหตุ", max_length=255, blank=True)
    order = models.ForeignKey(SheetPrintOrder, on_delete=models.SET_NULL, null=True, blank=True, related_name="supply_logs")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")

    def __str__(self) -> str:
        return f"{self.supply} {self.delta:+d}"


class RefundReceipt(models.Model):
    """ใบคืนเงิน: each one books a matching SchoolExpense (category คืนเงิน),
    so refunds come off revenue before net profit everywhere."""

    class RecipientType(models.TextChoices):
        STUDENT = "student", "นักเรียนในระบบ"
        ADMISSION = "admission", "ผู้สมัคร (Student Admission)"
        EXTERNAL = "external", "บุคคลภายนอก"

    refund_no = models.CharField("เลขที่ใบคืนเงิน", max_length=20, unique=True, blank=True)
    refund_date = models.DateField("วันที่คืนเงิน", default=timezone.localdate)
    recipient_type = models.CharField("ผู้รับเงินคืน", max_length=20, choices=RecipientType.choices)
    student = models.ForeignKey("Student", on_delete=models.SET_NULL, null=True, blank=True, related_name="refunds")
    admission = models.ForeignKey("AdmissionInquiry", on_delete=models.SET_NULL, null=True, blank=True, related_name="refunds")
    recipient_name = models.CharField("ชื่อผู้รับเงินคืน", max_length=255)
    recipient_phone = models.CharField("เบอร์ติดต่อ", max_length=50, blank=True)
    items = models.JSONField("รายการคืนเงิน", default=list)
    amount = models.DecimalField("ยอดคืนเงินรวม", max_digits=12, decimal_places=2)
    payment_method = models.CharField("วิธีคืนเงิน", max_length=20, choices=SchoolExpense.PaymentMethod.choices, default=SchoolExpense.PaymentMethod.TRANSFER)
    reason = models.TextField("เหตุผล", blank=True)
    expense = models.OneToOneField(SchoolExpense, on_delete=models.SET_NULL, null=True, blank=True, related_name="refund_receipt")
    is_void = models.BooleanField("ยกเลิกแล้ว", default=False)
    created_by = models.CharField("ผู้ออกใบ", max_length=150, blank=True)
    created_at = models.DateTimeField("วันที่บันทึก", default=timezone.now)

    class Meta:
        ordering = ("-refund_date", "-id")

    def __str__(self) -> str:
        return f"{self.refund_no} {self.recipient_name} {self.amount}"


# -----------------------
# 🎬 คลิปติวย้อนหลัง (online replay)
# -----------------------
class ReplayLesson(models.Model):
    """A set of YouTube clips (ReplayClip) sold as one deduction. Students
    sign in with the parent's phone number, confirm, and the first view
    deducts `deduct_sessions` once for the whole set, including clips added
    later. video1..3 are legacy: 0116 copied them into ReplayClip."""
    title = models.CharField("ชื่อคลิป/หัวข้อ", max_length=255)
    description = models.TextField("รายละเอียด", blank=True)
    tutoring_class = models.ForeignKey(
        TutoringClass, verbose_name="คลาส (ถ้ามี)", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="replay_lessons",
    )
    class_date = models.DateField("วันที่สอน", null=True, blank=True)
    planned_clips = models.PositiveIntegerField(
        "จำนวนคลิปทั้งหมดที่จะใส่", default=3,
        validators=[MinValueValidator(1), MaxValueValidator(50)],
    )
    deduct_sessions = models.PositiveIntegerField(
        "หักทั้งหมดกี่ครั้ง (ครั้งเดียวตอนเข้าดูครั้งแรก)", default=1,
        validators=[MinValueValidator(1), MaxValueValidator(20)],
    )
    video1 = models.CharField("ลิงก์ YouTube 1", max_length=255, blank=True)
    video2 = models.CharField("ลิงก์ YouTube 2", max_length=255, blank=True)
    video3 = models.CharField("ลิงก์ YouTube 3", max_length=255, blank=True)
    video1_label = models.CharField("ชื่อวีดีโอ 1", max_length=120, blank=True)
    video2_label = models.CharField("ชื่อวีดีโอ 2", max_length=120, blank=True)
    video3_label = models.CharField("ชื่อวีดีโอ 3", max_length=120, blank=True)
    is_active = models.BooleanField("เปิดให้ดู", default=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Replay Lesson"
        verbose_name_plural = "Replay Lessons"
        ordering = ("-class_date", "-created_at")

    def __str__(self) -> str:
        return self.title

    def videos(self):
        """Clips that can be played right now, in order."""
        out = []
        for c in self.clips.all():
            yid = ClassVideoClip(video_url=c.url).youtube_id
            if yid:
                out.append({"slot": c.position, "youtube_id": yid, "label": c.title or f"คลิปที่ {c.position}"})
        return out

    @property
    def total_clips(self) -> int:
        return max([self.planned_clips] + [c.position for c in self.clips.all()])


class ReplayClip(models.Model):
    """One YouTube clip of a replay lesson. Clips are added one at a time
    (e.g. one a day); adding more never deducts again."""
    lesson = models.ForeignKey(ReplayLesson, on_delete=models.CASCADE, related_name="clips")
    position = models.PositiveIntegerField("คลิปที่")
    title = models.CharField("ชื่อคลิป", max_length=120, blank=True)
    url = models.CharField("ลิงก์ YouTube", max_length=255)
    created_at = models.DateTimeField("วันที่ใส่คลิป", default=timezone.now)

    class Meta:
        verbose_name = "Replay Clip"
        verbose_name_plural = "Replay Clips"
        ordering = ("position",)
        constraints = [models.UniqueConstraint(fields=["lesson", "position"], name="uniq_replay_clip_position")]

    def __str__(self) -> str:
        return f"{self.lesson} | คลิปที่ {self.position}"


class ReplayView(models.Model):
    """First view of a replay set by a student: deducted once per set."""
    lesson = models.ForeignKey(ReplayLesson, on_delete=models.PROTECT, related_name="views")
    student = models.ForeignKey(Student, on_delete=models.PROTECT, related_name="replay_views")
    enrollment = models.ForeignKey(Enrollment, on_delete=models.PROTECT, related_name="replay_views")
    attendance = models.ForeignKey(Attendance, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    adjustment = models.ForeignKey(SessionAdjustment, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    sessions_deducted = models.PositiveIntegerField("จำนวนครั้งที่หัก", default=1)
    phone = models.CharField("เบอร์ที่ใช้เข้า", max_length=50, blank=True)
    viewed_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    open_count = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name = "Replay View"
        verbose_name_plural = "Replay Views"
        ordering = ("-viewed_at",)
        constraints = [models.UniqueConstraint(fields=["lesson", "student"], name="uniq_replay_view_per_student")]

    def __str__(self) -> str:
        return f"{self.lesson} | {self.student}"


class SeatCourse(models.Model):
    """A course that is about to open: how many seats, and who asked for one.
    Only a list -- booking creates no enrollment, receipt or attendance."""
    title = models.CharField("ชื่อคอร์ส", max_length=200)
    schedule = models.CharField("วันเวลาเรียน", max_length=200, blank=True)
    seats = models.PositiveIntegerField("จำนวนที่นั่ง", default=10)
    note = models.TextField("หมายเหตุ", blank=True)
    is_open = models.BooleanField("เปิดรับจอง", default=True)
    # Online reservation (/reserve/): parents pick a grade, then a course/time.
    is_public = models.BooleanField("แสดงในหน้าจองออนไลน์", default=False)
    grade_level = models.CharField("ระดับชั้น", max_length=20, blank=True, choices=AdmissionInquiry.GradeLevel.choices)
    time_slot = models.CharField("รอบเวลา", max_length=20, blank=True, choices=AdmissionInquiry.PreferredTimeSlot.choices)
    tutoring_class = models.ForeignKey(TutoringClass, verbose_name="ผูกกับ Class", on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="seat_courses")
    start_date = models.DateField("เริ่มเรียนประมาณ", null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Seat Course"
        verbose_name_plural = "Seat Courses"
        ordering = ("-is_open", "-created_at")

    def __str__(self) -> str:
        return self.title


class SeatBooking(models.Model):
    class Status(models.TextChoices):
        BOOKED = "booked", "จองแล้ว"
        WAITING = "waiting", "คิวสำรอง"
        ENROLLED = "enrolled", "เข้าเรียนแล้ว"
        CANCELLED = "cancelled", "ยกเลิก"

    course = models.ForeignKey(SeatCourse, on_delete=models.CASCADE, related_name="bookings")
    student = models.ForeignKey(
        Student, verbose_name="นักเรียนเดิม", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="seat_bookings",
    )
    name = models.CharField("ชื่อ", max_length=200)
    phone = models.CharField("เบอร์ / LINE", max_length=100, blank=True)
    note = models.CharField("หมายเหตุ", max_length=300, blank=True)
    full_name = models.CharField("ชื่อ-นามสกุล", max_length=300, blank=True)
    school = models.CharField("โรงเรียน", max_length=255, blank=True)
    source = models.CharField("ช่องทาง", max_length=10, default="staff")  # staff / online
    status = models.CharField("สถานะ", max_length=10, choices=Status.choices, default=Status.BOOKED)
    is_paid = models.BooleanField("ชำระเงินแล้ว", default=False)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Seat Booking"
        verbose_name_plural = "Seat Bookings"
        ordering = ("created_at", "id")
        constraints = [models.UniqueConstraint(fields=["course", "student"], name="uniq_seat_booking_student")]

    def __str__(self) -> str:
        return f"{self.course} | {self.name}"


class AdmissionLink(models.Model):
    """A sign-up link that fixes grade, time slot (and optionally the request
    type) for parents and books whoever signs up into one class."""
    code = models.CharField("รหัสลิงก์", max_length=20, unique=True)
    label = models.CharField("ชื่อเรียก", max_length=200, blank=True)
    tutoring_class = models.ForeignKey(TutoringClass, on_delete=models.CASCADE, related_name="admission_links", verbose_name="ห้อง")
    grade_level = models.CharField("ระดับชั้น", max_length=20, choices=AdmissionInquiry.GradeLevel.choices)
    time_slot = models.CharField("รอบเวลา", max_length=20, choices=AdmissionInquiry.PreferredTimeSlot.choices)
    request_type = models.CharField("ประเภท (ว่าง = ให้ผู้ปกครองเลือก)", max_length=20, blank=True,
                                    choices=AdmissionInquiry.RequestType.choices)
    is_active = models.BooleanField("เปิดใช้", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-is_active", "tutoring_class__name", "-created_at")

    def __str__(self) -> str:
        return f"{self.label or self.tutoring_class} ({self.code})"


class StarSpend(models.Model):
    """Stars used up in one go, e.g. a Christmas activity: every unused star
    of the students checked in as present on that day is marked used. The
    stars are kept (redeemed_at + spend), so an undo gives them back."""
    title = models.CharField("กิจกรรม", max_length=200)
    spend_date = models.DateField("วันที่กิจกรรม")
    class_ids = models.CharField("เฉพาะห้อง (id คั่นด้วย ,)", max_length=500, blank=True)
    student_count = models.PositiveIntegerField("จำนวนนักเรียน", default=0)
    star_count = models.PositiveIntegerField("จำนวนดาวที่ใช้", default=0)
    created_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    undone_at = models.DateTimeField("ยกเลิกเมื่อ", null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.title} {self.spend_date}"
