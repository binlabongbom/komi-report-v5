#define Product "KOMI Report V5.3"
#define Executable Product + ".exe"
#define Runtime BuildRoot + "\dist\" + Product

#if Version == "5.3.6"
  #define VersionLabel Version + "-fix6"
  #define VersionRevision "6"
#else
  #define VersionLabel Version
  #define VersionRevision "0"
#endif

[Setup]
AppId={code:InstallIdentity}
AppName={#Product}
AppVersion={#VersionLabel}
AppPublisher=KOMI Report
VersionInfoVersion={#Version}.{#VersionRevision}
VersionInfoProductVersion={#Version}.{#VersionRevision}
VersionInfoProductName={#Product}
DefaultDirName={code:DefaultLocation}
DefaultGroupName={#Product}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#Output}
OutputBaseFilename=KOMI_Report_V{#StringChange(Version, ".", "_")}_Windows_x64_Unified_Installer
SetupIconFile=..\..\source\Logo.ico
UninstallDisplayIcon={app}\{#Executable}
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
SetupMutex=KOMIReportV53Installer2977c0a71f4457cc92e7f7412719fb67
RestartApplications=no
UsePreviousAppDir=yes
UsePreviousLanguage=no
Uninstallable=not IsTestInstall
CreateUninstallRegKey=not IsTestInstall

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "prepare_legacy52.ps1"; Flags: dontcopy
; Share the PyInstaller payload with Setup's private migration workspace.
Source: "{#Runtime}\*"; DestDir: "{tmp}\migration"; Flags: dontcopy recursesubdirs
Source: "..\..\web\public\fonts\*.ttf"; DestDir: "{app}\web\public\fonts"; Flags: ignoreversion
Source: "..\..\web\public\fonts\OFL.txt"; DestDir: "{app}\web\public\fonts"; Flags: ignoreversion
Source: "{#Runtime}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#WebRoot}\.next\standalone\*"; DestDir: "{app}\_internal\web-runtime-seed"; Excludes: ".env*,*.key,*.pem,*.pfx,*.db,*.log,*.sqlite*,*.map"; Flags: ignoreversion recursesubdirs
Source: "{#WebRoot}\.next\static\*"; DestDir: "{app}\_internal\web-runtime-seed\.next\static"; Excludes: "*.map"; Flags: ignoreversion recursesubdirs
Source: "{#WebRoot}\public\*"; DestDir: "{app}\_internal\web-runtime-seed\public"; Flags: ignoreversion recursesubdirs
Source: "{#WebRoot}\server.mjs"; DestDir: "{app}\_internal\web-runtime-seed"; Flags: ignoreversion
Source: "{#NodeExe}"; DestDir: "{app}\_internal\node-runtime"; Flags: ignoreversion

[Icons]
Name: "{group}\{#Product}"; Filename: "{app}\{#Executable}"; AppUserModelID: KonicaMinolta.KOMIReport.V53; Check: (not IsTestInstall) and (not LegacyShortcut(False, False))
Name: "{autodesktop}\{#Product}"; Filename: "{app}\{#Executable}"; Tasks: desktopicon; AppUserModelID: KonicaMinolta.KOMIReport.V53; Check: (not IsTestInstall) and (not LegacyShortcut(True, False))
Name: "{autoprograms}\KOMI Report V5"; Filename: "{app}\{#Executable}"; AppUserModelID: KonicaMinolta.KOMIReport.V53; Check: LegacyShortcut(False, False)
Name: "{autoprograms}\KOMI Report Web"; Filename: "{app}\{#Executable}"; Parameters: "--open-web"; AppUserModelID: KonicaMinolta.KOMIReport.V53; Check: LegacyShortcut(False, True)
Name: "{autodesktop}\KOMI Report V5"; Filename: "{app}\{#Executable}"; AppUserModelID: KonicaMinolta.KOMIReport.V53; Check: LegacyShortcut(True, False)
Name: "{autodesktop}\KOMI Report Web"; Filename: "{app}\{#Executable}"; Parameters: "--open-web"; AppUserModelID: KonicaMinolta.KOMIReport.V53; Check: LegacyShortcut(True, True)

[Run]
Filename: "{app}\{#Executable}"; Description: "{cm:LaunchProgram,{#Product}}"; Flags: nowait postinstall skipifsilent; Check: not IsTestInstall

Filename: "{app}\{#Executable}"; Parameters: "--background"; Flags: nowait skipifnotsilent; Check: RollingUpdate

[Code]
function IsTestInstall: Boolean;
begin
  Result := ExpandConstant('{param:KomiTest|0}') = '1';
end;

const
  LegacyId = '{9C32D937-21A5-4A3A-90AE-F0662E60F24A}';
  CurrentId = '{2977c0a7-1f44-57cc-92e7-f7412719fb67}';
  UninstallBase = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\';
  ExeName = '{#Executable}';
  PendingName = '.komi-v53-pending';
  FontDir = 'web\public\fonts';
  LegacyTag = 'KOMIReportV52';
  CurrentTag = 'KOMIReportV53';

var
  PendingApp, SelectedId: String;
  Migrating, Staged: Boolean;

function RollingUpdate: Boolean;
begin
  Result := WizardSilent and (not IsTestInstall) and
            (ExpandConstant('{param:KOMI_ROLLING|0}') = '1');
end;

function IsLegacyTest: Boolean;
begin
  Result := IsTestInstall and (ExpandConstant('{param:KomiLegacyTest|0}') = '1');
end;

function UninstallKey(Id: String): String;
begin
  Result := UninstallBase + Id + '_is1';
end;

function InstallIdentity(Param: String): String;
begin
  // Preserve the original Inno uninstall log and identity on subsequent upgrades.
  if SelectedId = '' then begin
    if IsTestInstall then SelectedId := 'KOMIReportV53-Isolated-Test'
    else if RegKeyExists(HKCU64, UninstallKey(CurrentId)) then SelectedId := CurrentId
    else if RegKeyExists(HKCU64, UninstallKey(LegacyId)) then SelectedId := LegacyId
    else SelectedId := CurrentId;
  end;
  Result := SelectedId;
end;

function DefaultLocation(Param: String): String;
begin
  if InstallIdentity('') = LegacyId then
    Result := ExpandConstant('{localappdata}\Programs\KOMI Report V5')
  else Result := ExpandConstant('{localappdata}\Programs\{#Product}');
end;

function LegacyShortcut(Desktop, Web: Boolean): Boolean;
var
  Root, LinkName, Target, Args: String;
  Shell, Link: Variant;
begin
  Result := False;
  if IsTestInstall or (InstallIdentity('') <> LegacyId) then Exit;
  if Desktop then LinkName := ExpandConstant('{autodesktop}')
  else LinkName := ExpandConstant('{autoprograms}');
  if Web then LinkName := LinkName + '\KOMI Report Web.lnk'
  else LinkName := LinkName + '\KOMI Report V5.lnk';
  if not FileExists(LinkName) then Exit;
  Root := ExpandConstant('{app}');
  try
    Shell := CreateOleObject('WScript.Shell');
    Link := Shell.CreateShortcut(LinkName);
    Target := Link.TargetPath;
    Args := Link.Arguments;
    // Only update shortcuts owned by this installation.
    Result := (CompareText(Target, Root + '\' + ExeName) = 0) or
      ((CompareText(ExtractFileName(Target), 'wscript.exe') = 0) and
       (Pos(Lowercase(Root + '\START_KOMI_REPORT.vbs'), Lowercase(Args)) > 0)) or
      ((CompareText(Target, Root + '\runtime\pythonw.exe') = 0) and
       (Pos(Lowercase(Root + '\source\app.py'), Lowercase(Args)) > 0));
  except
    Log('Cannot verify old shortcut. Leaving it unchanged: ' + LinkName);
  end;
end;

function Attributes(Path: String): LongWord;
  external 'GetFileAttributesW@kernel32.dll stdcall';
function OpenExclusive(Path: String; Access, Share, Security, Creation, Flags, Template: LongWord): THandle;
  external 'CreateFileW@kernel32.dll stdcall';
function CloseFileHandle(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function PlainPath(Path: String): Boolean;
var
  Attr: LongWord;
  Parent: String;
begin
  Result := False;
  if Copy(Path, 1, 2) = '\\' then Exit;
  repeat
    Attr := Attributes(Path);
    if (Attr <> $FFFFFFFF) and ((Attr and $400) <> 0) then Exit;
    Parent := ExtractFileDir(Path);
    if Parent = Path then Break;
    Path := Parent;
  until Length(Path) <= 3;
  Result := True;
end;

function SafeLayout(Root: String): Boolean;
begin
  Result := PlainPath(Root + '\' + ExeName) and
            PlainPath(Root + '\_internal') and PlainPath(Root + '\' + FontDir);
end;

function BusyFile(Path: String): Boolean;
var
  Handle: THandle;
begin
  Result := False;
  if not FileExists(Path) then Exit;
  Handle := OpenExclusive(Path, $40000000, 0, 0, 3, 0, 0);
  Result := Handle = THandle(-1);
  if not Result then CloseFileHandle(Handle);
end;

function SamePath(A, B: String): Boolean;
begin
  Result := CompareText(RemoveBackslashUnlessRoot(ExpandFileName(A)),
                        RemoveBackslashUnlessRoot(ExpandFileName(B))) = 0;
end;

function IsChildPath(Parent, Child: String): Boolean;
begin
  Result := Pos(AddBackslash(Lowercase(ExpandFileName(Parent))),
                Lowercase(ExpandFileName(Child))) = 1;
end;

function IsolatedTest(Root: String): Boolean;
var
  I: Integer;
  TestRoot, TestUser, RealUser, Arg, Destination: String;
begin
  Result := False;
  Destination := '';
  for I := 1 to ParamCount do begin
    Arg := ParamStr(I);
    if CompareText(Copy(Arg, 1, 5), '/DIR=') = 0 then
      Destination := RemoveQuotes(Copy(Arg, 6, Length(Arg)));
  end;
  TestRoot := GetEnv('KOMI_UPGRADE_TEST_ROOT');
  TestUser := GetEnv('USERPROFILE');
  if (Destination = '') or (Length(TestRoot) < 5) or (TestUser = '') then Exit;
  if (Copy(TestRoot, 2, 2) <> ':\') or (Copy(TestUser, 2, 2) <> ':\') then Exit;
  // Don't allow an accidentally inherited live profile even with both QA flags.
  if not RegQueryStringValue(HKCU, 'Volatile Environment', 'USERPROFILE', RealUser) then Exit;
  if (RealUser = '') or SamePath(RealUser, TestRoot) or IsChildPath(TestRoot, RealUser) then Exit;
  Result := SamePath(Destination, Root) and PlainPath(TestRoot) and PlainPath(TestUser)
            and IsChildPath(TestRoot, Root) and IsChildPath(TestRoot, TestUser)
            and not SamePath(TestUser, Root) and not IsChildPath(Root, TestUser)
            and not IsChildPath(TestUser, Root) and not FileExists(Root + '\unins000.exe');
end;

function CheckInstallation(Root: String; var LegacyVersion: String): String;
var
  Key, InstalledRoot, Version: String;
  LegacyFound, CurrentFound: Boolean;
begin
  Result := '';
  LegacyVersion := '';
  if IsTestInstall then begin
    if IsLegacyTest then begin
      if not IsolatedTest(Root) then begin
        Result := 'Legacy test requires an isolated test profile and an explicit test directory.';
        Exit;
      end;
      LegacyVersion := 'test';
    end;
    Exit;
  end;
  if ExpandConstant('{param:KomiLegacyTest|0}') = '1' then begin
    Result := 'Legacy test is allowed only in test mode.';
    Exit;
  end;
  if RegKeyExists(HKLM64, UninstallKey(LegacyId)) or RegKeyExists(HKLM32, UninstallKey(LegacyId))
     or RegKeyExists(HKLM64, UninstallKey(CurrentId)) or RegKeyExists(HKLM32, UninstallKey(CurrentId)) then begin
    Result := 'KOMI Report is installed for all users. Ask your administrator to migrate this installation.';
    Exit;
  end;
  LegacyFound := RegKeyExists(HKCU64, UninstallKey(LegacyId));
  CurrentFound := RegKeyExists(HKCU64, UninstallKey(CurrentId));
  if LegacyFound and CurrentFound then begin
    Result := 'Both KOMI Report V5 and V5.3 are installed. Keep both profiles intact and contact support to select one installation.';
    Exit;
  end;
  if (InstallIdentity('') = LegacyId) <> LegacyFound then begin
    Result := 'The installed version changed. Close Setup and try again.';
    Exit;
  end;
  if not LegacyFound then Exit;
  Key := UninstallKey(LegacyId);
  Result := 'Cannot verify the current installation. Choose its original installation folder or contact support.';
  if not RegQueryStringValue(HKCU64, Key, 'InstallLocation', InstalledRoot) then Exit;
  if (InstalledRoot = '') or not SamePath(InstalledRoot, Root) then Exit;
  if not RegQueryStringValue(HKCU64, Key, 'DisplayVersion', Version) then Exit;
  if Copy(Version, 1, 4) = '5.2.' then LegacyVersion := Version
  else if (Copy(Version, 1, 4) <> '5.3.') or
    not (FileExists(Root + '\' + ExeName) or DirExists(Root + '\' + PendingName)) then Exit;
  Result := '';
end;

function ValidLegacy(Root, Expected: String): Boolean;
var
  Versions: TArrayOfString;
  I: Integer;
  Line, Version: String;
begin
  Result := False;
  if not (PlainPath(Root + '\source\komi_version.py') and
          PlainPath(Root + '\source\app.py') and
          PlainPath(Root + '\runtime\pythonw.exe') and
          PlainPath(Root + '\runtime\python.exe') and
          PlainPath(Root + '\node-runtime\node.exe') and
          PlainPath(Root + '\START_KOMI_REPORT.vbs')) then Exit;
  if not (FileExists(Root + '\START_KOMI_REPORT.vbs') and
          FileExists(Root + '\source\app.py') and FileExists(Root + '\runtime\pythonw.exe')) then Exit;
  if FileExists(Root + '\' + ExeName) or DirExists(Root + '\_internal') then Exit;
  if not LoadStringsFromFile(Root + '\source\komi_version.py', Versions) then Exit;
  for I := 0 to GetArrayLength(Versions) - 1 do begin
    Line := Trim(Versions[I]);
    if Pos('APP_VERSION = "5.2.', Line) = 1 then begin
      Version := RemoveQuotes(Copy(Line, 15, Length(Line)));
      Result := (Copy(Version, 1, 4) = '5.2.') and
                (StrToIntDef(Copy(Version, 5, Length(Version)), -1) >= 0) and
                ((Expected = 'test') or (Version = Expected));
      Exit;
    end;
  end;
end;

function StopLegacyAgent(Root: String): Boolean;
var
  Code: Integer;
  Args: String;
begin
  Result := True;
  if IsTestInstall then Exit;
  ExtractTemporaryFile('prepare_legacy52.ps1');
  Args := '-NoProfile -NonInteractive -File "' +
          ExpandConstant('{tmp}\prepare_legacy52.ps1') + '" -InstallDir "' + Root + '"';
  Result := Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
                 Args, Root, SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

function NewArchive(Root, Kind: String): String;
var
  N: Integer;
begin
  N := 0;
  repeat
    N := N + 1;
    Result := Root + '\.komi-v53-' + Kind + '-' + IntToStr(N);
  until Attributes(Result) = $FFFFFFFF;
end;

function MoveComponent(Source, Target, Name: String): Boolean;
begin
  Result := True;
  if not (FileExists(Source + '\' + Name) or DirExists(Source + '\' + Name)) then Exit;
  Result := ForceDirectories(ExtractFileDir(Target + '\' + Name)) and
            RenameFile(Source + '\' + Name, Target + '\' + Name);
end;

function RestoreComponent(Root, Saved, Partial, Name: String): Boolean;
begin
  Result := True;
  if not (FileExists(Saved + '\' + Name) or DirExists(Saved + '\' + Name)) then Exit;
  Result := MoveComponent(Root, Partial, Name) and MoveComponent(Saved, Root, Name);
end;

function TransferLegacy(Root, Saved, Partial: String; Restore: Boolean): Boolean;
var
  Parts: TArrayOfString;
  I: Integer;
begin
  // Move program files only. Keep the original uninstall log and user data.
  SetArrayLength(Parts, 11);
  Parts[0] := 'START_KOMI_REPORT.vbs';
  Parts[1] := 'START_KOMI_REPORT.cmd';
  Parts[2] := 'START_DEBUG.cmd';
  Parts[3] := 'runtime';
  Parts[4] := 'source';
  Parts[5] := 'node-runtime';
  Parts[6] := 'web-runtime-seed';
  Parts[7] := 'web';
  Parts[8] := 'runtime-config';
  Parts[9] := 'docs';
  Parts[10] := 'README-WINDOWS.txt';
  Result := False;
  for I := 0 to GetArrayLength(Parts) - 1 do
    if not (PlainPath(Root + '\' + Parts[I]) and PlainPath(Saved + '\' + Parts[I])) then Exit;
  if Restore then begin
    // Only a partial 5.3 install can own these two components.
    if not (MoveComponent(Root, Partial, ExeName) and
            MoveComponent(Root, Partial, '_internal')) then Exit;
    for I := GetArrayLength(Parts) - 1 downto 0 do
      if not RestoreComponent(Root, Saved, Partial, Parts[I]) then Exit;
  end else begin
    for I := 0 to GetArrayLength(Parts) - 1 do
      if not MoveComponent(Root, Saved, Parts[I]) then Exit;
  end;
  Result := True;
end;

function StageMigration: Boolean;
begin
  Result := False;
  try
    if not Staged then begin
      if ExtractTemporaryFiles('{tmp}\migration\*') <= 0 then Exit;
      Staged := True;
    end;
    Result := FileExists(ExpandConstant('{tmp}\migration\') + ExeName);
  except
    Log('KOMI migration staging failed: ' + GetExceptionMessage);
  end;
end;

function RollbackData(Root, Saved: String): Boolean;
var
  Code: Integer;
  Args, Marker: String;
begin
  Result := False;
  Marker := Saved + '\cutover.json';
  if not PlainPath(Marker) or DirExists(Marker) then Exit;
  if not FileExists(Marker) then begin
    Result := True;
    Exit;
  end;
  if not StageMigration then Exit;
  Args := '--rollback-upgrade-52';
  if IsLegacyTest then Args := Args + ' --upgrade-test-52';
  Result := Exec(ExpandConstant('{tmp}\migration\') + ExeName, Args, Root,
                 SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
  if not Result then Log('KOMI V5.2 rollback blocked. Retained pending backup for review.');
end;

function RestorePrevious(Root: String): Boolean;
var
  Saved, Partial: String;
  Tag: AnsiString;
begin
  Saved := Root + '\' + PendingName;
  Result := False;
  if not (SafeLayout(Root) and SafeLayout(Saved) and PlainPath(Saved + '\marker')) then Exit;
  if not LoadStringFromFile(Saved + '\marker', Tag) then Exit;
  Partial := NewArchive(Root, 'partial');
  if Tag = LegacyTag then begin
    if not Migrating then begin
      // An already registered 5.3 can have a final archive rename pending.
      // Never roll back that completed upgrade on the next update.
      if (InstallIdentity('') = LegacyId) and FileExists(Root + '\' + ExeName) then
        Result := RenameFile(Saved, NewArchive(Root, 'previous'));
      Exit;
    end;
    if not RollbackData(Root, Saved) then Exit;
    Result := TransferLegacy(Root, Saved, Partial, True);
  end else if Tag = CurrentTag then begin
    Result := RestoreComponent(Root, Saved, Partial, '_internal') and
              RestoreComponent(Root, Saved, Partial, FontDir) and
              RestoreComponent(Root, Saved, Partial, ExeName);
  end;
  if Result then Result := RenameFile(Saved, NewArchive(Root, 'recovered'));
  if Result then Log('KOMI previous application restored');
end;

function UpgradeData: String;
var
  Code: Integer;
  Args, Detail: String;
begin
  Result := 'Could not start the local V5.2 migration. Check your installation and retry.';
  Args := '--upgrade-from-52';
  if IsLegacyTest then Args := Args + ' --upgrade-test-52';
  if not Exec(ExpandConstant('{tmp}\migration\') + ExeName, Args, PendingApp,
              SW_HIDE, ewWaitUntilTerminated, Code) then Exit;
  if Code = 0 then begin
    Result := '';
    Exit;
  end;
  case Code of
    11: Detail := 'An existing V5.3 profile was found. Contact support before merging data.';
    12: Detail := 'V5.2 or its background reader is still running. Exit it and try again.';
    13: Detail := 'The V5.2 database or its backup could not be verified. Contact support.';
    14: Detail := 'Saved Windows credentials conflict or are unavailable. Check the original Windows account.';
    15: Detail := 'A Windows Startup entry conflicts with this upgrade. Check the existing shortcut.';
  else
    Detail := 'Could not migrate local data. Contact support.';
  end;
  Log('KOMI V5.2 migration error ' + IntToStr(Code) + ': ' + Detail);
  Result := 'V5.2 upgrade stopped (' + IntToStr(Code) + '). ' + Detail;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Root, Saved, LegacyVersion: String;
  WaitStep: Integer;
begin
  Root := ExpandConstant('{app}');
  Saved := Root + '\' + PendingName;
  Result := CheckInstallation(Root, LegacyVersion);
  if Result <> '' then Exit;
  Migrating := LegacyVersion <> '';
  Result := 'Choose a local application folder without symbolic links or junctions.';
  if not (SafeLayout(Root) and SafeLayout(Saved)) then Exit;
  Result := 'Save your work and choose Exit on the KOMI Report V5.3 tray icon, then retry Setup.';
  if RollingUpdate then begin
    if Migrating or not FileExists(Root + '\' + ExeName) then Exit;
    for WaitStep := 1 to 120 do begin
      if not BusyFile(Root + '\' + ExeName) then Break;
      Sleep(500);
    end;
  end;
  if BusyFile(Root + '\' + ExeName) then Exit;
  Result := 'Could not restore the previous program. Close KOMI Report and retry Setup.';
  if DirExists(Saved) then begin
    if not RestorePrevious(Root) then Exit;
    PendingApp := '';
  end;
  if Migrating then begin
    Result := 'KOMI Report V5.2 program files do not match the installed version. Check the installation folder.';
    if not ValidLegacy(Root, LegacyVersion) then Exit;
    // AfterInstall exceptions are non-fatal in Inno Setup. Run migration here,
    // before Setup can write files, shortcuts, or the uninstall registration.
    Result := 'Cannot prepare the migration helper. Check temporary disk space and retry.';
    if not StageMigration then Exit;
    Result := 'Exit KOMI Report V5.2 and its background reader using the tray icon, then retry Setup.';
    if not StopLegacyAgent(Root) then Exit;
    if BusyFile(Root + '\runtime\pythonw.exe') or BusyFile(Root + '\runtime\python.exe')
       or BusyFile(Root + '\node-runtime\node.exe') then Exit;
    Result := 'Could not back up KOMI Report V5.2. Close the old application and retry.';
    if not CreateDir(Saved) then Exit;
    if not SaveStringToFile(Saved + '\marker', LegacyTag, False) then begin
      RemoveDir(Saved);
      Exit;
    end;
    PendingApp := Root;
    if not TransferLegacy(Root, Saved, '', False) then begin
      if RestorePrevious(Root) then PendingApp := '';
      Exit;
    end;
    try
      Result := UpgradeData;
    except
      Log('KOMI migration failed: ' + GetExceptionMessage);
      Result := 'The V5.2 migration could not finish. Please retry Setup.';
    end;
    if Result <> '' then begin
      // Retry a failed recovery only on a new, explicit attempt, never again
      // from DeinitializeSetup while this same failure is being reported.
      PendingApp := '';
      if not RestorePrevious(Root) then
        Result := Result + ' Recovery is pending. Keep the program backup and contact support.';
      Exit;
    end;
  end else if FileExists(Root + '\START_KOMI_REPORT.vbs') then begin
    Result := 'This folder contains an unverified V5 installation. Choose a different folder or contact support.';
    Exit;
  end else if FileExists(Root + '\' + ExeName) then begin
    // Renames stay on the installation volume. The data directory and other
    // files in the installation root never participate in the swap.
    Result := 'Could not save the previous program. Close KOMI Report and retry Setup.';
    if not CreateDir(Saved) then Exit;
    if not SaveStringToFile(Saved + '\marker', CurrentTag, False) then begin
      RemoveDir(Saved);
      Exit;
    end;
    PendingApp := Root;
    if not (MoveComponent(Root, Saved, ExeName) and
            MoveComponent(Root, Saved, '_internal') and
            MoveComponent(Root, Saved, FontDir)) then begin
      if RestorePrevious(Root) then PendingApp := '';
      Exit;
    end;
  end else if DirExists(Root + '\_internal') or DirExists(Root + '\' + FontDir) then begin
    Result := 'The selected folder contains an incomplete installation. Choose an empty folder.';
    Exit;
  end;
  Result := '';
end;

procedure CurStepChanged(Step: TSetupStep);
var
  Saved, Root: String;
begin
  if (Step = ssPostInstall) and (PendingApp <> '') then begin
    Root := PendingApp;
    PendingApp := '';
    Saved := Root + '\' + PendingName;
    if not RenameFile(Saved, NewArchive(Root, 'previous')) then
      Log('KOMI installed successfully. The previous program archive remains pending.');
  end;
end;

procedure DeinitializeSetup;
begin
  if PendingApp <> '' then
    if not RestorePrevious(PendingApp) then
      Log('KOMI restore pending. Close the desktop and run Setup again.');
end;
