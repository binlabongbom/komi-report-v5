# KOMI Report 5.3.16 QA · 23 ธันวาคม 2569

รอบทดสอบ Windows x64 ใช้ CPython 3.14.11, Node.js 24.24.0, npm 12.2.3 และ uv 0.14.0
ตรวจเวอร์ชันจากโปรเซสที่รันจริงและตรวจ SHA-256 ของไฟล์ Python ก่อนแตกไฟล์
เก็บตัวแปลภาษาไว้นอกโฟลเดอร์ของ virtual environment อื่น เพื่อให้ตัวเปิด Python บน Windows ใช้ฐานที่ตั้งใจ

| กลุ่ม | เวอร์ชันเดิม → เวอร์ชันทดสอบ |
|---|---|
| เดสก์ท็อป | PyQt6 6.12.1 → 6.12.2, PyQt6-sip 13.13.1 → 13.13.2 |
| เครื่องพิมพ์ | pysnmp 7.1.36 → 7.1.38 |
| API | FastAPI 0.168.0 → 0.168.4, Starlette 1.10.0 → 1.11.2, Uvicorn 0.56.0 → 0.58.0, opentelemetry-api 1.46.1 → 1.46.2 |
| เว็บ | Next.js 16.5.1 → 16.5.3, TypeScript 7.0.2 → 7.1.2, @types/react 19.3.3 → 19.3.4 |
| เครื่องมือ | uv 0.13.15 → 0.14.0, Ruff 0.17.7 → 0.17.8, CycloneDX BOM 7.4.0 → 9.0.2, Inno Setup ใน CI 7.0.2 → 7.1.1 |

Qt และ Qt Charts ใช้ 6.12.1 ตามแพ็กเกจที่ผู้ผลิตเผยแพร่ แยกรุ่นออกจาก PyQt6
ใช้ @types/node สาย 24 ให้ตรงกับ Node ของโปรแกรม ทำให้ undici-types อยู่ในช่วง 7.24.0 ถึง 7.24.6
PostCSS ต้องใช้ nanoid สาย 3 และ Next.js ตรึง styled-jsx 5.1.6
ไฟล์ล็อก Python สำหรับพัฒนาคง marker ของแพลตฟอร์มอื่นไว้ รวมถึง NumPy สำหรับ Python ก่อน 3.12

## สร้างและตรวจล็อกซ้ำ

รันจากรากโครงการในสำเนาสะอาดที่ใช้เวอร์ชันข้างต้น บันทึกผลลัพธ์ในสาขาทดสอบเท่านั้น
เมื่อต้องการตรวจโดยไม่เปลี่ยนเวอร์ชัน ให้ใช้ `uv lock --project source --check` และ `npm --prefix web ci`
การสร้างล็อกใหม่ใช้คำสั่งต่อไปนี้

```powershell
uv lock --project source --python 3.14.11 --upgrade
uv export --project source --frozen --extra dev --group dev --no-emit-project --format requirements-txt --output-file source/requirements-dev.lock.txt
foreach ($name in 'requirements.lock.txt','requirements-windows-x64.lock.txt') {
    uv pip compile source/requirements.txt --python-platform x86_64-pc-windows-msvc --python-version 3.14 --generate-hashes --only-binary=:all: --upgrade --output-file "source/$name"
}
Push-Location tools/ci
uv pip compile requirements-audit.in --python-platform x86_64-pc-windows-msvc --python-version 3.14 --generate-hashes --only-binary=:all: --upgrade --output-file requirements-audit.lock.txt
Pop-Location
npm --prefix web install --package-lock-only --ignore-scripts --no-audit --no-fund
npm --prefix web update --package-lock-only --ignore-scripts --no-audit --no-fund
```

แยกเครื่องมือตรวจความปลอดภัยไว้ใน `tools/ci/requirements-audit.lock.txt` เพื่อให้ตรวจแฮชได้โดยไม่เพิ่มลงในโปรแกรม
ตรวจการติดตั้งด้วย `pip check`, `pip-audit --disable-pip --require-hashes -r <lock>`, `npm audit` และ `npm audit signatures`
หลังสร้างเว็บแล้วให้รัน `python packaging/windows/verify_runtime.py web <node.exe>` ในชุดพัฒนาก่อนแพ็กโปรแกรม

