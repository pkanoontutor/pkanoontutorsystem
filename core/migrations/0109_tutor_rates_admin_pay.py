from decimal import Decimal

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def seed(apps, schema_editor):
    Tutor = apps.get_model("core", "Tutor")
    Tutor.objects.filter(default_special_rate_325=True).update(rate_t3=Decimal("325"))


def dec(default, label):
    return models.DecimalField(decimal_places=2, default=default, max_digits=8, verbose_name=label)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0108_admin_tool_announcement_card"),
    ]

    operations = [
        migrations.AddField("tutor", "rate_t1", dec(550, "เรท/ชม. (สอน ≤1 ชม.)")),
        migrations.AddField("tutor", "travel_t1", dec(200, "ค่าเดินทาง (สอน ≤1 ชม.)")),
        migrations.AddField("tutor", "rate_t2", dec(350, "เรท/ชม. (สอน >1 ถึง <4 ชม.)")),
        migrations.AddField("tutor", "travel_t2", dec(150, "ค่าเดินทาง (สอน >1 ถึง <4 ชม.)")),
        migrations.AddField("tutor", "rate_t3", dec(300, "เรท/ชม. (สอน ≥4 ชม.)")),
        migrations.AddField("tutor", "travel_t3", dec(100, "ค่าเดินทาง (สอน ≥4 ชม.)")),
        migrations.AddField("tutor", "online_rate", dec(300, "เรทออนไลน์/ชม.")),
        migrations.AddField("tutor", "pay_order", models.IntegerField(default=0, verbose_name="ลำดับในรายงานจ่ายเงิน")),
        migrations.CreateModel(
            name="AdminStaff",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120, unique=True, verbose_name="ชื่อแอดมิน")),
                ("is_active", models.BooleanField(default=True, verbose_name="ใช้งาน")),
                ("pay_order", models.IntegerField(default=0, verbose_name="ลำดับในรายงานจ่ายเงิน")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("tutor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                            related_name="admin_profiles", to="core.tutor", verbose_name="เป็นติวเตอร์คนนี้ด้วย")),
            ],
            options={"ordering": ("pay_order", "name")},
        ),
        migrations.CreateModel(
            name="AdminMonthlyPay",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("month", models.DateField(verbose_name="เดือน (วันที่ 1)")),
                ("fixed", models.DecimalField(decimal_places=2, default=0, max_digits=12, verbose_name="ค่าจ้างประจำ")),
                ("fixed_special", models.DecimalField(decimal_places=2, default=0, max_digits=12, verbose_name="ค่าจ้างประจำพิเศษ")),
                ("review", models.DecimalField(decimal_places=2, default=0, max_digits=12, verbose_name="ค่าทำรีวิว")),
                ("other", models.DecimalField(decimal_places=2, default=0, max_digits=12, verbose_name="ค่าจ้างอื่นพิเศษ")),
                ("note", models.CharField(blank=True, max_length=255, verbose_name="หมายเหตุ")),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("staff", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="monthly_pays", to="core.adminstaff")),
            ],
            options={"ordering": ("-month", "staff__name")},
        ),
        migrations.AddConstraint(
            model_name="adminmonthlypay",
            constraint=models.UniqueConstraint(fields=("staff", "month"), name="uniq_admin_pay_month"),
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
