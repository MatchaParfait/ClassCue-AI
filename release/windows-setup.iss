#ifndef AppVersion
  #error AppVersion is required
#endif

[Setup]
AppId=ClassCue-AI
AppName=ClassCue-AI
AppVersion={#AppVersion}
AppPublisher=ClassCue-AI
DefaultDirName={localappdata}\Programs\ClassCue-AI
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
DisableDirPage=no
DisableProgramGroupPage=yes
UsePreviousAppDir=no
SetupIconFile={#Payload}\assets\desktop.ico
UninstallDisplayIcon={app}\assets\desktop.ico
OutputDir={#Output}
OutputBaseFilename=ClassCue-AI-{#AppVersion}-Windows-x64-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "{#Messages}"

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs
#ifdef UninstallBridgeSHA
; This fixed, hidden Inno bridge is not replaced by application auto-updates.
; It is compiled from the same signed external tool shipped in the ZIP.
Source: "{#Payload}\scripts\Uninstall.exe"; DestDir: "{app}"; DestName: ".classcue-inno-uninstall.exe"; Attribs: hidden; Flags: ignoreversion
#endif

[Icons]
Name: "{userdesktop}\ClassCue-AI"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\scripts\desktop_launcher.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\desktop.ico"
Name: "{userprograms}\ClassCue-AI\ClassCue-AI"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\scripts\desktop_launcher.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\desktop.ico"

; The in-app path never executes a program from an editable install directory.
; Normal Windows uninstall still uses Inno itself and preserves user data.
[UninstallDelete]
Type: files; Name: "{app}\.classcue-inno-registration"

[Run]
Filename: "{sys}\wscript.exe"; Parameters: """{app}\scripts\desktop_launcher.vbs"""; WorkingDir: "{app}"; Description: "立即启动 ClassCue-AI"; Flags: nowait postinstall skipifsilent

[Code]
var
  SpaceTip: TNewStaticText;

procedure InitializeWizard;
begin
  SpaceTip := TNewStaticText.Create(WizardForm);
  SpaceTip.Parent := WizardForm.SelectDirPage;
  SpaceTip.Left := WizardForm.DiskSpaceLabel.Left;
  SpaceTip.Top := WizardForm.DiskSpaceLabel.Top + WizardForm.DiskSpaceLabel.Height + ScaleY(12);
  SpaceTip.Width := WizardForm.SelectDirPage.ClientWidth - SpaceTip.Left;
  SpaceTip.AutoSize := False;
  SpaceTip.WordWrap := True;
  SpaceTip.Height := ScaleY(52);
  SpaceTip.Caption :=
    '字幕模型按需下载。准备 GPU 模型或多个模型时，所需空间可能超过 15 GB。建议选择剩余空间充足的磁盘。';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  FindRec: TFindRec;
  Target: String;
begin
  Result := '';
  Target := ExpandConstant('{app}');
  if FindFirst(AddBackslash(Target) + '*', FindRec) then
  begin
    try
      repeat
        if (FindRec.Name <> '.') and (FindRec.Name <> '..') then
        begin
          Result := '请选择一个空文件夹。已有 ClassCue-AI 安装请通过应用内更新升级。';
          Exit;
        end;
      until not FindNext(FindRec);
    finally
      FindClose(FindRec);
    end;
  end;
end;

function LegacyUninstall: Boolean;
begin
  Result := MsgBox('常规卸载会移除安装器部署的程序和快捷方式，并保留课程、数据库、设置和模型。' + #13#10 +
    '是否继续？', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

#ifdef UninstallBridgeSHA
function UninstallProcessId: LongWord;
  external 'GetCurrentProcessId@kernel32.dll stdcall uninstallonly';
function UninstallTicks: LongWord;
  external 'GetTickCount@kernel32.dll stdcall uninstallonly';
function OpenUninstallEvent(Attributes, ManualReset, InitialState: LongWord; Name: String): LongWord;
  external 'CreateEventW@kernel32.dll stdcall uninstallonly';
function WaitUninstallEvent(Handle, Milliseconds: LongWord): LongWord;
  external 'WaitForSingleObject@kernel32.dll stdcall uninstallonly';
function CloseUninstallEvent(Handle: LongWord): LongWord;
  external 'CloseHandle@kernel32.dll stdcall uninstallonly';
#endif

function InitializeUninstall: Boolean;
#ifdef UninstallBridgeSHA
var
  Root, Bridge, EventName, Args: String;
  Pid, ReadyEvent: LongWord;
  Child: Integer;
#endif
begin
  // UninstallSilent includes /SILENT, /VERYSILENT and Windows' QuietUninstallString.
  // It never grants permission to delete a user's course, settings or models.
  if UninstallSilent then
  begin
    Result := True;
    Exit;
  end;
#ifdef UninstallBridgeSHA
  Root := ExpandConstant('{app}');
  Bridge := AddBackslash(Root) + '.classcue-inno-uninstall.exe';
  if not FileExists(AddBackslash(Root) + '.classcue-inno-registration') or
     not FileExists(Bridge) or
     (CompareText(GetSHA256OfFile(Bridge), '{#UninstallBridgeSHA}') <> 0) then
  begin
    Result := LegacyUninstall;
    Exit;
  end;
  // Inno owns unins000.dat exclusively during this callback; transfer without
  // mutating files or registry. The bridge binds both handles, then waits for
  // Inno to exit before opening the real user-facing uninstaller.
  Result := False;
  Pid := UninstallProcessId;
  EventName := 'Local\ClassCue-Uninstall-' + IntToStr(Pid) + '-' + IntToStr(UninstallTicks);
  ReadyEvent := OpenUninstallEvent(0, 1, 0, EventName);
  if ReadyEvent = 0 then
  begin
    MsgBox('无法交接卸载。没有删除任何内容。', mbError, MB_OK);
    Exit;
  end;
  try
    Args := '--inno ' + IntToStr(Pid) + ' --ready "' + EventName + '"';
    if not Exec(Bridge, Args, ExtractFileDir(Root), SW_SHOWNORMAL, ewNoWait, Child) then
      MsgBox('无法运行外置卸载器。没有删除任何内容。', mbError, MB_OK)
    else if WaitUninstallEvent(ReadyEvent, 25000) <> 0 then
      MsgBox('卸载器未就绪。没有删除任何内容。', mbError, MB_OK);
  finally
    CloseUninstallEvent(ReadyEvent);
  end;
#else
  Result := LegacyUninstall;
#endif
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ExeFile, DatFile, Receipt: String;
begin
  if CurStep = ssDone then
  begin
    ExeFile := ExpandConstant('{uninstallexe}');
    DatFile := ChangeFileExt(ExeFile, '.dat');
    if FileExists(ExeFile) and FileExists(DatFile) then
    begin
      Receipt := GetSHA256OfFile(ExeFile) + #13#10 + GetSHA256OfFile(DatFile);
#ifdef UninstallBridgeSHA
      Receipt := Receipt + #13#10 + '{#UninstallBridgeSHA}';
#endif
      if SaveStringToFile(ExpandConstant('{app}\.classcue-inno-registration.tmp'), Receipt, False) then
      begin
        if not RenameFile(ExpandConstant('{app}\.classcue-inno-registration.tmp'),
                          ExpandConstant('{app}\.classcue-inno-registration')) then
        begin
          DeleteFile(ExpandConstant('{app}\.classcue-inno-registration.tmp'));
          Log('Uninstall receipt could not be installed; interactive uninstall will retain user data.');
        end;
      end
      else
        Log('Uninstall receipt could not be written; interactive uninstall will retain user data.');
    end;
  end;
end;