ตรวจที่มาจาก [Python 3.14.11](https://www.python.org/downloads/release/python-31411/),
[Node.js 24.24.0](https://nodejs.org/dist/v24.24.0/SHASUMS256.txt),
[PyPI](https://docs.pypi.org/api/json/), [npm](https://registry.npmjs.org/next/16.5.3)
และ [Inno Setup 7.1.1](https://github.com/jrsoftware/issrc/releases/tag/is-7_1_1)

# Runtime maintenance — 6 November 2026

KOMI Report 5.2.17 keeps the existing Python 3.14 and Node 24 LTS lines and the
existing Qt/product dependency set except for the targeted pyasn1 decoder security
patch (0.6.5). The current pins are Python **3.14.10**,
Node **24.22.2** and npm **12.2.2**. Development tooling is updated only for the
CA security advisory: certifi **2026.10.19**, pip **26.2.2**, uv **0.13.6**.

Python 3.14.10 rejects compromised eMudhra intermediate certificate keys.
The Python security team also recommends updating the separate CA tooling;
updating the interpreter alone is not a reason to retain older pip/CA locks.
Qt 6.11.2, PyQt 6.11.0 and all application/database code are unchanged. A follow-up
security check updates pyasn1 from 0.6.4 to 0.6.5 across all four Python locks;
other product libraries remain unchanged.

The Windows builders verify reviewed Python and Node SHA-256 pins before
extraction. Cloud setup verifies its Node archive against both the official
manifest and the reviewed checksum. Current validation workflows and their
bundled-runtime assertions are aligned. The historical 3.11-to-3.14 migration
workflow and 5.2.6 publication text remain historical, not current build paths.
The current candidate and desktop workflows read `.python-version`.

Lock generation uses uv 0.13.6 with targeted upgrades only:

```bash
uv lock --project source --python 3.14.10 \
  --upgrade-package certifi==2026.10.19 \
  --upgrade-package pip==26.2.2 --upgrade-package uv==0.13.6 \
  --upgrade-package pyasn1==0.6.5
uv export --project source --extra dev --group dev --no-emit-project \
  --format requirements-txt --output-file source/requirements-dev.lock.txt
```

Official sources:
- [Python 3.14.10 and archive checksums](https://www.python.org/downloads/release/python-31410/)
- [Python CA advisory and minimum secure tooling](https://discuss.python.org/t/information-for-python-users-regarding-emudhra-emsign-ca-certificate-security-incident/109576)
- [Node 24.22.2 and SHA-256 manifest](https://nodejs.org/en/blog/release/v24.22.2)
- [npm 12.2.2 release](https://github.com/npm/cli/releases/tag/v12.2.2)

The earlier report below describes September validation and does not represent the November runtime.

# Runtime and development toolchain — 24 September 2026

This update targets stable releases compatible with KOMI Report V5.2.12. Node
uses the supported 24 LTS line. Python prereleases and incompatible transitive
major versions are deliberately excluded.

| Component | Validated version |
| --- | --- |
| CPython (development and embedded Windows runtime) | 3.14.7 |
| Qt / Qt Charts native libraries | 6.11.2 |
| PyQt6 / PyQt6-Charts bindings | 6.11.0 |
| pyqtgraph | 0.14.0 |
| cryptography | 50.0.1 |
| FastAPI / Uvicorn | 0.141.1 / 0.53.0 |
| keyring / truststore | 25.7.0 / 0.10.4 |
| openpyxl / pysnmp | 3.1.5 / 7.1.29 |
| Node.js / npm | 24.21.0 / 12.1.0 |
| Next.js / React | 16.3.6 / 19.3.0 |
| TypeScript / tsx | 7.0.2 / 4.23.15 |
| pytest / Ruff | 9.1.1 / 0.16.8 |
| PyInstaller / uv / pip-audit | 6.22.3 / 0.12.18 / 2.10.1 |
| Git for Windows CLI (project-local MinGit) | 2.55.0.windows.5 |

All resolved dependencies and hashes are recorded in `source/uv.lock`, the
production requirements lockfiles, the new `source/requirements-dev.lock.txt`,
and `web/package-lock.json`. Production and development dependencies remain
separate. npm 12 permits the pinned esbuild installation script explicitly;
unrelated dependency scripts are not granted blanket permission.

## Local development

From this repository in PowerShell:

```powershell
. .\tools\activate-dev.ps1
python --version
node --version
npm.cmd --version
git --version
uv pip sync --python .venv/Scripts/python.exe --require-hashes source/requirements-dev.lock.txt
npm.cmd ci --prefix web
.\tools\start-dev.ps1
```

The activation script selects `.venv` and the verified runtimes under `.tools`.
It changes only the current terminal environment. The Node and Git installations
used by unrelated applications are not replaced. `.tools` and `.venv` are local
build prerequisites, not files to commit or ship to customers. Python must match
`.python-version`; Node must match `.node-version`. The Node archive is verified
against its official SHA-256 checksum. MinGit is verified against the GitHub
release asset digest.

## Build and CI

The Windows builder now packages Node 24.21.0 and prepares its web build with npm
12.1.0. The security workflow uses Python 3.14.7 and the same Node/npm versions.
Workflow actions are updated to checkout 7.0.1, setup-python 7.0.0,
upload-artifact 7.0.1, and download-artifact 8.0.1. Self-hosted runners must support
Node 24 actions (runner 2.327.1 or later). No remote runner upgrade or GitHub
workflow run is implied by this local change.

## Validation and limits

- Web TypeScript checking, 9 security tests, 2 numeric tests, and the production
  build passed using the new toolchain.
- `pip check`, Python compilation, release version consistency, and `uv lock
  --check` passed.
- npm audit and pip-audit reported no known package vulnerabilities at audit time.
- Desktop regression validation is recorded in
  `tmp/runtime-update-20260923/isolated-tests/summary.json`: **1,701 tests passed
  across 199 test files, with zero failures, errors, or skips**. Files run in
  separate processes to isolate native Qt state; corrected failing files were
  rerun and merged into this final result. The initial combined run exposed
  resource callbacks being cleared during cyclic Python/Qt destruction. Cleanup
  now uses retained, once-only finalizers, with dedicated Python/Qt/parent
  destruction tests. The original affected group subsequently passed all 309
  tests in one process; the 14 navigation/export regression tests also passed.
- Older test fixtures were aligned with the existing asynchronous report/export
  flow, Slot display names, daily chart evidence, and external delivery manuals.
  Date-range, ledger, error-reporting, and workbook-content assertions remain.
- Shared-epoch tests now record observations before checking the canonical
  journal, verify a 10-page next-day delta and 40-page combined delta, and check
  that member-local caches do not create duplicate ledger postings. Startup
  doubles include the manual-read feedback label used by the real shell.
- The built standalone web server served `/` and `/login` successfully under
  Node 24.21.0. Installed local Python packages, Node, source, and web runtime
  were updated without creating an installer. Existing data and credentials
  were preserved; old code/build directories are backed up under
  `tmp/runtime-update-20260923/`. VM 105 and remote CI were not exercised here.
- After the final regression run, `tools/start-dev.ps1` reopened the source app.
  Its KOMI main window responded, both configured device polls completed, and
  the active Next.js `/login` endpoint returned HTTP 200. The running Node
  process uses the verified project-local 24.21.0 executable.

Package audits do not prove the absence of native-library vulnerabilities.
Official CPython 3.14.7 currently embeds OpenSSL 3.5.7; Node 24.21.0 embeds 3.5.8,
and cryptography 50.0.1 embeds 4.0.2. CPython's DLLs are kept as its official
distribution rather than replaced with an unvalidated ABI combination.

Sources: [Python releases](https://www.python.org/downloads/),
[Node 24.21.0](https://nodejs.org/en/blog/release/v24.21.0),
[Qt 6.11.2](https://www.qt.io/blog/qt-6.11.2-released),
[Git for Windows](https://github.com/git-for-windows/git/releases/tag/v2.55.0.windows.5),
[GitHub checkout runner requirements](https://github.com/actions/checkout).
