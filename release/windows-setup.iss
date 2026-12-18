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

function InitializeUninstall: Boolean;
begin
  if UninstallSilent then
    Result := True
  else
    Result := MsgBox('卸载会移除安装器部署的程序和快捷方式。课程、数据库、设置和已下载的模型会保留。' + #13#10 +
      '需要恢复原有资料时，请先备份安装目录及外置数据目录。是否继续？', mbConfirmation, MB_YESNO) = IDYES;
end;


procedure CurStepChanged(CurStep: TSetupStep);
var
  ExeFile, DatFile: String;
begin
  if CurStep = ssDone then
  begin
    ExeFile := ExpandConstant('{uninstallexe}');
    DatFile := ChangeFileExt(ExeFile, '.dat');
    if FileExists(ExeFile) and FileExists(DatFile) then
      SaveStringToFile(ExpandConstant('{app}\.classcue-inno-registration'),
        GetSHA256OfFile(ExeFile) + #13#10 + GetSHA256OfFile(DatFile), False);
  end;
end;
