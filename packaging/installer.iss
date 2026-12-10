; Inno Setup script (https://jrsoftware.org/isinfo.php) for the Windows installer.
; Built by packaging\build_windows.ps1, which passes /DAppVersion=<version>.
;
; - Installs per user (no admin prompt) into %LOCALAPPDATA%\Programs\Asari Desktop.
; - Start-menu shortcut, optional desktop shortcut, uninstaller in "Installed apps".
; - Upgrades in place (fixed AppId); closes a running copy first.
; - User data (%LOCALAPPDATA%\AsariDesktop) and results are kept on uninstall.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{D9B7226D-C589-44E4-8FE0-12F007D25D29}
AppName=Asari Desktop
AppVersion={#AppVersion}
AppVerName=Asari Desktop {#AppVersion}
AppPublisher=Asari project
AppPublisherURL=https://asari.app
DefaultDirName={autopf}\Asari Desktop
DefaultGroupName=Asari Desktop
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=AsariDesktop-{#AppVersion}-windows-x64-setup
SetupIconFile=..\build\icons\icon.ico
UninstallDisplayIcon={app}\AsariDesktop.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no

[Files]
Source: "..\dist\AsariDesktop\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[InstallDelete]
; remove files from the previous version (e.g. renamed libraries)
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\Asari Desktop"; Filename: "{app}\AsariDesktop.exe"
Name: "{autodesktop}\Asari Desktop"; Filename: "{app}\AsariDesktop.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Run]
Filename: "{app}\AsariDesktop.exe"; Description: "Start Asari Desktop"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; stop a running copy (server + any asari job) before removing files
Filename: "{sys}\taskkill.exe"; Parameters: "/IM AsariDesktop.exe /T /F"; Flags: runhidden; RunOnceId: "StopApp"
