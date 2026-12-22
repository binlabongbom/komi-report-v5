# Reusable per-user GitHub update channel

HOLD. These QA source refs do not publish anything. Never ship the earlier
bf66e60 installer as a rolling upgrade. It predates signed channel support.
Build the new seed and every successor from the rolling updater source.

## First installation

Use the approved Windows builder and its existing signer. Keep the private
key there. Customer machines require no CLI, interpreter, GitHub account,
token, Tailscale, or separate updater service. Build the standalone web
payload and bundled runtime using the normal Build-V53 process. Use the
online package with no company printer trust or private configuration.
Check public redistribution of issuer material and certificate identity.

Inno uses PrivilegesRequired=lowest, HKCU and LocalAppData Programs. Install
as the signed-in standard user. An existing all-users install is rejected
and requires managed migration. IT must verify the publisher fingerprint
out of band and ensure Authenticode Valid for both EXEs using its approved
public certificate trust procedure. A pinned but NotTrusted file is blocked.
Do not distribute a PFX, change policy, or dismiss security warnings.

In Settings, choose Enroll update channel. For this rehearsal only, issue
a profile for each approved device code with the offline builder tool
packaging/windows/Sign-UpdateMetadata.ps1 using -MachineDigest, -Channel qa,
-Group pilot and -OutputFile pointing to a new private JSON file. Import it
once in Settings. Keep enrollment private. It binds the device, publisher,
channel, rollout group and approved GitHub origin. The file persists across
upgrades. It contains no future version or installer hash. No changes to
application registration or licensing are required.

## Publication contract

Build from a clean, reviewed commit with the pinned dependencies.
Preserve WINDOWS_MANIFEST.json, build/dist and staging including the
detached signature. On the approved builder use the same tool with
-Channel qa -Group pilot -BuildFolder, -ReviewedCommit (full SHA) and a new
-OutputFile. This step signs one metadata packet for the entire cohort.
It checks Authenticode, publisher, product, version, both hashes and the
detached installer signature. It does not publish, download or install.

Review the actual package including bundled files for secrets, configuration,
device data, logs, databases, private keys and printer trust. A prerelease is
publicly downloadable. Opt-in limits automatic selection, not public access.
Only after this review, stage a draft GitHub prerelease in the project repo.
Use tag v5.3.8-qa.pilot for the first candidate, target_commitish the full
reviewed commit, body exactly the generated JSON, and exactly one installer
asset. Verify the SHA256, byte count, target and flags before making it a
prerelease. Never mark latest, merge main or publish a stable release here.
No enrollment files or build directory belong on GitHub.

The client reads GitHub Releases directly. It ignores drafts, other cohorts
and non-prereleases. It verifies the signed payload bytes before reading
the manifest, then compares the version, URL, digest, size, source commit,
publisher and policy to the selected release. It accepts a seven-day
publication window. Refresh expired metadata for the same reviewed bytes
on the builder when needed. Keep the local high-water record and launch
markers intact. Replay protection assumes an accurate clock and intact local
state. Preserve the transaction folder and backups across recovery.

## Acceptance gates

Run from the installed shortcut in a clean, standard Windows account with
UAC and Defender intact. Test a proxy, offline recovery, clock skew, bad
metadata and a damaged asset. Check that disabling updates survives restart.
With updates enabled, allow five minutes or use Check now, then leave the
app idle. Enrolled groups require a verified reader before Setup. Active writes, unsaved settings
and modal UI defer installation. Check process identity, absence of elevation,
backup integrity, Setup exit, restart, installed version, app hash, settings
and preserved database history. Repeat for .9 without replacing enrollment.
Verify recovery separately using a disposable copy and retained signed Setup.
A launch marker is not proof of installation or rollback. Do not restore
over newer observations. No automatic database rollback is claimed.

