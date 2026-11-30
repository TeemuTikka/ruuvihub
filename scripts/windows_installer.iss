#ifndef ReleaseVersion
  #error ReleaseVersion is required
#endif
#ifndef PayloadDirectory
  #error PayloadDirectory is required
#endif

[Setup]
AppId=RuuviHub.User
AppName=RuuviHub
AppVersion={#ReleaseVersion}
DefaultDirName={localappdata}\Programs\RuuviHub
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
UsePreviousAppDir=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.22000
OutputBaseFilename=ruuvihub-{#ReleaseVersion}-windows-x64
Uninstallable=yes
CloseApplications=no
Compression=lzma2
SolidCompression=yes

[Files]
Source: "{#PayloadDirectory}\*"; DestDir: "{tmp}\payload"; Flags: dontcopy noencryption recursesubdirs
Source: "windows_update.cmd"; DestDir: "{app}"; DestName: "ruuvihub-update.cmd"; Flags: ignoreversion
Source: "windows_manage.cmd"; DestDir: "{app}"; DestName: "ruuvihub-manage.cmd"; Flags: ignoreversion
Source: "{#PayloadDirectory}\management\*"; DestDir: "{app}\management"; Flags: ignoreversion recursesubdirs

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Uninstall\RuuviHub.User_is1"; ValueType: dword; ValueName: "RuuviHubPurgeData"; ValueData: "1"; Flags: uninsdeletevalue

[UninstallDelete]
Type: filesandordirs; Name: "{app}\releases"
Type: files; Name: "{app}\switch.json"
Type: files; Name: "{app}\update.lock"
Type: dirifempty; Name: "{app}"

[Code]
var
  PurgeUserData: Boolean;

function CurrentVersionParameter: String;
begin
  Result := ExpandConstant('{param:EXPECTEDCURRENT|}');
end;

function IsUpdate: Boolean;
begin
  Result := CurrentVersionParameter <> '';
end;

function AppDirectory: String;
begin
  Result := ExpandConstant('{localappdata}\Programs\RuuviHub');
end;

function DataDirectory: String;
begin
  Result := ExpandConstant('{localappdata}\RuuviHub');
end;

function RunPythonHelper(const ReleaseDir, Helper, Params: String; var ExitCode: Integer): Boolean;
var
  Python: String;
begin
  ExitCode := -1;
  Python := ReleaseDir + '\runtime\python-console.exe';
  if not FileExists(Python) then
    Python := ReleaseDir + '\runtime\python.exe';
  Result := Exec(Python,
    '-I -B "' + Helper + '" ' + Params,
    ReleaseDir, SW_HIDE, ewWaitUntilTerminated, ExitCode) and (ExitCode = 0);
  if not Result then
    Log('RuuviHub setup helper failed with code ' + IntToStr(ExitCode));
end;

function RunHelper(const ReleaseDir, Params: String; var ExitCode: Integer): Boolean;
begin
  Result := RunPythonHelper(ReleaseDir, ReleaseDir + '\setup.py', Params, ExitCode);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExitCode: Integer;
  Payload, Params: String;
  I: Integer;
begin
  if CompareText(ExpandConstant('{app}'), AppDirectory) <> 0 then
  begin
    Result := 'RuuviHub uses its fixed per-user installation directory.';
    Exit;
  end;
  for I := 1 to Length(CurrentVersionParameter) do
    if Pos(CurrentVersionParameter[I], 'v0123456789.') = 0 then
    begin
      Result := 'Invalid version supplied by the updater.';
      Exit;
    end;
  Payload := ExpandConstant('{tmp}\payload');
  ExtractTemporaryFiles('{tmp}\payload\*');
  Params := 'verify --version "{#ReleaseVersion}" --installer "' + ExpandConstant('{srcexe}') + '"';
  if not RunHelper(Payload, Params, ExitCode) then
    Result := 'RuuviHub could not verify this installer. Check your connection and download setup from the official GitHub release.'
  else
    Result := '';
end;

procedure InitializeWizard;
begin
  WizardForm.WelcomeLabel2.Caption :=
    'RuuviHub runs in your Windows user session. Scanning pauses when you sign out.';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Params: String;
  ExitCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    Params := 'install --version "{#ReleaseVersion}" --base-dir "' + AppDirectory +
      '" --data-dir "' + DataDirectory + '"';
    if IsUpdate then
      Params := Params + ' --expected-current "' + CurrentVersionParameter + '"';
    if not RunHelper(ExpandConstant('{tmp}\payload'), Params, ExitCode) then
      RaiseException('RuuviHub could not activate the release. Persistent data was not removed.');
  end;
end;

function InitializeUninstall: Boolean;
var
  Answer: Integer;
begin
  Result := False;
  PurgeUserData := ExpandConstant('{param:PURGEDATA|0}') = '1';
  if not UninstallSilent then
  begin
    Answer := MsgBox('Also permanently delete your RuuviHub readings, settings, logs, certificates and backups?' + #13#10 +
      'Yes: remove the app and its data. No: remove the app and keep data for reinstall.' + #13#10 +
      'Uploaded files in Azure or network folders are always kept.',
      mbConfirmation, MB_YESNOCANCEL or MB_DEFBUTTON2);
    if Answer = IDCANCEL then
      Exit;
    PurgeUserData := Answer = IDYES;
  end;
  Result := True;
end;

function StopForUninstall: Boolean;
var
  Files: TFindRec;
  Path, Candidate, Helper, Params: String;
  ExitCode: Integer;
begin
  Result := False;
  Helper := AppDirectory + '\management\windows_setup.py';
  if not FileExists(Helper) then
    Exit;
  if PurgeUserData and not FileExists(AppDirectory + '\management\uninstall_data.py') then
    Exit;
  Path := AppDirectory + '\releases\';
  if FindFirst(Path + 'v*', Files) then
  begin
    try
      repeat
        Candidate := Path + Files.Name;
        if FileExists(Candidate + '\runtime\python.exe') then
        begin
          Params := 'uninstall --base-dir "' + AppDirectory + '" --data-dir "' + DataDirectory + '"';
          if PurgeUserData then
            Params := Params + ' --purge-data';
          Result := RunPythonHelper(Candidate, Helper, Params, ExitCode);
          Break;
        end;
      until not FindNext(Files);
    finally
      FindClose(Files);
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  { Do not stop the task or delete data until all startup confirmation is done. }
  if CurUninstallStep = usUninstall then
    if not StopForUninstall then
      RaiseException('Could not verify that the RuuviHub task was stopped. Application files were kept. Repair or reinstall RuuviHub and retry, or check task and data permissions.');
end;
