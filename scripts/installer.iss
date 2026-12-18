; 小言 AI Windows installer (Inno Setup 6)
; Built from the VERIFIED-CLEAN release staging (no API keys, no accounts, no tokens).
; Per-user install (no admin needed). Mutable user data lives under
; %LOCALAPPDATA%\XiaoyanAI so application updates cannot replace it.
; Shortcuts start XiaoyanLauncher.pyw with the bundled pythonw.exe (signed by the Python
; Software Foundation). No script host, no hidden PowerShell, no -ExecutionPolicy Bypass:
; that chain (wscript -> powershell -> downloads -> logon task -> process killing) was
; blocked by some users' antivirus although this installer is signed (2026-11-20).

#define MyAppName "小言 AI"
; 版本由 build_installer.py 以 /DMyAppVersion=<RELEASE_VERSION> 覆寫;這裡是後備預設。
#ifndef MyAppVersion
  #define MyAppVersion "0.0.1"
#endif
#define MyAppPython "python311\pythonw.exe"
#define MyAppLauncher "XiaoyanLauncher.pyw"
#define MyAppIconName "app\orb\orb.ico"

[Setup]
AppId={{4C1B7E90-7A2D-4E6B-9C3A-XIAOYANAI0001}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=小言 AI
AppCopyright=Copyright (C) 小言 AI. All rights reserved.
VersionInfoCompany=小言 AI
VersionInfoCopyright=Copyright (C) 小言 AI
AppPublisherURL=https://twfzai.com
AppSupportURL=https://twfzai.com/guide/install
AppUpdatesURL=https://twfzai.com/download
DefaultDirName={localappdata}\Programs\XiaoyanAI
DefaultGroupName=小言 AI
DisableProgramGroupPage=yes
DisableDirPage=no
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=XiaoyanAI-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName=小言 AI
UninstallDisplayIcon={app}\app\orb\orb.ico
SetupIconFile=staging\app\orb\orb.ico
; The license page is shown on a manual install. Updates run /VERYSILENT, which
; skips wizard pages, so an update never waits on a click nobody can see.
LicenseFile=staging\LICENSE
SetupLogging=yes
#ifdef UseSignTool
; The uninstaller Windows keeps in the program folder is signed too. Before, only the
; setup file was, and an unsigned unins000.exe written into AppData is one more thing a
; strict antivirus stops.
SignTool=xiaoyansign
SignedUninstaller=yes
#endif

[Languages]
Name: "zh_tw"; MessagesFile: "compiler:Default.isl"

[Messages]
zh_tw.WelcomeLabel1=歡迎安裝小言 AI
zh_tw.WelcomeLabel2=這個精靈會將小言 AI 安裝到你的電腦。安裝完成後，你可以用桌面捷徑開啟小言對話球。
zh_tw.SelectDirDesc=請選擇小言 AI 的安裝位置
zh_tw.SelectDirLabel3=安裝程式會把小言 AI 安裝到下列資料夾。
zh_tw.ReadyLabel1=安裝程式已準備好開始安裝小言 AI。
zh_tw.FinishedHeadingLabel=小言 AI 安裝完成
zh_tw.FinishedLabelNoIcons=小言 AI 已安裝完成。按「完成」關閉安裝程式後，可從桌面「小言 AI」開啟；第一次啟動會準備本機環境。
zh_tw.ExitSetupTitle=離開安裝
zh_tw.ExitSetupMessage=確定要離開小言 AI 安裝程式嗎？
zh_tw.ButtonBack=< 上一步
zh_tw.ButtonNext=下一步 >
zh_tw.ButtonInstall=開始安裝
zh_tw.ButtonFinish=完成
zh_tw.ButtonCancel=取消
zh_tw.SelectStartMenuFolderDesc=選擇開始功能表資料夾
zh_tw.SelectStartMenuFolderLabel3=安裝程式會在下列開始功能表資料夾建立捷徑。
zh_tw.InstallingLabel=正在安裝小言 AI，請稍候...
zh_tw.FinishedLabel=小言 AI 已安裝完成。按「完成」關閉安裝程式後，可從桌面「小言 AI」開啟；第一次啟動會準備本機環境。
; The license page had no Chinese messages, so it appeared in English (I accept the
; agreement) in the middle of an otherwise Chinese installer.
zh_tw.WizardLicense=使用者授權條款
zh_tw.LicenseLabel=請先閱讀以下條款，再繼續安裝。
zh_tw.LicenseLabel3=請閱讀以下使用者授權條款。你必須同意這些條款才能安裝小言 AI。
zh_tw.LicenseAccepted=我同意(&A)
zh_tw.LicenseNotAccepted=我不同意(&D)

[Files]
; The staging folder is the extracted clean release (scripts/build_installer.py fills it).
Source: "staging\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; Used only during setup, to stop an older install before its files are replaced.
Source: "staging\app\bootstrap\stop.py"; Flags: dontcopy
Source: "staging\app\bootstrap\procs.py"; Flags: dontcopy

[InstallDelete]
; Remove old desktop shortcut names from earlier test installers.
Type: files; Name: "{userdesktop}\重啟小言對話球.lnk"
Type: files; Name: "{app}\啟動小言.vbs"
; The script-host launcher of earlier versions, replaced by XiaoyanLauncher.pyw.
Type: files; Name: "{app}\LaunchXiaoyan.vbs"
Type: files; Name: "{app}\StartXiaoyan.ps1"
Type: files; Name: "{app}\scripts\manage_autostart.ps1"
Type: files; Name: "{app}\scripts\initialize_user_data.ps1"
Type: files; Name: "{userstartup}\Xiaoyan AI.lnk"

[Icons]
Name: "{group}\小言 AI"; Filename: "{app}\{#MyAppPython}"; Parameters: "-E -s ""{app}\{#MyAppLauncher}"" --packaged"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppIconName}"
Name: "{group}\修復小言"; Filename: "{app}\修復小言.bat"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppIconName}"
Name: "{group}\停止小言"; Filename: "{app}\停止小言.bat"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppIconName}"
Name: "{group}\解除安裝 小言 AI"; Filename: "{uninstallexe}"
Name: "{userdesktop}\小言 AI"; Filename: "{app}\{#MyAppPython}"; Parameters: "-E -s ""{app}\{#MyAppLauncher}"" --packaged"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppIconName}"

