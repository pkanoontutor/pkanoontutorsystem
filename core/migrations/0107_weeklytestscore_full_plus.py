from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0106_enrollment_pay_after_class"),
    ]

    operations = [
        migrations.AlterField(
            model_name="weeklytestscore",
            name="result",
            field=models.CharField(blank=True, default="", max_length=20, verbose_name="ผล Test", choices=[
                ("fail", "ไม่ผ่าน"), ("medium", "ปานกลาง"), ("good", "ดี"), ("great", "ดีมาก"),
                ("full", "เต็ม"), ("full_plus", "เต็มมากๆ")]),
        ),
    ]
