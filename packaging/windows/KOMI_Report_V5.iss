#ifndef PayloadDir
  #error PayloadDir must point to the staged KOMI Report V5 payload
#endif
#ifndef OutputDir
  #error OutputDir must point to the RC evidence directory
#endif
#ifndef SourceCommit
  #define SourceCommit "UNCOMMITTED"
#endif
#ifndef OutputBaseFilename
  #define OutputBaseFilename "KOMI_Report_V5_3_0_Windows_x64_RC"
#endif
#ifndef VersionInfoDescription
  #define VersionInfoDescription "KOMI Report V5.3.0 Release Candidate"
#endif
#ifndef EditionLabel
  #define EditionLabel "Online Registration"
#endif

#define AppVersion "5.3.0"
#define AppName "KOMI Report V5.3"
#define AppPublisher "Wongsakorn Uphonram"
#define AppLauncher "START_KOMI_REPORT.vbs"
#define AppUserModelId "KonicaMinolta.KOMIReport.V53"

[Setup]
AppId={{2977c0a7-1f44-57cc-92e7-f7412719fb67}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion} — {#EditionLabel}
AppPublisher={#AppPublisher}
; Separate per-user installation; no running process or legacy install is changed.
DefaultDirName={localappdata}\Programs\KOMI Report V5.3
DefaultGroupName=KOMI Report V5.3
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBaseFilename}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
SetupIconFile={#PayloadDir}\source\Logo.ico
UninstallDisplayIcon={app}\source\Logo.ico
LicenseFile=..\..\LICENSE
VersionInfoVersion=5.3.0.0
VersionInfoDescription={#VersionInfoDescription}
VersionInfoProductName=KOMI Report V5.3
VersionInfoProductVersion=5.3.0
VersionInfoCompany={#AppPublisher}
VersionInfoCopyright=Copyright (c) 2026 Wongsakorn Uphonram. All Rights Reserved.
UsePreviousAppDir=no
CloseApplications=no
RestartApplications=no
ChangesEnvironment=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\KOMI Report V5.3"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppLauncher}"""; WorkingDir: "{app}"; IconFilename: "{app}\source\Logo.ico"; AppUserModelID: "{#AppUserModelId}"
Name: "{autoprograms}\KOMI Report V5.3 Web"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\source\app.py"" --open-web"; WorkingDir: "{app}"; IconFilename: "{app}\source\Logo.ico"; AppUserModelID: "{#AppUserModelId}"
Name: "{autodesktop}\KOMI Report V5.3"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppLauncher}"""; WorkingDir: "{app}"; IconFilename: "{app}\source\Logo.ico"; AppUserModelID: "{#AppUserModelId}"; Tasks: desktopicon
Name: "{autodesktop}\KOMI Report V5.3 Web"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\source\app.py"" --open-web"; WorkingDir: "{app}"; IconFilename: "{app}\source\Logo.ico"; AppUserModelID: "{#AppUserModelId}"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: checkedonce

; No post-install launch, Auto-start/task registration, process/service stop,
; legacy uninstaller, data adoption, move, deletion or credential migration.
[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Target: String;
begin
  Result := '';
  Target := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  if CompareText(Target, ExpandConstant('{localappdata}\Programs\KOMI Report V5.3')) <> 0 then
    Result := 'Only the separate per-user KOMI Report V5.3 program folder is supported.'
  else if DirExists(Target) then
    Result := 'The destination already exists. This separate-install recipe never overwrites or stops an existing installation. Keep the existing installation and request a reviewed update path.';
end;

// Uninstall contains no custom cleanup. Only this AppId's program files,
// shortcuts and uninstall registration belong to 5.3. All data/backups/vaults
// remain outside {app}; no old task/service/registry entry is changed.
