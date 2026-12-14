# KOMI Report V5.3.5

โปรแกรมเก็บมิเตอร์จากเครื่องพิมพ์ bizhub ตรวจสถานะหมึกและถาดกระดาษ สรุปการใช้งานรายเครื่องและรายบัญชี พร้อมคำนวณค่าใช้จ่ายตามราคาที่กำหนด

**[ดาวน์โหลดรุ่นทดสอบ](https://github.com/binlabongbom/komi-report-v5/releases/tag/v5.3.5)** · [คู่มือพร้อมภาพ](docs/v5.3.5/README.md) · [คู่มือ PDF](https://github.com/binlabongbom/komi-report-v5/releases/download/v5.3.5/KOMI_Report_5.3.5_Guide_TH.pdf) · [สิ่งที่เปลี่ยนจาก V5.2.17](docs/v5.3.5/CHANGES.md)

| เครื่องที่ใช้ | ไฟล์ติดตั้ง | สิ่งที่ควรรู้ |
| --- | --- | --- |
| Windows 10 / 11 x64 | [ตัวติดตั้ง .exe](https://github.com/binlabongbom/komi-report-v5/releases/download/v5.3.5/KOMI_Report_V5_3_5_Windows_x64_Unified_Installer.exe) | ติดตั้งใหม่หรืออัปเกรด V5.2 ที่รองรับด้วยบัญชีเดิม |
| macOS 14.4+ ชิป Apple M | [Apple Silicon · arm64](https://github.com/binlabongbom/komi-report-v5/releases/download/v5.3.5/KOMI_Report_5.3.5-macOS-arm64.zip) | แตก ZIP แล้วลากแอปไปที่ Applications |
| macOS 15+ ชิป Intel | [Intel · x86_64](https://github.com/binlabongbom/komi-report-v5/releases/download/v5.3.5/KOMI_Report_5.3.5-macOS-x86_64.zip) | ตรวจชนิดชิปใน About This Mac ก่อนดาวน์โหลด |

> รุ่นทดสอบนี้ให้ดาวน์โหลดเอง Windows ใช้ใบรับรองที่โครงการออกเอง ส่วนแอป Mac ลงนามแบบ ad hoc และยังไม่ผ่าน Apple notarization ควรทดสอบกับเครื่องสำรองก่อนนำไปใช้งานจริง

## เริ่มใช้งาน

1. เชื่อมต่อคอมพิวเตอร์และเครื่องพิมพ์ในเครือข่ายที่เข้าถึงกันได้ เตรียมชื่อหน่วยงานและราคาแต่ละขนาดกระดาษ
2. [ติดตั้งตามระบบปฏิบัติการ](docs/v5.3.5/README.md) และทำตามหน้าตั้งค่า 4 ขั้นตอน ตรวจหมายเลขเครื่องและยอดเริ่มต้นก่อนบันทึก
3. ตรวจการอ่านครั้งแรกที่ **อุปกรณ์** และตรวจเวลาบันทึกที่ **ตั้งค่า › สถานะและประวัติ**

![ตัวอย่างหน้าสรุปก่อนเปิดใช้งานจากข้อมูลสมมติ](docs/v5.3.5/images/06-review.png)

### ถ้าใช้ V5.2 อยู่

สำรองข้อมูลและปิดตัวอ่านเดิมก่อน Windows จะตรวจชุดติดตั้งแบบรายผู้ใช้และคัดลอกฐานที่รองรับให้ V5.3 ส่วน Mac ใช้ฐานแยก อย่าเปิดตัวอ่านสองรุ่นพร้อมกัน ตรวจ[เงื่อนไขการย้ายและข้อจำกัด](docs/v5.3.5/CHANGES.md) ก่อนดำเนินการ

### สำหรับผู้พัฒนา

- [โค้ดเดสก์ท็อป](source/) · [Web](web/) · [ตัวสร้างชุด Windows](packaging/windows/Build-V53.ps1) · [ตัวสร้างชุด Mac](packaging/macos/build.sh)
- [บันทึกงานทดสอบ Mac](https://github.com/binlabongbom/komi-report-v5/actions/runs/49250413178) · [ทดสอบย้าย V5.2 ด้วยโปรไฟล์จำลอง](packaging/windows/verify_legacy_upgrade.py)
- [เอกสารเดิมที่แท็ก V5.2.17](https://github.com/binlabongbom/komi-report-v5/blob/v5.2.17/README.md) · [แจ้งปัญหาความปลอดภัย](SECURITY.md) · [เงื่อนไขการใช้](LICENSE)
