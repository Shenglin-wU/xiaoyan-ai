; 小言 AI — Windows 安裝精靈 (Inno Setup 6)。
; Build 目錄(payload + 圖示 + 語言檔)由 build.ps1 透過 /DBuild 傳入。
; 簽署:有程式碼簽章 .pfx 時用 build.ps1 -Pfx ...(見 README.md)。

[Setup]
AppId={{8F3A2C10-58E1-4D77-9A21-3B6FE0AA0001}
AppName=小言 AI
AppVersion=0.6.0
AppPublisher=小言 AI
AppPublisherURL=https://www.twfzai.com
DefaultDirName={autopf}\Xiaoyan AI
DefaultGroupName=小言 AI
DisableProgramGroupPage=yes
OutputDir={#Build}
OutputBaseFilename=XiaoyanAI-Setup
SetupIconFile={#Build}\xiaoyan.ico
UninstallDisplayIcon={app}\xiaoyan.ico
UninstallDisplayName=小言 AI
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
ShowLanguageDialog=no

[Languages]
Name: "zhtw"; MessagesFile: "{#Build}\ChineseTraditional.isl"

[Tasks]
Name: "desktopicon"; Description: "建立桌面捷徑"; GroupDescription: "捷徑："; Flags: checkedonce

[Files]
Source: "{#Build}\xiaoyan.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Build}\payload\newxiaoyan\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\小言 AI"; Filename: "{app}\啟動小言.bat"; WorkingDir: "{app}"; IconFilename: "{app}\xiaoyan.ico"
Name: "{autoprograms}\解除安裝小言 AI"; Filename: "{uninstallexe}"; IconFilename: "{app}\xiaoyan.ico"
Name: "{autodesktop}\小言 AI"; Filename: "{app}\啟動小言.bat"; WorkingDir: "{app}"; IconFilename: "{app}\xiaoyan.ico"; Tasks: desktopicon
; 開機自動啟動對話球(放使用者啟動資料夾,免管理員權限)
Name: "{userstartup}\小言對話球"; Filename: "{app}\啟動小言對話球.bat"; WorkingDir: "{app}"; IconFilename: "{app}\xiaoyan.ico"

[Run]
Filename: "{app}\啟動小言.bat"; Description: "立即啟動小言 AI（會浮出對話球）"; WorkingDir: "{app}"; Flags: shellexec nowait postinstall skipifsilent
