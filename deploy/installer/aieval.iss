; Установщик AI Eval для Windows (Inno Setup 6).
;   iscc /DAppVersion=0.7.0 deploy\installer\aieval.iss      → dist\aieval-setup.exe
; Ставится без прав администратора в %LOCALAPPDATA%\Programs\AI Eval, создаёт ярлык в меню «Пуск»
; и деинсталлятор. Данные (база, ключ шифрования) лежат отдельно, в %LOCALAPPDATA%\AIEval,
; и при удалении программы сохраняются.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8C2E5A4F-6B7D-4E1A-9F3C-2D5B7A1E9C40}
AppName=AI Eval
AppVersion={#AppVersion}
AppVerName=AI Eval {#AppVersion}
AppPublisher=AI Eval
AppComments=Graph-based testing of RAG systems
DefaultDirName={autopf}\AI Eval
DefaultGroupName=AI Eval
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\dist
OutputBaseFilename=aieval-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\aieval.exe
UninstallDisplayName=AI Eval
CloseApplications=yes
#ifdef SignCommand
SignTool=signcmd
SignedUninstaller=yes
#endif

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\..\dist\aieval.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\AI Eval"; Filename: "{app}\aieval.exe"
Name: "{autodesktop}\AI Eval"; Filename: "{app}\aieval.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\aieval.exe"; Description: "{cm:LaunchProgram,AI Eval}"; Flags: nowait postinstall skipifsilent