[Run]
; Register or repair per-user autostart on every install and upgrade: a logon task that
; starts the launcher (the per-user Run key where an account may not create tasks).
Filename: "{app}\{#MyAppPython}"; Parameters: "-E -s ""{app}\{#MyAppLauncher}"" --autostart install"; WorkingDir: "{app}"; Flags: waituntilterminated
; An update launched by Xiaoyan restarts the new build automatically. A normal
; first install keeps the existing optional finish-page choice.
Filename: "{app}\{#MyAppPython}"; Parameters: "-E -s ""{app}\{#MyAppLauncher}"" --packaged"; WorkingDir: "{app}"; Flags: nowait; Check: IsXiaoyanUpdate
Filename: "{app}\{#MyAppPython}"; Parameters: "-E -s ""{app}\{#MyAppLauncher}"" --packaged"; WorkingDir: "{app}"; Description: "現在開啟小言 AI（第一次啟動會準備本機環境）"; Flags: nowait postinstall unchecked skipifsilent; Check: IsNormalInstall

[UninstallRun]
; Remove the logon task before deleting the launcher it points to.
Filename: "{app}\{#MyAppPython}"; Parameters: "-E -s ""{app}\{#MyAppLauncher}"" --autostart remove"; WorkingDir: "{app}"; Flags: waituntilterminated skipifdoesntexist; RunOnceId: "RemoveXiaoyanAutostart"
; Stop the local brain, desktop orb, and child Playwright driver before files are removed.
Filename: "{app}\{#MyAppPython}"; Parameters: "-E -s ""{app}\{#MyAppLauncher}"" --stop"; WorkingDir: "{app}"; Flags: waituntilterminated skipifdoesntexist; RunOnceId: "StopXiaoyanBeforeRemove"

[UninstallDelete]
; Remove the runtime data (env, cache) created after install so uninstall is clean.
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\python311"
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\__pycache__"

[Code]
function IsXiaoyanUpdate: Boolean;
begin
  Result := ExpandConstant('{param:XIAOYANUPDATE|0}') = '1';
end;

function IsNormalInstall: Boolean;
begin
  Result := not IsXiaoyanUpdate;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  OldPython, StopScript: String;
  ResultCode: Integer;
begin
  Result := '';
  // Stop a running copy with the Python it already has and this installer's own stop
  // script (standard library; ends only processes of this install). Before 2026-11-20
  // the old 停止小言.bat ran PowerShell -ExecutionPolicy Bypass to end processes.
  OldPython := ExpandConstant('{app}\python311\pythonw.exe');
  if FileExists(OldPython) then
  begin
    ExtractTemporaryFile('stop.py');
    ExtractTemporaryFile('procs.py');
    Exec(OldPython, '-E -s "' + ExpandConstant('{tmp}\stop.py') + '" "' + ExpandConstant('{app}') + '"',
      ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Sleep(500);
  end
  else
  begin
    StopScript := ExpandConstant('{app}\停止小言.bat');
    if FileExists(StopScript) then
    begin
      Exec(ExpandConstant('{cmd}'), '/C call "' + StopScript + '" /quiet', ExpandConstant('{app}'),
        SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Sleep(800);
    end;
  end;
end;