The Linux fixtures exercise signed metadata, GitHub response selection,
SQLite backup, replay rejection, download integrity, cancellation and timer
behavior. They cannot certify Windows trust, file locks, public asset safety,
silent installation, post-launch readback or live GitHub delivery.

## การทดสอบตั้งแต่ 5.3.9

รุ่น 5.3.8 ที่ติดตั้งอยู่ตัดสินใจเริ่ม Setup ด้วยตัวเอง จึงต้องจัดรอบแรกทีละเครื่อง
ผ่านตัวเลือกอัปเดตอัตโนมัติในแอปบนเครื่องทดสอบ รักษาผู้อ่านเดิมไว้จนเครื่องสำรอง
อัปเดตกลับมา ตรวจรุ่น ลายเซ็น สถานะลงทะเบียน ประวัติ และอ่าน Web ได้จริง
จากนั้นจึงคืนตัวเลือกเดิมบนอีกเครื่อง ห้ามใช้การปิดโปรเซสแทนกลไกอัปเดต

ตั้งแต่ 5.3.9 เครื่องที่มีสมาชิกต้องติดต่อผู้อ่านที่ได้รับสิทธิ์ในกลุ่มเดียวกัน
ตรวจข้อมูลเครื่องพิมพ์ รอบมิเตอร์ รุ่นการตั้งค่า และผลอ่าน Web ใหม่ภายใน 10 นาที
ผู้อ่านรับรองเครื่องที่ขอติดตั้งได้ทีละเครื่อง เมื่อสมาชิกที่สามออฟไลน์ยังต้องได้สองเสียง
รายการสมาชิกต้องตรงกัน หากขาดการเชื่อมต่อหรือเปลี่ยนผู้รับรองระหว่างสำรองฐานให้รอรอบถัดไป
เครื่องที่ไม่มีสมาชิกอื่นและยืนยันฐานได้อัปเดตเองได้

เมื่อผู้อ่านเดิมต้องอัปเดต ให้ตรวจหลักฐานว่าเครื่องที่รับช่วงใช้รุ่นเป้าหมายแล้ว
และอ่านได้หลังเปิดโปรแกรมใหม่ ทุกครั้งที่ส่งต่อหน้าที่ต้องได้ผล Web อีกครั้ง
แม้ยอดคงเดิม การยืนยันก่อนเปิด Setup มีอายุไม่เกิน 60 วินาที
ผู้รับรองกันสิทธิ์ไว้ 10 นาที หากเปิดใหม่โดยมีเครื่องหมายการจองค้างอยู่
ให้เริ่มนับเวลารอใหม่จากนาฬิกาเดินหน้าในเครื่อง ห้ามลบเครื่องหมายเพื่อเร่งการติดตั้ง
หากเครื่องที่รับช่วงดับหลังการยืนยันครั้งสุดท้าย การอ่านอาจสะดุดได้

ตรวจรอบ 5.3.9 ไป 5.3.10 โดยเปิด Auto ทั้งคู่และเทียบเวลารัน Setup กับผล Web
ที่ระบุต้นทางได้จากทั้งสองเครื่อง ตรวจไฟล์สำรอง สถานะกลุ่ม และใบตอบรับหลังเริ่มใหม่
การจำลองบน loopback ไม่เพียงพอสำหรับอนุมัติส่งลูกค้า

บิลด์ QA ยังคงใช้โปรไฟล์ลงนาม ส่วนบิลด์ลูกค้าต้องกำหนดช่อง stable ตอนสร้าง
และให้ผู้เผยแพร่ลงนามข้อมูลรุ่นสำหรับ stable/public บนแท็กปกติ
ห้ามสลับช่องจากค่าแวดล้อมหรือใช้การอ่านฟีดสาธารณะแทนเมื่อโปรไฟล์ QA มีปัญหา
ต้องทดสอบบิลด์ลูกค้าแยกด้วย Windows ที่ตรวจลายเซ็นได้ตามนโยบายเดิม
